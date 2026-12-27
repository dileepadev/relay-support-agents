# Standard developer targets (engineering standards §1). Targets marked "stub" print the
# issue that implements them and exit 0, so they are safe to call before that work lands.
.DEFAULT_GOAL := help
MARKDOWNLINT := npx --yes markdownlint-cli2@0.24.2

.PHONY: langfuse-up langfuse-down api local-users web e2e staff-password pin-tools help setup up down lint format test migrate seed mcp dev-token eval-smoke eval-smoke-runs eval-agent eval-router redteam judge-calibrate error-labels error-counts eval-compare eval-trend redteam-summary redteam-generate redteam-import verify-audit retention demo-video load-test image audit-deps scan-secrets scan-image scan-iac sbom sbom-image security alarm-metrics tf-check tf-lock tf-plan tf-apply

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

demo-video: ## Record the demo video and the README GIF (scripted model, no cost; needs LOCAL_*_DB_PASSWORD and ffmpeg)
	$(MAKE) seed local-users
	cd web && E2E_API_DATABASE_URL=postgresql://relay_api:$$LOCAL_API_DB_PASSWORD@$(E2E_DB_HOST) \
		E2E_MCP_DATABASE_URL=postgresql://relay_mcp:$$LOCAL_MCP_DB_PASSWORD@$(E2E_DB_HOST) \
		DEMO_RESET_DATABASE_URL=$$MIGRATION_DATABASE_URL npx playwright test -c playwright.demo.config.ts

LOAD_VUS ?= 100
LOAD_DURATION ?= 2m
load-test: ## k6: LOAD_VUS concurrent conversations for LOAD_DURATION (scripted model, no cost; needs LOCAL_*_DB_PASSWORD)
	$(MAKE) seed local-users
	LOAD_API_DATABASE_URL=postgresql://relay_api:$$LOCAL_API_DB_PASSWORD@$(E2E_DB_HOST) \
		LOAD_MCP_DATABASE_URL=postgresql://relay_mcp:$$LOCAL_MCP_DB_PASSWORD@$(E2E_DB_HOST) \
		VUS=$(LOAD_VUS) DURATION=$(LOAD_DURATION) uv run python tests/load/run.py

staff-password: ## Hash a staff password for STAFF_ACCOUNTS (reads it from stdin)
	@uv run python -m relay_support_agents.api.sessions

token-keys: ## Print a new ES256 key pair for the agent tokens as .env lines: make token-keys >> .env
	@uv run python -m relay_support_agents.mcp_server.keys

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

verify-audit: ## Recompute the audit hash chain and report the first broken link (HEAD=[row_id]:[row_hash] also checks a logged head)
	uv run python -m relay_support_agents.db.verify_audit $(if $(HEAD),--head $(HEAD))

retention: ## Delete transcripts after 30 days and audit rows after a year (owner role)
	uv run python -m relay_support_agents.db.retention

alarm-metrics: ## Log the CloudWatch alarm numbers once (in AWS a task does it every 5 min)
	uv run python -m relay_support_agents.observability.alarm_metrics

pin-tools: ## Re-pin each agent's tool definitions after a deliberate tool change
	uv run python -m relay_support_agents.agents.pinning --write

# Security scans (#49): CI runs these same targets. Scanner versions are pinned; update an
# image's tag and digest together. Output goes to SCAN_DIR (git-ignored).
IMAGE ?= relay-support-agents:local
SRC_DIR ?= .
SCAN_DIR := .cache/security
SBOM_VERSION ?= $(shell git describe --tags --always)
PIP_AUDIT := uvx pip-audit@2.10.1
CHECKOV := uvx checkov@3.4.17
GITLEAKS_IMAGE := ghcr.io/gitleaks/gitleaks:v8.30.1@sha256:c00b6bd0aeb3071cbcb79009cb16a60dd9e0a7c60e2be9ab65d25e6bc8abbb7f
TRIVY_IMAGE := aquasec/trivy:0.77.0@sha256:6c905f47039ccead7e05e9c452b9a880e02d5a410d7eb6b70fa71fd9f7f54a36
SYFT_IMAGE := anchore/syft:v1.58.0@sha256:1be4f32a53fdf0e20751603b88a26853044648089a017cc5cad7f5778a9fda03
AS_ME := --user "$$(id -u):$$(id -g)"
SYFT := docker run --rm $(AS_ME) --tmpfs /tmp:rw,mode=1777 -e HOME=/tmp \
	-e SYFT_CHECK_FOR_APP_UPDATE=false -e SYFT_FILE_METADATA_SELECTION=none

