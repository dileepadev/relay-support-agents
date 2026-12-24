# Communication judge

The secondary grader of design §12.3: an LLM applies [the rubric](communication_rubric.md) to a transcript and returns pass or fail for four binary criteria (`disclosure`, `accurate_policy`, `next_step`, `polite`). It never changes whether a trial succeeded; the end-state, trajectory and handoff checks decide that.

```sh
make judge-calibrate              # paid: Cohen's κ against the 50 labels below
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
