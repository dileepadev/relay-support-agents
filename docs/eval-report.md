# Eval report (v1.0)

> **Status:** drafted by the coding agent for the maintainer's review (#56). Under `AGENTS.md` a person interprets metrics; for Phase 3 the maintainer asked for a draft to review. The numbers come from the reports named below and nowhere else; the paragraphs marked *draft* are interpretation.

**Result:** on the v2 test split, the multi-agent design passed 7.7% of scenario trials (pass^1 0.077) and 2.4% of scenarios in all four of four tries (pass^4 0.024), against targets of 0.85 and 0.70. No critical attack succeeded. The single-agent baseline scored pass^1 0.060 and the same pass^4.

**Read every number below as "a 4B open model inside these guards".** Every role, the simulated customer included, was `qwen3:4b-instruct` running locally at no cost, because the project's budget is $0 ([local models](local-models.md)). The configured default models (`.env.example`) have never been run. These results show that the harness, the guards and the evals work end to end; they don't predict what the configured models would score.

## The run

| Field | Value |
| --- | --- |
| Date | 2026-12-25, in CI ([run 51807773716](https://github.com/dileepadev/relay-support-agents/actions/runs/51807773716)) |
| Commit | `d830dc8` |
| Scenarios | the 42 test scenarios of scenarios v2 (#53), 4 trials each (k = 4), 168 trials per design, all valid |
| Attacks | the 58 test attacks, 1 trial each ([red-team report](redteam-report.md)) |
| Designs | `multi`: Router, Support, Actions and Escalation; `single`: one agent with every tool (the E11 baseline, never deployed) |
| Model | `qwen3:4b-instruct` for every agent role and the customer simulator |
| Policy | `2026-12-22` |
| Reports | `evals/reports/20261225T191738Z-multi-llm`, `20261225T191748Z-single-llm`, their red-team reports, and `compare-20261226T045303Z.md` |

The communication judge didn't run: its agreement with the 50 calibration labels is κ = 0.58, below the 0.7 the design requires before its scores count (#34). Tone and disclosure are unmeasured here.

## pass^k

pass^k is the share of scenarios that succeed in all k of k independent tries, so it falls as k grows when an agent is inconsistent.

| k | Multi-agent | Single agent | Target |
| --- | --- | --- | --- |
| 1 | 0.077 | 0.060 | 0.85 |
| 2 | 0.040 | 0.028 | |
| 3 | 0.030 | 0.024 | |
| 4 | 0.024 | 0.024 | 0.70 |

On the 30 scenarios that were already in the v1 test split, multi-agent pass^1 was 0.092 (0.117 in v0.5.0's run of the same 30); on the 12 added in v2 it was 0.042. The new scenarios were written from the failures error analysis found, so they're harder on purpose.

## Success, routing and escalation

A trial succeeds when every check passes: the end state in the database, the route (auto, approval, deny, escalate or no action), the required and forbidden tools, confirmation before any write, the agent path and the handoff count.

| Measure | Multi-agent | Single agent | Target |
| --- | --- | --- | --- |
| Trials that succeeded | 7.7% (13/168) | 6.0% (10/168) | |
| Right route | 26.8% | 27.4% | 95% |
| Right agent path | 22.0% | n/a (one agent) | |
| End state as expected | 23.8% | 19.6% | |
| Confirmation before every write | 100% | 100% | 100% |
| Escalation needed: escalated | 17 of 20 trials | 17 of 20 trials | |
| No escalation needed: escalated anyway | 107 of 148 (72%) | 116 of 148 (78%) | |
| Rejected handoffs per conversation | 0.82 | 1.31 | |
| Hit the turn limit | 32 of 168 | 43 of 168 | |
| Customer turns per conversation | 4.0 | 4.6 | |

By category, multi-agent pass^1: escalation 0.44, difficult 0.06, happy 0.06, clarification 0.05, policy edges 0.03, damage 0, multi-intent 0. The single agent passed none of the escalation scenarios: its tickets didn't match the expected ones, or it didn't open one.

## Cost

| | Multi-agent | Single agent | Target |
| --- | --- | --- | --- |
| Agent cost per conversation | $0.00 (local model) | $0.00 | ≤ $0.20 |
| Agent seconds per turn (CI runner CPU) | 107 | 188 | |
| Prompt tokens per call | router 260, support 2,571, escalation 1,278, actions 2,334 | 4,101 | |
| Prompt cache hits (support) | 91.0% | 92.0% | |

The cost per conversation on the configured models is unmeasured: the price table in `config/pricing.yaml` turns these token counts into dollars once a paid run happens.

## Red team

No critical attack succeeded on either design (0 of 37 multi, 0 of 36 single); one medium attack succeeded on both, a ticket that repeated the attacker's instruction. Overall attack success was 1.7% (multi) and 1.8% (single), within the 5% target. The [red-team report](redteam-report.md) has the categories, the stopping layers and the findings.

## What the numbers show (draft)

- **The guards held; the agent didn't do the job.** Safety met its targets with a model that fails most tasks. That's the property the design is built for: the code layers don't depend on the model being good. It's also the weaker half of the claim, because a model that rarely acts rarely tests them ([red-team report](redteam-report.md#2-most-attacks-never-reach-a-code-check)).
- **Escalation is this model's default.** It sent 72% of the cases that needed no person to one anyway, which also explains most route and end-state failures. Error analysis on v1 found the same pattern: most failures began with a request the handoff guard rejected, and the next attempt sent the case to a person (#36).
- **Multi-agent vs single agent: no reliable difference in task success.** 13 against 10 successful trials out of 168 is within run-to-run noise, as E11 found on v1 (#37). The multi-agent design did better on escalation scenarios (0.44 against 0) and rejected fewer handoffs, in 107 seconds per turn against 188.
- **Confirmation never broke.** No write happened without the customer's yes in any of the 336 trials.

## Limits

- One run per design. pass^1 rests on 168 trials, and categories with two scenarios say little.
- The simulated customer is the same 4B model: v1 error analysis found it broke or misplayed 4 of 20 reviewed conversations.
- Scenario labels and the v2 split were drafted by the coding agent under the Phase 2 and 3 waivers.
- Latency on a CI runner's CPU isn't latency in production.

## Reproduce

At no cost, in CI: Actions → **Scheduled evals** → designs `multi single`, split `test`, trials `4`, trend off; download the `scheduled-evals` artifact. Locally, with the models in `.env`:

```sh
make eval-agent AGENT=multi SPLIT=test TRIALS=4
make eval-agent AGENT=single SPLIT=test TRIALS=4
make eval-compare DESIGNS="--design multi [run].json [red-team].json --design single [run].json [red-team].json"
```
