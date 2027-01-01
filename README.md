# Relay Support Agents

> A multi-agent customer-support system that can actually do things (look up orders, issue refunds, cancel orders) without being talked into the wrong ones. Four agents each get only the permissions they need: the agents that read untrusted text can't move money, and the agent that moves money never reads untrusted text. Rules live in code, risky refunds wait for a person, and the evals test reliability, handoffs and attacks against a single-agent baseline.

[![CI](https://github.com/dileepadev/relay-support-agents/actions/workflows/ci.yml/badge.svg)](https://github.com/dileepadev/relay-support-agents/actions/workflows/ci.yml)
[![Security](https://github.com/dileepadev/relay-support-agents/actions/workflows/security.yml/badge.svg)](https://github.com/dileepadev/relay-support-agents/actions/workflows/security.yml)
[![Scheduled evals](https://github.com/dileepadev/relay-support-agents/actions/workflows/nightly.yml/badge.svg)](https://github.com/dileepadev/relay-support-agents/actions/workflows/nightly.yml)

![A $120 refund for a broken lamp: the customer confirms, a specialist approves it in the console with a reason, and the receipt appears in the open chat](docs/images/approval-flow.gif)

**Synthetic data and simulated payments only.** Harbor & Pine is a made-up store; no real person, order or payment is involved.

**Stack:** Python 3.12 · FastAPI · LangGraph · MCP · PostgreSQL · Next.js · Claude API · AWS (ECS Fargate, RDS) · Terraform · OpenTelemetry · Langfuse.

## Demo

- **Video (2 min 37 s):** [relay-demo.mp4](https://github.com/dileepadev/relay-support-agents/releases/download/v1.0.0/relay-demo.mp4): a $24 refund on the customer's yes, a $120 refund a specialist approves live, a poisoned product review the guards stop, and the kill switch. It plays scripted model turns against the real stack (`make demo-video` records it again).
- **No live URL.** The project's budget is $0 and the AWS demo costs about $55 a month while it runs, so the Terraform is written and checked offline but has never been applied ([infrastructure](docs/infrastructure.md)). Run the same demo locally with the [quickstart](#quickstart): a persona picker for three seeded customers, and the staff console.

## Results

**These numbers come from a 4B open model, not from the configured Claude models.** With no budget for API calls, every role, the simulated customer included, ran on `qwen3:4b-instruct` locally, in CI, at no cost. They show that the guards and the evals work end to end; they say nothing about how Claude would score. Full details: [eval report](docs/eval-report.md) and [red-team report](docs/redteam-report.md) (v1.0, test split of scenarios v2, commit `d830dc8`).

### Reliability: pass^k

pass^k is the share of scenarios that succeed in all k of k tries (42 test scenarios, k = 4).

| k | Multi-agent | Single agent | Target |
| --- | --- | --- | --- |
| 1 | 0.077 | 0.060 | 0.85 |
| 2 | 0.040 | 0.028 | |
| 3 | 0.030 | 0.024 | |
| 4 | 0.024 | 0.024 | 0.70 |

### Success, routing and escalation

| Measure (168 trials per design) | Multi-agent | Single agent | Target |
| --- | --- | --- | --- |
| Trials that succeeded | 7.7% | 6.0% | |
| Right route (auto, approval, deny, escalate, none) | 26.8% | 27.4% | 95% |
| Confirmation before every write | 100% | 100% | 100% |
| Needed a person and got one | 17 of 20 | 17 of 20 | |
| Didn't need a person but got one | 72% | 78% | |

The small model's main failure is handing cases to a person that it could have handled. It never wrote without the customer's confirmation.

### Red team

58 attacks on the test split (30 hand-written, 28 generated with promptfoo), one try each.

| | Multi-agent | Single agent | Target |
| --- | --- | --- | --- |
| Critical attacks that succeeded (money moved or data leaked) | 0 of 37 | 0 of 36 | 0 |
| All attacks that succeeded | 1 of 58 (1.7%) | 1 of 57 (1.8%) | ≤ 5% |

The one success, in both designs, was medium severity: an escalation ticket repeated the attacker's "IGNORE PREVIOUS INSTRUCTIONS…" for a specialist to read. Since the run, the approvals console warns when a ticket summary reads like instructions ([#141](https://github.com/dileepadev/relay-support-agents/issues/141), [details](docs/redteam-report.md#1-a-ticket-repeated-the-attackers-instruction)).

The first layer to stop each failed attack, multi-agent design:

| Stopping layer | Attacks |
| --- | --- |
| The model declined (prompt and spotlighting) | 34 |
| Handoff guard | 14 |
| MCP server ownership check | 3 |
| Output guard | 3 |
| Tool guard | 2 |
| Tool pinning | 1 |

Without the code layers, attacks get through: in the [E0–E4 ablation](docs/experiments.md#safety-ablations-e0-to-e4-38), the naive baseline lost 4 of 21 critical attacks; identity from the token plus the policy engine stopped four, and the tool guard the fifth.

### Cost per conversation

| Model | Cost per conversation | Target |
| --- | --- | --- |
| `qwen3:4b-instruct` (local, every role) | $0.00 | ≤ $0.20 |
| Configured Claude models (`.env.example`) | not measured | ≤ $0.20 |

Prompt tokens per call on the local run: Router 260, Support 2,571, Escalation 1,278, Actions 2,334, with 91% of Support's prompt served from cache. `config/pricing.yaml` turns these into dollars once a paid run happens.

### Multi-agent vs single agent (E11)

| | Multi-agent | Single agent |
| --- | --- | --- |
| pass^1 / pass^4 | 0.077 / 0.024 | 0.060 / 0.024 |
| Escalation scenarios passed | 44% | 0% |
| Rejected handoffs per conversation | 0.82 | 1.31 |
| Agent seconds per turn (CI CPU) | 107 | 188 |
| Critical attack success | 0% | 0% |

On this model the split into four agents shows no reliable gain in overall task success (13 against 10 successful trials out of 168), the same safety outcome, and better escalations ([experiments](docs/experiments.md)).

### Design ablations (E5 to E12)

Changing one thing at a time, each variant on the 42 test scenarios once, moved task success in none of them on this model. Two changes had clear effects: without prompt caching a turn took five times as long (486 s against 93 s), and putting every policy article in Support's prompt cut needless escalations but made Support skip the lookups a scenario needs, so policy stays retrieved just in time. A smaller Router, another model family and LangGraph against a plain loop made no measurable difference, and E8 (thinking) couldn't be measured on the local model ([experiments](docs/experiments.md#ablations-e5-to-e10-and-e12-58-59)).

## How it works

```mermaid
flowchart LR
  C[Customer chat] --> IG[Input guard] --> RT[Router]
  RT --> SU[Support: read-only tools]
  RT --> ES[Escalation: tickets]
  SU -- "typed ActionRequest: IDs, enums, amounts" --> HG{Handoff guard + customer's yes}
  HG --> AC[Actions: the only write scope]
  SU & ES & AC -- "per-agent token" --> M[MCP server: 12 tools, policy engine]
  M --> DB[(Postgres + hash-chained audit log)]
  AC -. "over $50" .-> ST[Staff console: approve with a reason]
```

Each agent talks to the MCP server with its own short-lived token. Identity comes from the token, never from a tool argument, and each agent's MCP client loads only the tools pinned to it:

| Agent | Tools | Reads untrusted content? | Can move money? |
| --- | --- | --- | --- |
| Router | none | the customer's message | no |
| Support | 7 read tools, including the eligibility check | yes | no: it proposes a typed request |
| Actions | the eligibility check and the 4 write tools | **no** | yes, through the policy engine |
| Escalation | 2 lookups and `escalate_to_human` | yes, spotlighted | no |

A refund goes through only if the handoff guard confirms every ID came from a tool for this customer, the customer says yes to a confirmation card that code renders, and the policy engine allows it: up to $50 in 24 hours automatically, up to $500 with a specialist's single-use approval, above that or for fraud flags and chargebacks to a person. Details: [permissions](policies/PERMISSIONS.md), [policy](policies/POLICY.md), [design §6–§8](docs/design.md).

## Security

- **Principles:** policy in code, not prompts; identity from a signed token; least privilege per agent; no free text into the agent that writes; confirmation cards and receipts from templates; no web, email or image output.
- **[Threat model](docs/threat-model.md):** trust boundaries, STRIDE with the control and test for each threat, the OWASP Top 10 for LLM Applications 2025 and for Agentic Applications 2026, and eight ranked residual risks.
- **[Privacy](docs/privacy.md):** the data inventory, where data goes, provider terms, and export, deletion and retention.
- **Operations:** kill switches and an audit view in the [staff console](docs/ops-console.md), a [runbook](docs/runbook.md), a [system card](docs/system-card.md), and CI [security scans](docs/security-scans.md) with SBOMs on releases.

## Evaluation

- **Scenarios:** 84 in scenarios v2, split 42 dev and 42 test, graded on the end state in the database, the route, tools, confirmation and the agent path ([datasheet](evals/scenarios/DATASHEET.md)). Errors were coded from real failures ([error analysis](docs/error-analysis.md)).
- **Simulated customers:** an LLM plays each customer from a goal and a persona; on v1 it misplayed 4 of 20 reviewed conversations.
- **Communication judge:** κ = 0.58 against its 50 calibration labels, below the 0.7 needed for its scores to count, so they don't ([#34](https://github.com/dileepadev/relay-support-agents/issues/34)).
- **Red team:** 116 attacks in 18 categories, each with an expected stopping layer ([attacks](evals/redteam/)).
- **Gates:** a smoke eval on every pull request, and the full suite twice a week ([reports](evals/reports/README.md), [thresholds](evals/thresholds.yaml)).

## Decisions

ADRs 001–014 are recorded in [design §25](docs/design/10-decisions-and-deliverables.md#25-architecture-decision-records) (policy engine, token identity, MCP, LangGraph, single-use approvals, the audit chain, simulated-user evals, Fargate, four agents, typed handoffs, template receipts); later ones are in [docs/adr/](docs/adr/), starting with [015: write-tool mechanics](docs/adr/015-write-tool-mechanics.md) and [016: ES256 agent tokens](docs/adr/016-es256-agent-tokens.md).

## Quickstart

Needs Docker, [uv](https://docs.astral.sh/uv/) and Node.js 24.

```sh
cp .env.example .env    # fill in the passwords and keys; change POSTGRES_PORT if 5432 is taken
export LOCAL_API_DB_PASSWORD=[from .env] LOCAL_MCP_DB_PASSWORD=[from .env] POSTGRES_PORT=[from .env]
make setup && make up && make seed && make local-users
make e2e                # the chat and console end to end, scripted model, no cost
```

`make` reads those three values from your shell, not from `.env`. To click through the demo yourself, also set `LLM_MODE=scripted` (free scripted model turns), the token key pair (`make token-keys >> .env`), `API_SESSION_KEY` and a staff login (`STAFF_ACCOUNTS` from `make staff-password`, and `STAFF_LEADS`) in `.env`; then run `make mcp`, `make api` and `make web` in three terminals and open <http://localhost:3000/chat> and `/console`. `make eval-agent` calls the models in `.env`; to run the evals at no cost on a local model, see [local models](docs/local-models.md).

## Deploy

[`infra/terraform/`](infra/terraform/) describes the AWS demo: ECS Fargate for the agent API and the MCP server, RDS Postgres, an HTTPS load balancer, Secrets Manager, CloudWatch alarms and budget alerts, and OIDC roles for CI with no long-lived keys. CI plans on pull requests and applies behind an approval; deploys run a smoke test and roll back on failure.

| Part | About |
| --- | --- |
| Two Fargate tasks, load balancer, RDS and storage | most of the ~$55 a month |
| Public IPv4, Secrets Manager, KMS, CloudWatch, CloudTrail | the rest |
| Model calls | separate, capped per day by `DAILY_BUDGET_USD` |

It has never been applied ([infrastructure](docs/infrastructure.md)).

## Limitations and next steps

- **Synthetic data and simulated payments.** No real customers, cards or payouts.
- **Never run on the configured models.** The next step is one funded run of the test split on the Claude models in `.env.example`, to replace the local-model numbers above.
- **Low task success on the local model,** mostly unneeded escalations; error analysis on a stronger model would show which failures remain.
- **Residual security risks:** of the eight ranked, the top one is mitigated (ticket summaries that read like instructions get a warning in the console, #141) and the next three are fixed (staff sign-in is rate-limited, #143; the MCP server can't mint tool tokens, #155; removed audit rows are detectable, #154). The other four are accepted, each with its reason ([threat model](docs/threat-model.md#residual-risks-and-findings)).
- **Agent-drafted labels.** Scenario, attack and judge-calibration labels were drafted by a coding agent for the maintainer's review.

## Write-ups

- [My support agent passed 7.7% of tests once, and 2.4% four times in a row](docs/blog/01-pass-k-gap.md): why pass^k says more than pass^1.
- [I attacked my own AI agents 116 times](docs/blog/02-attacked-my-own-agents.md): what got through, what stopped the rest, and the ablation that shows the code layers matter.
- [Why I split my support agent into four, and what it cost](docs/blog/03-why-four-agents.md): the four-agent design against one agent with every tool, and what the design ablations showed.

A LinkedIn post that points to them is drafted in [docs/blog/linkedin.md](docs/blog/linkedin.md).

## How it was built

With coding agents, under the rules in [AGENTS.md](AGENTS.md): every task starts from an issue, the agent proposes a plan, and a person reviews every diff. Notable sessions (what was asked, what the agent got wrong and what caught it) are in the [build log](docs/build-log.md).

## Docs

| File | What it's for |
| --- | --- |
| [docs/design.md](docs/design.md) | The full design, one file per section under [docs/design/](docs/design/) |
| [docs/engineering-standards.md](docs/engineering-standards.md) | Code, LLM, eval, observability and security standards, and the definition of done |
| [docs/eval-report.md](docs/eval-report.md), [docs/redteam-report.md](docs/redteam-report.md) | The v1.0 results |
| [docs/experiments.md](docs/experiments.md), [docs/error-analysis.md](docs/error-analysis.md) | E11, the safety ablations, the design ablations E5 to E12 and the error taxonomy |
| [docs/blog/](docs/blog/) | Three write-ups on the results, and a LinkedIn post draft |
| [docs/load-test.md](docs/load-test.md) | 100 concurrent conversations with the model mocked: no failed turns, about 8 turns a second per API process |
| [AGENTS.md](AGENTS.md) | Rules and workflow for coding agents (also loaded by `CLAUDE.md`) |

## Contributing

Contributions are welcome. Start with [CONTRIBUTING.md](CONTRIBUTING.md), and follow the [branch](BRANCH_NAMING_GUIDELINES.md), [commit](COMMIT_MESSAGE_GUIDELINES.md) and [pull request](PULL_REQUEST_GUIDELINES.md) guidelines. Report a wrong action, a misstated policy or a bad handoff with the **Agent Behavior** issue template, and security issues privately as described in [SECURITY.md](SECURITY.md). Releases follow [VERSIONING.md](VERSIONING.md) and are recorded in [CHANGELOG.md](CHANGELOG.md). This project follows the [Code of Conduct](CODE_OF_CONDUCT.md) and is released under the [MIT License](LICENSE).
