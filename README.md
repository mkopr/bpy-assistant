# bpy-assistant

A RAG-powered assistant for Blender's Python API (`bpy`). Describe a 3D task in plain English — the system retrieves the relevant documentation for your pinned Blender version, grounds a local code LLM, and generates a working `bpy` script that runs and self-corrects in a sandboxed headless Blender subprocess.

## The Problem

Blender's `bpy` API changes significantly between releases. Operators, types, and method signatures that work in 4.x may not exist in 5.x. General-purpose LLMs hallucinate `bpy` symbols freely — they confidently produce code for methods that don't exist in the installed version.

This project solves that by:

- Indexing official `bpy` documentation for a **pinned Blender version** into a Qdrant vector store
- Enriching the index with **live API introspection** of the installed Blender binary
- Grounding every request against those chunks — no background knowledge about `bpy` is used
- Running generated scripts in a **sandboxed headless Blender subprocess** and feeding errors back to the model until it succeeds or hits the iteration cap

## How It Works

Two modes — streaming Q&A (`/api/v1/ask`) and agent script generation (`/api/v1/agent/generate`):

<p align="center">
  <img src="docs/diagram1.jpg" alt="Flow A: Q&A streaming · Flow B: write-run-fix agent loop" width="860">
</p>

Both paths start with hybrid retrieval (BM25 + dense HNSW + RRF fusion + cross-encoder rerank). The agent path then enters a LangGraph write-run-fix loop: the model writes a `bpy` script, `execute_bpy` runs it in a sandboxed Blender subprocess, errors are injected back into context, and the loop retries until the script succeeds or the iteration cap is reached.

## Technology Stack

| Layer | Technology |
|-------|------------|
| API server | FastAPI + uvicorn |
| Vector store | Qdrant |
| Local inference | Ollama (GPU) |
| Embedding model | nomic-embed-text (~300 MB) |
| Generation model | qwen2.5-coder:7b (~5 GB Q4) |
| Agent framework | LangGraph |
| Tool protocol | MCP (Model Context Protocol, SSE transport) |
| LangChain bridges | langchain-mcp-adapters · langchain-ollama |
| Async task queue | arq + Redis |
| Blender sandbox | `blender --background` subprocess |
| Evaluation | RAGAS · executable script runner · hallucination checker |
| Package manager | uv |
| Python | 3.13 |

## Services

<p align="center">
  <img src="docs/diagram2.jpg" alt="Runtime service topology" width="860">
</p>

All services start via Docker Compose. The arq worker runs as a standalone process and handles async ingestion jobs (embed + upsert to Qdrant). The MCP server exposes Blender tools over SSE on port 3000.

## Prerequisites

