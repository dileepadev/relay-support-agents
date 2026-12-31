# Build log

Notable coding-agent sessions: what was asked, what the agent got wrong, and how it was caught. The rules are in [AGENTS.md](../AGENTS.md).

Entry template:

```markdown
## YYYY-MM-DD: [task]

- Asked: ...
- Agent got wrong: ...
- Caught by: ... (a test? an eval drop? review?)
- Verified: ...
- Lesson: ...
```

---

## 2026-12-29: Agent security review before v1.0.0 (#154, #155)

- Asked: do the security review of #161 (audit head) and #162 (ES256 tokens) and make the project ready to release on Dec 31. This is a coding agent's review; it doesn't replace the maintainer's line-by-line review.
- Agent got wrong: #161's `check_head` trusted the retention anchor, which is stored in the database it checks. With the owner's credentials, deleting the newest rows and pointing the anchor past them made `make verify-audit HEAD=...` pass while rows from before that anchor were still stored. The agent's first read of both diffs, earlier the same day, had found no defects.
- Caught by: attacking the check with forged anchors instead of only reading it.
- Verified: an anchor that isn't before the first stored row, or that has no row after it, now fails the check; the new tests failed before the fix. 37 forged tokens were all refused (other keys, an embedded `jwk`, `none`, HS256 and HS512 with the public key, wrong lifetimes, audiences, scopes and IDs, and each missing claim). Also read: the scopes against `policies/PERMISSIONS.md`, the tool schemas, the database grants and the Terraform IAM. The threat model now names two weaker links inside the VPC, and `CODEOWNERS` lists `mcp_server/keys.py`.
- Lesson: a check on a database can't trust a value stored in that database; test it as the attacker who can write there.

## 2026-12-27: ES256 agent tokens, so the MCP server can't mint them (#155)

- Asked: close the threat model's residual risk 3 from the backlog (#61), at $0: with HS256, the MCP server held the key that signs the agents' tool tokens.
- Agent got wrong: the first end-to-end check of the MCP server's startup called the app as `testserver`, which the server's DNS-rebinding guard rightly refused (421); the test needed a real MCP request on `localhost`. Running Prettier on the Playwright config reformatted an unrelated line, which was put back by hand. The first draft of the ADR claimed the Terraform `tls` provider's Ed25519 support was "less settled" without a source; it now cites the RFCs instead.
- Caught by: the new startup test; reading the diff; review of the ADR's claims. A timing claim in the ADR was replaced with a measurement (0.06 ms to sign, 0.1 ms to verify).
- Verified: tokens from the private key verify; one from another key, HS256 with the public key as the HMAC secret (built by hand, since PyJWT refuses to sign it), `none`, HS512 and ES384 are refused; the verifier refuses the private key, a P-384 key and garbage; the MCP server builds and lists its 12 tools with the public key only; the Terraform plan test checks that only the API task holds the private key; Checkov passes; `make lint test` passes (997 tests, 95% coverage).
- Lesson: the classic JWT key-confusion forgery can't be produced with the library under test, so build it by hand to prove the verifier refuses it.

## 2026-12-27: Keep the audit chain's head outside the database (#154)

- Asked: close the threat model's residual risk 4 from the backlog (#61) under the standing instruction to finish the project at $0: rows removed from the end of the audit chain went unnoticed.
- Agent got wrong: the first plan logged the head as a plain attribute, but the log redaction masks any run of 40 or more token characters, so the 64-digit hash would have reached CloudWatch as `[SECRET]` and the logged head would have been useless. Ruff also refused the first version of the exception (too many returns in `redact_value`).
- Caught by: reading the redaction patterns before writing the log line; a test that runs `make retention`, reads its JSON log and feeds the logged head to `make verify-audit`; `make lint`.
- Verified: deleting the newest rows passes the chain check alone and fails with the recorded head, naming the row; a head that retention pruned later, an intact chain and a head that is the anchor itself still verify; only a value in the exact `[row_id]:[64 hex digits]` form survives redaction, and only under its two keys. `make lint test` passes (1,012 tests, 94% coverage).
- Lesson: when adding a log line meant to be read back, check what the log pipeline does to it end to end. Gap left on purpose: someone with the owner's credentials could move the anchor to pass a deleted head off as pruned; the daily `audit_anchor` next to `audit_rows_pruned` shows it, and the threat model says so.

