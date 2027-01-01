.DEFAULT_GOAL := help
.PHONY: help setup check test model

help: ## Show these commands
	@awk -F ':.*## ' '/^[a-z]+:.*## / {printf "make %-6s %s\n", $$1, $$2}' $(MAKEFILE_LIST)

setup: ## Install everything the project needs (safe to run again)
	uv sync
	uv run playwright install chromium --only-shell
	uv run pre-commit install

check: ## Run the linters, type checks and file checks
	SKIP=no-commit-to-branch uv run pre-commit run --all-files

test: ## Run the tests
	uv run pytest

model: ## Start Ollama for local models (keep it running; stop with Ctrl+C)
	OLLAMA_CONTEXT_LENGTH=32768 ollama serve
