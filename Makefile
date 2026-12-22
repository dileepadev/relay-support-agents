# Standard developer targets (engineering standards §1). Targets marked "stub" print the
# issue that implements them and exit 0, so they are safe to call before that work lands.
.DEFAULT_GOAL := help
MARKDOWNLINT := npx --yes markdownlint-cli2@0.24.2

.PHONY: help setup up down lint format test seed eval-smoke eval-agent verify-audit run

help: ## List the targets
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*## "}; {printf "  %-14s %s\n", $$1, $$2}'

setup: ## Install Python 3.12, the dependencies and the pre-commit hooks
	uv sync --locked
	uv run pre-commit install

up: ## Start Postgres (and, as they land, the API, MCP server and web app)
	docker compose up -d --wait

down: ## Stop the local stack
	docker compose down

lint: ## Ruff, formatting, mypy (strict) and markdownlint
	uv run ruff check .
	uv run ruff format --check .
	uv run mypy
	$(MARKDOWNLINT) "**/*.md" "#node_modules" "#.venv"

format: ## Fix lint and formatting where possible
	uv run ruff check --fix .
	uv run ruff format .

test: ## Unit tests with coverage
	uv run pytest

seed: ## stub: build the synthetic store database (#11)
	@echo "make seed: not implemented yet; lands with #11" >&2

eval-smoke: ## stub: PR smoke scenarios and critical attacks (#35)
	@echo "make eval-smoke: not implemented yet; lands with #17 and #35" >&2

eval-agent: ## stub: run scenarios end to end and report pass^k (#17)
	@echo "make eval-agent: not implemented yet; lands with #17" >&2

verify-audit: ## stub: recompute the audit hash chain (#13)
	@echo "make verify-audit: not implemented yet; lands with #13" >&2

run: ## stub: run the agent API locally (#28)
	@echo "make run: not implemented yet; lands with #28" >&2
