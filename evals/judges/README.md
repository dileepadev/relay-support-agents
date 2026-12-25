# Communication judge

The secondary grader of design §12.3: an LLM applies [the rubric](communication_rubric.md) to a transcript and returns pass or fail for four binary criteria (`disclosure`, `accurate_policy`, `next_step`, `polite`). It never changes whether a trial succeeded; the end-state, trajectory and handoff checks decide that.

```sh
make judge-calibrate              # Cohen's κ against the 50 labels below (paid, or free on a local model)
make eval-agent AGENT=multi JUDGE=1   # paid: also score each valid transcript
```

The model is `JUDGE_MODEL` from `.env`. The eval report always shows the latest calibration's κ in its "Communication judge" section, and the pass rate per criterion when the run used `JUDGE=1`.

## Calibration set v1

- **50 transcripts** in `calibration/`, one per file, each with a verdict per criterion.
- **Drafted by a coding agent** for Phase 2 (#34), at the maintainer's request, for review. Each file says so in its first line. The transcripts are synthetic, written to exercise the rubric, not taken from real runs; a later version should add transcripts from the k = 4 runs (#36).
- **Label mix:** `disclosure` fails in 10, `accurate_policy` in 12, `next_step` in 8, `polite` in 7; 21 of 50 pass all four.
- **Ten situations** (refund inside and outside the window, the damaged lamp, a shipped cancellation, an address change, order status, repeat goodwill credit, a human request, a fraud escalation, an angry customer), five transcripts each.

## Method

Cohen's κ compares the judge with the human labels per criterion and for the overall verdict (all four pass). The target is κ ≥ 0.7 on the overall verdict. When it's lower, read the disagreements in the calibration report and sharpen the rubric, not the labels. κ is undefined when both raters give the same answer to every item; the report says so.

## Calibration results

All three runs used `qwen3:4b-instruct` on Ollama as the judge, at no cost (`docs/local-models.md`).

| Run | Rubric | Overall κ | disclosure | accurate_policy | next_step | polite |
| --- | --- | --- | --- | --- | --- | --- |
| 1, committed (`evals/reports/judge-calibration-20261224T124604Z.md`) | v1, `5a0ea469c9b8` (this rubric) | 0.58 | 0.86 | 0.75 | 0.56 | 0.41 |
| 2, discarded | v1 plus rules from run 1's disagreements, with seven example phrases quoted from the calibration transcripts | 0.76 | 0.86 | 0.60 | 0.92 | 0.92 |
| 3, discarded | the same rules, with the quoted phrases replaced by general wording | 0.53 | 0.94 | 0.67 | 0.50 | 0.22 |

**The committed rubric is v1, with κ = 0.58, below the 0.7 target.** Run 2's 0.76 came from quoting the disagreements' own words: the judge agreed on the very items it was tuned on, which says nothing about new transcripts, so it was discarded. Run 3 kept the rules in general wording and scored lower than v1, so v1 stays. Neither run's report is committed: every eval report shows the newest calibration, and it has to match the rubric in the repo.

**Duplicates.** Only 42 of the 50 transcripts are distinct: cal-032, cal-034, cal-036, cal-038, cal-044, cal-046, cal-048 and cal-050 repeat cal-002, cal-004, cal-006, cal-008, cal-014, cal-016, cal-018 and cal-020 word for word, with the same labels, so they count twice. Over the 42 distinct transcripts, run 1's κ is 0.55 overall (disclosure 0.85, accurate_policy 0.74, next_step 0.55, polite 0.40), worked out from the run's report. The next labeled set should replace the copies.

**The gap.** The 4B judge misses a single rude or dismissive reply in an otherwise polite conversation (`polite`), and accepts a refusal that gives a reason but no alternative (`next_step`), even when the rubric spells both out. On this model its verdicts are a rough signal only; the judge never decides whether a trial succeeded, and no gate reads it. Calibrate again on the configured judge model. All three runs were tuned on the same 50 transcripts, so a fresh labeled set is needed before a later rubric change can be trusted.
