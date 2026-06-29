# bpy-assistant — Claude Code project context

## Stack

- **Runtime**: Python 3.13, FastAPI, uvicorn[standard], httpx, qdrant-client, pydantic-settings
- **Phase 4**: langgraph (>=1.2.6,<1.3.0), langchain-mcp-adapters (>=0.3.0,<0.4.0), langchain-ollama (>=1.1.0,<1.2.0) — LangGraph framework layer for graph-based agent loop. Versions pinned to the resolved minor to protect StateGraph compile() and ChatOllama interfaces used in US-39.
- **Dev**: ruff (py313, line-length 88, E/F/I/UP), mypy (strict), pytest, pytest-asyncio, pytest-cov

## Commands

All entry points are make targets — never run tools directly.

| Target              | Purpose                                      |
|---------------------|----------------------------------------------|
| `make install`      | Install dependencies (pip + extras)          |
| `make up`           | Start all four Docker services in detached mode and wait for health checks |
| `make down`         | Stop and remove containers (named volumes preserved)                       |
| `make worker`       | Start the arq background ingestion worker (Redis must be running, stack must be up) |
| `make mcp-server`   | Start the MCP server (SSE transport, port 3000; MCP_HOST and MCP_PORT read from .env) |
| `make blender-check` | Verify Blender is reachable; prints version and exits 0, or error and exits non-zero |
| `make logs`         | Tail logs from all services (Ctrl-C to stop)                               |
| `make logs-tail`    | Print last 50 log lines from all services (non-blocking)                   |
| `make pull-models`  | Pull Ollama models                           |
| `make smoke-embed`  | Smoke-test the embedding endpoint            |
| `make smoke-gen`    | Smoke-test the generation endpoint           |
| `make smoke`        | Run all smoke tests                          |
| `make test`         | Full test suite                              |
| `make test-unit`    | Unit tests only (no services needed)         |
| `make test-integration` | Integration tests (services must be up) |
| `make lint`         | ruff check (style, imports — read-only gate) |
| `make format`       | Auto-format and auto-fix code (ruff format + ruff check --fix; always succeeds) |
| `make typecheck`    | mypy strict (requires --explicit-package-bases)|
| `make ci`           | format → lint + typecheck + test (CI gate)   |
| `make chunk`        | Split cleaned_docs/ into embedding-ready chunks; write chunks.json |
| `make introspect`   | Live Blender introspection; write introspected_chunks.json (needs `BLENDER_BIN` or Blender in PATH) |
| `make clean`        | Remove build artefacts and caches            |
| `make benchmark-retrieval` | Compare sequential vs concurrent retrieval latency (stack + index required) |
| `make benchmark-ingestion` | Measure ingestion throughput: sequential vs concurrent, per-stage timings |
| `make parity-test` | Run behavior parity test comparing /agent/run (Phase 3) and /agent/graph-run (Phase 4); stack and MCP server must be running |
| `make tradeoffs`   | Run parity test then print path to docs/ai/PHASE4_TRADEOFFS_.md (stack + MCP server required) |
| `make eval-golden-check` | Validate all golden task files in eval/golden/; exits non-zero if any task is malformed |
| `make eval-run` | Run executable script evaluator against all golden tasks; write pass/fail/error results to eval/results/ |
| `make eval-hallucination` | Check bpy.* symbol hallucinations in golden task reference scripts against introspected_chunks.json |
| `make eval-ragas` | Run ragas context recall / faithfulness / response relevancy metrics over golden tasks; write eval/results/ragas_<timestamp>/ (Qdrant + Ollama + index required) |
| `make eval-all`   | Run eval-run, eval-hallucination, and eval-ragas in sequence; write combined summary to eval/results/ |
| `make e2e`        | Full-stack end-to-end validation: starts services, builds index, submits each golden task to POST /api/v1/agent/generate, runs hallucination check and headless Blender on the generated script, tears down; **Phase 5 acceptance gate** |

## Rules

**Docker networking**: When the `api` service runs as a Docker container, `QDRANT_URL` must be
`http://qdrant:6333` and `OLLAMA_BASE_URL` must be `http://ollama:11434` (Docker service names,
not `localhost`). Set these values in `.env` before running `make up`.

