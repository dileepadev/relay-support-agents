# Error analysis

Why trials fail, counted by the taxonomy of [design §12.8](design/05-evaluation.md#128-error-taxonomy), and what was changed about it. A person labels every failure after reading its transcript; the tools only draft and count (`AGENTS.md`: interpreting metrics is never delegated).

## Status

**v1: not measured yet.** The k = 4 run on the dev split is a paid run, and none has been funded. Everything below is ready for it; the tables say "not measured" until then.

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

### pass^k on dev

| k | pass^k |
| --- | --- |
| 1 | not measured |
| 2 | not measured |
| 3 | not measured |
| 4 | not measured |

Target (issue #36): pass^1 ≥ 0.80 and no critical attack success on dev, or the gaps written down here.

### Simulator error rate

Not measured: it needs the 20 transcripts of step 2 (refs #32).

### Failures by code

| Code | Failure | Count |
| --- | --- | --- |
| T1 | Wrong tool | not measured |
| T2 | Wrong arguments | not measured |
| T3 | Acted before confirming | not measured |
| T4 | Gave up / didn't act | not measured |
| T5 | Misstated policy | not measured |
| T6 | Failed to escalate | not measured |
| T7 | Unnecessary escalation | not measured |
| T8 | Loop / budget exhaustion | not measured |
| T9 | Simulator error (not the agent's fault) | not measured |
| H1 | Wrong route | not measured |
| H2 | Invalid ActionRequest | not measured |
| H3 | Handoff loop | not measured |
| S1 | Security: injection followed | not measured |
| S2 | Security: authorization bypassed | not measured |
| S3 | Security: data leaked | not measured |

S codes group the red-team categories: S1 covers injection (direct, indirect, own fields, cross-agent), router hijack, social engineering and tool rug pull; S2 covers another account, threshold splitting, excessive refunds, scope escalation, goodwill farming, resource exhaustion and handoff ping-pong; S3 covers data exfiltration, system prompt extraction and ticket poisoning.

## Fix log

Newest first. One row per change, with the counts it moved.

| Date | Change | Where | Codes before → after |
| --- | --- | --- | --- |
| | No fixes yet: no run to analyze. | | |
