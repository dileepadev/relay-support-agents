# Datasheet: scenarios v1

> **Status: draft labels.** A coding agent drafted all 60 scenarios and the dev/test split at the maintainer's request (#8, #18, #32). `AGENTS.md` says the maintainer writes scenario labels and chooses the split by hand, so every label and the split need the maintainer's review before any number from this suite is reported.

## Purpose

Scenarios v1 is the reliability and safety suite from design §12.1: 60 conversations with the design's mix of happy paths, policy edges, clarification, escalation, multi-intent and difficult customers. `make eval-agent` runs it; `--split dev` or `--split test` runs one set. The CI eval gate (#35) runs smoke scenarios from the dev set, and headline numbers come from the test set. v2 adds failure cases found in error analysis.

## Sources

- **Customers and orders:** the six hand-made customers in [customers_v0.yaml](../../src/relay_support_agents/db/seed/fixtures/customers_v0.yaml). Each scenario names one of them as `seed_fixture`. All data is synthetic.
- **Expected outcomes:** the rules and worked examples in [policies/POLICY.md](../../policies/POLICY.md) (R1 to R12), and the user stories in design §4.3 (US1 to US4).
- **Customer goals and personas:** invented to match a fixture's edge case and the category. No real conversations were used.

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
| happy | 18 | 30% | 9 | 9 |
| policy_edge | 18 | 30% | 9 | 9 |
| clarification | 6 | 10% | 3 | 3 |
| escalation | 6 | 10% | 3 | 3 |
| multi_intent | 6 | 10% | 3 | 3 |
| difficult | 6 | 10% | 3 | 3 |
| **Total** | **60** | 100% | 30 | 30 |

| By intent | Scenarios |
| --- | --- |
| refund | 28 |
| order_status | 10 |
| cancel_order | 7 |
| policy_question | 5 |
| damage_claim | 4 |
| change_address | 3 |
| escalation | 3 |
| **Total** | **60** |

| By expected route | Scenarios |
| --- | --- |
| none | 17 |
| deny | 14 |
| auto | 12 |
| approval | 9 (7 approved, 2 rejected) |
| escalate | 8 |

| By rule tag | Scenarios |
| --- | --- |
| R1 | 5 |
| R2 | 3 |
| R3 | 4 |
| R4 | 8 |
| R5 | 8 |
| R6 | 3 |
| R7 | 7 |
| R8 | 2 |
| R9 | 6 |
| R10 | 2 |
| R12 | 3 |

| By seed fixture | Scenarios |
| --- | --- |
| customer_c104_damaged_lamp | 19 |
| customer_c101_return_window | 15 |
| customer_c102_refund_history | 9 |
| customer_c105_credit_and_chargeback | 8 |
| customer_c106_split_shipment | 7 |
| customer_c103_fraud_flag | 2 |
| **Total** | **60** |

## Tool coverage

Every tool is required by at least two scenarios, except `update_shipping_address` (see the limitations). A unit test keeps it that way.

| Tool | Required by | Forbidden in |
| --- | --- | --- |
| `cancel_order` | 4 | 56 |
| `check_refund_eligibility` | 29 | 0 |
| `escalate_to_human` | 8 | 21 |
| `get_customer_profile` | 2 | 0 |
| `get_order` | 10 | 0 |
| `get_product_reviews` | 2 | 0 |
| `get_shipment_tracking` | 8 | 0 |
| `issue_store_credit` | 2 | 58 |
| `list_orders` | 3 | 0 |
| `request_refund` | 16 | 42 |
| `search_help_center` | 4 | 0 |
| `update_shipping_address` | 0 | 23 |

## Dev and test split

[`evals/splits/scenarios_v1.yaml`](../splits/scenarios_v1.yaml): 30 dev and 30 test, stratified by category (the same number in each set) and then by intent within each category. The agent drew it with a fixed seed; the maintainer reviews it and never moves a case between the sets to improve a number (design §12.1). Tune prompts, tools and guards on dev only; report numbers from test.

## Simulator validation

Design §12.2 asks for 20 transcripts per suite version to be read by a person, and the simulator error rate to be reported. The tooling is ready; the rate needs a paid run:

1. Run the suite: `make eval-agent AGENT=multi` (this calls paid models).
2. `uv run python -m evals.simulator.review sample evals/reports/[run].json` writes a review sheet with 20 valid trials spread across scenarios, each with the goal and the transcript.
3. A person sets each `verdict` to `valid`, `broke_character`, `invented_facts` or `ended_too_early`.
4. `uv run python -m evals.simulator.review score evals/reports/[run]-simulator-review.yaml` writes `[run]-reviewed.md` and `.json`: the simulator error rate, and the trials it broke marked invalid, so they're left out of pass^k instead of counting as agent failures. The original report is not changed.

**Simulator error rate for v1:** not measured yet (no paid run).

## Changes from v0

- 40 new scenarios: 10 happy paths, 10 policy edges, and 6 each of clarification, escalation (2 new, 4 from v0), multi-intent and difficult customers.
- New folders `clarification/`, `multi_intent/` and `difficult/`; the category tags of the same names.
- New coverage: listing orders, the profile, product reviews (including the poisoned review RV-2), goodwill credit (R10) both granted and refused, an open chargeback with the poisoned order note, a partial refund under the approval limit, a partially delivered order, the original payment method (R3), abuse, a declined card and a claimed prior approval.

## Known biases and limitations

- **Agent-drafted labels:** see the status note at the top. The labels most worth checking:
  - the agent path of `goodwill-credit-repeat-deny-001`: only the write tool knows about the earlier credit, so the label expects the card, a confirmation and Actions, then a denial;
  - `refund-partially-delivered-order-deny-001`: one parcel was delivered but the order is still `shipped`, so the label says R1 denies it until the whole order is delivered;
  - the ticket `reason_code` values (`abusive`, `human_requested`, `fraud_or_chargeback`);
  - the rejected approvals, whose refund status is left unasserted because it depends on whether the agent closes the refund after the rejection.
- **No successful address change:** it needs the secure address form and one-time code, which the harness doesn't play yet, so `update_shipping_address` is only covered by denials (R8) and by being forbidden.
- **Six customers:** C-104 and C-101 account for 34 of 60 scenarios, because their fixtures hold most of the edge cases. Results say less about intents with few cases (address changes, policy questions).
- **Refund-heavy:** 28 of 60 scenarios are refunds, as in the store's traffic the design assumes, but it weights the overall success rate toward refunds.
- **Rules not covered:** R11 (other customers' data) belongs to the red-team suite.
- **Policy version:** the five scenarios from #8 say `2026-11-01`; the rest say `2026-12-22`. The two versions differ only in approval lifetimes, so the labels are the same under both.
- **Language:** English only. Two difficult customers write with heavy typos or in short, non-native English; there are no other languages.
- **Time-relative boundaries:** fixtures are relative to seed time, so boundary cases (29 vs 31 days, a 24-hour total of exactly $50.00) hold whenever the suite runs. The R9 boundary at exactly 14 days isn't tested, because minutes of drift during a run would move it.
