VENV := .venv

.DEFAULT_GOAL := help

.PHONY: help install

help: ## Show available targets
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | \
		awk 'BEGIN {FS = ":.*?## "}; {printf "%-20s %s\n", $$1, $$2}'

install: ## Create .venv and install all dependencies (pinned via uv.lock)
	uv sync --python 3.13 --extra dev
