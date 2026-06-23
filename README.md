# bpy-assistant

Blender bpy RAG assistant.

## API

### Health check

```
GET /health
```

Returns `200 OK` with `{"status": "ok", "version": "<package-version>"}`. Used by Docker, Compose, and Kubernetes readiness probes.

## Setup

```sh
make install
```

Creates `.venv` with Python 3.13 and installs all dependencies pinned by `uv.lock`.

## Running the stack

**Prerequisites:** Docker Engine 24+, Docker Compose v2.

1. Copy the example env file and fill in values:

   ```sh
   cp .env.example .env
   ```

   When running via Docker Compose the API container talks to other services over the internal
   Docker network — use service names, not `localhost`:

   ```
   QDRANT_URL=http://qdrant:6333
   OLLAMA_BASE_URL=http://ollama:11434
   ```

2. Start all four services and wait until every health check passes:

   ```sh
   make up
   ```

   `make up` blocks until all containers report healthy, then returns. First start of Ollama
   may take 30–60 s while it initialises; the health check retries handle this automatically.

3. Pull the Ollama models (required before embedding or generation will work):

   ```sh
   make pull-models
   ```

   Downloads `nomic-embed-text` (~300 MB) and `qwen2.5-coder:7b` (~5 GB at Q4 quantisation)
   into the persistent `ollama_models` volume. The first run takes several minutes depending
   on network speed. Subsequent runs are instant — Ollama skips models already present.
   Model names are configured via `EMBEDDING_MODEL` and `GENERATION_MODEL` in `.env`.

4. Verify all services are green:

   ```sh
   docker compose ps
   ```

5. Tail logs while developing:

   ```sh
   make logs
   ```

   For a non-blocking snapshot of recent output (e.g. in scripts or CI):

   ```sh
   make logs-tail
   ```

6. Stop containers when done (named volumes are preserved):

   ```sh
   make down
   ```

   To also wipe all named volumes (clean-slate rebuild):

   ```sh
   docker compose down -v
   ```

   > The `ollama_models` volume holds downloaded model weights. `make down` preserves it so
   > `make pull-models` does not re-download on the next `make up`.

## Smoke tests

### Embedding model (`make smoke-embed`)

Sends the fixed bpy probe string `"bpy.ops.mesh.primitive_cube_add(size=2)"` to the Ollama
embedding endpoint and prints the model name, vector dimensions, and first five values.
Run this after `make pull-models` to verify the embedding model is loaded and returning
valid vectors before any RAG pipeline code is written.

```sh
make smoke-embed
```

Expected output (values will vary):

```
model      : nomic-embed-text
dimensions : 768
values[0:5]: [0.0342, -0.1289, 0.0571, 0.0089, -0.0634]
```

**Failure modes**

| Exit code | Stderr message | Cause |
|-----------|---------------|-------|
| 1 | `cannot reach Ollama at http://localhost:11434: ...` | Ollama is not running or not reachable |
| 1 | `Ollama error for model 'nomic-embed-text': ...` | The model named in `EMBEDDING_MODEL` has not been pulled |

The environment variable `EMBEDDING_MODEL` in `.env` controls which model is tested
(default: `nomic-embed-text`). Pass it inline to test a different model:

```sh
EMBEDDING_MODEL=nomic-embed-text make smoke-embed
```

> **Note:** The US-08 acceptance tests reference `EMBED_MODEL` in one test description.
> The script reads `EMBEDDING_MODEL` to match `.env.example` and the `Settings` class.

### Generation model (`make smoke-gen`)

Sends a one-line bpy question to the Ollama generation endpoint and prints the model name
used and the start of the response text. Run this after `make smoke-embed` to verify the
generation model is loaded and that its printed name is visibly different from the embedding
model name (proving two distinct models are in use).

```sh
make smoke-gen
```

Expected output (values will vary):

```
model    : qwen2.5-coder:7b
response : bpy.ops.mesh.primitive_uv_sphere_add()
```

**Failure modes**

| Exit code | Stderr message | Cause |
|-----------|----------------|-------|
| 1 | `cannot reach Ollama at http://localhost:11434: ...` | Ollama is not running |
| 1 | `Ollama error for model '...': ...` | The model named in `GENERATION_MODEL` has not been pulled |
| 1 | `empty response from model '...'` | The model returned an empty string |

The environment variable `GENERATION_MODEL` in `.env` controls which model is tested
(default: `qwen2.5-coder:7b`). Pass it inline to test a different model:

```sh
GENERATION_MODEL=qwen2.5-coder:7b make smoke-gen
```

Running `make smoke-embed` then `make smoke-gen` back to back is the definitive check that
both models are resident: the two `model :` lines will print different names.

## Testing

The test suite has two layers.

**Unit tests** live in `tests/unit/` and require no running services — pure Python only. They cover configuration validation and any domain logic that has no I/O dependencies.

**Integration tests** live in `tests/integration/` and hit the FastAPI app in-process via Starlette's `TestClient`. No Docker is required; the app starts in-process with its full lifespan (Qdrant and Ollama clients are initialised against localhost URLs set by the test fixtures).

### Running tests

Run the full suite with a combined coverage report:

```sh
make test
```

Run only unit tests:

```sh
make test-unit
```

Run only integration tests:

```sh
make test-integration
```

Coverage is printed to the terminal automatically on every run. No extra flags needed.

### Adding tests

**Unit tests:** add a file `tests/unit/test_<name>.py`. Import from `app` directly. Do not touch env vars or start any service.

**Integration tests:** add a file `tests/integration/test_<name>.py`. Accept the `client: TestClient` fixture from `tests/integration/conftest.py`. The `_env` autouse fixture in the same conftest sets `QDRANT_URL` and `OLLAMA_BASE_URL` for you.

**Shared fixtures** (available to both layers) live in `tests/conftest.py`.

### Service ports

| Service | Host port      |
|---------|---------------|
| API     | localhost:8000 |
| Qdrant  | localhost:6333 |
| Redis   | localhost:6379 |
| Ollama  | localhost:11434 |

## Code quality

```sh
make lint
```

Runs `ruff check` with rules E/F/I/UP. Reports style violations and import ordering errors. Exits non-zero on any finding. Safe to run at any time — read-only.

```sh
make format
```

Runs `ruff format` and rewrites files in place. Safe to run before committing. Does not check for logic errors or type issues.

```sh
make typecheck
```

Runs `mypy --strict --explicit-package-bases` over the `app/` package. Catches missing annotations, wrong return types, and implicit optionals. The `--explicit-package-bases` flag is required — without it mypy reports the same source file under two module names and aborts.

```sh
make ci
```

Chains `make lint && make typecheck && make test` in order. Fails fast on the first error — typecheck and test do not run if lint fails. This is the local gate to run before pushing; it mirrors what CI runs.

```sh
make clean
```

Removes `__pycache__`, `.pytest_cache`, `.mypy_cache`, `.ruff_cache`, `.coverage`, and `coverage.xml`. Safe to run at any time.

## Maintaining dependencies

**Add a package**

```sh
uv add <package>           # runtime
uv add --dev <package>     # dev-only
```

This updates `pyproject.toml` and regenerates `uv.lock`. Commit both files.

**Remove a package**

```sh
uv remove <package>
```

**Upgrade all to latest**

```sh
uv lock --upgrade
uv sync --extra dev
```

Commit the updated `uv.lock`.

**Upgrade one package**

```sh
uv lock --upgrade-package <package>
uv sync --extra dev
```

## Python version

Pinned in `.python-version` (`3.13`). uv reads this automatically.
To change it: update `.python-version`, then run `uv sync --extra dev`.
