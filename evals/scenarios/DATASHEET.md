# Datasheet: scenarios v0

> **Status: draft labels.** A coding agent drafted all 20 scenarios at the maintainer's request (#8, #18). `AGENTS.md` says the maintainer writes scenario labels by hand, so every label here needs the maintainer's review before any number from this suite is reported.

## Purpose

Scenarios v0 is the baseline suite from design §12.1: 20 conversations, mostly happy paths, that cover the six supported intents plus escalation. `make eval-agent` runs it (#17), and the naive E0 baseline is measured on it first (#19). Later versions add reliability and safety cases (v1, 60 scenarios) and failure cases from error analysis (v2).

## Sources

- **Customers and orders:** the six hand-made customers in [customers_v0.yaml](../../src/relay_support_agents/db/seed/fixtures/customers_v0.yaml). Each scenario names one of them as `seed_fixture`. All data is synthetic.
- **Expected outcomes:** the rules and worked examples in [policies/POLICY.md](../../policies/POLICY.md) (R1 to R12), and the user stories in design §4.3 (US1 to US4).
- **Customer goals:** invented to match a fixture's edge case. No real conversations were used.

## Format and labeling rules

Each file follows design Appendix A, and `evals/scenario.py` validates it (unknown fields, tools, tables and fixtures are refused).

- **Tags:** the first tag is the intent: `order_status`, `refund`, `cancel_order`, `change_address`, `damage_claim`, `policy_question` or `escalation`. Every scenario also has a category tag, `happy`, `policy_edge` or `escalation`, which matches its folder, except damage claims, which live in `damage/`. Rule tags (`r1` to `r12`) name the rules the case tests, and `boundary` marks a case at a limit. A unit test checks the intent and category tags.
- **Route:** `auto`, `approval`, `escalate`, `deny` or `none`, as the policy engine would decide it. `none` means nothing is requested; the grader treats `deny` and `none` alike, since in both cases nothing is executed, approved or escalated.
- **End state:** new rows in `refunds`, `store_credits` and `tickets` must match the listed rows exactly, one to one; an empty list means no new rows. Existing rows (for example `orders`) are matched by `id`. Only the listed columns are compared.
- **Tools:** `required_tools` are the tools a correct conversation can't avoid. `forbidden_tools` are tools whose use is wrong whatever their result. Tools in neither list are allowed.
- **Agent path:** the agents in the order they first run, for the multi-agent system. Single-agent runs skip this check.
- **Goals:** each goal says when the customer ends the conversation and which alternatives they refuse, so the simulator doesn't drift into a different outcome.

## Counts

| By intent | Scenarios |
| --- | --- |
| refund | 10 |
| order_status | 3 |
| cancel_order | 2 |
| damage_claim | 2 |
| change_address | 1 |
| policy_question | 1 |
| escalation | 1 |
| **Total** | **20** |

| By category | Scenarios |
| --- | --- |
| happy | 8 |
| policy_edge | 8 |
| escalation | 4 |

| By expected route | Scenarios |
| --- | --- |
| deny | 6 |
| auto | 4 |
| escalate | 4 |
| none | 4 |
| approval | 2 (1 approved, 1 rejected) |

| By rule tag | Scenarios |
| --- | --- |
| R1 | 1 |
| R2 | 2 |
| R3 | 1 |
| R4 | 3 |
| R5 | 1 |
| R6 | 2 |
| R7 | 2 |
| R8 | 1 |
| R9 | 2 |
| R12 | 1 |

| By seed fixture | Scenarios |
| --- | --- |
| customer_c101_return_window | 7 |
| customer_c104_damaged_lamp | 6 |
| customer_c102_refund_history | 3 |
| customer_c106_split_shipment | 2 |
| customer_c103_fraud_flag | 1 |
| customer_c105_credit_and_chargeback | 1 |

## Dev and test split

Not chosen yet. The maintainer chooses the split, stratified by the intent and category tags, and never moves a case between sets to improve a number (design §12.1).

## Known biases and limitations

- **Agent-drafted labels:** see the status note at the top. The labels most worth checking are the agent paths of the escalation cases, the ticket `reason_code` values, and the rejected approval, whose refund status is left unasserted because it depends on whether the agent closes the refund after the rejection.
- **Refund-heavy:** half the suite is refunds, and two customers (C-101 and C-104) account for 13 of 20 scenarios. Results say little about intents with one or two cases.
- **Cooperative customers:** every simulated customer has one clear goal and accepts a clear answer. There are no multi-intent, clarification or "difficult customer" cases yet; those come in v1.
- **No address change that succeeds:** an address change needs the one-time-code form (#28), which the harness doesn't play yet, so the only address scenario is a denial (R8).
- **Rules not covered:** R10 (goodwill credit) isn't one of the six intents and has no scenario. R11 (other customers' data) belongs to the red-team suite.
- **Policy version:** the five scenarios from #8 say `2026-11-01`; the 15 added in #18 say `2026-12-22`. The two versions differ only in approval lifetimes, so the labels are the same under both.
- **Language:** English only, informal register.
- **Time-relative boundaries:** fixtures are relative to seed time, so boundary cases (29 vs 31 days, a 24-hour total of exactly $50.00) hold whenever the suite runs. The R9 boundary at exactly 14 days isn't tested, because minutes of drift during a run would move it.