**Blender prerequisite**: Blender must be configured before starting the MCP server. Run
`make blender-check` to verify the binary is reachable. Set `BLENDER_BIN=/path/to/blender` in
`.env`; leave empty to rely on PATH lookup. The MCP server logs a startup ERROR if Blender is not
found but does not crash — tool calls will return structured errors until Blender is configured.

**YOU MUST**: Run all model-generated `bpy` only in the sandboxed headless throwaway Blender
instance. Never against host files or real `.blend` data. The PreToolUse hook enforces this
independent of the model.

**IMPORTANT**: Routes are `async def`. No blocking calls inside an async context. Offload
CPU-bound embedding to a thread or worker. Bound Ollama concurrency with a semaphore. One
blocking call freezes the event loop for all requests.

3. Access config only via `get_settings()` from `app/core/config.py`. No `os.environ` or
   `os.getenv` in business code.

4. Open Ollama client, Qdrant client, HTTP sessions, and Redis pool once in `lifespan` and
   inject via `Depends()`. No module-level client construction at import time.

5. Package layout is by domain — `ingestion/`, `retrieval/`, `agent/`. No top-level
   `routers/`, `services/`, or `models/` folders.

6. One pinned Blender version per Qdrant collection. Never mix versions in one index.

7. Use the same embedding model for indexing and querying. Mixing models is a silent failure
   with no error.

8. Surface tool and execution errors to the caller — never swallow them. Trim output before
   it re-enters context.

## Docker gotchas

**`qdrant/qdrant` and `ollama/ollama` images do not ship curl.**
Health checks use bash `/dev/tcp` instead:
```yaml
test: ["CMD", "bash", "-c", "exec 3<>/dev/tcp/localhost/6333 && printf 'GET /readyz HTTP/1.0\\r\\n...\\r\\n\\r\\n' >&3 && head -1 <&3 | grep -q '200'"]
```
`python:3.13-slim` (api container) also lacks curl — its health check uses `python3 -c "import urllib.request; ..."`.

**`UV_SYSTEM_PYTHON=1` does not affect `uv sync`.**
`uv sync` always creates a `.venv` regardless of that env var. The Dockerfile adds `ENV PATH="/app/.venv/bin:$PATH"` after the sync step so `uvicorn` is reachable from CMD without an explicit path.

**`GET /health` returns `"version":"unknown"` (open).**
`importlib.metadata` cannot resolve the package version when running inside the container because the package is not installed as a distribution (no `METADATA` file). Will be fixed when the package is properly installed via `uv pip install .` or when a `__version__` literal is added.

## Testing gotchas

**`httpx.ASGITransport` does NOT trigger ASGI lifespan.**
`async with AsyncClient(transport=ASGITransport(app=app))` never calls startup/shutdown.
Use `starlette.testclient.TestClient` (or `fastapi.testclient.TestClient`) as a context manager — it is the correct ASGI test client for lifespan testing.
```python
# correct
with TestClient(app) as client:
    assert app.state.qdrant is not None
```

**Starlette `TestClient` + httpx deprecation warning.**
Starlette emits `StarletteDeprecationWarning: Using httpx with starlette.testclient is deprecated; install httpx2 instead.` This is harmless while `httpx` remains the project's HTTP client. Do not switch `app/main.py` to `httpx2` just to silence it unless the whole project migrates.

**Session-scoped env-var fixtures bleed across pytest modules.**
`os.environ.setdefault()` in a `scope="session"` fixture sets env vars for the whole process — unit tests running after integration tests will see them.
Fix: use `pytest.MonkeyPatch()` with `scope="module"` + `yield` + `.undo()` inside `tests/integration/conftest.py`.
```python
@pytest.fixture(autouse=True, scope="module")
def _env() -> Generator[None, None, None]:
    mp = pytest.MonkeyPatch()
    mp.setenv("QDRANT_URL", "http://localhost:6333")
    mp.setenv("OLLAMA_BASE_URL", "http://localhost:11434")
    yield
    mp.undo()
```

**`mypy app/ --strict` needs `--explicit-package-bases`.**
Without it mypy reports `Source file found twice under different module names: "config" and "app.core.config"` and aborts. Always pass `--explicit-package-bases` when running mypy directly (the `make typecheck` target should include it).

**pydantic-settings `Settings()` triggers mypy `call-arg` under `--strict`.**
Fields populated from environment variables have no Python-level default, so mypy treats them as required keyword arguments and rejects `return Settings()`. Suppress with `# type: ignore[call-arg]` on that line.

