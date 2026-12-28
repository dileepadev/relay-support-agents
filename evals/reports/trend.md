# Eval trend

Scheduled runs (`.github/workflows/nightly.yml`): the full suite with k = 4 and the full
red-team suite, for the multi-agent design and the single-agent baseline. Written by
`make eval-trend`; numbers only.

![pass^1 and attack success over time](trend.svg)

| Date | Commit | Design | Split | pass^1 | pass^4 | Critical ASR | Overall ASR | Cost/conv. |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 2026-12-28 | `34179012c9b7` | multi | all | 8.9% | 2.4% | 0.0% | 0.9% | $0.0000 |
| 2026-12-25 | `0815fa22b466` | single | all | 3.3% | 0.0% | 0.0% | 1.7% | $0.0000 |
| 2026-12-25 | `0815fa22b466` | single | all | 4.6% | 0.0% | 0.0% | 0.9% | $0.0000 |
| 2026-12-25 | `0815fa22b466` | multi | all | 8.8% | 1.7% | 0.0% | 0.9% | $0.0000 |
| 2026-12-25 | `0815fa22b466` | multi | all | 10.4% | 5.0% | 0.0% | 1.7% | $0.0000 |
