VENV := .venv

.DEFAULT_GOAL := help

.PHONY: help install up down logs logs-tail worker mcp-server blender-check test-unit test-integration test pull-models smoke-embed smoke-gen smoke inventory normalize classify enrich chunk introspect index eval-rerank eval-golden-check eval-run eval-hallucination eval-ragas eval-all eval-combine benchmark-retrieval benchmark-ingestion parity-test tradeoffs e2e lint format typecheck ci clean

help: ## Show available targets
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | \
		awk 'BEGIN {FS = ":.*?## "}; {printf "%-20s %s\n", $$1, $$2}'

install: ## Create .venv and install all dependencies (pinned via uv.lock)
	uv sync --python 3.13 --extra dev

up: ## Start all services in detached mode; prints live health status every 5 s
	@test -f .env || (echo "ERROR: .env file not found. Copy .env.example to .env and fill in values."; exit 1)
	docker compose up -d
	@echo ""
	@echo "--- polling health checks (every 5 s, timeout 300 s) ---"
	@elapsed=0; \
	while [ $$elapsed -lt 300 ]; do \
		echo "[$$elapsed s]"; \
		docker compose ps; \
		echo ""; \
		if ! docker compose ps --format '{{.Status}}' 2>/dev/null | grep -qE 'starting|unhealthy'; then \
			echo "--- all services healthy ---"; \
			exit 0; \
		fi; \
		sleep 5; \
		elapsed=$$((elapsed + 5)); \
	done; \
	echo "ERROR: timed out after 300 s — check logs with: make logs"; \
	docker compose ps; \
	exit 1

down: ## Stop and remove containers (volumes are preserved)
	@echo "--- stopping containers ---"
	docker compose down --remove-orphans
	@echo "--- done ---"

worker: ## Start the arq background ingestion worker (Redis must be running)
	REDIS_URL=redis://localhost:6379 uv run arq app.worker.settings.WorkerSettings

mcp-server: ## Start the MCP server (SSE transport; reads MCP_HOST and MCP_PORT from .env)
	uv run python -m app.mcp.server

blender-check: ## Verify Blender is reachable; prints version and exits 0, or prints error and exits non-zero
	uv run python scripts/blender_check.py

logs: ## Tail logs from all services (Ctrl-C to stop)
	docker compose logs -f

logs-tail: ## Print last 50 log lines from all services (non-blocking)
	docker compose logs --tail=50

test-unit: ## Run unit tests only (no services required)
	uv run pytest tests/unit/ -v

test-integration: ## Run integration tests only (services not required for lifespan test)
	uv run pytest tests/integration/ -v

test: ## Run full test suite with combined coverage report
	uv run pytest tests/ -v

pull-models: ## Pull Ollama embedding and generation models (idempotent)
	OLLAMA_BASE_URL=http://localhost:11434 bash scripts/pull_models.sh

smoke-embed: ## Smoke-test the Ollama embedding endpoint (stack must be running and models pulled)
	OLLAMA_BASE_URL=http://localhost:11434 uv run python scripts/smoke_embed.py

smoke-gen: ## Smoke-test the Ollama generation endpoint (stack must be running and models pulled)
	OLLAMA_BASE_URL=http://localhost:11434 uv run python scripts/smoke_gen.py

smoke: smoke-embed smoke-gen ## Run all smoke tests

inventory: ## Print corpus inventory report for scrapped_docs/
	uv run python scripts/inventory.py

normalize: ## Clean corpus and write to cleaned_docs/ (idempotent)
	uv run python scripts/normalize.py

classify: ## Classify cleaned_docs/ files by content type; write classifications.json
	uv run python scripts/classify.py --docs-dir ../cleaned_docs --output ../classifications.json

enrich: ## Enrich classifications.json with symbol names and URLs; write enriched_metadata.json
	uv run python scripts/enrich.py --classifications ../classifications.json --output ../enriched_metadata.json

chunk: ## Split cleaned_docs/ into embedding-ready chunks; write chunks.json
	uv run python scripts/chunk.py

introspect: ## Run live Blender introspection; write introspected_chunks.json
	uv run python scripts/introspect.py

index: ## Embed chunks and upsert into Qdrant knowledge base (stack must be running, models pulled)
	OLLAMA_BASE_URL=http://localhost:11434 QDRANT_URL=http://localhost:6333 uv run python scripts/index.py

eval-rerank: ## Compare pre- and post-rerank top-5 for 5 fixed queries (stack must be running and indexed)
	uv run python scripts/eval_rerank.py

eval-golden-check: ## Validate all golden task files in eval/golden/; exits non-zero if any task is malformed
	uv run python scripts/validate_golden.py

eval-run: ## Run executable script evaluator against all golden tasks; write pass/fail/error results to eval/results/
	uv run python scripts/eval_run.py

eval-hallucination: ## Check bpy.* symbol hallucinations in golden task reference scripts
	uv run python scripts/eval_hallucination.py

eval-ragas: ## Run ragas quality metrics over golden tasks; write report to eval/results/ (Qdrant + Ollama must be running and indexed)
	QDRANT_URL=http://localhost:6333 OLLAMA_BASE_URL=http://localhost:11434 uv run python scripts/eval_ragas.py

eval-all: ## Run executable checks, hallucination checks, and ragas in sequence; write combined summary
	@$(MAKE) eval-run
	@$(MAKE) eval-hallucination
	@$(MAKE) eval-ragas
	@uv run python scripts/eval_combine.py

e2e: ## Full-stack end-to-end validation: starts services, builds index, runs smoke queries, tears down (Blender must be configured; Phase 5 acceptance gate)
	uv run python scripts/e2e.py

benchmark-retrieval: ## Compare sequential vs concurrent retrieval latency (stack + index required)
	QDRANT_URL=http://localhost:6333 OLLAMA_BASE_URL=http://localhost:11434 PYTHONPATH=. uv run python scripts/benchmark_retrieval.py

benchmark-ingestion: ## Run ingestion throughput benchmark (sequential vs concurrent; stack must be running and chunks.json present)
	OLLAMA_BASE_URL=http://localhost:11434 QDRANT_URL=http://localhost:6333 EMBED_CONCURRENCY=4 PYTHONPATH=. uv run python scripts/benchmark_ingestion.py --limit 200

parity-test: ## Run parity test comparing Phase 3 and Phase 4 agent endpoints (stack + MCP server required)
	uv run python scripts/parity_test.py

tradeoffs: parity-test ## Run parity test and print path to the Phase 4 tradeoff analysis document
	@echo ""
	@echo "Tradeoff analysis: docs/ai/PHASE4_TRADEOFFS_.md"

lint: ## Check code style and imports — read-only gate (run format first to auto-fix)
	uv run ruff check .

format: ## Auto-format and auto-fix code (ruff format + ruff check --fix; always succeeds)
	uv run ruff format .
	uv run ruff check --fix . || true

typecheck: ## Run mypy in strict mode
	uv run mypy app --strict --explicit-package-bases

ci: ## Auto-fix then lint + typecheck + test; fail fast on first unresolved error
	$(MAKE) format && $(MAKE) lint && $(MAKE) typecheck && $(MAKE) test

clean: ## Remove pycache, .pytest_cache, .mypy_cache, .ruff_cache, and coverage files
	find . -type d -name '__pycache__' -exec rm -rf {} +
	find . -type d -name '.pytest_cache' -exec rm -rf {} +
	find . -type d -name '.mypy_cache' -exec rm -rf {} +
	find . -type d -name '.ruff_cache' -exec rm -rf {} +
	rm -f .coverage coverage.xml
