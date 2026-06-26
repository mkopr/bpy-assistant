# Conventions

## Dependency injection

`lifespan` in `app/main.py` creates all singletons (Ollama client, Qdrant client, Redis pool,
`httpx.AsyncClient`) and stores them on `app.state`. Dependency factories in
`app/core/dependencies.py` expose them for `Depends()`.

No client is instantiated inside a route handler or service function. No module-level client
construction at import time.

```python
# app/core/dependencies.py
from fastapi import Request
from qdrant_client import AsyncQdrantClient

def get_qdrant(request: Request) -> AsyncQdrantClient:
    return request.app.state.qdrant
```

## Async rule

All routes are `async def`. Never call `requests.get`, `time.sleep`, or any blocking IO
inside an async function.

- Offload CPU-bound embedding to `asyncio.get_event_loop().run_in_executor()` or a
  `ProcessPoolExecutor`.
- Bound Ollama concurrency with an `asyncio.Semaphore` initialised in `lifespan`.
- Use `httpx.AsyncClient` for all outbound HTTP.
- Stream large responses with `StreamingResponse` with backpressure.

One blocking call inside an async route freezes the event loop for every concurrent request.

### Bounded-concurrency pattern for local model calls

Concurrent calls to local Ollama are bounded with asyncio.Semaphore. The semaphore is
created once — in the FastAPI lifespan (app.state) for API paths, in the arq startup()
hook (ctx) for worker paths — and is never constructed inside a request handler or task
function.

The in-flight count is tracked with a nonlocal int counter incremented inside
`async with semaphore:` and decremented in the finally clause. Checking the counter
before acquiring the semaphore is race-free in asyncio's cooperative model (no await
between the check and the acquire). Do not access asyncio.Semaphore._value directly
(private attribute; mypy strict cannot verify it and CONVENTIONS.md forbids # type: ignore).

Use asyncio.gather for fan-out. The variadic overload returns list[Any]; use
typing.cast(list[YourType], list(await asyncio.gather(...))) to satisfy mypy strict
without suppressing the error.

## Error handling

Tool and execution errors are structured and re-raised to the caller. Never catch an exception
and silently discard it. `execute_bpy` failures must surface before any retry or continuation.

Output from bpy execution is trimmed to a token budget before it re-enters the agent context.
Long tracebacks overflow the context window and degrade generation quality.

## Config access

`Settings` lives in `app/core/config.py`, loaded once via a `@lru_cache`-wrapped
`get_settings()` function.

```python
# app/core/config.py
from functools import lru_cache
from pydantic_settings import BaseSettings

class Settings(BaseSettings):
    qdrant_url: str = "http://localhost:6333"
    ollama_url: str = "http://localhost:11434"
    ...

@lru_cache
def get_settings() -> Settings:
    return Settings()
```

Business code imports `get_settings()` only. Direct reads of `os.environ` or `os.getenv` in
business code are forbidden.

## Code quality tooling

Invoke all code quality tools via make targets — never directly. Direct invocations can omit
required flags (e.g. `--explicit-package-bases` for mypy) and produce different results from CI.

| Target | Tool | What it checks |
|--------|------|----------------|
| `make lint` | `ruff check` | Style (E/F), unused imports (F401), import order (I), upgrades (UP) |
| `make format` | `ruff format` | Formatting — rewrites files in place |
| `make typecheck` | `mypy --strict --explicit-package-bases` | Type annotations across `app/` |
| `make ci` | all three above | Local CI gate; chains lint → typecheck → test with fail-fast |
| `make clean` | `find` / `rm` | Removes `__pycache__`, `.pytest_cache`, `.mypy_cache`, `.ruff_cache`, `.coverage` |

## Type annotations

All code is fully typed. Every function signature carries explicit parameter and return type
annotations. Use `from __future__ import annotations` at the top of each module. Prefer
`TypeAlias`, `Protocol`, and `TypeVar` over `Any`. `mypy --strict` passes with zero errors;
never use `# type: ignore` to silence a type error — fix the underlying issue instead.

## Docstrings

Public functions, classes, and modules have a single-paragraph docstring that explains the
**why** and the non-obvious behaviour. Do not list parameters or return values in the
docstring (the type annotations already carry that information). Do not add step-by-step
inline comments; the code should be readable without them. One short sentence is better than
a multi-paragraph explanation.

## Logging

Use `structlog` or the stdlib `logging` module configured at startup. Never use `print()` in
production paths.

## Testing

All production code is covered by tests. Every module has a corresponding test file. The
testing pyramid has three layers:

- **Unit tests** — no running services; cover pure functions, schema validation, chunking
  logic, and error paths in isolation. Fast; run on every save.
- **Integration tests** — hit the FastAPI app in-process via `starlette.testclient.TestClient`
  used as a context manager. `httpx.AsyncClient` with `ASGITransport` does NOT trigger ASGI
  lifespan and must not be used for tests that depend on `app.state`. Tests that need Qdrant
  or Redis use a real local instance, not mocks — mock/real divergence has burned us before.
  No Docker required.
- **E2E tests** — exercise the full stack with all Docker services running. Cover the golden
  paths: ingest a document, query it, and verify the generated answer is grounded in the
  retrieved chunk.

Distinguish test failure modes:

- **Retrieval failures** — wrong chunks returned; generation had no chance of being correct.
- **Generation failures** — correct chunks returned, wrong or hallucinated answer.

Executable bpy checks are the primary correctness signal for the agent domain.

### Fixtures

Shared fixtures (settings, helpers) live in `tests/conftest.py` and are available to all tests. Layer-specific fixtures live in `tests/unit/conftest.py` or `tests/integration/conftest.py`.

The integration layer uses a module-scoped autouse `_env` fixture in `tests/integration/conftest.py` that sets `QDRANT_URL` and `OLLAMA_BASE_URL` via `pytest.MonkeyPatch` and undoes them after each module to prevent env-var bleed.

The integration layer exposes a function-scoped `client` fixture that yields a `TestClient(app)` and triggers the full lifespan cycle for each test.
