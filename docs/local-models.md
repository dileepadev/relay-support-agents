# Running the evals on a local model

Every eval can run on an open model served by a local [Ollama](https://ollama.com) server instead of a paid API (#111). A local run costs $0.00: the price table refuses any price other than 0 for an `ollama` model, and with no API key set nothing can reach a paid provider.

Local numbers describe the local model, not Claude. Every report records the model that produced it, so keep the two apart when you read or publish results.

## Set up

1. Install Ollama and pull a model with tool calling, for example:

   ```bash
   ollama pull qwen3:4b-instruct
   ```

2. Add the model to `config/pricing.yaml` under `models`, with `provider: ollama` and every price `"0"`. A model without an entry can't be called.
3. In `.env`, point every role at it and leave the API keys empty:

   ```bash
   OLLAMA_BASE_URL=http://localhost:11434/v1
   ROUTER_MODEL=qwen3:4b-instruct
   SUPPORT_MODEL=qwen3:4b-instruct
   ACTIONS_MODEL=qwen3:4b-instruct
   ESCALATION_MODEL=qwen3:4b-instruct
   SIMULATOR_MODEL=qwen3:4b-instruct
   JUDGE_MODEL=qwen3:4b-instruct
   ANTHROPIC_API_KEY=
   OPENAI_API_KEY=
   LLM_MODE=live
   LLM_RECORDINGS_DIR=evals/recordings-local
   LLM_TIMEOUT_SECONDS=600
   MAX_TURN_SECONDS=1800
   ```

   Use `live` for runs with more than one trial: `cached` replays a response whenever the request is the same, and every trial of a scenario starts with the same simulator request, so all k trials would be one conversation repeated. `cached` (with the git-ignored `evals/recordings-local/`) suits a single trial you rerun while debugging. A CPU is much slower than an API, so the timeouts are longer.

## Run

The usual targets work unchanged:

```bash
make eval-agent AGENT=multi SIMULATOR=llm TRIALS=4 SPLIT=dev
make redteam AGENT=multi SIMULATOR=llm SPLIT=dev
make judge-calibrate
```

promptfoo can generate attacks with the same model:

```bash
make redteam-generate REDTEAM_GENERATOR_MODEL=ollama:chat:qwen3:4b-instruct
```

## In CI

Without the API key secrets, both eval workflows use the same local model on GitHub's runners, which cost nothing on a public repository. `.github/actions/local-model` installs a pinned Ollama (checked against its SHA-256), caches it with the model, and points every role at it.

- **PR gate** (`evals.yml`): eight jobs each run a shard of the smoke scenarios and critical attacks, at temperature 0 so that unchanged code gets the same answers; a last job reports every trial from the shards' caches and applies the gate.
- **Scheduled runs** (`nightly.yml`): twenty shards, with fresh samples per trial (`LLM_MODE=live`). A manual run can choose the designs, the split and the trials, for example the E11 comparison on the test split:

  ```bash
  gh workflow run nightly.yml -f designs="multi single" -f split=test -f trials=4 -f trend=false
  ```

  The ablation variants (`evals/variants.py`) can use other local models, named in `config/ablations.yaml`. The `models` input pulls them, for example:

  ```bash
  gh workflow run nightly.yml -f designs="multi e6-router-small e6-llama" -f split=test \
    -f trials=1 -f attacks=false -f trend=false -f models="qwen3:1.7b llama3.2:3b"
  ```

  At most two models stay in memory on a runner: a variant's model and the simulator's.

To shard a run yourself, give each part `--shard I/N`, then rerun the same command with `--cache-only` to write the whole report from the cached trials.

## Limits

- **Speed:** on a laptop CPU, one scenario trial takes minutes, not seconds. Run long suites overnight with `--concurrency 1`: parallel trials only queue on the same CPU.
- **Quality:** a small open model follows tools and policies less reliably than Claude. A failure can be the model, not the design; error analysis should say which.
- **One model family:** the simulator and the judge should come from a different family than the agents (design §17). With one local model they don't, so treat simulator and judge results as weaker evidence.
