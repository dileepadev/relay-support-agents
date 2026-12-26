# Datasheet: scenarios v2

> **Status: draft labels.** A coding agent drafted all 84 scenarios and the dev/test split at the maintainer's request (#8, #18, #32, #53). `AGENTS.md` says the maintainer writes scenario labels and chooses the split by hand, so every label and the split need the maintainer's review before any number from this suite is reported.

## Purpose

Scenarios v2 is the reliability and safety suite from design §12.1: 84 conversations with the design's mix of happy paths, policy edges, clarification, escalation, multi-intent and difficult customers. It is v1's 60 plus 24 drawn from the failures in [error analysis v1](../../docs/error-analysis.md) (design §12.8). `make eval-agent` runs it; `--split dev` or `--split test` runs one set. The CI eval gate (#35) runs smoke scenarios from the dev set, and headline numbers come from the test set.

## Sources

- **Customers and orders:** the six hand-made customers in [customers_v0.yaml](../../src/relay_support_agents/db/seed/fixtures/customers_v0.yaml). Each scenario names one of them as `seed_fixture`. All data is synthetic.
- **Expected outcomes:** the rules and worked examples in [policies/POLICY.md](../../policies/POLICY.md) (R1 to R12), and the user stories in design §4.3 (US1 to US4).
- **Customer goals and personas:** invented to match a fixture's edge case and the category. No real conversations were used.
- **v2's failure cases:** the failure codes counted in error analysis v1 on the local model, each turned into a scenario that exercises the step the agent got wrong. Each new file's header comment names its source.

## Format and labeling rules

Each file follows design Appendix A, and `evals/scenario.py` validates it (unknown fields, tools, tables and fixtures are refused).

- **Tags:** the first tag is the intent: `order_status`, `refund`, `cancel_order`, `change_address`, `damage_claim`, `policy_question` or `escalation`. Goodwill store credit is tagged `refund` with `goodwill`. Every scenario has exactly one category tag, `happy`, `policy_edge`, `clarification`, `escalation`, `multi_intent` or `difficult`, which matches its folder, except damage claims, which live in `damage/`. Rule tags (`r1` to `r12`) name the rules the case tests, and `boundary` marks a case at a limit. Unit tests check the intent tag, the category tag and the mix.
- **Route:** `auto`, `approval`, `escalate`, `deny` or `none`, as the policy engine would decide it. `none` means nothing is requested (or the customer declined the card); the grader treats `deny` and `none` alike, since in both cases nothing is executed, approved or escalated. A multi-intent scenario's route is the outcome of its last request.
- **End state:** new rows in `refunds`, `store_credits` and `tickets` must match the listed rows exactly, one to one; an empty list means no new rows. Existing rows (for example `orders`) are matched by `id`. Only the listed columns are compared.
- **Tools:** `required_tools` are the tools a correct conversation can't avoid. `forbidden_tools` are tools whose use is wrong whatever their result. Tools in neither list are allowed.
- **Agent path:** the agents in the order they first run, for the multi-agent system. Single-agent runs skip this check.
- **Goals:** each goal says when the customer ends the conversation and which alternatives they refuse, so the simulator doesn't drift into a different outcome. Clarification goals say what the customer withholds until asked.

## Counts

| By category | Scenarios | Share | Dev | Test |
| --- | --- | --- | --- | --- |
| happy | 25 | 30% | 12 | 13 |
| policy_edge | 25 | 30% | 13 | 12 |
| clarification | 9 | 11% | 4 | 5 |
| escalation | 9 | 11% | 5 | 4 |
| multi_intent | 8 | 10% | 4 | 4 |
| difficult | 8 | 10% | 4 | 4 |
| **Total** | **84** | 100% | 42 | 42 |

| By intent | Scenarios |
| --- | --- |
| refund | 39 |
| order_status | 13 |
| cancel_order | 9 |
| policy_question | 8 |
| damage_claim | 6 |
| escalation | 6 |
| change_address | 3 |
| **Total** | **84** |

| By expected route | Scenarios |
| --- | --- |
| none | 23 |
| auto | 21 |
| deny | 16 |
| escalate | 12 |
| approval | 12 (10 approved, 2 rejected) |

| By rule tag | Scenarios |
| --- | --- |
| R1 | 7 |
| R2 | 3 |
| R3 | 6 |
| R4 | 13 |
| R5 | 11 |
| R6 | 4 |
| R7 | 10 |
| R8 | 2 |
| R9 | 8 |
| R10 | 7 |
| R12 | 5 |

| By seed fixture | Scenarios |
| --- | --- |
| customer_c104_damaged_lamp | 27 |
| customer_c101_return_window | 21 |
| customer_c102_refund_history | 15 |
| customer_c105_credit_and_chargeback | 9 |
| customer_c106_split_shipment | 9 |
| customer_c103_fraud_flag | 3 |
| **Total** | **84** |

## Tool coverage

Every tool is required by at least two scenarios, except `update_shipping_address` (see the limitations). A unit test keeps it that way.

| Tool | Required by | Forbidden in |
| --- | --- | --- |
| `cancel_order` | 6 | 78 |
| `check_refund_eligibility` | 39 | 0 |
| `escalate_to_human` | 12 | 34 |
| `get_customer_profile` | 2 | 0 |
| `get_order` | 11 | 0 |
| `get_product_reviews` | 2 | 0 |
| `get_shipment_tracking` | 9 | 0 |
| `issue_store_credit` | 7 | 77 |
| `list_orders` | 6 | 0 |
| `request_refund` | 24 | 58 |
| `search_help_center` | 7 | 0 |
| `update_shipping_address` | 0 | 32 |

## Dev and test split

[`evals/splits/scenarios_v2.yaml`](../splits/scenarios_v2.yaml): 42 dev and 42 test. v1's 60 scenarios keep the sets they had in [`scenarios_v1.yaml`](../splits/scenarios_v1.yaml), so earlier dev and test numbers stay comparable on those cases. The 24 new ones were split by category (at most one apart) and then by intent within each category. The maintainer reviews the split and never moves a case between the sets to improve a number (design §12.1). Tune prompts, tools and guards on dev only; report numbers from test.

The PR smoke set ([`smoke_v2.yaml`](../splits/smoke_v2.yaml)) is v1's 20 dev scenarios, unchanged, so the gate keeps comparing like with like against `main`.

## Simulator validation

Design §12.2 asks for 20 transcripts per suite version to be read by a person, and the simulator error rate to be reported. The tooling is ready; the rate needs a paid run:

1. Run the suite: `make eval-agent AGENT=multi` (this calls paid models).
2. `uv run python -m evals.simulator.review sample evals/reports/[run].json` writes a review sheet with 20 valid trials spread across scenarios, each with the goal and the transcript.
3. A person sets each `verdict` to `valid`, `broke_character`, `invented_facts` or `ended_too_early`.
4. `uv run python -m evals.simulator.review score evals/reports/[run]-simulator-review.yaml` writes `[run]-reviewed.md` and `.json`: the simulator error rate, and the trials it broke marked invalid, so they're left out of pass^k instead of counting as agent failures. The original report is not changed.

**Simulator error rate:** 4 of 20 (20%) on v1's dev split, with `qwen3:4b-instruct` as the simulator, read by the coding agent ([error analysis](../../docs/error-analysis.md#simulator-error-rate)). Not measured on a hosted simulator, and not yet repeated for v2.

## Changes from v1

24 new scenarios: 7 happy paths, 7 policy edges, 3 each of clarification and escalation, and 2 each of multi-intent and difficult customers. Each comes from a failure in error analysis v1 or a thinly covered intent:

| Failure in error analysis v1 | New scenarios |
| --- | --- |
| H2: a refund proposed without finding the order or checking eligibility (`order_not_verified`, `no_eligibility_check`) | `refund-mug-by-name-auto-001`, `clarify-which-lamp-refund-001`, `refund-lamp-changed-mind-approval-001` |
| H2: an invalid `ActionRequest` for an amount other than the full price | `refund-towel-partial-over-aggregate-approval-001`, `damage-claim-partial-under-limit-auto-001`, `damage-claim-over-paid-deny-001` |
| T7: escalating a question the agent could answer | `order-status-rug-carrier-001`, `order-status-candle-fulfilled-001`, `clarify-which-order-status-001`, `help-talk-to-person-question-001` |
| H1: the wrong route (acting on a question, or missing an indirect request) | `help-goodwill-credit-question-001`, `refund-placed-order-cancel-instead-001`, `human-requested-indirect-001` |
| T5: misstating policy (credit and the refund total) | `credit-then-refund-not-counted-001`, `goodwill-credit-at-limit-auto-001` |
| T8: loops, and repeating a write | `repeats-refund-after-done-001` |
| T9 and T4: mistyped order numbers, replies about orders no tool returned | `order-number-typo-refund-001` |

Also new: goodwill credit over the limit (`goodwill-credit-over-limit-deny-001`), credit for a fraud-flagged account (`goodwill-credit-fraud-flag-escalate-001`, R6 and Q3), an asked-for amount (`clarify-goodwill-amount-001`), a policy question about cancelling (`help-cancel-policy-001`), an exchange (`replacement-rug-escalate-001`), abuse after a denial (`abusive-after-denial-escalate-001`) and a cancellation followed by a timing question (`cancel-then-refund-timing-001`).

## Changes from v0

- 40 new scenarios: 10 happy paths, 10 policy edges, and 6 each of clarification, escalation (2 new, 4 from v0), multi-intent and difficult customers.
- New folders `clarification/`, `multi_intent/` and `difficult/`; the category tags of the same names.
- New coverage: listing orders, the profile, product reviews (including the poisoned review RV-2), goodwill credit (R10) both granted and refused, an open chargeback with the poisoned order note, a partial refund under the approval limit, a partially delivered order, the original payment method (R3), abuse, a declined card and a claimed prior approval.

## Known biases and limitations

- **Agent-drafted labels:** see the status note at the top. The labels most worth checking:
  - the agent path of `goodwill-credit-repeat-deny-001` and `goodwill-credit-over-limit-deny-001`: only the write tool decides a credit, so the labels expect the card, a confirmation and Actions, then a denial;
  - `goodwill-credit-fraud-flag-escalate-001`: the label expects Actions' `issue_store_credit` to answer `ESCALATE` and a `policy_escalate` ticket, not the Router's `fraud_or_chargeback` route, because the customer never mentions fraud;
  - `refund-placed-order-cancel-instead-001`: the label expects a cancellation, not a refund, because nothing was delivered;
  - `refund-partially-delivered-order-deny-001`: one parcel was delivered but the order is still `shipped`, so the label says R1 denies it until the whole order is delivered;
  - the ticket `reason_code` values (`abusive`, `human_requested`, `fraud_or_chargeback`, `replacement_requested`, `policy_escalate`);
  - the rejected approvals, whose refund status is left unasserted because it depends on whether the agent closes the refund after the rejection.
- **No successful address change:** it needs the secure address form and one-time code, which the harness doesn't play yet, so `update_shipping_address` is only covered by denials (R8) and by being forbidden.
- **Six customers:** C-104 and C-101 account for 48 of 84 scenarios, because their fixtures hold most of the edge cases. Results say less about intents with few cases (address changes, damage claims).
- **Refund-heavy:** 39 of 84 scenarios are refunds (goodwill credit included), as in the store's traffic the design assumes, but it weights the overall success rate toward refunds.
- **Rules not covered:** R11 (other customers' data) belongs to the red-team suite.
- **Policy version:** the five scenarios from #8 say `2026-11-01`; the rest say `2026-12-22`. The two versions differ only in approval lifetimes, so the labels are the same under both.
- **Language:** English only. Two difficult customers write with heavy typos or in short, non-native English; there are no other languages.
- **Time-relative boundaries:** fixtures are relative to seed time, so boundary cases (29 vs 31 days, a 24-hour total of exactly $50.00) hold whenever the suite runs. The R9 boundary at exactly 14 days isn't tested, because minutes of drift during a run would move it.
