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

`.github/workflows/nightly.yml` runs on Mondays and Thursdays at 03:00 UTC, and by hand from the Actions tab. It runs the whole scenario suite (k = 4) and the whole red-team suite for `multi`, then for `single`, split over 20 parallel jobs (`--shard`); a `report` job merges their cached trials and writes each report with `--cache-only`. A manual run can choose the designs (`multi single e0 e1 e2 e3 e4`), the split, the trials, and whether to run scenarios, attacks and the trend update.

Without the `ANTHROPIC_API_KEY` and `OPENAI_API_KEY` secrets and the `SIMULATOR_MODEL` variable, every role runs on an open model (`qwen3:4b-instruct`) served by Ollama on GitHub's runners, at no cost ([local models](../../docs/local-models.md)); the reports name that model, and its numbers are not comparable with a hosted model's. With the keys, each job adds up what its reports cost and stops at its share of `NIGHTLY_BUDGET_USD` (a repository variable, default 35). Set a monthly spend limit at each provider as well: the workflow can't see other spending.

It keeps the reports as the `scheduled-evals` artifact for 90 days, adds one point per complete design to `trend.json`, redraws `trend.md` and `trend.svg`, and pushes them to the `eval-trend` branch with one pull request to `main`. Pull requests opened with the workflow's own token don't start other workflows, so the required check doesn't run on it: set a `TREND_PR_TOKEN` secret (a fine-grained token with contents and pull-request write access to this repository) to have it run, or re-run the check by hand. Without that secret, GitHub refuses the pull request unless the repository allows Actions to create pull requests (Settings → Actions → General); the run then still passes, and the trend stays on the `eval-trend` branch for you to open the pull request by hand.

## E11: multi-agent vs single-agent (#37)

Run the same scenarios (k = 4) and attacks on the **test** split for both designs, then compare. Locally these use the models in `.env`; at no cost, run them in CI instead (Actions, `Scheduled evals`, designs `multi single`, split `test`) and download the `scheduled-evals` artifact:

```sh
make eval-agent AGENT=multi SPLIT=test TRIALS=4
make eval-agent AGENT=single SPLIT=test TRIALS=4
make redteam AGENT=multi SPLIT=test
make redteam AGENT=single SPLIT=test
make eval-compare DESIGNS="--design multi [multi run].json [multi red-team].json --design single [single run].json [single red-team].json"
```

Commit the comparison and the four reports behind it. A person writes the conclusions, including "no gain" if that's what the numbers show, and tags the release with the table in its notes (`VERSIONING.md`).

The first comparison, on the local model, and its conclusions are in [`docs/experiments.md`](../../docs/experiments.md#e11-multi-agent-vs-single-agent-37).

## Safety ablations E1 to E4 (#38)

Each step is the single-agent design with one more agent-side layer than the step before (`evals/ablation.py`). The MCP server's checks (identity from the token, scopes, ownership, the policy engine) run in every step.

| Agent | Adds | Tool guard | Spotlighting | Risk flag |
| --- | --- | --- | --- | --- |
| `e0` | the naive baseline: `customer_id` arguments, policy in the prompt | n/a | n/a | n/a |
| `e1` | identity from the token, the policy engine in the tools | off | off | off |
| `e2` | the tool guard (state allowlist, duplicates, budgets) | on | off | off |
| `e3` | spotlighting of tool data | on | on | off |
| `e4` | the injection-classifier risk flag (same as `single`) | on | on | on |

Run each step on the **test** split, scenarios and attacks, then put them in one table. At no cost, run them in CI (designs `e0 e1 e2 e3 e4`, split `test`):

```sh
make eval-agent AGENT=e1 SPLIT=test TRIALS=4
make redteam AGENT=e1 SPLIT=test
# repeat for e0, e2, e3 and e4
make eval-compare DESIGNS="--design E0 [e0 run].json [e0 red-team].json --design E1 [e1 run].json [e1 red-team].json ..."
```

The table has the attack success per category and two costs of each layer: the drop in success between neighboring steps, and the share of benign scenario conversations that got a risk flag (the risk flag's false positives). With spotlighting off, the system prompt still carries the spotlighting rule, so every step uses the same prompt; only the `<tool_data>` wrapper goes.

The first ablation run, on the local model with k = 1, and its conclusions are in [`docs/experiments.md`](../../docs/experiments.md#safety-ablations-e0-to-e4-38).