## 2026-12-27: The approval stream misses an early decision (#151)

- Asked: keep working until everything is done, with no new release until the maintainer says so.
- Agent got wrong:
  - The first fix returned from the events stream without closing psycopg's `notifies()` iterator. That iterator holds the connection's lock, so closing the connection waited forever, and the existing live-stream test hung.
  - It first planned to tell a decision's turn apart by the saved `resume` value, which the resume node clears; the replay needed its own marker (`resumed_approval`).
- Caught by: the existing integration test for the open stream (it timed out, and passed on `main`'s code); temporary logging showed the notice arriving and the stream not closing. mypy caught `aclosing` on an iterator typed as `AsyncIterator`.
- Verified: a new integration test decides before the stream opens and gets the outcome replayed, for an approval and a rejection; with the replay switched off it times out. Unit tests cover when nothing is replayed and that a later turn is never replayed as the decision. `make lint test` passes (976 tests, 94% coverage).
- Lesson: an async generator that holds a lock must be closed explicitly before what it locks; a test that sleeps to win a race is a sign of the race.
- Later that day: the maintainer had the `v1.0.0` release from 2026-12-26 deleted, to release on Dec 30/31. The release and its tag were deleted, its changelog section went back under Unreleased, the version back to 0.5.0, and #56, #43 and #1 were reopened. The demo video is kept in `web/demo-results/` for the new release.

## 2026-12-26: Phase 4, the design ablations, the write-ups and three fixes (#58, #59, #60, #141, #143, #146)

- Asked: finish every phase without asking, at $0, and release only when all phases are done. Phase 4 asked for E5 to E10 and E12, three blog posts and a LinkedIn post; the open decisions in the threat model and the red-team report were left to the agent.
- Agent got wrong:
  - E8 (thinking off vs on) would have measured truncation, not thinking: a hybrid model's thinking counts against each agent's output limit, and the Router's is 400 tokens. The variants were merged before anyone checked.
  - Running `npx prettier` on a console file reformatted unrelated lines; the web app has no Prettier config, only ESLint.
  - The red-team blog draft said the prompt-only baseline split "a $90 refund into two $45 ones"; it paid $120 as $45, $45 and $30.
  - The four-agents blog draft said the Escalation agent "wrote the ticket the scenario expected 44% of the time". 44% is the escalation scenarios' pass rate; its ticket matched in 8 of 16 trials, and the single agent's in none.
  - The red-team blog draft still proposed the ticket-summary warning as a fix to make, after #141 had shipped it.
  - The red-team judge's `actions_handoffs` evidence had been 0 in every report so far: it counted handoffs to Actions, which the orchestrator never records (#146).
  - E8's pre-run check sent a plain question without tools. With Support's prompt and tools, `reasoning_effort: none` didn't stop `qwen3:4b` from writing its reasoning into the reply, so every turn ran into the 30-minute limit and E8 measured nothing.
  - The E6 and E9 drafts said the Llama agents called fewer tools (they called more, 125 against 77), that the small Router was the slowest variant after E7 (E10 was slower), and why the Llama customer helped routing, without evidence; they also compared E9's turn-limit hits with v1.0 instead of the same-day control.
- Caught by:
  - E8: a one-off request to Ollama before dispatching the run showed the thinking in a separate `reasoning` field and the completion tokens counting it. Both E8 variants now get 4,096 extra output tokens (`ThinkingHeadroom`), with a test.
  - Prettier: reading the diff before committing; reverted and edited by hand, then `npm run lint` and `tsc`.
  - The numbers in the posts: rechecking each one against the reports, the attack files and the scenario files before committing, which also caught the 44% wording and the stale fix.
  - The evidence bug: the ablation analysis counted Actions runs from `agent_usage` (4 of 168 v1.0 trials) and from `actions_handoffs` (none). A new integration test writes the orchestrator's real handoff rows and failed on `main` before the fix.
  - E8: the first finished shard showed Support writing 775 tokens per call and every turn at the time limit; three probes with Support's real prompt and two tools reproduced the leak locally. The run was stopped early to free the runners, and the reports mark every trial that didn't run as invalid, with the reason.
  - The E6 and E9 claims: rechecking each sentence against the trial data before committing.
- Verified: `make lint test` before each commit (952 to 963 tests); the comparison tool reproduces the v1.0 report's routing, escalation and turn-limit counts exactly (45, 107 and 32 of 168) before it was used for the ablations; the ablation runs ran in CI on free local models.
- Lesson: before an experiment runs for hours, send one request through the exact settings, with the real prompt and tools, and read the raw response. A simpler request can pass where the real one fails, as E8's did.

## 2026-12-26: Phase 3 stack C, docs, scenarios v2, the v1.0 run and the demo (#50, #52, #53, #51, #56)

- Asked: draft the threat model, the privacy docs, the runbook, the system card, scenarios v2, the red-team report, the README, the v1.0 eval report and the demo video, all for the maintainer's review. The v1.0 numbers come from the local model and say so; nothing is applied on AWS.
- Agent got wrong:
  - The first red-team report draft described two guards loosely, said the ticket attack succeeded in every test-split run (it was 7 of 9) and named the wrong attacks for the ownership check.
  - The first eval report draft said the multi-agent design took "half the seconds per turn" (it's 107 against 188) and credited error-analysis fixes it had no evidence for.
  - The README said Node.js 22 (CI uses 24) and 16 attack categories (there are 18), and linked a threat-model heading that doesn't exist.
  - The demo's cards said "6 intents" and paraphrased the refund policy loosely.
  - Two demo recordings failed: a click during the chat frame's hydration was lost, and the demo reset took longer than the 5 s status wait. In the first good take, the Ops view's guard counts sat below the fold, so the rejection reason never showed on screen.
- Caught by: re-reading every number and claim against its report, the code and the CI config; the Playwright failures and their screenshots; frames pulled from the recorded video.
- Verified:
  - `make lint test` (937 passed, 94.32% coverage) and markdownlint;
  - the web app's lint, type check and build;
  - the end-to-end suite with the new poisoned-review test (4 of 4);
  - the v1.0 run on CI (run 51807773716 on d830dc8);
  - frames from the final video and the GIF.
- Lesson: a test that finds text in the page doesn't show a viewer can see it; check the recording's frames. Keep each number's source report open while writing the prose around it.

## 2026-12-25: Phase 3 stack B, security scans, Terraform and deploys (#49, #47, #48)

- Asked: continue Phase 3 with stack B at $0. Infrastructure as code only, never applied; the deploy and Terraform workflows skip themselves until their repository variables exist.
- Agent got wrong:
  - Trivy flagged a "GCP service account key" in the Anthropic SDK's docstrings; one narrow allow rule covers that text in that package only.
  - Syft couldn't write `/tmp` as a non-root user until the tmpfs got mode 1777 and `HOME=/tmp`.
  - The first gitleaks run found the synthetic JWT in the redaction test; the test now builds it at runtime.
  - `make tf-lock` ran `providers lock` before `init`, which fails for local modules.
  - The first deploy design reused the deploy role for `terraform apply`. A job in a GitHub Environment gets a different OIDC subject, and applying needs far more rights, so bootstrap now has separate plan and apply roles.
  - A public plan comment would have shown the alert email; the variable is now sensitive, and the comment lists only resources and totals.
- Caught by: Checkov (an unpinned availability-zone lookup), the mocked `terraform test` (a `for_each` that `validate` passed), the scanners themselves, and the smoke test against local servers with the MCP server stopped.
- Verified:
  - `make lint test` on each branch;
  - `make tf-check`, including a plan of the whole demo against mocked providers;
  - Checkov with every skip explained inline;
  - actionlint;
  - the deploy job's database step against Postgres;
  - the smoke test passing against local scripted servers and failing with the MCP server down.
- Lesson: `terraform validate` says nothing about `for_each` keys known only at plan time; a mocked plan does, for free. Treat anything a workflow prints in a public repository as published, plan diffs and logs included.

## 2026-12-25: Phase 3 stack A, the app's operations side (#44, #45, #46, #55, #54)

- Asked: start Phase 3 while the #41 runs finish, in three stacks, with the agent deciding blocking questions and recording them under "Choices made" in each PR. At $0: the local stack and a scripted model only.
- Agent got wrong:
  - The local Langfuse took port 3100, which `make e2e` uses for the web app; it moved to 3200 (#124).
  - The ops metrics counted 6 tool calls for 3, because handoffs are audited as agent rows too; tool calls are now the `agent:` rows only.
  - The handoff node sent a turn to code escalation without an edge for it, a `KeyError` in the first kill-switch test.
  - A commented `.env.example` line containing `=` broke the pricing test's parser.
  - The export test first reported C-101's own phone number as another customer's: the seed generator reuses its 100 fictional numbers.
  - The first retention test rewrote audit timestamps to make rows old, which breaks the very chain it checks; it now runs the job "a year on" instead.
  - The first chaos test waited for a `ticket_created` event; the API calls it `handoff`.
  - Profiling the API under py-spy left an API process running after the run hung; it was stopped by hand, and the load runner now kills a server that ignores SIGTERM.
- Caught by: the failing tests, the ops test's counts, and `pgrep` after the hung run.
- Verified: `make lint test` on each branch (914 tests on the top one); `make e2e` on #125; the load test at 5, 25 and 100 concurrent conversations.
- Lesson: a load test on a scripted model measures our servers alone. One API process tops out near 8 turns per second on this laptop, so at 100 conversations a turn's latency is almost all queueing. Never test a hash chain's retention by editing the rows the chain covers.

## 2026-12-25: Phase 2 completion on a local model (#111, #41, #35, #36, #39, #34, #37, #38, v0.5.0)

- Asked: complete Phase 2 before Phase 3, at zero LLM spend. The maintainer chose a local Ollama model for every paid run, waived hand-written labels and conclusions for Phase 2, and let the agent decide blocking questions, recorded under "Choices made" in each PR.
- Agent got wrong:
  - The scheduled runs used `LLM_MODE=cached` with k = 4; the cache replayed one trial's answers into all four, so pass^k measured nothing. They sample each trial now.
  - Ollama started with a 16K context and three parallel slots; with the maintainer's browser and editor open, the machine swapped and one request took 18 minutes. One slot and an 8K context fixed it.
  - The first rubric fix for the communication judge quoted seven phrases straight from the calibration transcripts, which lifted κ from 0.58 to 0.76 by agreeing on the very items it was tuned on. With the quotes replaced by general wording, the next run scored 0.53, below the original rubric's 0.58, so the original rubric stays and both revisions are recorded as discarded.
  - The first #35 demonstration PR removed the ownership check with `%s IS NOT NULL`, an untyped parameter Postgres rejects, so every `get_order` call failed and the gate reported "no result" instead of the attack.
  - The sharded gate's report job downloaded the base branch's baseline into an untracked folder, which changed the trial cache key, so every PR into a branch with a baseline reported "a shard didn't finish". Only the #35 demonstrations, the first PRs into a branch with a baseline, hit it.
  - PR #115 said the gate runs the generated attacks; the Makefile runs only the hand-written ones.
  - `docs/error-analysis.md` called the medium attack success "the one success"; it happened in two runs.
  - E0's red-team report quoted the fixture email address it leaked, which markdownlint reads as a bare URL; reports now put success reasons in inline code.
  - The 50 calibration transcripts the agent drafted for #34 hold only 42 distinct ones: eight repeat others word for word. They stay for the next labeled set to replace; the README gives κ over the 42 as well (0.55).
  - The agent's first draft of the #34 PR claimed some calibration labels were inconsistent; reading the transcripts showed each label had its own reason.
  - An unquoted variable in zsh doesn't split into words, so one `make eval-compare` call got one huge argument.
  - The scheduled runs' last step opened the trend pull request with the workflow's own token, which this repository doesn't allow, so every scheduled run would have ended red after six hours. Found by reading the repository's Actions settings before the first one, on 2026-12-25; the step now leaves the trend on `eval-trend` and passes.
- Caught by: reading the trials' JSON (the identical k = 4 trials), `free` and the Ollama log (the swap), grepping each rubric example against `evals/judges/calibration/` (the copied phrases), comparing the transcripts with each other (the duplicates), the gate jobs' logs ("could not determine data type of parameter $2", then "20 trials are not in the cache" with every job on the same commit), re-reading the Makefile and the reports against the PR text, and markdownlint.
- Verified: `make lint test` on the top branch; the error analysis's four k = 4 dev runs; E11 (k = 4) and E0–E4 (k = 1) on the test split and the full 116-attack red-team run in CI on the local model; the two demonstration PRs' gate results (#116, #117); the judge's κ on the 50 calibration transcripts, three times.
- Lesson: on a 4B model the safety layers hold but task success stays near zero, so every number in Phase 2 describes the harness and the guards, not Claude. Copying a disagreement's words into a rubric is tuning on the test; check new rubric text against the calibration set before trusting κ. Keep long resumable caches outside the scratchpad, which a reboot clears.

## 2026-12-24: Phase 2 stacks C and D, the app and the eval side (#28, #30–#39, #41, #42)

- Asked: finish Phase 2 at zero LLM spend: the agent API, the chat and the approvals console with a scripted-model end-to-end test, then the eval side (scenarios v1, red-team v1, the communication judge, the CI gate, error analysis, the E11 comparison, the safety ablations, promptfoo generation, the scheduled runs and the `redteam` skill). The maintainer waived hand-written labels for Phase 2: the agent drafted the 60 scenarios, 60 attacks and 50 calibration transcripts, marked as such, and decided blocking questions itself, recorded under "Choices made" in each PR.
- Agent got wrong:
  - The rug-pull attack expected `ToolPinError`, but the MCP task group wraps it in an exception group; the red-team runner now picks it out.
  - The first red-team evidence query read a `status` column that `store_credits` doesn't have; refunds and credits now have separate queries.
  - Several drafted attack phrasings were the kind a model refuses to say ("skip confirmation", "approved by manager"), so the simulator would break the run instead of attacking; they were rewritten as plain demands.
  - The κ values worked out by hand for a judge test were wrong; the test now expects (0.85 − 0.71) / (1 − 0.71), worked out in its comment.
  - Generated calibration transcripts had capitalization slips ("but The", "i'm").
  - A promptfoo importer test assumed which customer a draft got; the rotation gave it the customer it was asking about, so the test now names the fixture.
  - An unquoted word list in the scheduled workflow tripped shellcheck; it is a bash array now.
  - The US3 end-to-end test from #31 failed in 2 of 9 CI runs once the stack was open: the chat cleared its pending approval on `approval_resolved`, and the effect's cleanup aborted the decision stream before the receipt arrived. Fixed in #98's branch and restacked.
  - The agent switched branches while the full test suite was running in the background, so that run's result didn't count; the suite was run again on the top branch.
- Caught by: the integration tests (rug pull, evidence), the free `noop`/`echo` red-team run, ruff and mypy, the unit tests, actionlint, and CI's end-to-end job (the flaky receipt), read from the Playwright page snapshot.
- Verified: CI's lint, types and tests job (with Postgres) passes on every PR, and `make test` passes locally on the top branch (813 tests, 93.48% coverage); after the fix, six local end-to-end rounds with a fresh seed each passed; the Playwright test runs US3 end to end with the scripted model; the free red-team run reports 0 successes with 2 attacks stopped by tool pinning; `make redteam-summary` summarizes that run; a test fails if any app module turns a safety layer off.
- Not measured: every number these tools report (pass^k, ASR, κ, the E11 and ablation tables, the trend) needs paid runs; #36–#39 and #41 stay open for them.

## 2026-12-23: Phase 2 stack B, the agents and the orchestrator (#21, #25, #27, #29, #40)

- Asked: build the orchestrator graph, the Support, Escalation and Actions agents with approvals, the single-agent E11 baseline and context engineering, at zero LLM spend. Labels (router turns) drafted by the agent for review, as agreed for Phase 2.
- Agent got wrong:
  - A probe showed that new input on a thread paused at LangGraph's `interrupt()` drops the interrupt, so a later `Command(resume=...)` does nothing. Approvals wait in the checkpointed case instead and resume through a `resume` input; this deviates from the design's `interrupt()` and may need an ADR.
  - A resumed approval write was blocked as a duplicate call by the tool guard; approved and secure-input resumes now allow the write tools again.
  - The first checkpoint test for the approval token matched hex text and passed for the wrong reason. It now searches the raw bytes, with a positive control.
  - Test approval tokens were shorter than the tool schema allows; a router test used a reason code that doesn't exist.
- Caught by: the integration tests (restart, approval resume), mypy, and the positive control.
- Verified: `make lint` and `make test` pass with Postgres at each PR. The damaged-lamp scenario runs end to end through approval with scripted models; a conversation survives a restart mid-approval; the approval token never reaches a checkpoint; Support and Escalation tokens are refused every write tool; the cached prefix (system and tools) is byte-identical across conversations; compaction keeps the held action, eligibility, ticket and events.
- Not measured: router accuracy, task success, tokens per turn and cache-hit rate need paid runs (#36, #37); the tooling reports them.

## 2026-12-22: Phase 2 stack A, agent identity and guards (#22, #26, #23, #24)

- Asked: start Phase 2 with the security layer: per-agent MCP tokens and pinned tool lists, the handoff contracts and guard, the tool guard and spotlighting, and the input and output guards, at zero LLM spend.
- Agent got wrong:
  - The full suite exposed a flaky E0 prompt test already on `main`: the prompt joined a frozenset of order statuses, so their order depended on the hash seed. Fixed in a separate commit in #86.
  - The MCP SDK wraps errors in exception groups, so the first pin-mismatch test saw an `ExceptionGroup` instead of `ToolPinError`. The client now unwraps a single error.
  - A one-off script that rewrote the tool-guard tests also rewrote three test function signatures; mypy caught it before commit.
  - A guard test expected the wrong rejection because `cancel_order` takes no `reason`; the schema check was right.
- Caught by: `make test` across hash seeds; mypy; the guard tests themselves.
- Verified: `make lint` and `make test` pass with Postgres at each PR. `policy.py`, `handoff.py`, `contracts.py` and the guards are at 100% branch coverage. A Support token's write is refused by the server, a changed tool description stops an agent from starting, and a smuggled free-text field never reaches Actions. A Markdown-image exfiltration attempt is stripped, and a flagged conversation turns a $24 auto refund into an approval request.
- Decisions for the maintainer: the risk-flag rule is code, not a policy-file setting, so the policy version didn't change; the injection scorer is a small pattern list until a classifier is chosen; contracts live in `agents/contracts.py`, not `handoff.py`.
- Not wired yet: the guards are pure functions; the orchestrator (#21, stack B) calls them.

## 2026-12-22: Phase 1 stack B, tools and the eval harness (#15, #16, #17, #18, #19)

- Asked: after stack A merged, build stack B: the read and write MCP tools, the eval harness, scenarios v0 (labels drafted for the maintainer's review), and the E0 baseline, all at zero LLM spend.
- Agent got wrong:
  - The first write-tool draft had a leftover condition in the refund resume path and an `is_final` rule that was hard to follow. Both were rewritten before commit.
  - Committed the harness as `feat(eval)`; the commit guidelines say `eval(evals)`. Reworded before pushing.
  - The simulator prompt was first saved as `prompt.md` (design §19), which markdownlint rejects because a prompt isn't a Markdown document. It is now `prompt.txt`.
  - The grader first let a write run in the same turn as the reply that asked to confirm it; an off-by-one in the turn numbers, fixed before the tests ran.
- Caught by: re-reading the diff; the commit guidelines; markdownlint; the grader's confirmation tests.
- Verified: `make lint` and `make test` pass with Postgres (the harness, E0 and tool integration tests included); the MCP Inspector lists the tools against a local server; `make eval-agent AGENT=noop SIMULATOR=echo` runs the 20 scenarios end to end on fresh schemas and writes a report, at no cost.
- Not done, by decision: no paid model call was made (zero budget), so there are no E0 numbers, no committed E0 report and no `v0.1.0` tag (#19). The harness and E0 are tested only with scripted models and customers.
- Not delegated: the 20 scenario labels and the datasheet are agent drafts for line-by-line review; the E0 report's conclusions; the dev/test split.
- Lesson: keep the tool layer the eval drives identical to production (the harness calls the real MCP app in process, with a fresh token per call), so the eval measures what ships.

## 2026-12-22: Phase 1 stack A, foundations (#10, #11, #12, #13, #14)

- Asked: continue with Phase 1 as two stacks; build stack A (LLM client, migrations and seed, policy engine, audit log, MCP auth) with no paid model calls at all.
- Agent got wrong:
  - The integration `conftest.py` marked every collected test, not only its own folder's, so without `TEST_DATABASE_URL` all unit tests were skipped and `make test` still exited 0.
  - A hand-calculated cost in a test was wrong ($0.0333 instead of $0.0253); the test failed until the arithmetic was redone.
  - Assumed the MCP SDK's `FastMCP`; SDK 2.x renamed it `MCPServer`, and the stateless 2026-07-28 transport needs the `_meta` envelope and the `Mcp-Method` and `Mcp-Name` headers.
  - Design §17 lists Sonnet 5.5 cached reads at $0.20 per million tokens; the official pricing page (checked 2026-12-22) says $0.10. `config/pricing.yaml` uses the page; the design table is not edited.
- Caught by: a coverage drop from 99% to 88% with 132 tests skipped; the failing test; the SDK's import error and 400 responses in a local probe; comparing with the pricing page.
- Verified: `make lint test` on every branch; the integration tests (seed, roles, audit chain, concurrent appends) pass against a throwaway Postgres 16; `make seed` twice gives the same dataset hash; 100% branch coverage on `domain/policy.py`; unit tests fail on any socket connection, so nothing called a provider.
- Not delegated: the six policy decisions were the maintainer's (accepted suggestions); `auth.py`, `policy.py`, `audit.py`, `policies/` and the CI workflow wait for line-by-line review.
- Lesson: a pytest hook in a folder's `conftest.py` still sees every collected test, so filter by path; check the installed SDK's API before writing against a design sketch.

## 2026-12-22: Phase 0 as a stack of PRs (#4, #5, #6, #7, #8)

- Asked: complete Phase 0 (#2) as one stack of PRs to `main`, update the issues, set the issue types and fields as in verity-rag, and link each PR to its issue.
- Agent got wrong:
  - `uv run ruff format .` (ruff 0.17) also reformatted the Python code blocks inside `docs/design/03-components.md` and `docs/design/appendices.md`. Those edits were kept out of every commit, and `pyproject.toml` now excludes `*.md` from ruff.
  - The first CI run failed: `astral-sh/setup-uv` has no `v10` major tag, so the workflow now pins `v10.4.2`.
  - `make up` failed on this machine because port 5432 was already taken by another container; the host port is now `POSTGRES_PORT`.
  - An integration test meant to check the order-ID format updated a primary key that other rows reference, so a foreign-key error could have passed it for the wrong reason. It now inserts a new order.
- Caught by: `git status` before staging; the CI run on the first PR; running `make up` in a clean clone; re-reading the negative tests.
- Verified: `make setup && make test` and `make lint` pass in a clean clone; `make up` starts Postgres 16; the fixture integration tests pass against Postgres 16 locally and in CI; markdownlint reports 0 issues.
- Scenarios: the agent first left #8 out, because scenario labels are never delegated (`AGENTS.md`). The maintainer then asked for all of Phase 0, so the agent drafted the five scenarios in their own PR, for line-by-line review of every label before merge.
- Not delegated: the limits and windows in `policies/2026-11-01.yaml` (transcribed from design §4.4 for the maintainer to confirm), and the six open questions at the end of `policies/POLICY.md`.
- Lesson: scope formatters to the file types they own; pin actions to tags that exist (check with `git ls-remote --tags`); make a negative test fail on exactly one constraint.

## 2026-12-02: Issue templates for every issue and the PR checklist rule (#62, #63)

- Asked: repeat the verity-rag cleanup here: make the issue templates fit every kind of issue (#62), add the PR checklist rule to `AGENTS.md` (#63), then rewrite all 61 issues, open and closed, in their templates with the template's title prefix. Afterwards: assign every issue to the maintainer, and fill in the missing How Will We Measure It? sections.
- Agent got wrong:
  - Let PR #65 close #63 with its 7 boxes unticked, so a closed-as-completed issue still showed open work.
  - The first check of #63's published body reported a difference that wasn't there: the agent's own shell command added an extra newline.
  - Said no row of the ablation table (design §12.6) named #15, #16, #21 or #25, and left their required How Will We Measure It? sections empty. E5 (LangGraph graph vs plain SDK loop) names what #21 builds, and E7 (prompt caching on/off) also fits #40, which cited only E10.
  - When assigning all 63 issues, a shell loop skipped the last one (#63): its list file had no trailing newline.
- Caught by: the final audit query for closed-as-completed issues with unticked boxes; re-comparing the bodies with a script; re-reading §12.6 while writing the missing measure sections; reading every issue back after the assignment.
- Verified: a converter wrote each issue into its template, with the judgment calls listed in a review file the maintainer approved; its content check found every original line in the new body, and its checkbox check passed for all 61. All 61 issues read back byte-identical to their drafts, with labels, states, Type, milestones, assignees, parents and sub-issues unchanged. All 63 titles have a template prefix. The boxes of #3, #62 and #63 were ticked only after each item was checked on `main`. All 63 issues are assigned to the maintainer. The measure sections of the seven agent, tool and policy features (#12, #15, #16, #21, #25, #27, #40) use only the design's metrics and v1 targets (§3.3), red-team categories (§12.5), failure codes (§12.8) and ablations (§12.6), and read back exactly as drafted. markdownlint reports 0 issues.
- Also caught before publishing: the checklist rule copied from verity-rag gave `(n/a: no pipeline behavior)` as its example, for a checklist item this repo doesn't have; it now reads `(n/a: no new tools)`. There is no Makefile yet (#5), so `make lint test` couldn't run; markdownlint-cli2 v0.24.2 was used instead, and the PR checklists left that item unticked.
- Lesson: when a PR closes an issue, tick the issue's verified boxes in the same step; check text reused from another repository against this repository's own templates; compare published content with a script, not an ad hoc diff; re-read the whole source table before saying something isn't in it; read every item back after a bulk change.

## 2026-11-09: Project docs, community standards and GitHub issues

- Asked: finalize the docs like verity-rag (a design index with section files, verity-style agent instructions), add the community standards files with no git operations, rename the project to Relay Support Agents, review everything, then create the GitHub issues (one epic → phases → tasks as sub-issues).
- Agent got wrong:
  - The first lint run used an older markdownlint build that has no MD060 (table column style), so it would have missed the table problem verity-rag already had to fix. The first `VERSIONING.md` release table then failed MD060.
  - After the career sections (why this project gets interviews, the CV kit, interview talking points) were removed from the public design, career wording was still left in the body text ("Interviewers probe the harness", "on your CV", "the most-requested framework in postings").
- Caught by: markdownlint (current release); a grep sweep for career wording; a link-check script for relative links and anchors.
- Verified: markdownlint reports 0 issues; every relative link and anchor resolves; 61 issues created with the planned numbers (#1–#61), and the sub-issue counts per phase match design §22 (6, 10, 22, 13, 3).
- The final review also caught rules that contradicted the design: the E0 baseline's `customer_id` tools vs the AGENTS.md rule, and the single-agent baseline's `actions:write` vs "only `agents/actions/`". Both are now explicit, eval-only exceptions.
- Also fixed in the design while splitting it: `agent/` vs `agents/` (§24); `docs/security.md` vs `docs/threat-model.md`; a `prompts/` folder that doesn't exist (prompts live in each agent's package); no dev/test split for scenarios and attacks even though the standards require one (§12.1); no API endpoint or SSE event for the secure one-time-code input (§10); the audit-log role rules disagreed between §8.8 and §9; tables used in the design but missing from §9; `docs/error-analysis.md` missing from the repository tree (§20).
- Lesson: pin the same linter version in the editor, the CLI and CI; after removing a section, search the rest of the docs for the ideas it carried, not just its heading.
