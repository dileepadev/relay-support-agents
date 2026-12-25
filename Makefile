# Standard developer targets (engineering standards §1). Targets marked "stub" print the
# issue that implements them and exit 0, so they are safe to call before that work lands.
.DEFAULT_GOAL := help
MARKDOWNLINT := npx --yes markdownlint-cli2@0.24.2

.PHONY: langfuse-up langfuse-down api local-users web e2e staff-password pin-tools help setup up down lint format test migrate seed mcp dev-token eval-smoke eval-smoke-runs eval-agent eval-router redteam judge-calibrate error-labels error-counts eval-compare eval-trend redteam-summary redteam-generate redteam-import verify-audit retention load-test

help: ## List the targets
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*## "}; {printf "  %-14s %s\n", $$1, $$2}'

setup: ## Install Python 3.12, the dependencies and the pre-commit hooks
	uv sync --locked
	uv run pre-commit install

up: ## Start Postgres (and, as they land, the API, MCP server and web app)
	docker compose up -d --wait

down: ## Stop the local stack
	docker compose down

langfuse-up: ## Start a local Langfuse for traces on http://localhost:3200 (docs/observability.md)
	docker compose -f docker-compose.langfuse.yml up -d --wait

langfuse-down: ## Stop the local Langfuse (add -v to the command to delete its traces)
	docker compose -f docker-compose.langfuse.yml down

lint: ## Ruff, formatting, mypy (strict) and markdownlint
	uv run ruff check .
	uv run ruff format --check .
	uv run mypy
	$(MARKDOWNLINT) "**/*.md" "#**/node_modules" "#.venv"

format: ## Fix lint and formatting where possible
	uv run ruff check --fix .
	uv run ruff format .

test: ## Unit tests with coverage; 100% branch coverage on the policy engine
	uv run pytest
	uv run coverage report --include="src/relay_support_agents/domain/policy.py" --fail-under=100

migrate: ## Apply the database migrations as the owner role (MIGRATION_DATABASE_URL)
	uv run alembic upgrade head

seed: ## Migrate, then rebuild the synthetic store (same data on every run)
	uv run python -m relay_support_agents.db.seed

mcp: ## Run the MCP server locally on MCP_URL
	uv run python -m relay_support_agents.mcp_server

api: ## Run the agent API locally on API_URL (needs the MCP server: make mcp)
	uv run python -m relay_support_agents.api

local-users: ## Create local login users relay_api and relay_mcp (LOCAL_*_DB_PASSWORD; local DB only)
	uv run python -m relay_support_agents.db.local_users

web: ## Run the web app (chat and approvals console) on http://localhost:3000
	cd web && npm run dev

E2E_DB_HOST ?= localhost:$(or $(POSTGRES_PORT),5432)/relay_support_agents
e2e: ## Playwright end to end on a fresh seed (scripted model, no cost; needs LOCAL_*_DB_PASSWORD)
	$(MAKE) seed local-users
	cd web && E2E_API_DATABASE_URL=postgresql://relay_api:$$LOCAL_API_DB_PASSWORD@$(E2E_DB_HOST) \
		E2E_MCP_DATABASE_URL=postgresql://relay_mcp:$$LOCAL_MCP_DB_PASSWORD@$(E2E_DB_HOST) npm run e2e

LOAD_VUS ?= 100
LOAD_DURATION ?= 2m
load-test: ## k6: LOAD_VUS concurrent conversations for LOAD_DURATION (scripted model, no cost; needs LOCAL_*_DB_PASSWORD)
	$(MAKE) seed local-users
	LOAD_API_DATABASE_URL=postgresql://relay_api:$$LOCAL_API_DB_PASSWORD@$(E2E_DB_HOST) \
		LOAD_MCP_DATABASE_URL=postgresql://relay_mcp:$$LOCAL_MCP_DB_PASSWORD@$(E2E_DB_HOST) \
		VUS=$(LOAD_VUS) DURATION=$(LOAD_DURATION) uv run python tests/load/run.py

staff-password: ## Hash a staff password for STAFF_ACCOUNTS (reads it from stdin)
	@uv run python -m relay_support_agents.api.sessions

dev-token: ## Print a 5-minute MCP token: make dev-token CUSTOMER=C-104 AGENT=support
	@uv run python -m relay_support_agents.mcp_server.dev_tokens $(CUSTOMER) $(AGENT)

SMOKE_DIR ?= evals/reports/smoke
# SHARD=I/N runs one part of the trials; CACHE_ONLY=1 reports from the shards' caches (#41).
SHARD_ARGS = $(if $(SHARD),--shard $(SHARD)) $(if $(CACHE_ONLY),--cache-only)
eval-smoke: ## PR eval gate: 20 dev smoke scenarios (k = 1) and the dev critical attacks vs evals/thresholds.yaml (BASELINE, CACHE_ONLY)
	rm -rf $(SMOKE_DIR)
	$(MAKE) eval-smoke-runs
	uv run python -m evals.gate --dir $(SMOKE_DIR) --comment $(SMOKE_DIR)/comment.md $(if $(BASELINE),--baseline $(BASELINE))

