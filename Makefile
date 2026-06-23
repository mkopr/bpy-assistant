VENV := .venv

.DEFAULT_GOAL := help

.PHONY: help install test-unit test-integration test

help: ## Show available targets
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | \
		awk 'BEGIN {FS = ":.*?## "}; {printf "%-20s %s\n", $$1, $$2}'

install: ## Create .venv and install all dependencies (pinned via uv.lock)
	uv sync --python 3.13 --extra dev

test-unit: ## Run unit tests only (no services required)
	uv run pytest tests/unit/ -v

test-integration: ## Run integration tests only (services not required for lifespan test)
	uv run pytest tests/integration/ -v

test: test-unit test-integration ## Run all tests