- Docker Engine 24+ and Docker Compose v2
- NVIDIA GPU with 8 GB VRAM + NVIDIA Container Toolkit (for Ollama)
- Blender 5.1 binary — [download](https://www.blender.org/download/), then set `BLENDER_BIN` in `.env`
- ~6 GB disk space for model weights

## Quick Start

```sh
# 1. Configure
cp .env.example .env
# Edit .env: set BLENDER_BIN=/path/to/blender-5.1/blender

# 2. Start all services (blocks until every health check passes)
make up

# 3. Pull Ollama models (~5.3 GB total, skipped on subsequent runs)
make pull-models

# 4. Build the knowledge base from the corpus (see Corpus Pipeline below)
make index

# 5. Confirm Blender is reachable
make blender-check
```

**Ask a question (SSE stream):**

```sh
curl -N -X POST http://localhost:8000/api/v1/ask \
  -H "Content-Type: application/json" \
  -d '{"query": "how do I add a cube?", "version": "5.1", "limit": 5}'
```

**Generate and execute a bpy script:**

```sh
curl -X POST http://localhost:8000/api/v1/agent/generate \
  -H "Content-Type: application/json" \
  -d '{"task": "add a red cube at (1, 0, 0)", "version": "5.1"}'
```

Response includes `script`, `blender_output`, `winning_iteration`, and the full iteration log.

## API Endpoints

| Method | Path | Description |
|--------|------|-------------|
| `GET` | `/health` | Service health + version |
| `POST` | `/api/v1/ask` | SSE streaming RAG answer with citations |
| `POST` | `/api/v1/ingestion/jobs` | Enqueue document ingestion job |
| `GET` | `/api/v1/ingestion/jobs/{id}` | Poll ingestion job status |
| `POST` | `/api/v1/retrieval/search` | Hybrid search (no generation) |
| `POST` | `/api/v1/agent/run` | Hand-rolled write-run-fix loop |
| `POST` | `/api/v1/agent/graph-run` | LangGraph write-run-fix loop |
| `POST` | `/api/v1/agent/generate` | RAG-grounded agent generate (main entry point) |

See [docs/ai/ARCHITECTURE.md](docs/ai/ARCHITECTURE.md) for full endpoint contracts and response shapes.

## MCP Tools

The MCP server (port 3000, SSE transport) exposes three tools that the agent uses:

| Tool | Description |
|------|-------------|
| `execute_bpy` | Run Python in a sandboxed headless Blender subprocess; state accumulates within a session via `session.blend` |
| `introspect_api` | Query the live `bpy` module surface for exact signatures and property lists |
| `get_scene_state` | Compact JSON summary of all objects in the current Blender scene |

## Corpus Pipeline

The knowledge base is built offline from Blender documentation. Pipeline **artifacts are not committed** — only the scripts that produce them are. Corpus data can be large, may have licensing constraints, and is always reproducible from the pipeline.

<p align="center">
  <img src="docs/diagram3.jpg" alt="RAG knowledge base build pipeline" width="640">
</p>

| Step | Make target | Output |
|------|-------------|--------|
| Inventory | `make inventory` | report to stdout |
| Normalise | `make normalize` | `../cleaned_docs/` |
| Classify | `make classify` | `../classifications.json` |
| Enrich | `make enrich` | `../enriched_metadata.json` |
| Chunk | `make chunk` | `../chunks.json` |
| Introspect | `make introspect` | `introspected_chunks.json` |
| Index | `make index` | Qdrant collection |

Run `make chunk && make index` to (re)build from `../cleaned_docs/`. See [docs/ai/CORPUS_PIPELINE.md](docs/ai/CORPUS_PIPELINE.md) for scraping instructions and full pipeline details.

## Evaluation

| Make target | What it measures |
|-------------|------------------|
| `make eval-run` | Executable script pass rate on golden tasks |
| `make eval-hallucination` | `bpy.*` symbol hallucination rate vs. introspected API surface |
| `make eval-ragas` | Context recall / faithfulness / response relevancy (RAGAS) |
| `make e2e` | Full round-trip: Docker → index → generate → headless Blender execution |

Golden tasks live in `eval/golden/`. See [docs/eval/ARCHITECTURE.md](docs/eval/ARCHITECTURE.md).

## Smoke Tests

After `make pull-models`, verify both models are resident before building the index:

```sh
make smoke-embed   # confirms nomic-embed-text returns valid vectors
make smoke-gen     # confirms qwen2.5-coder:7b returns a non-empty response
```

Running both back-to-back and seeing two different model names printed confirms `OLLAMA_MAX_LOADED_MODELS=2` is working and both models fit in VRAM.

## Running the Stack

```sh
make up            # start all services, wait for health checks
make pull-models   # pull Ollama models (first run only)
make logs          # tail logs from all services
make logs-tail     # print last 50 lines (non-blocking)
make down          # stop containers, preserve named volumes
```

Named volumes (`qdrant_data`, `redis_data`, `ollama_models`) are preserved across `make down`. Use `docker compose down -v` for a clean-slate rebuild.

**Docker Compose networking:** when the `api` container talks to other services, use Docker service names in `.env`:

```
QDRANT_URL=http://qdrant:6333
OLLAMA_BASE_URL=http://ollama:11434
REDIS_URL=redis://redis:6379
MCP_SERVER_URL=http://mcp:3000/sse
```

## Testing

```sh
make test              # full suite with combined coverage report
make test-unit         # unit tests only (no running services needed)
make test-integration  # integration tests (services must be up)
```

Unit tests live in `tests/unit/` and require no running services. Integration tests live in `tests/integration/` and hit the FastAPI app in-process via Starlette's `TestClient`.

## Code Quality

```sh
make lint       # ruff check (E/F/I/UP rules) — read-only gate
make format     # ruff format + ruff check --fix — rewrites files in place
make typecheck  # mypy --strict
make ci         # format → lint + typecheck + test (local CI gate)
```

## Service Ports

| Service | Host port |
|---------|-----------|
| API | `localhost:8000` |
| Qdrant | `localhost:6333` |
| Redis | `localhost:6379` |
| Ollama | `localhost:11434` |
| MCP server | `localhost:3000` |

## Maintaining Dependencies

```sh
uv add <package>              # add runtime dependency
uv add --dev <package>        # add dev dependency
uv remove <package>           # remove dependency
uv lock --upgrade && uv sync --extra dev  # upgrade all to latest
```

Commit both `pyproject.toml` and `uv.lock` after any change.

## Python Version

Pinned to `3.13` in `.python-version`. uv reads this automatically. To change: update `.python-version` then run `uv sync --extra dev`.
