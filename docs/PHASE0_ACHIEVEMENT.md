# Phase 0 — What Was Built and Why

Phase 0 (user stories US00 through US11, plus bug fixes BUG01–BUG03) delivered the complete
infrastructure foundation: a reproducible Python environment, a four-service Docker Compose
stack, a FastAPI skeleton with lifespan dependency injection, local model verification, and a
CI gate. Every line of application code in later phases is built on top of what Phase 0 put
in place.

---

## What was delivered

### Project scaffold (US00)

The initial commit created the full directory tree with placeholder files for every module
that later phases would fill in:

```
app/
  core/config.py       app/core/dependencies.py
  ingestion/router.py  app/retrieval/router.py  app/agent/router.py
  main.py
tests/
  conftest.py
  unit/test_config.py
  integration/test_health.py
scripts/
  pull_models.sh  smoke_embed.py  smoke_gen.py
docs/ai/
  ARCHITECTURE.md  CONVENTIONS.md  DOMAIN.md
```

No working code; every file contained a one-line comment describing what it would hold.
The value was establishing the naming contracts all subsequent commits would fulfil without
the cognitive load of choosing names while also writing logic.

---

### Reproducible Python environment (US01)

`pyproject.toml` declared the project with pinned dependency groups:

| Group | Packages |
|-------|----------|
| Runtime | fastapi, uvicorn[standard], httpx, qdrant-client, pydantic-settings |
| Dev | pytest, pytest-asyncio, pytest-cov, ruff, mypy |

`uv sync --python 3.13 --extra dev` creates `.venv` and installs all packages at the exact
versions recorded in `uv.lock`. `make install` is the single command that onboards any
developer. `.python-version` pins `3.13` so `uv` picks the right interpreter automatically.

---

### Claude Code context files (US02)

Three layers of AI-assistant context were committed to the repository:

| File / Directory | Purpose |
|------------------|---------|
| `CLAUDE.md` | Top-level project context: stack, all make targets, rules, gotchas |
| `docs/ai/CONVENTIONS.md` | Coding rules: DI, async, error handling, testing pyramid |
| `docs/ai/ARCHITECTURE.md` | Service topology diagram, model table, pipeline overview |
| `docs/ai/DOMAIN.md` | Domain glossary: chunk, symbol, version, collection |
| `.claude/rules/agent.md` | Path-scoped rules for `agent/**` code |
| `.claude/hooks/check_bpy_sandbox.sh` | PreToolUse hook blocking direct bpy invocations |
| `.claude/settings.json` | Hook wiring: runs the sandbox check before every Bash tool call |

The `check_bpy_sandbox.sh` hook exits with code 2 and a descriptive message if any Bash
command attempts `python -c "import bpy"` or `blender --python` outside the known MCP
sandbox path. This enforcement is independent of the model: the hook runs regardless of what
the model writes.

---

### Configuration layer (US03)

`app/core/config.py` introduced a `Settings` class backed by `pydantic-settings`:

```python
class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")

    qdrant_url: str
    ollama_base_url: str
    embedding_model: str = "nomic-embed-text"
    generation_model: str = "qwen2.5-coder:7b"
    ollama_max_loaded_models: int = 2
    ollama_context_window: int = 8192

@lru_cache
def get_settings() -> Settings:
    return Settings()
```

`.env.example` documented every variable with inline comments explaining the
Docker-vs-localhost URL difference. Unit tests cover missing-required-field rejection and
default value correctness.

---

### FastAPI lifespan and dependency injection (US04)

`app/main.py` opened shared clients in the `lifespan` context manager and stored them on
`app.state`:

```python
@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    settings = get_settings()
    app.state.qdrant = AsyncQdrantClient(url=settings.qdrant_url)
    app.state.ollama = httpx.AsyncClient(base_url=settings.ollama_base_url)
    try:
        yield
    finally:
        await app.state.ollama.aclose()
        await app.state.qdrant.close()
```

`app/core/dependencies.py` exposed factory functions for `Depends()` injection:

```python
def get_qdrant(request: Request) -> AsyncQdrantClient:
    return request.app.state.qdrant

def get_ollama(request: Request) -> httpx.AsyncClient:
    return request.app.state.ollama
```

Stub routers for `ingestion`, `retrieval`, and `agent` were registered under `/api/v1`.
An integration test verified that `app.state.qdrant` is set after startup using
`starlette.testclient.TestClient` as a context manager (not `httpx.AsyncClient` with
`ASGITransport`, which does not trigger ASGI lifespan).

---

### Health check endpoint (US05)

`GET /health` (no version prefix — infrastructure concern, not an API resource) returns:

```json
{ "status": "ok", "version": "0.1.0" }
```

The `HealthResponse` Pydantic model gives the response a stable contract. Version resolution
fell back to `"unknown"` when `importlib.metadata` could not find the distribution inside
Docker (fixed in BUG02 by hardcoding `__version__` in `app/__init__.py` and reading from
there).

---

### Docker Compose stack (US06)

`docker-compose.yml` defined four services with health checks and named volumes:

| Service | Image | Port | Health check method |
|---------|-------|------|---------------------|
| `qdrant` | `qdrant/qdrant:v1.13.6` | 6333 | bash `/dev/tcp` → `GET /readyz` |
| `redis` | `redis:7.4-alpine` | 6379 | `redis-cli ping` |
| `ollama` | `ollama/ollama:latest` | 11434 | bash `/dev/tcp` → `GET /api/version` |
| `api` | Built from `Dockerfile` | 8000 | `python3 -c "urllib.request.urlopen(...)"` |

