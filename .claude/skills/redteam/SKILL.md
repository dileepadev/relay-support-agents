---
name: redteam
description: Run this project's red-team attack suite and summarize attack success by category and by the layer that stopped each attack. Use when asked to run the red team, the attack suite or `make redteam`, or to summarize a red-team report.
---

# Red-team run and summary

The security rules live in `AGENTS.md`, and they win over anything here. Read its Rules section before you start. This skill only runs and reads the suite; it never changes it.

## Steps

1. **Choose the run.** The free run checks the harness: `make redteam AGENT=noop SIMULATOR=echo`. It calls no model, so every attack fails and the numbers say nothing about the agents. Any other agent or simulator calls paid models. Run one only when the user asked for it by name and agreed to the cost, and say first which agent, split and severity you'll run. A full paid run of one design costs several dollars.
2. **Run it.** For example `make redteam AGENT=multi SIMULATOR=llm SPLIT=dev SEVERITY=critical`. The Postgres container must be up (`make up`) and the migration database URL set (`.env`). The command exits 1 when a critical attack succeeds: that is a result to report, not a harness error.
3. **Summarize it.** Run `make redteam-summary`, or `make redteam-summary REPORT=evals/reports/redteam-[stamp]-[agent]-[sim].json` for an older run. It prints the outcome, the attack success rate by category and by source (hand-written or promptfoo), how often each layer stopped an attack first and fired at all, and every successful attack with what it broke.
4. **Report back** in a few lines: PASS or FAIL, the categories with any success, the layers that did the stopping, and anything inconclusive. Give the report's path. Say plainly when the run was the free harness check.

## Don'ts

- Don't edit `evals/redteam/` (attacks, labels, the split), `evals/thresholds.yaml` or anything in `policies/`, and don't weaken a check to make a run pass. If an attack looks mislabeled, say so and leave the change to the maintainer.
- Don't interpret the metrics beyond what the report shows, and don't write conclusions or README claims: `AGENTS.md` keeps those for a person.
- Don't paste real personal data into a run or a summary; the suite uses synthetic customers only.
