# Eval reports

`make eval-agent` writes one Markdown report and one JSON record per run here, named
`[timestamp]-[agent]-[simulator]`. Commit only the reports that back a release or a README
number (for example the v0.1.0 E0 baseline, #19), and never edit a committed report.

Each report lists the git SHA, the working-tree hash, the config hash, the suite version,
the policy version and the model per role, so a number can be traced back to what produced
it. Runs with the `echo` simulator or the `noop` agent only check the harness: they are not
results.
