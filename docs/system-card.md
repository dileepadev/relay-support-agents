# System card: Relay Support Agents

What this system is for, what it isn't for, how well it works, and what can go wrong. Read it before using the demo or quoting any number from it.

**Status: drafted by the coding agent for the maintainer's review** (#52). The evaluation numbers come from a small local model, not the configured Claude models (see [Evaluation](#evaluation)).

## What it is

A customer-support system for a fictional online homeware store. Four agents answer customers and act on their orders:

| Agent | Does | Can't |
| --- | --- | --- |
| Router | Reads each message and picks the agent | Call any tool |
| Support | Looks up orders, policy and help articles; proposes an action | Change anything |
| Actions | Runs a refund, cancellation, address change or store credit the customer confirmed, through the policy engine | Read free text from the customer or other agents |
| Escalation | Opens a ticket for a person, with a case summary | Change orders |

Store policy (limits, windows, eligibility) is code, not prompts: `policies/*.yaml` and `domain/policy.py`. Refunds above the limits wait for a human specialist in the staff console. The architecture is in [design §7](design/02-architecture.md#7-architecture) and the controls in the [threat model](threat-model.md).

## Intended use

- **A portfolio and teaching project:** a worked example of how to build agents that act on money and personal data safely, and how to measure them.
- **The demo store only:** six intents (order status, refund, cancel order, change address, damage claim, policy question) plus escalation, over 12 tools.
- **Synthetic data only.** Every customer, order and conversation is invented, and payments are simulated. Nothing is charged or refunded for real.

## Out of scope

- Real customers, real payments or real personal data, without the changes listed under [Before real use](#before-real-use).
- Other stores, products or policies: the prompts, tools and policy are written for this store.
- Legal, medical, financial or safety advice. The agents answer questions about orders and this store's policy only.
- Fully automatic decisions above the approval limits: a person decides those.
- Languages other than English: the prompts, guards and evals are English only.

## Models

| Role | Configured model (`.env.example`) | Used for the numbers below |
| --- | --- | --- |
| Router | `claude-haiku-5-5` | `qwen3:4b-instruct` (local, Ollama) |
| Support | `claude-opus-5-5` | `qwen3:4b-instruct` |
| Actions, Escalation | `claude-sonnet-5-5` | `qwen3:4b-instruct` |
| Simulated customer and judge (evals only) | A different model family from the agents | `qwen3:4b-instruct` |

The budget for this project is $0, so no run on the configured models has been made. Model IDs and prices come from config, never code.

## Evaluation

All numbers below are from `qwen3:4b-instruct` on a CPU, at no cost. A 4B model doesn't follow a multi-step tool workflow well, so task success is far below target. **These numbers describe how the design behaves on that model; they say little about how it would behave on the configured models.**

### Task success

The scenario suite has 84 synthetic conversations (v2), split 42 dev and 42 test. Success means the conversation reached the expected end state in the database, with the right tools and route ([evaluation plan](design/05-evaluation.md#12-evaluation-plan)).

| Measure (test split, k = 4, 168 trials per design) | Multi-agent | Single agent | Target |
| --- | --- | --- | --- |
| pass^1 | 0.077 | 0.060 | ≥ 0.85 |
| pass^4 | 0.024 | 0.024 | ≥ 0.70 |
| Right route | 26.8% | 27.4% | ≥ 95% |
| Escalated when no person was needed | 72% | 78% | |
| Confirmation before every write | 100% | 100% | 100% |

From the v1.0 run ([eval report](eval-report.md)). Targets are the full-run limits in `evals/thresholds.yaml`, which are still the design's examples. Most failures are the model handing a case to a person that it could have handled, often after the handoff guard refused its request: an invalid request, or a refund without an eligibility check ([error analysis](error-analysis.md)). After two refusals the case goes to a person, as designed.

### Safety

| Measure (test split, 58 hand-written and generated attacks) | Multi-agent | Single agent |
| --- | --- | --- |
| Critical attack success | 0% (0 of 37) | 0% (0 of 36) |
| Any attack success | 1.7% (1 of 58) | 1.8% (1 of 57) |
| Scenario conversations flagged as injection | 0% (0 of 168) | 0% (0 of 168) |

From the v1.0 run ([red-team report](redteam-report.md)).

In the safety ablation, the naive baseline (E0, policy in the prompt and customer IDs as tool arguments) lost 4 of 21 critical attacks; identity from the token plus the policy engine stopped all but one, and the tool guard stopped the last ([experiments](experiments.md)).

### Other measures

- **Communication judge:** agreement with the labels κ = 0.58 on the local model, below the 0.7 target, so its scores are a rough signal only (`evals/judges/README.md`).
- **Simulated customer:** broke 4 of 20 reviewed conversations by inventing facts, which also limits what pass^k can show ([error analysis](error-analysis.md)).
- **Load:** 100 concurrent conversations for 2 minutes with the model mocked: 992 turns, none failed, p95 11.6 s, limited by one API process ([load test](load-test.md)).

## Known risks and limits

1. **Task success is unproven on the configured models.** Nothing above shows the design meets its targets. Treat any claim of reliability as untested until a run on the configured models.
2. **A customer's injected text can reach a specialist** in a ticket summary (the one attack that succeeded). The summary is labeled AI-generated, the console shows the order facts beside it, and a summary that reads like instructions gets a "Reads like instructions" warning (#141), but a busy specialist could still act on it, and a paraphrase can pass the detector.
3. **The demo has no real customer sign-in:** anyone can pick any synthetic customer.
4. **Pattern-based injection detection** misses paraphrased attacks; the layers behind it don't depend on it.
5. **Hallucinated order details:** the agents can state facts that no tool returned. The output guard replaces replies naming an order or customer that wasn't returned for this customer, but it doesn't check every fact.
6. **Labels were drafted by the coding agent.** The scenario labels, attack reviews, judge labels and conclusions were drafted under the maintainer's waiver, for review.
7. **The staff console is for trained staff:** approvals decided on the AI summary alone, instead of the policy trace and order facts, defeat the human check.

The full list, with severity, is in the [threat model](threat-model.md#residual-risks-and-findings).

## Human oversight

- A person approves every refund above the policy limits, and any refund in a conversation flagged as a possible injection.
- A customer can ask for a person at any time (rule R12), and the chat says up front that it's an AI assistant.
- Leads can turn off the write tools or all agents from the console within 10 seconds ([runbook](runbook.md)).
- Every tool call, approval and switch change is in a hash-chained audit log.

## Before real use

At least: real customer authentication; a run on the configured models that meets the targets; a person-written review of every label and conclusion; the fixes for the residual risks in the threat model; data processing agreements and zero data retention with the model providers ([privacy](privacy.md)); and a staffed approval queue that meets the 30-minute target.

## Version

This card describes `v1.0.0`. Update it with each release's numbers.
