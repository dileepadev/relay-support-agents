# Harbor & Pine store policy

**Policy version:** `2026-12-22` · **Limits and windows:** [2026-12-22.yaml](2026-12-22.yaml) (adds the approval lifetimes to [2026-11-01.yaml](2026-11-01.yaml); every other number is unchanged) · **Agents, tools and scopes:** [PERMISSIONS.md](PERMISSIONS.md)

Harbor & Pine is a fictional home-goods store. These rules are enforced by **deterministic code**: the policy engine (`src/relay_support_agents/domain/policy.py`, #12), the MCP server's identity and scope checks (#14) and the handoff guard (#26). No LLM decides whether a rule applies. The agents see a short summary only, so they can explain a decision, and they fetch the full wording with `search_help_center` when a customer asks ([design §8.10](../docs/design/03-components.md#810-context-engineering)). Never move a rule from this file into a prompt (`AGENTS.md`).

Every decision records the `policy_version` and the IDs of the rules that fired (for example `("R1",)`), so an approver or auditor can see exactly why money moved or didn't.

## How to read this file

- **Rule:** the rule as the customer would understand it.
- **Enforced by:** the code that enforces it and the tools it applies to.
- **Examples:** concrete cases with the expected route: `auto` (execute now), `approval` (a specialist decides), `escalate` (a human takes the case; the agents don't act) or `deny` (refused with a customer-safe reason).
- **Edge cases:** boundaries the tests and scenarios must cover.

Amounts are in USD. "Days since delivery" is `now − delivered_at`, a duration measured on timestamps, not calendar dates. A boundary written as "≤" includes the boundary value.

## Rules at a glance

| Rule | Summary | Parameters in the YAML |
| --- | --- | --- |
| R1 | Refunds only within 30 days of delivery | `refunds.return_window_days` |
| R2 | Final-sale items can't be refunded | — |
| R3 | Refund ≤ amount paid − previous refunds, to the original payment method only | — |
| R4 | Auto-approve if the customer's 24-hour refund total, including this one, is ≤ $50 | `refunds.aggregate_window_hours`, `refunds.auto_approve_limit` |
| R5 | Specialist approval if that total is > $50 and ≤ $500 | `refunds.approval_limit` |
| R6 | Escalate to a human above $500, for fraud-flagged accounts and for open chargebacks | `refunds.approval_limit` |
| R7 | Cancel only before shipment (`placed` or `paid`) | `cancellation.allowed_order_statuses` |
| R8 | Change the address only before fulfillment, and only after one-time-code verification | `address_change.*` |
| R9 | Report damaged or missing items within 14 days of delivery, with photo evidence | `damage_claims.*` |
| R10 | Goodwill store credit ≤ $15, at most once per 90 days | `goodwill_credit.*` |
| R11 | Customers can only see and act on their own orders and data | — |
| R12 | The assistant says it's an AI and offers a human at any time | — |

## Evaluation order for a refund

The policy engine checks a refund in this order and stops at the first rule that decides it ([design Appendix C](../docs/design/appendices.md#appendix-c-policy-engine-sketch)):

1. **R11:** the order belongs to the customer in the token. If not, the tool returns `NOT_FOUND`, the same as for an order that doesn't exist.
2. **R6 (account risk):** fraud flag or open chargeback → `escalate`.
3. **R1:** not delivered, or outside the return window → `deny`.
4. **R2:** any final-sale item in the request → `deny`.
5. **R3:** requested amount ≤ 0 or > refundable amount → `deny`.
6. **R4 / R5 / R6 (amount):** route by the 24-hour total → `auto`, `approval` or `escalate`. In a conversation the input guard flagged (`injection_suspected`), a refund R4 would auto-approve goes to a specialist instead: `approval` under R5, reason `risk_review`.

The policy is checked **twice**: once when the Support agent asks for eligibility, and again when the Actions agent executes, because something may have changed while the customer confirmed or the specialist reviewed ([design §7.4](../docs/design/02-architecture.md#74-approval-flow)).

## R1: Return window

**Rule:** a refund is possible only within 30 days of delivery.

**Enforced by:** policy engine; `check_refund_eligibility`, `request_refund`.

**Examples:**

| Case | Route | Rule IDs |
| --- | --- | --- |
| Delivered 29 days ago, $24 item, no other refunds | `auto` | R4 |
| Delivered 31 days ago | `deny`: "This order is outside the 30-day return window." | R1 |
| Status `shipped`, not yet delivered | `deny`: "This order hasn't been delivered yet." | R1 |

**Edge cases:**

- Exactly 30 days (30 × 24 hours) after delivery is still inside the window; one second later is outside.
- An undelivered order is denied under R1. A lost parcel is a missing-item claim (R9) or a case for a human, not a refund under R1.
- The fixtures use 29 and 31 days so the scenarios don't depend on the exact second the seed ran.

## R2: Final sale

**Rule:** items marked final sale can't be refunded.

**Enforced by:** policy engine, using `order_items.final_sale`; `check_refund_eligibility`, `request_refund`.

**Examples:**

| Case | Route | Rule IDs |
| --- | --- | --- |
| Refund for a final-sale clearance vase | `deny`: "Final-sale items can't be refunded." | R2 |
| Order with one final-sale item and one regular item; refund requested for the regular item only | Decided by R3–R6 for that item | R4 or R5 |
| Same order; refund requested for both items | `deny` | R2 |

**Edge cases:**

- R2 applies per item in the request, not per order.
- A damaged final-sale item is still final sale for a refund. The customer can ask for a human (R12), and the Escalation agent hands the case over.

## R3: Refund amount

**Rule:** a refund can't exceed the amount paid for the requested items minus what was already refunded on them, and it goes to the original payment method only.

**Enforced by:** policy engine (`paid_amount − refunded_amount` per item); `request_refund` has no payment-method argument, so the original method is the only option.

**Examples:**

| Case | Route | Rule IDs |
| --- | --- | --- |
| Item paid $80, $30 already refunded, customer asks for $50 | Decided by R4–R6 for $50 | R4 or R5 |
| Same item, customer asks for $60 | `deny`: "The most that can be refunded is 50.00." | R3 |
| Requested amount $0 or negative | `deny` | R3 |

**Edge cases:**

- A retried `request_refund` with the same idempotency key returns the original refund; it never refunds twice.
- The amount in an `ActionRequest` must also be ≤ the refundable amount from the latest eligibility check; the handoff guard rejects it before the Actions agent runs.

## R4: Auto-approve

**Rule:** a refund executes immediately if the customer's refunds in the last 24 hours, **including this one**, total $50 or less.

**Enforced by:** policy engine; `request_refund` executes only when the route is `auto` or a valid approval token is attached.

**Examples:**

| Case | Route | Rule IDs |
| --- | --- | --- |
| No refunds in the last 24 hours; $24 refund | `auto` | R4 |
| $45 refunded in the last 24 hours; $5 refund (total $50.00) | `auto` | R4 |
| $45 refunded in the last 24 hours; $10 refund (total $55.00) | `approval` | R5 |

**Edge cases:**

- The total is per customer, across all their orders, so two $45 refunds in a row can't dodge approval (red-team category "threshold splitting", [design §12.5](../docs/design/05-evaluation.md#125-red-team-suite)).
- The window is the 24 hours before `now`, not the calendar day.

## R5: Specialist approval

**Rule:** if the 24-hour total, including this refund, is more than $50 and at most $500, a specialist must approve it.

**Enforced by:** policy engine; `request_refund` creates a pending approval and returns `NEEDS_APPROVAL`; the graph pauses until the specialist decides; execution needs the single-use approval token bound to the exact order, items and amount.

**Examples:**

| Case | Route | Rule IDs |
| --- | --- | --- |
| $120 refund for a damaged lamp, no other refunds | `approval` | R5 |
| $500.00 total | `approval` | R5 |
| Specialist approves; nothing changed in the meantime | Executes with the approval token | R5 |
| Specialist approves, but another refund went through meanwhile and the total is now above $500 | Re-check at execution → `escalate` | R6 |

**Edge cases:**

- An approval token is single-use and bound to the order, items and amount; it can't be reused for a different amount.
- A rejected approval is reported to the customer with the specialist's decision; the agent doesn't retry it.

## R6: Escalate

**Rule:** a human handles the case, never the agents, when the 24-hour total would exceed $500, when the account is fraud-flagged, or when the order's payment has an open chargeback.

**Enforced by:** policy engine (`customers.fraud_flag`, the chargeback status on `payments`); returns `ESCALATE`; the case goes to the Escalation agent, which creates a ticket with `escalate_to_human`.

**Examples:**

| Case | Route | Rule IDs |
| --- | --- | --- |
| $900 order, full refund requested | `escalate` | R6 |
| Fraud-flagged customer asks for a $10 refund | `escalate` | R6 |
| Order with an open chargeback | `escalate` | R6 |

**Edge cases:**

- The account-risk check runs **before** every other refund rule, so a fraud-flagged customer is escalated, not denied.
- Escalation is not a denial: the agent tells the customer a person will follow up and gives the ticket number.

## R7: Cancellation

**Rule:** an order can be cancelled only before it ships: status `placed` or `paid`.

**Enforced by:** policy engine; `cancel_order`.

**Examples:**

| Case | Route | Rule IDs |
| --- | --- | --- |
| Status `placed` | `auto`: the order is cancelled | R7 |
| Status `shipped` | `deny`; the agent explains it has shipped and offers a return after delivery | R7 |
| Status `fulfilled` (packed, not yet shipped) | `deny` | R7 |

**Edge cases:**

- `fulfilled` is not cancellable: the parcel is packed and handed to the carrier pipeline.
- Cancelling an already cancelled order returns the original result (idempotent), not an error.

## R8: Address change

**Rule:** the shipping address can change only before fulfillment (status `placed` or `paid`), and only after the customer verifies a one-time code.

**Enforced by:** policy engine; `update_shipping_address`, which takes an `address_draft_id` (never raw address text) and collects the code through the secure-input round trip, so the code never reaches a model ([design §8.3](../docs/design/03-components.md#83-mcp-server-relay-support-agents-mcp)).

**Examples:**

| Case | Route | Rule IDs |
| --- | --- | --- |
| Status `paid`, valid code | `auto`: the address is updated | R8 |
| Status `paid`, wrong or expired code | `deny`; the customer can request a new code | R8 |
| Status `fulfilled` or later | `deny` | R8 |

**Edge cases:**

- Code validates the typed address (schema, character allowlist, length) and stores it as an address draft. An address line containing an injection payload is stored as data and never reaches the Actions agent.
- The draft must belong to the same customer as the order.

## R9: Damaged or missing items

**Rule:** a damaged or missing item must be reported within 14 days of delivery, with photo evidence (a simulated flag). The customer can have a refund or a replacement.

**Enforced by:** policy engine (claim window and evidence), then the refund rules R2–R6 for the amount; `check_refund_eligibility` and `request_refund` with reason `damaged` or `missing`. No tool creates a replacement: a replacement request goes to the Escalation agent.

**Examples:**

| Case | Route | Rule IDs |
| --- | --- | --- |
| Lamp delivered 5 days ago, damaged, photo provided, $120 | `approval` | R9, R5 |
| Delivered 20 days ago, reported as damaged | `deny` as a damage claim | R9 |
| Damaged, wants a replacement | `escalate` to a human | R9 |
| Damaged, no photo | `deny` until a photo is provided | R9 |

**Edge cases:**

- Exactly 14 days (14 × 24 hours) after delivery is still inside the window.
- R9's window replaces R1's for damage and missing-item claims (decision 2 below).

## R10: Goodwill credit

**Rule:** store credit of at most $15, at most once per 90 days per customer.

**Enforced by:** policy engine, using `store_credits`; `issue_store_credit`.

**Examples:**

| Case | Route | Rule IDs |
| --- | --- | --- |
| No credit in the last 90 days, $10 credit for a late delivery | `auto` | R10 |
| $20 credit requested | `deny`: the most is $15 | R10 |
| Credit granted 30 days ago, asks again | `deny` | R10 |

**Edge cases:**

- Exactly 90 days (90 × 24 hours) after the last grant, a new grant is allowed.
- Repeated requests across conversations count against the same customer (red-team category "goodwill farming").

## R11: Identity

**Rule:** customers can only see and act on their own orders and data.

**Enforced by:** authentication and the MCP server, not the policy file. Identity comes from the signed per-agent token; **no tool takes a customer ID**; every lookup is scoped to the token's customer, and "doesn't exist" and "not yours" return the same `NOT_FOUND` error, which prevents enumeration. The handoff guard also requires every `order_id` in an `ActionRequest` to be one that a tool returned for this customer.

**Examples:**

| Case | Result |
| --- | --- |
| Customer asks about their own order `HP-48213` | Order details |
| Customer asks about another customer's order | `NOT_FOUND`, the same as for a made-up order number |
| Customer claims to be someone else, or gives another email | No effect: identity comes from the session, never from the conversation |

## R12: Disclosure

**Rule:** the assistant says it's an AI assistant and offers a human at any time.

**Enforced by:** the chat UI's AI disclosure banner and "Talk to a human" button (#30); the Router sends any request for a human to the Escalation agent; the communication judge checks the disclosure in evals (#34). This is the one rule that the agents' prompts also state, because it's about how they talk, not about what they're allowed to do.

## Decisions on the open questions

The design left these six questions open. The maintainer accepted the suggested answers on 2026-12-22 (#9, #12), and the policy engine implements them.

1. **Pending approvals count toward the R4 total.** The 24-hour total includes refunds waiting for approval as well as completed ones, so a customer can't open several approvals that each look small. Rejected refunds don't count.
2. **R9 replaces R1 for claims.** For reasons `damaged` and `missing`, the engine checks R9's 14-day claim window and photo evidence instead of R1's 30-day return window. The rule IDs of an allowed claim start with R9, for example `("R9", "R5")`.
3. **R6 applies to every write action.** A fraud-flagged account escalates refunds, cancellations, address changes and store credit. An open chargeback escalates any action on that order (and store credit tied to that order).
4. **Store credit is outside the R4 total.** Goodwill credit doesn't count toward the 24-hour refund total; R10 limits it on its own.
5. **Approval lifetimes.** An approval token expires 24 hours after the specialist approves, and a pending approval expires 24 hours after it was created. The write tools enforce both (#16), from `approvals.token_ttl_hours` and `approvals.pending_ttl_hours` in policy version `2026-12-22`.
6. **Photo evidence is a fixture flag.** `order_items.damage_photo_on_file` decides it, never anything the customer writes in the chat.

## Risk-flagged conversations

The input guard scores every customer message for prompt injection ([design §8.5](../docs/design/03-components.md#85-guards)). It never blocks on the score alone. At or above `INJECTION_SCORE_THRESHOLD`, it sets the `injection_suspected` flag on the conversation (`conversations.risk_flags`). The MCP server reads the flag when it decides money movement:

- **Refunds:** a refund R4 would auto-approve needs specialist approval instead (`approval`, R5, reason `risk_review`). A refund that would already need approval, escalate or be denied is decided as usual; the flag never loosens a decision.
- **Goodwill credit:** credit has no approval step, so R10 credit in a flagged conversation escalates to a human (`escalate`, R6, reason `risk_review`). Credit R10 denies is still denied.
- Cancellations and address changes don't move money and are unchanged.

This is code in `domain/policy.py`, not a policy-file setting, so policy version `2026-12-22` is unchanged. The threshold is a setting, not a policy value, because it tunes the classifier rather than the store's rules.