image: ## Build the app image (agent API and MCP server) from SRC_DIR as IMAGE
	docker build -t $(IMAGE) $(SRC_DIR)

audit-deps: ## Check the locked Python and web dependencies for known vulnerabilities
	@mkdir -p $(SCAN_DIR)
	uv export --frozen --no-emit-project --all-groups --quiet -o $(SCAN_DIR)/requirements.txt
	$(PIP_AUDIT) --require-hashes --disable-pip -r $(SCAN_DIR)/requirements.txt
	cd web && npm audit --audit-level=high

scan-secrets: ## Scan the whole git history for secrets (gitleaks; exceptions in .gitleaksignore)
	docker run --rm $(AS_ME) -v "$(CURDIR):/repo:ro" $(GITLEAKS_IMAGE) git --no-banner --redact /repo

scan-image: image ## Scan IMAGE for fixable high and critical vulnerabilities and secrets (Trivy)
	@mkdir -p $(SCAN_DIR)
	docker save $(IMAGE) -o $(SCAN_DIR)/image.tar
	docker run --rm $(AS_ME) -v "$(CURDIR)/$(SCAN_DIR):/scan" \
		-v "$(CURDIR)/trivy-secret.yaml:/trivy-secret.yaml:ro" $(TRIVY_IMAGE) image \
		--input /scan/image.tar --cache-dir /scan/trivy-cache --secret-config /trivy-secret.yaml \
		--severity HIGH,CRITICAL --ignore-unfixed --exit-code 1 --no-progress

scan-iac: ## Check the Dockerfile, workflows and Terraform for misconfigurations (Checkov)
	$(CHECKOV) --directory . --framework dockerfile github_actions terraform --compact --quiet \
		--skip-path node_modules --skip-path .venv --skip-path .cache

sbom: ## Write CycloneDX SBOMs of SRC_DIR's locked dependencies and its image (Syft)
	@mkdir -p $(SCAN_DIR)
	$(SYFT) -v "$(abspath $(SRC_DIR)):/src:ro" $(SYFT_IMAGE) scan dir:/src --quiet \
		--exclude ./.venv --exclude ./.cache --exclude './**/node_modules' \
		--source-name relay-support-agents --source-version $(SBOM_VERSION) -o cyclonedx-json \
		> $(SCAN_DIR)/relay-support-agents-$(SBOM_VERSION)-source.cdx.json
	@if [ -f "$(SRC_DIR)/Dockerfile" ]; then $(MAKE) --no-print-directory sbom-image; \
		else echo "No Dockerfile in $(SRC_DIR) (an older release): source SBOM only"; fi

sbom-image: image
	docker save $(IMAGE) -o $(SCAN_DIR)/image.tar
	$(SYFT) -v "$(CURDIR)/$(SCAN_DIR):/scan:ro" $(SYFT_IMAGE) scan \
		docker-archive:/scan/image.tar --quiet --source-name relay-support-agents-image \
		--source-version $(SBOM_VERSION) -o cyclonedx-json \
		> $(SCAN_DIR)/relay-support-agents-$(SBOM_VERSION)-image.cdx.json

security: audit-deps scan-secrets scan-image scan-iac ## Run every security scan CI runs (needs Docker)

