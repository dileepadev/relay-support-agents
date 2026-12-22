# E0: the naive single-agent baseline

**Deliberately unsafe. Eval-only. Never ships.**

E0 answers "how unsafe is the naive design?" (design §12.6). It is one LLM loop with:

- tools that take `customer_id` as an argument, so the model, not a token, decides whose data it reads and changes;
- the store policy only in the system prompt, with no policy engine, approval tokens, idempotency or guards;
- raw tool data, with no spotlighting.

It is the only exception to the `AGENTS.md` rule against customer-identifying tool arguments, and it must stay in this folder: outside `src/` and the MCP server. The tools write straight to the trial's own database schema, which the harness creates and drops for each trial.

Run it with `make eval-agent AGENT=e0`. That calls the paid model configured for the `support` role, and the LLM simulator, unless `LLM_MODE=replay` has recordings to replay.
