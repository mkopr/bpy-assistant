# Phase 0 — Design Decisions

This document records every non-obvious architectural or tooling choice made during Phase 0,
with the reasoning and the alternatives that were considered and rejected. The goal is to
make the constraints visible so they can be revisited deliberately rather than silently
inherited.

---

## 1 — uv over pip / Poetry / conda

**Decision:** `uv sync` is the only dependency management command. `pip` and `pip-tools` are
not used. Poetry is not used.

**Why:**
- `uv sync --frozen` reproduces the exact environment from `uv.lock` in under two seconds,
  including the Python interpreter, with no network traffic if the cache is warm.
- A single tool handles virtual environment creation, dependency resolution, and lock file
  generation. pip + venv + pip-tools are three separate tools with three separate
  configuration surfaces.
- `uv.lock` is committed and cross-platform. Developers and CI always install the same
  versions.

**Alternatives rejected:**
- **pip + requirements.txt**: no transitive dependency pinning; `requirements.txt` does not
  lock hashes; two environments built from the same file can diverge.
- **Poetry**: adds a separate `pyproject.toml` schema layer; slower resolver; `poetry.lock`
  is less portable than `uv.lock` in practice.
- **conda**: environment export is not deterministic; environment files encode platform
  specifics; too heavy for a pure-Python project.

---

## 2 — Domain layout over layered layout

**Decision:** packages are `ingestion/`, `retrieval/`, `agent/`. There is no top-level
`routers/`, `services/`, or `models/` directory.

**Why:** Adding a new pipeline stage (e.g., a re-ranking tier or an evaluation domain)
requires creating one new package directory. Adding a route in a layered layout requires
touching `routers/`, `services/`, and `models/` — three directories for one logical change.
The domain layout keeps each change local to one place.

**The rule that follows:** each domain package owns its full slice — router, service, schema.
No cross-domain imports except through `app/core/` (config, dependencies).

**Alternatives rejected:**
- **Layered (routers / services / models)**: familiar Django / Rails pattern, but requires
  cross-cutting edits for every new domain. Works fine for CRUD apps; becomes a liability
  when the "model" and "router" concepts are tightly coupled to a pipeline stage.
- **Flat (all files in app/)**: works up to ~5 files; breaks at the first naming collision.

---

## 3 — FastAPI lifespan for singleton clients

**Decision:** Qdrant client, Ollama HTTP client, and (later) Redis pool are opened once
in the `lifespan` context manager and stored on `app.state`. Route handlers receive them
via `Depends()` factory functions.

**Why:**
- A per-request `AsyncQdrantClient(url=...)` creates a TCP connection on every request and
  closes it at handler return. This negates connection pooling and adds round-trip latency.
- A module-level singleton is created at import time, before the event loop starts. It cannot
  be properly closed, and test isolation becomes difficult.
- `lifespan` guarantees exactly-once open, exactly-once close regardless of whether the
  server shuts down gracefully or a test client exits.
- The `asyncio.Semaphore` that bounds Ollama concurrency (introduced in Phase 2) must live
  here — a module-level semaphore is garbage-collected before it can bound anything across
  concurrent requests.

**Testing implication:** `httpx.AsyncClient(transport=ASGITransport(app=app))` does NOT
trigger ASGI lifespan. The correct test client is `starlette.testclient.TestClient(app)` used
as a context manager. This is documented in `CLAUDE.md` and in `docs/ai/CONVENTIONS.md`
because the wrong choice produces tests that pass but never exercise `app.state`.

---

## 4 — pydantic-settings with `@lru_cache`

**Decision:** `Settings` subclasses `pydantic_settings.BaseSettings`. `get_settings()` is
wrapped with `@lru_cache`.

**Why:**
- `BaseSettings` reads from `.env`, environment variables, and `model_config` in a defined
  priority order. Missing required fields (no default, not set in env) raise `ValidationError`
  at startup rather than at the first request that tries to read them. Fail fast.
- `@lru_cache` ensures Settings is constructed once per process. The `.env` file is read once.
- Business code calls `get_settings()` — never `os.environ.get()`. This keeps environment
  variable access in one place and makes the dependency explicit.