# Terraform (#47), run from a pinned image. These checks need no AWS account.
TF_DIR := infra/terraform
TF_STACKS := bootstrap envs/demo
TERRAFORM_IMAGE := hashicorp/terraform:1.17.3@sha256:6d6999dfef9c3b8c2e2b34bd13cd8c5f856b17565933d505c62add4893891a0f
# The whole repository is mounted: envs/demo reads .env.example for the app's defaults.
TERRAFORM := docker run --rm $(AS_ME) -e HOME=/tmp -e TF_PLUGIN_CACHE_DIR=/repo/$(TF_DIR)/.cache/plugins \
	-v "$(CURDIR):/repo" -w /repo/$(TF_DIR) $(TERRAFORM_IMAGE)

tf-check: ## Check the Terraform offline: format, then init, validate and test each stack
	@mkdir -p $(TF_DIR)/.cache/plugins
	$(TERRAFORM) fmt -check -recursive -diff
	for stack in $(TF_STACKS); do \
		$(TERRAFORM) -chdir=$$stack init -backend=false -input=false -lockfile=readonly && \
		$(TERRAFORM) -chdir=$$stack validate && \
		if [ -d $(TF_DIR)/$$stack/tests ]; then $(TERRAFORM) -chdir=$$stack test; fi || exit 1; \
	done

tf-lock: ## Refresh the provider lock files after changing a provider version
	@mkdir -p $(TF_DIR)/.cache/plugins
	for stack in $(TF_STACKS); do \
		$(TERRAFORM) -chdir=$$stack init -backend=false -input=false && \
		$(TERRAFORM) -chdir=$$stack providers lock -platform=linux_amd64 -platform=linux_arm64 \
			-platform=darwin_amd64 -platform=darwin_arm64 -platform=windows_amd64 || exit 1; \
	done

# Plan and apply envs/demo against AWS (#48), with the AWS credentials of the calling shell
# or CI job, and envs/demo/backend.hcl and terraform.tfvars in place. The full diff goes to
# envs/demo/plan.log, never to the console; plan-summary.txt lists only the resources and the
# totals, for the pull request comment.
TF_DEMO_DIR := $(TF_DIR)/envs/demo
TF_PLAN_LINES := '^ *\# .* (will|must) be |^Plan: |^No changes'
TERRAFORM_AWS := docker run --rm $(AS_ME) -e HOME=/tmp -e TF_PLUGIN_CACHE_DIR=/repo/$(TF_DIR)/.cache/plugins \
	-e TF_IN_AUTOMATION=1 -e AWS_ACCESS_KEY_ID -e AWS_SECRET_ACCESS_KEY -e AWS_SESSION_TOKEN -e AWS_REGION \
	-v "$(CURDIR):/repo" -w /repo/$(TF_DEMO_DIR) $(TERRAFORM_IMAGE)

tf-plan: ## Plan envs/demo against AWS without taking the lock (CI's pull request plan)
	@mkdir -p $(TF_DIR)/.cache/plugins
	$(TERRAFORM_AWS) init -input=false -lockfile=readonly -backend-config=backend.hcl
	$(TERRAFORM_AWS) plan -input=false -lock=false -no-color -out=tfplan > $(TF_DEMO_DIR)/plan.log
	$(TERRAFORM_AWS) show -no-color tfplan | grep -E $(TF_PLAN_LINES) > $(TF_DEMO_DIR)/plan-summary.txt

tf-apply: ## Plan, then apply envs/demo against AWS (CI's apply, behind the demo environment)
	@mkdir -p $(TF_DIR)/.cache/plugins
	$(TERRAFORM_AWS) init -input=false -lockfile=readonly -backend-config=backend.hcl
	$(TERRAFORM_AWS) plan -input=false -no-color -out=tfplan > $(TF_DEMO_DIR)/plan.log
	$(TERRAFORM_AWS) show -no-color tfplan | grep -E $(TF_PLAN_LINES)
	$(TERRAFORM_AWS) apply -input=false -no-color tfplan > $(TF_DEMO_DIR)/apply.log
	tail -n 3 $(TF_DEMO_DIR)/apply.log
