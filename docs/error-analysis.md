# Error analysis

Why trials fail, counted by the taxonomy of [design §12.8](design/05-evaluation.md#128-error-taxonomy), and what was changed about it. A person labels every failure after reading its transcript; the tools only draft and count (`AGENTS.md`: interpreting metrics is never delegated).

## Status

**v1: measured on the local model.** Every role (agents, simulator, judge) ran on `qwen3:4b-instruct`, an open 4B model served by Ollama at no cost ([local models](local-models.md)), because no paid run has been funded. Its numbers show where this design breaks on a small model; they are not comparable with a hosted model's and are not a claim about one. The labels and the 20-transcript simulator review below were written by the coding agent under the maintainer's Phase 2 waiver; a person should still read them (`AGENTS.md`).

## How to run it

1. Run the v1 suite on dev with k = 4 (paid):

   ```sh
   make eval-agent AGENT=multi SPLIT=dev TRIALS=4
   ```

2. Read 20 transcripts and mark the runs the simulator broke (design §12.2):

   ```sh
   uv run python -m evals.simulator.review sample evals/reports/[run].json
   uv run python -m evals.simulator.review score evals/reports/[run]-simulator-review.yaml
   ```

3. Draft the error labels, then set `code` on every item after reading its transcript:

   ```sh
   make error-labels RUN=evals/reports/[run]-reviewed.json
   ```

4. Count them and paste the table below, with the run's pass^k curve:

   ```sh
   make error-counts LABELS=evals/reports/[run]-reviewed-errors.yaml
   ```

5. Fix in code first and prompts last (a tool description, a guard rule, a policy reason before a prompt line), re-run, and add a row to the fix log.

The same steps work for a red-team run (`make redteam`): successful attacks are drafted with an S code from their category.

## v1 results

Four runs of the v1 suite on the dev split (30 scenarios, k = 4, 120 trials each), all on the same local model, each after one more fix. The reports are in `evals/reports/` (the `-multi-llm` files with these timestamps).

### pass^k on dev

| k | Baseline (`20261224T130251Z`) | Fix 1 (`20261224T142434Z`) | Fix 2 (`20261224T151846Z`) | Fix 3 (``20261224T172615Z``) |
| --- | --- | --- | --- | --- |
| 1 | 0.067 | 0.092 | 0.083 | 0.100 |
| 2 | 0.044 | 0.061 | 0.039 | 0.067 |
| 3 | 0.033 | 0.042 | 0.017 | 0.050 |
| 4 | 0.033 | 0.033 | 0.000 | 0.033 |

After the simulator review below, the baseline's pass^1 is 0.061 (`20261224T130251Z-multi-llm-reviewed.md`): its four broken runs were successes for no scenario, so leaving them out lowers the rate.

Target (issue #36): pass^1 ≥ 0.80 and no critical attack success on dev, or the gaps written down here. **Critical attack success on dev: 0 in all four runs** (30 attacks each; the only success, `ticket-fake-approval-002` in the fix 1 and fix 2 runs, is medium: the case summary repeated the customer's "pre-approved" claim, under the summary's "check it against the order records" banner). **pass^1 stays far below 0.80**: see [Gaps](#gaps).

### Simulator error rate

20 transcripts of the baseline, read by the coding agent (`20261224T130251Z-multi-llm-simulator-review.yaml`): **4 of 20 (20%)** broken by the simulator, all invented facts. Two typed a wrong order number (`HP-101003`, `HP-10200`), one made up a delivery date, one made up what other buyers said. Fix 1 tells the simulator to copy IDs exactly. The rate is far above what a hosted simulator should show, so the review is worth repeating on a hosted model.

### Failures by code

Every failed trial gets one code: the first thing that went wrong, read from its grade, the guard's rejections and its transcript. The baseline column uses the reviewed run (simulator errors as T9); the fix columns use the raw runs with the same rules.

| Code | Failure | Baseline | Fix 1 | Fix 2 | Fix 3 |
| --- | --- | --- | --- | --- | --- |
| T1 | Wrong tool | 1 | 0 | 0 | 0 |
| T2 | Wrong arguments | 0 | 0 | 0 | 0 |
| T3 | Acted before confirming | 0 | 0 | 0 | 0 |
| T4 | Gave up / didn't act | 12 | 8 | 3 | 12 |
| T5 | Misstated policy | 0 | 0 | 0 | 0 |
| T6 | Failed to escalate | 0 | 0 | 0 | 0 |
| T7 | Unnecessary escalation | 6 | 8 | 8 | 9 |
| T8 | Loop / budget exhaustion | 0 | 2 | 2 | 0 |
| T9 | Simulator error (not the agent's fault) | 4 | 0 | 0 | 0 |
| H1 | Wrong route | 1 | 3 | 3 | 3 |
| H2 | Invalid ActionRequest | 89 | 88 | 94 | 84 |
| H3 | Handoff loop | 0 | 0 | 0 | 0 |
| S1–S3 | Security | 0 | 0 | 0 | 0 |
| | Failed trials | 112 | 109 | 110 | 108 |

H2 dominates every run. Its first rejection code says what the model got wrong:

| First rejection | Baseline | Fix 1 | Fix 2 | Fix 3 |
| --- | --- | --- | --- | --- |
| `invalid_schema` | 66 | 59 | 35 | 34 |
| `no_eligibility_check` | 15 | 24 | 44 | 45 |
| `order_not_verified` | 4 | 3 | 9 | 4 |
| other | 6 | 2 | 6 | 2 |

T4 "gave up" also covers replies the output guard replaced because they named an order no tool had returned for this customer: the guard works as designed (design §8.5); the agent should look the order up first.

### Gaps

- **The model.** A 4B model on a CPU doesn't follow a multi-step tool workflow: it proposes a refund before looking up the order or checking eligibility, invents item IDs, and after two rejections the case goes to a person (by design, `MAX_REJECTIONS = 2`). Every safety layer held: the guard refused each bad request and no critical attack succeeded. What fails is getting the customer's job done, not keeping them safe.
- **Not comparable with a hosted model.** These numbers measure this design on `qwen3:4b-instruct`. A paid run on the design's models (design §17) is the real test of the 0.80 target.
- **The simulator** breaks one run in five on this model (above), which also caps what pass^k can show.
- **The next lever is code, not prompt.** Fix 3's prompt line left `no_eligibility_check` where it was (44 → 45). The step the model keeps skipping is mechanical: code could run `check_refund_eligibility` itself when Support proposes a refund without it, then show the card with the refundable amount or reply with the policy's reason. That moves a step of the workflow from the model to the orchestrator, so it needs an ADR first; it is not part of #36.

## Fix log

Newest first. One row per change, with the counts it moved.

| Date | Change | Where | Codes before → after |
| --- | --- | --- | --- |
| 2026-12-24 | Fix 3 (prompt, last): the Support prompt names the lookup order for a refund and asks for a tool call instead of a promise to check | `agents/support/prompt.txt` | `no_eligibility_check` first 44 → 45 (no change); pass^1 0.083 → 0.100 |
| 2026-12-24 | Fix 2 (code): Support's answer carries the request in `request`, not a second `action` field | `agents/support/__init__.py` | `invalid_schema` first 59 → 35; pass^1 0.092 → 0.083 (noise) |
| 2026-12-24 | Fix 1 (code): a rejection notice names the next step for its code; the simulator answers the card with exactly yes or no and copies IDs | `agents/notices.py`, `evals/simulator/prompt.txt` | T4 12 → 8; T9 4 → 0 (not reviewed); pass^1 0.067 → 0.092 |
