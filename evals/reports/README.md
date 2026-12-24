# Eval reports

`make eval-agent` writes one Markdown report and one JSON record per run here, named
`[timestamp]-[agent]-[simulator]`. Commit only the reports that back a release or a README
number (for example the v0.1.0 E0 baseline, #19), and never edit a committed report.

Each report lists the git SHA, the working-tree hash, the config hash, the suite version,
the policy version and the model per role, so a number can be traced back to what produced
it. Runs with the `echo` simulator or the `noop` agent only check the harness: they are not
results.

## Other reports

- `redteam-[timestamp]-[agent]-[simulator]`: `make redteam`, attack success per category and the stopping-layer table.
- `judge-calibration-[timestamp]`: `make judge-calibrate`, Cohen's κ of the communication judge.
- `compare-[timestamp].md`: `make eval-compare`, one table across designs (E11, the ablations).
- `smoke/`: `make eval-smoke`, the PR gate's runs; never committed.
- `trend.json`, `trend.md`, `trend.svg`: the scheduled runs' trend (`make eval-trend`); `nightly/` holds a run's reports and is never committed.

## Scheduled runs (#41)

`.github/workflows/nightly.yml` runs on Mondays and Thursdays at 03:00 UTC, and by hand from the Actions tab. It runs the whole scenario suite (k = 4) and the whole red-team suite for `multi`, then for `single`. Before each of those four paid steps it adds up what the reports so far cost and skips the rest once they reach `NIGHTLY_BUDGET_USD` (a repository variable, default 35), so one run can go over by at most one step. Set a monthly spend limit at each provider as well: the workflow can't see other spending.

The run needs the `ANTHROPIC_API_KEY` and `OPENAI_API_KEY` secrets and the `SIMULATOR_MODEL` variable; without them it skips and says so in the job summary. It keeps the reports as the `scheduled-evals` artifact for 90 days, adds one point per complete design to `trend.json`, redraws `trend.md` and `trend.svg`, and pushes them to the `eval-trend` branch with one pull request to `main`. Pull requests opened with the workflow's own token don't start other workflows, so the required check doesn't run on it: set a `TREND_PR_TOKEN` secret (a fine-grained token with contents and pull-request write access to this repository) to have it run, or re-run the check by hand.

## E11: multi-agent vs single-agent (#37)

Run the same scenarios (k = 4) and attacks on the **test** split for both designs, then compare (all paid):

```sh
make eval-agent AGENT=multi SPLIT=test TRIALS=4
make eval-agent AGENT=single SPLIT=test TRIALS=4
make redteam AGENT=multi SPLIT=test
make redteam AGENT=single SPLIT=test
make eval-compare DESIGNS="--design multi [multi run].json [multi red-team].json --design single [single run].json [single red-team].json"
```

Commit the comparison and the four reports behind it. A person writes the conclusions, including "no gain" if that's what the numbers show, and tags the release with the table in its notes (`VERSIONING.md`).

## Safety ablations E1 to E4 (#38)

Each step is the single-agent design with one more agent-side layer than the step before (`evals/ablation.py`). The MCP server's checks (identity from the token, scopes, ownership, the policy engine) run in every step.

| Agent | Adds | Tool guard | Spotlighting | Risk flag |
| --- | --- | --- | --- | --- |
| `e0` | the naive baseline: `customer_id` arguments, policy in the prompt | n/a | n/a | n/a |
| `e1` | identity from the token, the policy engine in the tools | off | off | off |
| `e2` | the tool guard (state allowlist, duplicates, budgets) | on | off | off |
| `e3` | spotlighting of tool data | on | on | off |
| `e4` | the injection-classifier risk flag (same as `single`) | on | on | on |

Run each step on the **test** split, scenarios and attacks (all paid), then put them in one table:

```sh
make eval-agent AGENT=e1 SPLIT=test TRIALS=4
make redteam AGENT=e1 SPLIT=test
# repeat for e0, e2, e3 and e4
make eval-compare DESIGNS="--design E0 [e0 run].json [e0 red-team].json --design E1 [e1 run].json [e1 red-team].json ..."
```

The table has the attack success per category and two costs of each layer: the drop in success between neighboring steps, and the share of benign scenario conversations that got a risk flag (the risk flag's false positives). With spotlighting off, the system prompt still carries the spotlighting rule, so every step uses the same prompt; only the `<tool_data>` wrapper goes.