## References

- docs/ai/ARCHITECTURE.md
- docs/ai/CONVENTIONS.md
- docs/ai/DOMAIN.md
- docs/ai/CORPUS_PIPELINE.md
- docs/ai/PHASE4_TRADEOFFS_.md
- docs/eval/GOLDEN_SET.md
- docs/eval/ARCHITECTURE.md (eval pipeline overview)
- docs/eval/RAGAS_METRICS.md (ragas metric interpretation and diagnostic split)

## Key routes

`POST /api/v1/ask` returns `Content-Type: text/event-stream` (SSE). Event types: `token` (one
per non-empty Ollama token), `done` (full citation list), `not_found` (empty retrieval, no LLM
call). Test manually with:

```bash
curl -N -X POST http://localhost:8000/api/v1/ask \
  -H "Content-Type: application/json" \
  -d '{"query":"how do I add a cube?","version":"5.1","limit":5}'
```

`POST /api/v1/agent/run` returns JSON (`AgentRunResponse`). Drives the local model through a
capped write-run-fix loop using MCP tools. Body:
`{"steps": ["1. ...", "2. ..."], "max_iterations": 10}` (`max_iterations` is optional).
Returns `{"answer": "...", "iterations": [...], "iteration_limit_reached": false, "total_iterations": 3}`.
MCP server must be running (`make mcp-server`) before invoking this endpoint. Default iteration
cap is `MAX_AGENT_ITERATIONS` (env var, default 10). `MCP_SERVER_URL` (env var, default
`http://localhost:3000/sse`) is the SSE URL the FastAPI agent loop connects to as an MCP
client — must be reachable from the FastAPI process. In Docker Compose this is typically the
MCP server container URL.

`POST /api/v1/agent/generate` returns JSON (`AgentGenerateResponse`). Drives the local model
through a RAG-grounded write-run-fix loop. Unlike `/agent/run` it accepts a free-text task
description and runs `hybrid_search` before entering the agent loop. Requires MCP server
running (`make mcp-server`) AND Qdrant index present (`make index`) for the requested version.
Body: `{"task": "add a red cube", "version": "5.1", "limit": 5, "rerank": true,
"max_iterations": 10}` (`limit`, `rerank`, `max_iterations` are optional).
Returns: `{"script": "...", "blender_output": "...", "winning_iteration": 2,
"last_error": null, "iterations": [...], "iteration_limit_reached": false,
"total_iterations": 3}`.

`POST /api/v1/agent/graph-run` returns JSON (`AgentRunResponse`). Re-implements the
write-run-fix loop as a LangGraph `StateGraph` with named nodes (`model_call`,
`tool_dispatch`) and explicit typed state (`GraphState`). Accepts the same input contract as
`/agent/run`: `{"steps": ["1. ...", "2. ..."], "max_iterations": 10}` (`max_iterations` is
optional, defaults to `MAX_AGENT_ITERATIONS`). Returns the same response shape:
`{"answer": "...", "iterations": [...], "iteration_limit_reached": false, "total_iterations": 3}`.
MCP server must be running (`make mcp-server`) before invoking. Uses `ChatOllama` (from
`langchain-ollama`) instead of raw `httpx` calls to Ollama. `ChatOllama` is constructed
per-request inside `run_graph_loop` — this is intentional and correct for LangChain wrapper
models that manage their own HTTP connection. Every graph iteration emits exactly two log
lines: `node=model_call iteration=N messages_in_context=M` and
`node=tool_dispatch iteration=N tool=NAME status=S`.

**Phase 5 acceptance gate**: `make e2e` is the final validation step for Phase 5. It runs the full round-trip with no mocks: starts all Docker services, builds the Qdrant index, submits each golden task to `POST /api/v1/agent/generate`, checks the generated script for hallucinations and headless Blender executability, writes `eval/results/e2e_<timestamp>.json`, and tears down. Blender must be configured (`BLENDER_BIN` in `.env` or in `PATH`). All services must be cold before running — `make e2e` starts and stops them itself.

## Personal overrides

Local overrides (API keys, personal preferences) go in a gitignored local file or an
`@~/.claude/...` import. Never commit personal overrides to `CLAUDE.md`.