**Testing pattern:** unit tests call `Settings(_env_file=None, qdrant_url=..., ollama_base_url=...)`
to bypass `.env` file lookup entirely. The `mypy --strict` `call-arg` error this generates
(required env fields have no Python default) is suppressed with `# type: ignore[call-arg]`
only at the call site in `conftest.py`, not in production code.

---

## 5 — Docker health checks without curl

**Decision:** Qdrant and Ollama health checks use bash `/dev/tcp` to open a raw TCP socket
and send a minimal HTTP request. The API container's health check uses `python3 -c
"import urllib.request; ..."`.

**Why:** `qdrant/qdrant` and `ollama/ollama` images do not ship `curl` or `wget`. `bash`
is available in both. `python:3.13-slim` (the api base image) does not ship `curl` either,
but the Python standard library is always present.

**The correct pattern for Qdrant:**
```yaml
test: ["CMD", "bash", "-c", "exec 3<>/dev/tcp/localhost/6333 && printf 'GET /readyz HTTP/1.0\\r\\nHost: localhost\\r\\nConnection: close\\r\\n\\r\\n' >&3 && head -1 <&3 | grep -q '200'"]
```

**Why not `CMD-SHELL`:** Docker Compose's `CMD-SHELL` form invokes the shell with `-c`, which
is equivalent for single-string commands. The `CMD` JSON array form is preferred because it
avoids an extra shell-quoting layer and is unambiguous across Compose versions.

**BUG01 context:** the initial Compose file used `qdrant/qdrant:v1.13.6`. The Python client
`qdrant-client` version in `uv.lock` expected the same server version. Mismatched client/server
versions produce a connection error with no version-mismatch message in the error text. The fix
was to pin both to the same release.

---

## 6 — Separate unit and integration test layers

**Decision:** `tests/unit/` contains tests that need no running services. `tests/integration/`
contains tests that hit the FastAPI app in-process (no Docker). `make test-unit` and
`make test-integration` are separate targets.

**Why:**
- Unit tests run in milliseconds; developers run them on every save. Integration tests take
  several seconds; developers run them before pushing. Mixing them makes the fast loop slow.
- Integration tests that require Qdrant or Redis hit a real local instance, not mocks. Mock/
  real divergence has caused incorrect green CI before (see `docs/ai/CONVENTIONS.md`).
- E2E tests (full Docker stack) are a third layer not required to pass in the unit or
  integration make targets.

**Fixture isolation:** the integration `conftest.py` uses a `scope="module"` autouse
`_env` fixture with `pytest.MonkeyPatch` to set and undo `QDRANT_URL` / `OLLAMA_BASE_URL`
between modules, preventing env-var bleed from integration tests into unit tests when pytest
runs all tests in one process.

---

## 7 — Makefile as the single developer entry point

**Decision:** every developer action — install, start, stop, test, lint, format, type-check,
CI, clean — is a `make` target. Direct tool invocations are explicitly discouraged in
`CLAUDE.md`.

**Why:**
- `make typecheck` always passes `--explicit-package-bases` to mypy. Running
  `mypy app --strict` directly omits this flag and produces spurious duplicate-module errors.
  If the flag is not in the Makefile, someone will forget it.
- `make ci` chains `format → lint → typecheck → test` in the correct order. Running lint
  before format fails on style issues that format would have fixed.
- The Makefile is the authoritative command reference. `make help` lists all targets and
  their descriptions from the target comment.

**`mypy --explicit-package-bases` detail:** without this flag, mypy reports
`Source file found twice under different module names: "config" and "app.core.config"` and
aborts. This happens because `app/` is not a namespace package in the traditional sense —
the flag tells mypy to use the project root as the base for module name resolution.

---

## 8 — CI order: format → lint → typecheck → test

**Decision:** `make ci` runs in this exact order. Format is always first. Lint and typecheck
are read-only gates. Tests are last.

**Why:**
- If lint runs before format, a purely stylistic violation fails CI even though format would
  fix it automatically. Running format first means any lint failure is a genuine problem.
- typecheck before test: a type error in a route signature can cause a misleading test
  failure. Catching the type error first gives a more actionable signal.
- `make lint` is a read-only gate (`ruff check` with no `--fix`). `make format` auto-fixes.
  The two targets are never merged into one so the read-only gate can run in CI without side
  effects. BUG05 (Phase 1) enforced this separation explicitly.

---

## 9 — Claude Code context files as first-class project artifacts

**Decision:** `CLAUDE.md`, the `docs/ai/` files, and the `.claude/` directory are committed
to the repository and maintained alongside the code.

**Why:** The project uses Claude Code as a collaborative coding assistant. The assistant's
output quality is bounded by the context it receives. Committing context files means:
- Every team member (human or AI session) starts with the same project knowledge.
- Conventions and gotchas that were discovered once (e.g., the `ASGITransport` lifespan
  issue, the mypy `call-arg` suppression pattern) are encoded once and not re-discovered.
- The `.claude/rules/agent.md` file uses path-scoped rules (`paths: ["agent/**"]`) so
  agent-specific conventions are only injected when working on agent code, not globally.

**The PreToolUse hook:** `.claude/hooks/check_bpy_sandbox.sh` blocks any Bash tool call that
attempts `python -c "import bpy"` or `blender --python` outside the known MCP sandbox path.
This is a safety constraint, not a style convention — it prevents the assistant from running
model-generated bpy code against the host file system. The hook exits with code 2 (not 1) to
signal a deliberate block rather than a script error.

---

## 10 — Ollama model selection: nomic-embed-text + qwen2.5-coder:7b

**Decision:** the embedding model is `nomic-embed-text` (~300 MB). The generation model is
`qwen2.5-coder:7b` (Q4, ~5 GB).

**Why:**
- The binding hardware constraint is 8 GB VRAM. The two models must both be resident
  simultaneously. 300 MB + 5 GB = 5.3 GB, which fits within the budget.
- `nomic-embed-text` is the safe default for open-source embedding: well-tested with Qdrant,
  768-dimension output, consistent performance on code documentation retrieval tasks.
- `qwen2.5-coder` is fine-tuned on code and code documentation. For a project that answers
  questions about a Python API, a code-aware model produces better Python syntax than a
  general-purpose model of the same size.
- `OLLAMA_MAX_LOADED_MODELS=2` keeps both models in VRAM so neither is evicted between the
  embed call and the generate call in the retrieval + generation pipeline.

**Context window:** `OLLAMA_CONTEXT_WINDOW=8192` is the cap. A 128K context window at 7B
parameters exceeds 8 GB VRAM — the model would swap to system RAM and generation would stall.
8192 tokens fits safely alongside the embedding model.

---

## 11 — Smoke tests without third-party HTTP libraries

**Decision:** `scripts/smoke_embed.py` and `scripts/smoke_gen.py` use only `urllib.request`
from the Python standard library.

**Why:** smoke tests run before the virtual environment may be set up, and they run from
outside Docker where the project packages are not necessarily installed. Standard library
only means the scripts work anywhere Python 3.13 is available with no `pip install` step.

The scripts also serve as documentation: they show exactly which Ollama API endpoints are
used (`/api/embed`, `/api/generate`), what the request payload looks like, and what a
successful response contains — useful when debugging Ollama connectivity issues.

---

## 12 — Version resolution via `app/__init__.__version__` (BUG02)

**Decision:** `app/__init__.py` contains `__version__ = "0.1.0"` as a literal string. The
health router reads from `app.__version__` rather than `importlib.metadata.version(...)`.

**Why:** `importlib.metadata` resolves the package version from distribution metadata
(`METADATA` / `RECORD` files created by `pip install` or `uv pip install .`). The Dockerfile
runs `uv sync --no-dev --frozen`, which installs dependencies but does not install the
project itself as a distribution. No `METADATA` file exists inside the container, so
`version("bpy-assistant")` raises `PackageNotFoundError` and the health endpoint returns
`"version": "unknown"`.

The fix adds a one-line literal in `app/__init__.py`. The health router imports it as
`from app import __version__`. No distribution metadata required at runtime.
