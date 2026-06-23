# bpy-assistant — Claude Code project context

## Stack

- **Runtime**: Python 3.13, FastAPI, uvicorn[standard], httpx, qdrant-client, pydantic-settings
- **Dev**: ruff (py313, line-length 88, E/F/I/UP), mypy (strict), pytest, pytest-asyncio, pytest-cov

## Commands

All entry points are make targets — never run tools directly.

| Target              | Purpose                                      |
|---------------------|----------------------------------------------|
| `make install`      | Install dependencies (pip + extras)          |
| `make up`           | Start Docker services (Qdrant, Redis, Ollama)|
| `make down`         | Stop and remove containers                   |
| `make logs`         | Follow container logs                        |
| `make pull-models`  | Pull Ollama models                           |
| `make smoke-embed`  | Smoke-test the embedding endpoint            |
| `make smoke-gen`    | Smoke-test the generation endpoint           |
| `make smoke`        | Run all smoke tests                          |
| `make test`         | Full test suite                              |
| `make test-unit`    | Unit tests only (no services needed)         |
| `make test-integration` | Integration tests (services must be up) |
| `make lint`         | ruff check + format check                    |
| `make typecheck`    | mypy strict                                  |
| `make ci`           | lint + typecheck + test (CI gate)            |
| `make clean`        | Remove build artefacts and caches            |

## Rules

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

## References

- docs/ai/ARCHITECTURE.md
- docs/ai/CONVENTIONS.md
- docs/ai/DOMAIN.md

## Personal overrides

Local overrides (API keys, personal preferences) go in a gitignored local file or an
`@~/.claude/...` import. Never commit personal overrides to `CLAUDE.md`.