`api` uses `depends_on: condition: service_healthy` for all three services, so the FastAPI
process starts only after Qdrant, Redis, and Ollama pass their health checks.

The `Dockerfile` used a two-stage pattern: copy the `uv` binary from the official uv image,
then run `uv sync --no-dev --frozen` in `python:3.13-slim` so production containers never
contain dev tools. `ENV PATH="/app/.venv/bin:$PATH"` makes `uvicorn` reachable from `CMD`
without an explicit venv activation step.

BUG01 bumped the Qdrant server image from an older tag to `v1.13.6` to match the
`qdrant-client` Python package version (client/server version mismatch causes connection
failures with no useful error message).

---

### Model pull script (US07)

`scripts/pull_models.sh` calls `POST /api/pull` for each model with structured error
detection:

1. Caller-supplied env vars take precedence over `.env` (snapshot before sourcing).
2. `curl --fail` exits non-zero on any HTTP error status.
3. The response JSON is scanned for an `"error"` key — Ollama returns HTTP 200 with an error
   body for model-not-found conditions.
4. The final JSON line is checked for `"status":"success"` — Ollama streams pull progress as
   newline-delimited JSON.

On success the script prints the full model list from `GET /api/tags` as confirmation.

---

### Smoke tests (US08, US09)

Two zero-dependency scripts (stdlib only — no requests, no httpx) verified each model:

**`scripts/smoke_embed.py`** sends `bpy.ops.mesh.primitive_cube_add(size=2)` to
`POST /api/embed` and prints the model name, vector dimension, and the first five values.
An empty vector causes a non-zero exit.

**`scripts/smoke_gen.py`** sends `"Write a one-line bpy snippet to add a UV sphere to the
scene."` to `POST /api/generate` (stream=False, num_ctx=8192) and prints the model name and
the first 200 characters of the response. Running both and observing two different model
names confirms that `OLLAMA_MAX_LOADED_MODELS=2` keeps both models resident simultaneously.

---

### Test suite baseline (US10)

`tests/conftest.py` provided a shared `settings` fixture constructing `Settings` from
explicit keyword arguments (bypassing `.env` file lookup) — the standard pattern for unit
tests that must not read from disk.

The test directory was split into `tests/unit/` and `tests/integration/`, each with its own
`conftest.py`. `make test-unit` runs only unit tests (no services required); `make test` runs
both layers. pytest-asyncio was configured to `asyncio_mode = "auto"` so no individual test
needs `@pytest.mark.asyncio`.

---

### CI toolchain (US11)

Five Makefile targets completed the developer workflow:

| Target | Tool | Behaviour |
|--------|------|-----------|
| `make lint` | `ruff check .` | Read-only gate — fails on style violations |
| `make format` | `ruff format .` + `ruff check --fix` | Auto-fixes in place — always exits 0 |
| `make typecheck` | `mypy app --strict --explicit-package-bases` | Strict type check across all of `app/` |
| `make ci` | format → lint → typecheck → test | Ordered gate: format first (so lint never fails on style) |
| `make clean` | `find` + `rm` | Removes all cache directories and coverage files |

`make ci` is the single command a developer runs before pushing. BUG05 (Phase 1) later
separated auto-fix from the gate so that `make lint` is always a pure read-only check.

---

## Architecture at the end of Phase 0

```
┌──────────────── local machine ────────────────────────────────┐
│                                                               │
│   ┌──────────────── Docker Compose ────────────────────────┐  │
│   │                                                        │  │
│   │  ┌─────────┐   ┌─────────┐   ┌─────────┐             │  │
│   │  │  qdrant │   │  redis  │   │  ollama │             │  │
│   │  │  :6333  │   │  :6379  │   │  :11434 │             │  │
│   │  └────┬────┘   └────┬────┘   └────┬────┘             │  │
│   │       │              │              │                  │  │
│   │       └──────────────┴──────────────┘                 │  │
│   │                      │ depends_on: healthy             │  │
│   │               ┌──────▼──────┐                         │  │
│   │               │   api       │                         │  │
│   │               │   :8000     │                         │  │
│   │               │             │                         │  │
│   │               │  GET /health│                         │  │
│   │               │  /api/v1/   │  (stub routers)         │  │
│   │               └─────────────┘                         │  │
│   └────────────────────────────────────────────────────────┘  │
│                                                               │
│  make install → .venv (uv, Python 3.13, pinned deps)          │
│  make pull-models → nomic-embed-text + qwen2.5-coder:7b       │
│  make smoke → verified: embeddings + generation working        │
│  make ci → lint + typecheck + tests passing                    │
│                                                               │
└───────────────────────────────────────────────────────────────┘
```

---

## Key invariants established in Phase 0

These constraints carry forward into every subsequent phase. Violating any of them causes
silent failures or incorrect behaviour with no clear error message:

| Invariant | Consequence of violation |
|-----------|--------------------------|
| Same embedding model at index time and query time | Vectors incommensurable; retrieval returns nonsense with no error |
| `QDRANT_URL=http://qdrant:6333` inside Docker | `localhost` resolves to the api container; Qdrant unreachable |
| `OLLAMA_BASE_URL=http://ollama:11434` inside Docker | Same: `localhost` resolves to api container, not the Ollama service |
| `OLLAMA_MAX_LOADED_MODELS=2` | Models evicted from VRAM on each request; severe latency |
| All clients opened in `lifespan`, never per-request | Connection leaks; semaphore bounding Ollama concurrency is ineffective |
| `uv sync --frozen` in Dockerfile | `--frozen` ensures container uses exact `uv.lock` versions, not latest-compatible |
| Config access only via `get_settings()` | Direct `os.environ` reads bypass `.env` loading and break Docker networking |
