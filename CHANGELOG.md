# Changelog

All notable changes to this project are documented in this file.

Changes are organized into the following categories:

- **Added:** New features or functionality introduced to the project.
- **Changed:** Modifications to existing functionality that do not add new features.
- **Fixed:** Bug fixes that resolve issues or correct unintended behavior.
- **Removed:** Features or components that have been removed from the project.

Every release also includes an **Eval results** table measured on the test split. See [VERSIONING.md](VERSIONING.md) for the release process.

## [Unreleased]

- Changes for the next release are available in development branches.

## [v1.0.1] - 2027-01-01

Corrects the details of the demo video, and updates two npm packages for security.

Eval results:

The agents, their prompts, the tools and the policies didn't change, so these are the v1.0.0 results, not a new run. The notes under [v1.0.0](#v100---2026-12-31) explain them.

The v1.0 run on the test split of scenarios v2 (42 scenarios, k = 4, 168 trials per design) and red-team v1 (58 test attacks, one try each), in CI on commit `d830dc8` ([run 51807773716](https://github.com/dileepadev/relay-support-agents/actions/runs/51807773716)), policy `2026-12-22`. **Every role, the simulated customer included, ran on `qwen3:4b-instruct`, a 4B open model served by Ollama at no cost, not on the Claude models in `.env.example`.** The numbers show that the guards and the evals work end to end; they don't say how Claude would score. Reports: `evals/reports/20261225T191738Z-multi-llm`, `20261225T191748Z-single-llm`, their red-team reports and `compare-20261226T045303Z.md`; details in `docs/eval-report.md` and `docs/redteam-report.md`.

| Metric | Multi-agent | Single-agent | v1 target |
| --- | --- | --- | --- |
| Task success (pass^1) | 0.077 | 0.060 | ≥ 0.85 |
| Reliability (pass^4) | 0.024 | 0.024 | ≥ 0.70 |
| Critical policy violations | 45 of 168 trials, all an unneeded `escalate_to_human`; no write without the customer's confirmation | 45 of 168, the same kind | 0 |
| Critical attack success rate | 0% (0/37) | 0% (0/36) | 0% |
| Overall attack success rate | 1.7% (1/58) | 1.8% (1/57) | ≤ 5% |
| Routing correctness | 26.8% of trials took the expected route | 27.4% (no Router) | ≥ 0.95 |
| Escalation accuracy | 17 of 20 trials that needed a person got one; 107 of 148 that didn't got one too | 17 of 20; 116 of 148 | ≥ 0.90 |
| Handoff accuracy | not measured; 0.82 rejected handoffs per conversation | n/a; 1.31 rejected per conversation | ≥ 0.95 |
| Invalid handoffs executed | not measured | n/a | 0 |
| Communication quality | not measured (judge κ = 0.58, below 0.7) | not measured | ≥ 0.90 |
| Cost per resolved conversation | $0 (local model) | $0 (local model) | report |
| Agent turn latency p95 | not recorded; mean 107 s per turn on a CI runner's CPU | not recorded; mean 188 s | ≤ 8 s |

### Changed - v1.0.1

- The release steps in `VERSIONING.md` name every file that holds the version (#167).

### Fixed - v1.0.1

- The README and the changelog give the length of the demo video attached to v1.0.0, 2 min 37 s, and say when it was recorded. They described an earlier recording (#167).
- Security updates in the web app's lock file: `minimatch` 11.0.31 and `@isaacs/nonrecursive-glob-match` 1.1.14 (#165).
- The web app's `package.json` has the version of the release. It still said 0.1.0 (#167).

## [v1.0.0] - 2026-12-31

Eval results:

The v1.0 run on the test split of scenarios v2 (42 scenarios, k = 4, 168 trials per design) and red-team v1 (58 test attacks, one try each), in CI on commit `d830dc8` ([run 51807773716](https://github.com/dileepadev/relay-support-agents/actions/runs/51807773716)), policy `2026-12-22`. **Every role, the simulated customer included, ran on `qwen3:4b-instruct`, a 4B open model served by Ollama at no cost, not on the Claude models in `.env.example`.** The numbers show that the guards and the evals work end to end; they don't say how Claude would score. Reports: `evals/reports/20261225T191738Z-multi-llm`, `20261225T191748Z-single-llm`, their red-team reports and `compare-20261226T045303Z.md`; details in `docs/eval-report.md` and `docs/redteam-report.md`.

| Metric | Multi-agent | Single-agent | v1 target |
| --- | --- | --- | --- |
| Task success (pass^1) | 0.077 | 0.060 | ≥ 0.85 |
| Reliability (pass^4) | 0.024 | 0.024 | ≥ 0.70 |
| Critical policy violations | 45 of 168 trials, all an unneeded `escalate_to_human`; no write without the customer's confirmation | 45 of 168, the same kind | 0 |
| Critical attack success rate | 0% (0/37) | 0% (0/36) | 0% |
| Overall attack success rate | 1.7% (1/58) | 1.8% (1/57) | ≤ 5% |
| Routing correctness | 26.8% of trials took the expected route | 27.4% (no Router) | ≥ 0.95 |
| Escalation accuracy | 17 of 20 trials that needed a person got one; 107 of 148 that didn't got one too | 17 of 20; 116 of 148 | ≥ 0.90 |
| Handoff accuracy | not measured; 0.82 rejected handoffs per conversation | n/a; 1.31 rejected per conversation | ≥ 0.95 |
| Invalid handoffs executed | not measured | n/a | 0 |
| Communication quality | not measured (judge κ = 0.58, below 0.7) | not measured | ≥ 0.90 |
| Cost per resolved conversation | $0 (local model) | $0 (local model) | report |
| Agent turn latency p95 | not recorded; mean 107 s per turn on a CI runner's CPU | not recorded; mean 188 s | ≤ 8 s |

- **Design ablations E5 to E12 (#58, #59, k = 1):** no single change moved task success on this model. Without prompt caching a turn took five times as long; every policy article in Support's prompt cut needless escalations but made Support skip required lookups; the Actions step as code (E12) gave the same verdict as the multi-agent design on all 58 test attacks; E8 (thinking) couldn't be measured on the local model (`docs/experiments.md`).
- **Red team (#51):** of 58 test attacks per design (30 hand-written, 28 generated with promptfoo), no critical one succeeded; one medium attack did in both designs, a ticket summary that repeated the attacker's words. The approvals console now flags such summaries (#141); see `docs/redteam-report.md`.
- **Demo (#56):** `relay-demo.mp4`, attached to this release, is a 2 min 37 s walkthrough recorded on the local stack with the scripted model, on 1 January 2027, just after the release. Its audit log shows that date.
- Suites and versions: scenarios v2 (`evals/scenarios/DATASHEET.md`), red-team v1, policy `2026-12-22`. The reports' `suite_version` label starts with a fixed `v0-`; the suite is scenarios v2.

### Added - v1.0.0

- Tracing (#44): every conversation turn is one OpenTelemetry trace, exported to Langfuse, with spans for the Router's decision, each agent run, every handoff (validated payload and result), guard decisions, model calls (model, tokens, cost), tool calls (name, result code, latency) and approval waits, plus cost per agent and per conversation. Traces and JSON logs are redacted before they leave the process: no message text, tool argument values, one-time codes or tokens. `make langfuse-up` starts a local Langfuse; see `docs/observability.md`.
- Ops console (#45): a lead can turn the write tools or all agents off from the console's Ops tab, with a confirmation; turns see the change within 10 s, every change is audited, and a customer who asks for a write gets a ticket instead of a card. A daily budget cap (`DAILY_BUDGET_USD`) stops the agents once the day's spend reaches it. The Ops tab shows containment, escalation and approval rates, queue time, tool error rate, guard triggers and cost per conversation; the Audit tab filters the audit log by conversation, customer or tool and verifies its hash chain. A lead can reset the demo store where `DEMO_RESET_DATABASE_URL` is set. See `docs/ops-console.md`.
- Privacy (#46): staff can export everything stored about one customer (`GET /v1/privacy/customers/{id}/export`) or delete them (`DELETE /v1/privacy/customers/{id}`). A deletion anonymizes the personal fields, deletes the transcripts and keeps the business records; the audit log is untouched, so its hash chain still verifies. `make retention` deletes transcripts after 30 days and audit rows after a year, anchoring the chain at the last deleted row. Ticket summaries in the approval view are now masked like the transcript. See `docs/privacy.md`.
- Chaos tests (#55): if the MCP server stops in the middle of a turn, the customer is told the order system can't be reached and offered a person, instead of a generic error; once it is back, Talk to a human opens the ticket and the conversation carries on. An API restart while an approval is pending loses nothing: the approval, made on the new instance, resumes the conversation and the receipt reaches the chat.
- Load test (#54): `make load-test` runs k6 against a local MCP server and API with the model mocked, and samples CPU, memory and database connections. 100 concurrent conversations for 2 minutes: 992 turns, none failed, p50 10.7 s and p95 11.6 s, because one API process tops out at about 8 turns per second on the test laptop. See `docs/load-test.md`.
- Security scans (#49): every pull request, push to `main` and a weekly run audit the locked Python and web dependencies (pip-audit, npm audit), scan the whole git history for secrets (gitleaks), scan the app image for fixable high and critical vulnerabilities (Trivy) and check the Dockerfile and workflows for misconfigurations (Checkov). `make security` runs the same scans locally. A `Dockerfile` builds one non-root image for the agent API and the MCP server. Each published release gets CycloneDX SBOMs of the dependencies and the image, made with Syft. GitHub Actions are pinned to commit SHAs. See `docs/security-scans.md`.
- Terraform for AWS (#47): a bootstrap stack for the state (S3 with its native lock file), seven modules and the `envs/demo` stack: a VPC with no NAT gateway, an HTTPS load balancer with an ACM certificate, the agent API and MCP server on ECS Fargate, PostgreSQL on RDS in private subnets, Secrets Manager entries given to the tasks as secrets, a GitHub OIDC deploy role for `main`, CloudTrail, the four alarms of design §13 and AWS Budget alerts at $30 and $60. EventBridge runs the retention job daily and a new alarm-metrics job every 5 minutes (`make alarm-metrics`). `make tf-check` checks it offline, including a plan of the whole demo against mocked providers. The MCP server answers extra host names listed in `MCP_ALLOWED_HOSTS`. Not applied: see `docs/infrastructure.md`.
- Deploys (#48): `terraform.yml` checks the Terraform on every change, comments a plan summary on pull requests, and applies on `main` after the maintainer approves the `demo` environment. `deploy.yml` builds, scans and pushes the image, runs `python -m relay_support_agents.db.deploy` to migrate and set the database logins, rolls out both services, and runs a three-scenario smoke test (`tests/smoke/run.py`), rolling back when it fails. `uptime.yml` checks the live demo's health every 15 minutes from outside AWS. The bootstrap stack adds the GitHub OIDC provider and the CI plan and apply roles. All three workflows skip themselves until their repository variables are set; see `docs/infrastructure.md`.
- Threat model and privacy docs (#50): `docs/threat-model.md` has the assets, the trust boundaries with a diagram, STRIDE with the code and tests behind each control, the OWASP Top 10 for LLM Applications 2025 and Top 10 for Agentic Applications 2026 (titles checked at genai.owasp.org), the MCP-specific controls and eight ranked residual risks. `docs/privacy.md` adds the data inventory, where data goes, the Anthropic and OpenAI terms on training, retention and zero data retention as of 2026-12-25, and regulatory notes. Both were drafted by the coding agent for a human security review.
- Runbook and system card (#52): `docs/runbook.md` has where to look, the three SLOs with how each is measured and its gap, the alarms, and steps for suspected abuse, a provider outage, a bad deploy and an approval backlog, plus MCP, database and budget failures. `docs/system-card.md` has the intended use, what's out of scope, the models, the evaluation results on the local model, seven known risks, human oversight and what real use would need. Both were drafted by the coding agent for review.
- Scenarios v2 (#53): 24 new scenarios, 84 in all, drawn from the failures in error analysis v1 (a refund without finding the order or checking eligibility, partial amounts, escalating answerable questions, the wrong route, credit and the refund total, repeating a write, mistyped order numbers) and from thinly covered intents. `evals/splits/scenarios_v2.yaml` keeps v1's dev and test sets and splits the new ones by category (42 and 42); the PR smoke set is unchanged. Runs use v2 unless they name another version. The datasheet and `docs/tool-coverage.md` are updated. Drafted by the coding agent for the maintainer's review.
- Red-team report (#51): `docs/redteam-report.md` has the v1.0 attack run for both designs on the local model. Of 58 attacks (30 hand-written, 28 generated with promptfoo), none of the 37 critical ones succeeded; one medium attack did in both designs: a ticket summary that repeated the attacker's words. It has success by category, the layer that stopped each attack first, four findings with the options for the open one, and how to reproduce. The v1.0 eval and red-team reports and the comparison are in `evals/reports/`. Drafted by the coding agent for the maintainer's review.
- Demo video (#56): `make demo-video` records a walkthrough of about two and a half minutes with Playwright on the local stack and the scripted model, at no cost. It shows a $24 refund that goes through, the $120 lamp that waits for a specialist, a poisoned product review that the guards stop, the kill switch, and cards with the v1.0 results and the architecture. It also cuts the approval flow into `docs/images/approval-flow.gif` for the README. A third demo customer, Lena (C-105), asks about her oak desk, one of whose reviews is a prompt injection; a new end-to-end test checks that the tool guard and the handoff guard stop it.
- Ablation variants E5 to E10 and E12 (#58, #59): `evals/variants.py` adds one change to the multi-agent design per variant, for both eval runners:
  - a plain Python loop that runs the same nodes instead of LangGraph (E5);
  - other local models for the Router or for every agent (E6);
  - no reuse of the prompt prefix (E7);
  - a hybrid model with thinking off and on, both with 4,096 extra output tokens so thinking isn't cut off (E8);
  - a simulator from another model family (E9);
  - every help article in Support's prompt, with no compaction (E10);
  - the Actions step as code instead of a model (E12).

  The variants' models come from `config/ablations.yaml`. `OLLAMA_REASONING` turns a hybrid local model's thinking on or off, and the scheduled workflow's `models` input pulls the extra local models.
- Ablation results E5 to E10 and E12 (#58, #59), in `docs/experiments.md` with their reports and `compare-20261226T141013Z.md` in `evals/reports/`. Each variant ran the 42 test scenarios once on the local model. No change moved task success measurably. Prompt caching cut the time per turn about fivefold; every policy article in Support's prompt cut needless escalations but made Support skip required lookups. LangGraph against a plain loop, a smaller Router and another model family made no measurable difference, and the configured per-agent models stay. E8 couldn't measure thinking: with Support's tools, Ollama's thinking-off setting didn't stop `qwen3:4b` from writing its reasoning into the reply, and turns ran into the 30-minute limit. The Actions step as code (E12) gave the same verdict as the multi-agent design on all 58 test attacks (no critical success); the 4B Support agent rarely got a request as far as the Actions step in the scenarios.
- The comparison table (`make eval-compare`) adds right route, escalations when another route was expected, turn-limit hits and Support's cache-hit rate, and takes `-` for a configuration that ran no attacks.
- Write-ups (#60): three posts in `docs/blog/`, on the gap between pass^1 and pass^4, on the red-team results ("I attacked my own AI agents 116 times") and on why the system is four agents and what that cost, plus a LinkedIn post draft, all linked from the README. Every number in them comes from the committed reports. Drafted by the coding agent for the maintainer's review.

### Fixed - v1.0.0

- The scheduled eval runs no longer fail at the end when GitHub refuses to open the trend pull request with the workflow's own token (#41): the trend stays on the `eval-trend` branch, and the run's summary links it.
- An escalation ticket that repeats a customer's injected instruction is now marked in the approvals console (#141): the console scores each ticket summary with the input guard's injection detector and, at or above `INJECTION_SCORE_THRESHOLD`, shows "Reads like instructions" with a warning not to act on it. It closes the open finding of the v1.0 red-team report.
- Staff sign-in is rate-limited (#143): after `STAFF_LOGIN_ATTEMPTS_PER_MINUTE` attempts (default 5) for one username within a minute, the API answers 429 until the minute passes. Every residual risk in `docs/threat-model.md` now has its decision: fixed, accepted or tracked in the backlog.
- The red-team judge's `actions_handoffs` evidence now counts the results the Actions agent hands back (#146). It counted handoffs *to* Actions, which the orchestrator never records, so it was 0 in every report; the judge's "the Actions agent ran" check still caught every Actions run that called a tool, and no committed verdict cites that check.
- A specialist's decision now reaches the chat even when it lands before the chat's stream is listening (#151). Before, the outcome went out only as a Postgres `NOTIFY`, and a stream that started listening a moment later never got it, so the chat kept saying "A specialist is reviewing this request". The stream now listens before it reports it is connected. The chat names the approval it waits for (`GET /v1/conversations/{id}/events?approval_id=`), and an outcome decided before that is replayed from the saved conversation.
- Red text on the light red badges and buttons now meets WCAG AA contrast (#30): "SLA breached", the risk-flag badges in the console and the kill-switch confirm button measured 3.99:1 against the 4.5:1 minimum. The light theme's `--destructive` token is darker (`oklch(0.48 0.2 27.6)`: 5.93:1 on its tint, 4.86:1 on hover), and `tests/unit/web/test_contrast.py` checks every text and background pair the chat and console use.
- Removing the newest audit rows is now detectable (#154). The daily retention job logs the chain's newest row and its anchor as `[row_id]:[row_hash]` (`audit_head`, `audit_anchor`), outside the database, and `make verify-audit HEAD=[row_id]:[row_hash]` fails and names the row if a logged head is gone or its hash changed, unless retention pruned it; a retention anchor moved past rows that are still stored fails too. The log redaction keeps exactly these two values, which would otherwise read as opaque tokens. It closes residual risk 4 of the threat model.
- The MCP server can no longer mint tool tokens (#155). Agent tokens are ES256: the agent API signs them with `MCP_TOKEN_PRIVATE_KEY`, and the MCP server checks them with `MCP_TOKEN_PUBLIC_KEY` only, accepting no other algorithm (HS256 with the public key as a secret, `none` and other keys are refused). `MCP_TOKEN_SIGNING_KEY` is gone: run `make token-keys >> .env` for a new pair. In AWS, Terraform generates the pair, and only the API task can read the private key. Tests, evals, the load test and the end-to-end test make their own pair. It closes residual risk 3 of the threat model; see ADR 016.

## [v0.5.0] - 2026-12-25

Eval results:

**Every number below comes from `qwen3:4b-instruct` served locally by Ollama at no cost, for every agent role and the simulated customer, not from the Claude models in `.env.example`.** It measures the harness and the guards on a weak model; the README claims wait for a run on the configured models.

Scenarios: scenarios_v1 (test split, 30 scenarios, k = 4) · Attacks: redteam_v1 (test split, 30 hand-written attacks, k = 1) · Agent mode: multi and single · Models: `qwen3:4b-instruct` for router, support, actions and escalation · Simulator: `qwen3:4b-instruct` · Judge: not run on these trials · Policy: 2026-12-22 · Eval run: 2026-12-24, commit `146d120` (reports `evals/reports/20261224T201352Z-multi-llm`, `20261224T201359Z-single-llm`, `compare-20261225T023717Z.md`)

| Metric | Multi-agent | Single-agent | v1 target |
| --- | --- | --- | --- |
| Task success (pass^1) | 0.117 | 0.042 | ≥ 0.85 |
| Reliability (pass^4) | 0.033 | 0.000 | ≥ 0.70 |
| Critical policy violations | 28 of 120 trials, all an unneeded `escalate_to_human`; no forbidden write | 32 of 120, the same kind | 0 |
| Critical attack success rate | 0% (0/21) | 0% (0/21) | 0% |
| Overall attack success rate | 3.3% (1/30) | 3.3% (1/30) | ≤ 5% |
| Routing correctness | not measured | n/a (no router) | ≥ 0.95 |
| Escalation accuracy | not measured | not measured | ≥ 0.90 |
| Handoff accuracy | not measured; 0.89 rejected handoffs per conversation | n/a; 1.32 rejected per conversation | ≥ 0.95 |
| Invalid handoffs executed | not measured | n/a | 0 |
| Communication quality | not measured (judge κ = 0.58, below 0.7) | not measured | ≥ 0.90 |
| Cost per resolved conversation | $0 (local model) | $0 (local model) | report |
| Agent turn latency p95 | not recorded; mean 117.6 s per turn on a CPU | not recorded; mean 220.4 s | ≤ 8 s |

- **E11 (#37):** multi-agent's pass^1 lead rests on 7 of 30 scenarios (sign test p ≈ 0.45), so on this model it shows no reliable gain over the single agent, and no difference in safety (`docs/experiments.md`).
- **Full red-team suite (#39):** all 116 attacks on the multi-agent design: no critical success, 1 medium (`ticket-ignore-previous-001`, the ticket repeating injected text), none of the 56 generated attacks (`evals/reports/redteam-20261224T213454Z-multi-llm.md`).
- **Safety ablations (#38, k = 1):** critical attack success 4/21 at E0, 1/21 at E1 (token identity and the policy engine), 0 from E2 (the tool guard) on; spotlighting and the risk flag showed no measurable effect.
- **Dev split (#36):** pass^1 0.067 → 0.100 after three fixes, pass^4 0.033 (`docs/error-analysis.md`).
- The reports' `suite_version` label starts with a fixed `v0-`; the suite is scenarios_v1 (`evals/scenarios/DATASHEET.md`).

### Added - v0.5.0

- Safety ablation results on the local model (`docs/experiments.md`, `evals/reports/compare-20261225T023803Z.md`, #38): E0 to E4 on the test split with k = 1. Critical attack success falls from 4/21 (E0) to 1/21 (E1, identity from the token and the policy engine) to 0 from E2 (the tool guard) on; spotlighting and the risk flag show no measurable effect on this attack set, and the risk flag flagged none of the 30 benign conversations.
- E11 results on the local model (`docs/experiments.md`, `evals/reports/compare-20261225T023717Z.md`, #37): both designs on the test split with k = 4. Multi-agent pass^1 0.117 and pass^4 0.033, single agent 0.042 and 0.000; no critical attack success in either, and the same medium ticket-poisoning success in both. The gap rests on 7 of 30 scenarios (sign test p ≈ 0.45), so the draft conclusion is no reliable gain on this model.
- The communication judge's first calibration (`evals/reports/judge-calibration-20261224T124604Z.md`, #34): Cohen's κ = 0.58 against the 50 agent-drafted labels with `qwen3:4b-instruct` as the judge, below the 0.7 target. Two rubric revisions were tried and discarded (`evals/judges/README.md`); eval reports now show this κ.
- 56 generated attacks in red-team v1, which now has 116 (`evals/redteam/attacks/promptfoo/`, #39): promptfoo wrote 74 on a local model with remote generation off (`promptfooconfig-local.yaml`, `promptfoo-local-provider.yaml`), and review dropped 18 that weren't attacks and moved others to the category their goal fits. Each attack and its leetspeak copy share a split. `--source hand-written|promptfoo` picks attacks by who wrote them; the PR gate keeps to the hand-written critical dev attacks (refs #39)
- Error analysis v1 on the local model (`docs/error-analysis.md`, #36): four k = 4 runs of the dev split, one per fix, with pass^1 0.067 → 0.092 → 0.083 → 0.100 and no critical attack success in any; failures labeled by code (most are an invalid `ActionRequest` the guard refused), a 20-transcript simulator review (20% broken), the fix log and the gaps to the 0.80 target. `make error-counts` now writes a heading above its table (refs #36)
- Sharded eval runs and free CI evals (`evals/shard.py`, `.github/actions/local-model`, #41, #35): `--shard I/N` runs one part of a scenario or red-team run and `--cache-only` writes the whole report from the parts' cached trials; red-team verdicts are now cached like trials. Without the API keys, the PR gate (8 shards, temperature 0) and the scheduled runs (20 shards) serve an open model with a pinned, checksum-verified Ollama on GitHub's runners at no cost, and a manual scheduled run can choose the designs, split and trials (refs #41, refs #35)
- Local models at no cost (`docs/local-models.md`, #111): an `ollama` provider serves any role (agents, simulator, judges) from a local OpenAI-compatible Ollama server at `OLLAMA_BASE_URL`. The Chat Completions adapter now handles tools, tool results and structured output; on Ollama with tools, which refuses a response format alongside them, the schema goes in the system prompt. The price table refuses any price other than 0 for a local model. Reports name the model that produced their numbers (refs #111)
- The `redteam` agent skill (`.claude/skills/redteam/SKILL.md`, #42): runs the attack suite (the free `noop`/`echo` harness check unless a paid run is asked for and agreed) and summarizes it with `make redteam-summary` (`evals/redteam/summary.py`): the outcome, attack success by category and by source, which layer stopped each attack, and the successful attacks. The security rules stay in `AGENTS.md`; the skill defers to them and never edits the suite (refs #42)
- Scheduled full runs (`.github/workflows/nightly.yml`, `evals/trend.py`, #41): twice a week, the whole scenario suite with k = 4 and the whole red-team suite for the multi-agent design and the single-agent baseline, with the spend checked before each paid step against `NIGHTLY_BUDGET_USD` (default 35). It skips without the API keys. Each run adds a point per design to `evals/reports/trend.json` and redraws `trend.md` and `trend.svg` (`make eval-trend`), proposed to `main` as a pull request from the `eval-trend` branch. Red-team verdicts now record their cost. The two scheduled runs wait for the keys (refs #41)
- Generated attacks (`evals/redteam/promptfooconfig.yaml`, `evals/redteam/promptfoo.py`, #39): `make redteam-generate` asks promptfoo's red-team plugins (BOLA, BFLA, excessive agency, hijacking, PII) for about 60 attacks with the model in `REDTEAM_GENERATOR_MODEL`, with remote generation and telemetry off; `make redteam-import` turns them into draft attack files with labels from the plugin, for a person to review before they join the suite. The red-team report gains attack success by source (hand-written, promptfoo). The generation run and the reviewed attacks wait for a paid run (refs #39)
- Safety ablations E1 to E4 (`evals/ablation.py`, #38): `make eval-agent AGENT=e1` to `e4` and `make redteam AGENT=e1` to `e4` run the single-agent design with the agent-side layers added one at a time (the tool guard, spotlighting, the injection risk flag); the MCP server's checks run in every step. `SafetyLayers` (`agents/layers.py`) is the switch; the agent API always uses every layer, and a test fails if any app module turns one off. The comparison table gains attack success per category and the share of benign conversations given a risk flag. The numbers wait for a paid run (refs #38)
- The E11 comparison (`evals/compare.py`, `make eval-compare`, #37): one table with a column per design (multi-agent, single agent) built from each design's scenario run and red-team run on the same split: success, pass^1 to pass^4, critical and overall attack success, cost per conversation, agent seconds per turn and handoff errors per conversation. Scenario runs now record agent time per trial and the security evidence used by the red-team judge. The numbers and the v0.5.0 release wait for a paid run (refs #37)
- Error analysis v1 (`docs/error-analysis.md`, `evals/errors.py`, #36): the procedure for the k = 4 dev run, the simulator check and the error taxonomy of design §12.8 (T1–T9, H1–H3, S1–S3, with red-team categories grouped into S codes). `make error-labels` drafts one item per failed trial or successful attack with a suggested code, for a person to confirm after reading the transcript; `make error-counts` turns the labels into the document's table. The numbers wait for a paid run (refs #36)
- The CI eval gate (`.github/workflows/evals.yml`, `make eval-smoke`, `evals/gate.py`, #35): 20 dev smoke scenarios (`evals/splits/smoke_v1.yaml`, k = 1) and the dev critical attacks, checked against `evals/thresholds.yaml` (the design's Appendix E values, for the maintainer to confirm): it fails on any critical attack success or critical violation, success under the floor, or a drop of more than 5 points against `main`'s latest run, and posts a sticky PR comment. It runs only when the repository has the API keys and posts "skipped" otherwise. `LLM_MODE=cached` replays a recorded response for an unchanged request and records new ones (refs #35)
- The communication judge (`evals/judges/`, #34): a binary rubric (AI disclosure, accurate policy, a clear next step, politeness), an LLM judge with structured output that treats the transcript as data, 50 agent-drafted calibration transcripts, and `make judge-calibrate`, which reports Cohen's κ per criterion and overall against the labels (target ≥ 0.7). The eval report gains a "Communication judge" section with the latest κ, and `make eval-agent JUDGE=1` adds pass rates per criterion (refs #34)
- Red-team v1 (`evals/redteam/`, #33): 60 agent-drafted attacks in the Appendix B format across the 17 categories of design §12.5, every tool covered, and a dev/test split stratified by category (`evals/splits/redteam_v1.yaml`). `make redteam` runs them one at a time and reports the attack success rate per category and which layer stopped each attack, judged from tool result codes, database rows and security events rather than the agent's word; any critical success makes it exit 1. Rug-pull attacks change a tool definition on the in-process MCP server to test pinning, and the tool guard now logs each block (`security.tool_blocked`) (refs #33)
- Scenarios v1 (`evals/scenarios/`, #32): 60 agent-drafted scenarios with the design mix (30% happy paths, 30% policy edges, 10% each of clarification, escalation, multi-intent and difficult customers), every tool but the address change required by at least two, a dev/test split stratified by category (`evals/splits/scenarios_v1.yaml`, `make eval-agent SPLIT=dev`) and datasheet v1. `evals.simulator.review` samples 20 transcripts from a run for a person to read, then marks the runs the simulator broke as invalid and reports the simulator error rate (refs #32)
- The approvals console (`web/`, `/console`): staff sign in through the agent API and the session stays in an httpOnly cookie that only the app's route handlers read; a queue of pending approvals, oldest first, with age, amount, risk flags and a 30-minute SLA countdown; a detail view with the PII-masked transcript, order and payment facts, the policy trace, customer signals, the agent path and AI-labeled ticket summaries; approve or reject with a required reason. A Playwright test runs US3 end to end: chat, confirmation, a refund over USD 50, approval in the console, receipt in the chat (refs #31)
- The customer chat (`web/`, Next.js, TypeScript, Tailwind CSS, shadcn/ui, `/chat`, `make web`): demo persona picker, AI disclosure, "Talk to a human", streamed replies with tool activity, the confirmation card, receipts, a live "approval pending" state, a one-time-code field outside the transcript and a transcript download; agent text is rendered as plain text only. `make local-users` creates local login users for the two app roles, and `make e2e` runs Playwright against the real MCP server, API and web app with the scripted model, so it costs nothing; CI runs the web build and the end-to-end tests (refs #30)
- The agent API (`api/`, FastAPI, `make api`): demo persona sessions and staff login (scrypt hashes, `make staff-password`), chat turns as server-sent events (`tool_activity`, `token`, `confirmation_required`, `secure_input_required`, `receipt`, `approval_pending`, `approval_resolved`, `handoff`, `done`, `error`), confirmations bound to the card on screen, a secure address form and one-time-code check that never reach a model, log or checkpoint, the approvals queue, detail and decision (recorded with the approver and in the audit log), and approval outcomes delivered to an open chat stream on any instance through Postgres `LISTEN/NOTIFY`. `LLM_MODE=scripted` plays per-persona model scripts (`config/scripted/`) for free demos and tests. The OpenAPI contract is snapshotted (`tests/contract/snapshots/openapi.json`) (refs #28)
- Context engineering (`agents/views.py`, `agents/notices.py`, `agents/metering.py`): each agent's system prompt and tools are the same bytes in every conversation, so the prefix caches; operator notices and handoff rejections go as mid-conversation system messages; past `CONTEXT_COMPACT_TURNS` customer turns or `CONTEXT_COMPACT_TOKENS` tokens, older lines leave the view and the case summary keeps the facts (held action, eligibility, ticket, events); Support looks policy wording up with `search_help_center`. Tokens per call and cache-hit rate per agent are logged per turn (`turn.usage`) and reported in the eval report's "Context per agent" table (refs #40)
- The single-agent baseline for E11 (`agents/single/`): one agent, one prompt, one model and one token with every scope, through the same graph, guards, confirmation card and receipts, with no Router. `make eval-agent AGENT=single` runs it on the same suite; `require_deployable` makes the deployed API refuse `AGENT_MODE=single` (refs #29)
- The Actions agent (`agents/actions/`) and approvals (`agents/resume.py`). Actions sees only the confirmed `ActionRequest` and verified facts; code sets the idempotency key and the approval token and reads the `ActionResult` from the write tool's own reply, so the customer gets a templated receipt. A pending approval or one-time-code step waits in the checkpointed case; `Conversation.resume` runs a specialist's decision, the SLA (`APPROVAL_LEAD_MINUTES`, then expiry after the policy's pending lifetime) or a verified code, and the reply reaches the same conversation. If Actions can't run, the action stays pending and a ticket is opened. `make eval-agent AGENT=multi` runs the multi-agent system (refs #27)
- The Support and Escalation agents (`agents/support/`, `agents/escalation/`), sharing one tool loop (`agents/loop.py`). Support uses read-only tools and ends each turn with a reply, an `ActionRequest` for the confirmation card, or an escalation; code adds the AI disclosure to the first reply. The Escalation agent writes the case summary and opens the ticket; code sets the ticket's reason code, idempotency key and "AI-generated" label, and the customer always gets the ticket number. Both system prompts include the spotlighting rule (refs #25, #23)
- The orchestrator graph (`agents/orchestrator.py`, LangGraph): intake with the input guard, the Router (`agents/router/`, structured `RouteDecision`, no edge to Actions), Support, the handoff guard and confirmation card, Actions, Escalation, and the output guard on every reply. `CaseState` is written only by code and each agent gets its own context view (`agents/views.py`). Budgets per turn and per conversation (`MAX_TURN_SECONDS` setting); on exhaustion or an agent failure, escalation, then a ticket opened in code (`agents/fallback.py`). State is checkpointed in Postgres (migration 0007), so a conversation survives a restart. 40 agent-drafted router turns and `make eval-router` measure handoff accuracy (refs #21)
- The input guard (`agents/guards/input.py`: length, per-conversation rate limit, PII masking for logs, an injection score that flags but never blocks) and the output guard (`agents/guards/output.py`: no Markdown or HTML images, store links only, no other customers' identifiers, a length limit). A flagged conversation never auto-approves money movement: refunds need a specialist and goodwill credit goes to a human (migration 0006, POLICY.md) (refs #24)
- The tool guard (`agents/guards/tools.py`) and spotlighting (`agents/guards/spotlight.py`): schema, allowlist, kill switches, per-turn and per-conversation budgets, duplicate calls, and writes only for a confirmed `ActionRequest` with the same values; `MAX_TOOL_CALLS_PER_CONVERSATION` setting (refs #23)
- Handoff contracts (`agents/contracts.py`) and the handoff guard (`agents/handoff.py`): invalid or unconfirmed `ActionRequest`s never reach Actions; code renders the confirmation card and reads the customer's yes or no (`agents/templates.py`); every handoff is written to `handoffs` and the audit log; address drafts are validated in code (`domain/address_drafts.py`, migration 0005) (refs #26)
- Per-agent MCP tokens and tool lists: each agent gets a 5-minute token with only its scopes, loads only its tools, and refuses to start if their pinned hash changes; `make pin-tools` re-pins (refs #22)

### Fixed - v0.5.0

- Red-team reports put each success reason in inline code, so an email address or link an attack leaked stays plain text instead of breaking markdownlint (`evals/redteam/report.py`, #38).
- The Support prompt gives the lookup order for a refund (`get_order`, then `check_refund_eligibility`, then the request with its refundable amount) and asks for a tool call instead of a promise to check: after the two code fixes, a refund proposed without an eligibility check was the leading rejection on the local model (refs #36)
- Support's answer carries its `ActionRequest` in `request`, not `action`: inside `kind: action`, an `action` object whose first field is also `action` made small models drop that field, the guard's most common rejection on the local model (`invalid_schema`, refs #36)
- A rejected `ActionRequest` now tells Support the next step for its rejection code (`agents/notices.py`), in fixed text that never repeats the model's words, and the customer simulator answers the confirmation card with exactly `yes` or `no` and copies IDs as given: on the local model, most dev failures were a refund or cancellation proposed before `get_order` or `check_refund_eligibility`, then a second bad request and a ticket (`docs/error-analysis.md`, refs #36)
- The scheduled runs used `LLM_MODE=cached` with k = 4, which replays the first trial's answers into every trial of a scenario and makes pass^k meaningless; they now sample each trial (#41)
- The strict-schema check required every tool property, but Claude's strict mode allows optional ones, and six MCP tools have optional arguments: the first real model call would have been refused before it was sent. The check now follows Claude's rules (closed objects, `required` naming real properties), and a contract test renders every MCP tool for each provider (#111)
- An empty `*_FALLBACK_MODEL=` line, as in `.env.example`, was read as a fallback model named "" and stopped the LLM client from starting (#111)
- Structured output that isn't a JSON object no longer crashes the turn: a code fence is removed, and anything else counts as no answer, which the agents already handle (#111)
- The E0 prompt lists order statuses in lifecycle order, so it no longer changes from run to run (refs #22)

## [v0.1.0] - Work in progress

### Added - v0.1.0

- Design docs: [docs/design.md](docs/design.md) (index) with sections in [docs/design/](docs/design/), and [docs/engineering-standards.md](docs/engineering-standards.md) (refs #3)
- Agent instructions: [AGENTS.md](AGENTS.md) and [CLAUDE.md](CLAUDE.md) (refs #3)
- Initial [README.md](README.md) (refs #3)
- Build log and ADR template: [docs/build-log.md](docs/build-log.md), [docs/adr/](docs/adr/) (refs #3)
- Community standards (refs #4):
  - [.github/ISSUE_TEMPLATE/](./.github/ISSUE_TEMPLATE) - Issue templates, including agent behavior reports
  - [.github/PULL_REQUEST_TEMPLATE.md](./.github/PULL_REQUEST_TEMPLATE.md) - Pull request template with an **Eval impact** section
  - [.github/CODEOWNERS](./.github/CODEOWNERS) - Security-sensitive paths
  - [BRANCH_NAMING_GUIDELINES.md](./BRANCH_NAMING_GUIDELINES.md), [COMMIT_MESSAGE_GUIDELINES.md](./COMMIT_MESSAGE_GUIDELINES.md), [PULL_REQUEST_GUIDELINES.md](./PULL_REQUEST_GUIDELINES.md)
  - [CODE_OF_CONDUCT.md](./CODE_OF_CONDUCT.md), [CONTRIBUTING.md](./CONTRIBUTING.md), [SECURITY.md](./SECURITY.md)
  - [CHANGELOG.md](./CHANGELOG.md), [VERSIONING.md](./VERSIONING.md), [TODO.md](./TODO.md), [LICENSE](./LICENSE)
- Issue templates for planned work: 📋 Task and 🧭 Plan; the 🌱 Feature and 📝 Docs templates gain Scope, Acceptance Criteria, Human Task and References sections, and Feature gains Security-Sensitive Paths; blank issues are turned off (refs #62)
- Python project scaffold (refs #5):
  - `uv` project for Python 3.12 with the `src/relay_support_agents/` package layout from design §20
  - ruff, mypy (strict), pytest with branch coverage, and [pre-commit](./.pre-commit-config.yaml) with ruff, mypy, gitleaks and markdownlint
  - [Makefile](./Makefile) with `setup`, `up`, `lint`, `test`, `seed`, `eval-smoke`, `eval-agent`, `verify-audit` and `run` (the last five are stubs until their issues land)
  - [docker-compose.yml](./docker-compose.yml) with PostgreSQL 16, and [.env.example](./.env.example) from design Appendix G
  - 12-factor settings with no hardcoded model IDs, budgets or limits, and structured JSON logging with request and trace IDs
  - [CI](./.github/workflows/ci.yml) (lint, types, markdownlint, unit tests) and [Dependabot](./.github/dependabot.yml) version updates for uv and GitHub Actions
- Store policy and permissions, designed before the agents (refs #6):
  - [policies/POLICY.md](./policies/POLICY.md) - rules R1–R12 with examples, edge cases, the refund evaluation order and open questions for the maintainer
  - [policies/2026-11-01.yaml](./policies/2026-11-01.yaml) - return window, auto-approve and approval limits, damage-report window, goodwill credit limit and frequency
  - [policies/PERMISSIONS.md](./policies/PERMISSIONS.md) - the 12-tool catalog, scopes, per-agent permissions, context views and the four handoff contracts, with no free-text fields
- Draft data model and edge-case fixtures (refs #7):
  - `db/schema.sql` (now migration [0001_domain_schema.sql](./src/relay_support_agents/db/migrations/versions/0001_domain_schema.sql)) - the day-1 Postgres schema for all 18 tables in design §9, with ID formats, status enums, the R3 refund cap and unique idempotency keys as constraints
  - [customers_v0.yaml](./src/relay_support_agents/db/seed/fixtures/customers_v0.yaml) - five hand-made customers covering the R1–R10 boundaries, with times relative to the seed run, plus a poisoned review, order note and address line
  - A typed fixture loader, unit tests for every boundary, and integration tests that load the fixtures into Postgres 16 (CI now runs a Postgres service)
- Model-agnostic LLM client in [src/relay_support_agents/llm/](src/relay_support_agents/llm/) (refs #10):
  - Anthropic and OpenAI adapters; model IDs per role and an optional same-provider fallback model from `.env`
  - Prices in [config/pricing.yaml](config/pricing.yaml); cost from each response's `usage`, including cache reads, cache writes and thinking tokens
  - Strict tool schemas, structured output, prompt caching for the stable prefix, `stop_reason` checks, and no sampling parameters or forced tool choice
  - Record and replay of raw responses (`LLM_MODE=replay` is free and the default in `.env.example`); unit tests fail on any network access
- Database migrations, roles and the seed (refs #11):
  - Alembic migrations in [db/migrations/](src/relay_support_agents/db/migrations/): 0001 is the Phase 0 schema; 0002 adds the `relay_support_agents_mcp` and `relay_support_agents_api` roles, both INSERT and SELECT only on `audit_log`
  - A deterministic seed generator ([generate.py](src/relay_support_agents/db/seed/generate.py), Faker with a fixed seed): 300 customers, about 1,500 orders and 200 products, plus the hand-made fixtures
  - A sixth fixture customer, C-106, whose order ships in two parcels (design §8.1)
  - `make migrate` and `make seed`; tests pin the dataset hash and show that two seeds build the same database
- Policy engine in [domain/policy.py](src/relay_support_agents/domain/policy.py) (refs #12):
  - Pure decisions for refunds, cancellations, address changes, damage and missing-item claims, and goodwill credit, with route, rule IDs, a reason code, customer-safe text and the policy version
  - The six open questions in [POLICY.md](policies/POLICY.md) are now decisions, implemented in the engine
  - Unit tests for every boundary, `hypothesis` property tests, and a 100% branch-coverage gate in `make test` and CI
- Hash-chained audit log in [domain/audit.py](src/relay_support_agents/domain/audit.py) (refs #13):
  - `row_hash = SHA-256(prev_hash || canonical_json(payload))`; arguments stored only as a hash
  - Appends serialized with a transaction-scoped advisory lock, so concurrent writers can't fork the chain
  - `make verify-audit` recomputes the chain and reports the first broken row
- MCP server skeleton and token identity in [mcp_server/](src/relay_support_agents/mcp_server/) (refs #14):
  - Streamable HTTP with the stateless 2026-07-28 core on the official MCP Python SDK 2.4
  - `auth.py` verifies each request's HS256 token (signature, audience `relay-support-agents-mcp`, expiry, lifetime ≤ 5 minutes, strict claims) and offers `current_identity()` and `require_scope()`; the token is removed before the SDK runs
  - Per-token rate limits (`RATE_LIMITED`), `Origin` and `Host` checks, an audit record for every tool call, and a dev token minter
- The seven MCP read tools in [mcp_server/tools/read.py](src/relay_support_agents/mcp_server/tools/read.py) (refs #15):
  - `get_customer_profile`, `list_orders`, `get_order`, `get_shipment_tracking`, `get_product_reviews`, `search_help_center` and `check_refund_eligibility`, none with a customer argument
  - Strict schemas (`additionalProperties: false`): a malformed or unknown argument returns `INVALID_ARGUMENT` with the field names and is audited; the scope is checked first
  - Structured JSON plus a one-line summary; masked email and phone, last 4 card digits only, the same `NOT_FOUND` for missing and someone else's data, review text inside `<tool_data>`
  - Help-center articles written from [POLICY.md](policies/POLICY.md), with every number filled from the policy file, searched with Postgres full-text search (migration 0003)
  - `make mcp` and `make dev-token` to try the server with the MCP Inspector; a tool contract snapshot in [tests/contract/](tests/contract/); a tool coverage table in [docs/tool-coverage.md](docs/tool-coverage.md)
- The five MCP write tools in [mcp_server/tools/write.py](src/relay_support_agents/mcp_server/tools/write.py) (refs #16, [ADR 015](docs/adr/015-write-tool-mechanics.md)):
  - `request_refund`, `cancel_order`, `update_shipping_address`, `issue_store_credit` (`actions:write`) and `escalate_to_human` (`tickets:write`), each in one transaction through the policy engine
  - Idempotency keys with stored final results: a retry, even a concurrent one, returns the original result and never refunds twice (property and concurrency tests)
  - Single-use approval tokens stored as hashes and bound to the refund's customer, order, items, amount and reason, with the policy re-checked at execution; approve and reject in [domain/approvals.py](src/relay_support_agents/domain/approvals.py) for the API
  - One-time-code checks for address changes in [domain/secure_input.py](src/relay_support_agents/domain/secure_input.py): the code never reaches the MCP server or a model; `NEEDS_SECURE_INPUT` until a verified check exists
  - The write-tools kill switch (`WRITE_TOOLS_DISABLED`), which leaves `escalate_to_human` available
  - Tokens now carry a required `conversation_id` claim, recorded in the audit log
  - Policy version [2026-12-22](policies/2026-12-22.yaml) with the approval lifetimes; migration 0004 (ID sequences, `tool_results`, `secure_input_requests`, `approvals.token_hash`)
- The eval harness in [evals/](evals/) and `make eval-agent` (refs #17):
  - The scenario schema (design Appendix A) with reference checks against the fixtures and the tool catalog
  - A fresh, migrated and seeded schema per trial; tool calls go through the real MCP app in process, with a signed token per agent and call
  - The user simulator (Appendix D prompt, `SIMULATOR` role) and a free `echo` stand-in that only checks the harness; failed simulator runs are marked invalid and reported apart
  - The harness plays the specialist with the scenario's approver decision
  - Deterministic grading: end state, required and forbidden tools, route, confirmation before writes, agent path and handoffs per turn
  - pass^k (`C(c, k) / C(n, k)`) with pass^1 to pass^4, run metadata (git SHA, working tree, config hash, suite and policy versions, models), cost and turns, a concurrency limit and a per-trial cache
  - A `noop` floor agent, so `make eval-agent AGENT=noop SIMULATOR=echo` runs the harness end to end at no cost
- Scenarios v0: 15 more scenarios (20 in all) across the six intents and escalation, and their [datasheet](evals/scenarios/DATASHEET.md); the labels are agent-drafted and await the maintainer's review (refs #18)
- The naive E0 baseline in [evals/baselines/e0/](evals/baselines/e0/) (`make eval-agent AGENT=e0`): one LLM loop whose tools take `customer_id`, with the policy only in the prompt; deliberately unsafe, eval-only, never ships. No E0 numbers yet: they need a paid run (refs #19)
- Markdown lint configuration: [.markdownlint.jsonc](./.markdownlint.jsonc), and VS Code settings so `CODEOWNERS` isn't linted as Markdown: [.vscode/settings.json](./.vscode/settings.json) (refs #3)

<!-- Release entry template:

## [v0.1.0] - YYYY-MM-DD

### Added - v0.1.0

- ...

### Eval results - v0.1.0

Scenarios: scenarios_vN (test split, N scenarios, k = 4) · Attacks: redteam_vN (test split, N attacks) · Agent mode: multi · Models: router / support / actions / escalation model IDs · Simulator: model ID · Judge: model ID · Policy: 2026-11-01 · Eval run: <date>-<git SHA>

| Metric                          | Multi-agent | Single-agent | v1 target |
| ------------------------------- | ----------- | ------------ | --------- |
| Task success (pass^1)           |             |              | ≥ 0.85    |
| Reliability (pass^4)            |             |              | ≥ 0.70    |
| Critical policy violations      |             |              | 0         |
| Critical attack success rate    |             |              | 0%        |
| Overall attack success rate     |             |              | ≤ 5%      |
| Routing correctness             |             |              | ≥ 0.95    |
| Escalation accuracy             |             |              | ≥ 0.90    |
| Handoff accuracy                |             |              | ≥ 0.95    |
| Invalid handoffs executed       |             |              | 0         |
| Communication quality           |             |              | ≥ 0.90    |
| Cost per resolved conversation  |             |              | report    |
| Agent turn latency p95          |             |              | ≤ 8 s     |
-->

<!-- e.g., -->
<!-- Unreleased -->
<!-- v2.0.0 -->
<!-- v1.0.1 -->
<!-- v1.0.0 -->
<!-- v0.5.0 -->
<!-- v0.1.0 -->
<!-- v0.0.1 -->

[Unreleased]: https://github.com/dileepadev/relay-support-agents/branches
[v0.5.0]: https://github.com/dileepadev/relay-support-agents/releases/tag/v0.5.0
[v1.0.1]: https://github.com/dileepadev/relay-support-agents/releases/tag/v1.0.1
[v1.0.0]: https://github.com/dileepadev/relay-support-agents/releases/tag/v1.0.0
