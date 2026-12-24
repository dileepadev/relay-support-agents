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