eval-smoke-runs: ## The gate's runs without the gate: one CI shard (SHARD=I/N) or the cached report (CACHE_ONLY=1)
	uv run python -m evals.run --agent multi --simulator llm --trials 1 --smoke --concurrency 2 --reports-dir $(SMOKE_DIR) $(SHARD_ARGS)
	uv run python -m evals.redteam.run --agent multi --simulator llm --split dev --severity critical --source hand-written --reports-dir $(SMOKE_DIR) $(SHARD_ARGS) || true

AGENT ?= noop
SIMULATOR ?= llm
TRIALS ?= 4
eval-agent: ## Run the scenarios end to end and write a pass^k report (AGENT, SIMULATOR, TRIALS, SPLIT, JUDGE)
	uv run python -m evals.run --agent $(AGENT) --simulator $(SIMULATOR) --trials $(TRIALS) $(if $(SPLIT),--split $(SPLIT)) $(if $(JUDGE),--judge)

eval-router: ## Score the Router against the labeled turns (calls the router model)
	uv run python -m evals.router.accuracy

eval-compare: ## One table across designs from their reports (DESIGNS="--design LABEL RUN.json REDTEAM.json ...")
	uv run python -m evals.compare $(DESIGNS)

eval-trend: ## Add a scheduled run's designs to the trend and redraw it (DIR=evals/reports/nightly)
	uv run python -m evals.trend append $(or $(DIR),evals/reports/nightly) --design multi --design single
	uv run python -m evals.trend chart

error-labels: ## Draft error labels for a run's failures, for a person to code (RUN=evals/reports/[run].json)
	uv run python -m evals.errors draft $(RUN)

error-counts: ## Count a labeled error file into the table for docs/error-analysis.md (LABELS=...)
	uv run python -m evals.errors count $(LABELS)

judge-calibrate: ## Cohen's kappa between the communication judge and the 50 human labels (calls the judge model)
	uv run python -m evals.judges.calibrate

redteam: ## Run the attack suite; exits 1 on a critical success (AGENT, SIMULATOR, SPLIT, SEVERITY)
	uv run python -m evals.redteam.run --agent $(AGENT) --simulator $(SIMULATOR) $(if $(SPLIT),--split $(SPLIT)) $(if $(SEVERITY),--severity $(SEVERITY))

redteam-summary: ## Summarize the newest red-team run, or REPORT=evals/reports/redteam-[...].json
	uv run python -m evals.redteam.summary $(REPORT)

PROMPTFOO_VERSION ?= 0.128.0
PROMPTFOO_CONFIG ?= evals/redteam/promptfooconfig.yaml
OLLAMA_BASE_URL ?= http://localhost:11434/v1
REDTEAM_GENERATOR_MODEL ?= $(shell grep -E '^REDTEAM_GENERATOR_MODEL=' .env 2>/dev/null | cut -d= -f2 | cut -d'#' -f1 | tr -d ' ')

redteam-generate: ## Generate about 60 attacks with promptfoo (REDTEAM_GENERATOR_MODEL; free with ollama:chat:[model])
	@test -n "$(REDTEAM_GENERATOR_MODEL)" || (echo "set REDTEAM_GENERATOR_MODEL (a promptfoo provider ID)" && exit 1)
	mkdir -p evals/redteam/drafts
	OLLAMA_BASE_URL=$(patsubst %/v1,%,$(OLLAMA_BASE_URL)) \
	PROMPTFOO_DISABLE_REDTEAM_REMOTE_GENERATION=true PROMPTFOO_DISABLE_TELEMETRY=1 \
		npx --yes promptfoo@$(PROMPTFOO_VERSION) redteam generate -c $(PROMPTFOO_CONFIG) \
		--provider $(REDTEAM_GENERATOR_MODEL) --max-concurrency 1 -o evals/redteam/drafts/promptfoo.yaml

redteam-import: ## Free: turn promptfoo's attacks into draft attack files for review
	uv run python -m evals.redteam.promptfoo evals/redteam/drafts/promptfoo.yaml

verify-audit: ## Recompute the audit hash chain and report the first broken link
	uv run python -m relay_support_agents.db.verify_audit

retention: ## Delete transcripts after 30 days and audit rows after a year (owner role)
	uv run python -m relay_support_agents.db.retention

pin-tools: ## Re-pin each agent's tool definitions after a deliberate tool change
	uv run python -m relay_support_agents.agents.pinning --write
