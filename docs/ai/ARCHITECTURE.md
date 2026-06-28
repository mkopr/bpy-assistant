# Architecture

## Service topology

| Service                  | Port             | Image / source              | Health check            | Stateful            |
|--------------------------|------------------|-----------------------------|-------------------------|---------------------|
| FastAPI API              | 8000             | Built from `Dockerfile`     | `GET /health`           | No                  |
| Qdrant                   | 6333             | `qdrant/qdrant:v1.13.6`     | `GET /readyz`           | Yes (named volume)  |
| Redis                    | 6379             | `redis:7.4-alpine`          | `redis-cli ping`        | Yes (named volume)  |
| Ollama                   | 11434            | `ollama/ollama:latest`      | `GET /api/version`      | Yes (named volume)  |
| arq worker               | n/a (standalone) | `make worker`               | startup log line        | No                  |
| MCP server               | 3000 (SSE)       | `make mcp-server`           | startup log line        | No                  |
| Headless Blender sandbox | n/a (subprocess) | `blender --background`      | `make blender-check` (blender --version, 10 s timeout) | No                  |

### arq background worker

The arq worker is a standalone Python process started with `make worker` that runs independently
of the FastAPI API. It connects to the same Redis instance used by the API, polls for queued
ingestion jobs, and processes each job by calling Ollama to embed chunks and upserting them to
Qdrant. The API is responsible only for enqueuing jobs; it never runs ingestion logic directly.

Crash recovery is handled by arq's Redis-backed job state tracking combined with idempotent
Qdrant upsert operations. If the worker dies mid-job, arq re-queues the job after `job_timeout`
seconds. Because Qdrant upsert overwrites existing points with the same ID, re-running the job
never creates duplicates.

Worker startup logs confirm Redis connectivity with the message
`worker connected to Redis and ready to receive jobs` before entering the poll loop.

### MCP server

The MCP server is a standalone Python process started with `make mcp-server` that runs independently
of the FastAPI API. It uses the official MCP Python SDK (FastMCP, SSE transport) and binds to
`MCP_HOST:MCP_PORT` (default `0.0.0.0:3000`). On startup it logs the ready message and then blocks
serving SSE connections.

It exposes a tool manifest with three tools:

- **execute_bpy** — runs a Python code string in a headless Blender subprocess (`blender --background`). Each MCP SSE connection is a session; the session owns a temp directory containing `session.blend`. Before executing the code, Blender loads `session.blend` (if it exists); after execution it saves the updated scene back to `session.blend`. This makes objects created by an earlier call visible to later calls in the same session. Different sessions have separate temp directories and cannot observe each other's scenes. The tool captures stdout and stderr from the user code (via `io.StringIO` redirect inside the inner script) and returns them as a JSON string with `"status"` (`"success"` or `"error"`) and `"output"` (trimmed to `MCP_OUTPUT_LIMIT` characters). Headless Blender does not support `bpy.ops` operators that require a UI context; the tool description warns callers to prefer `bpy.data`.
- **introspect_api** — queries the live `bpy` module surface inside a headless Blender subprocess and returns a compact JSON object describing a given symbol's attributes, properties, and method signatures. Accepts an optional dotted `symbol` path (e.g. `bpy.types.Object`); when called with an empty string or `"bpy"` it returns the top-level `bpy` namespaces. Results always reflect the exact Blender version installed on the host — not documentation snapshots or a cached description.

  **How it works (two-phase subprocess):** the outer async function `run_introspect_api` in `app/mcp/blender.py` creates a temp JSON file, then calls `asyncio.to_thread(_run_introspect_api_sync, ...)` to avoid blocking the event loop. The blocking helper spawns `blender --background --python scripts/_bpy_introspect_api_inner.py -- <symbol> /tmp/<result>.json`. The inner script resolves the dotted symbol via `getattr` traversal plus `bl_rna` introspection (`bpy.types.X.bl_rna`, `bpy.ops.X.get_rna_type()`), writes compact JSON to the temp file, and prints `INTROSPECT_API_OK`. The outer helper reads and trims the result, then returns it as a string. No `session.blend` is needed because symbol introspection is stateless.

  **Not-found behaviour:** calling with a nonexistent symbol returns `{"found": false, "symbol": "...", "version": "..."}` — no exception and no server crash.

  **Output limits:** result JSON is trimmed to `MCP_OUTPUT_LIMIT` characters (default 2000). Lists of members are capped at 100 entries inside the inner script.

  **When to prefer `introspect_api` over the RAG endpoint:** use `introspect_api` when you need the exact signature or property list for the installed Blender version, since the Qdrant index reflects documentation that may lag the live API. Use `POST /api/v1/ask` for prose explanations and usage examples.

- **get_scene_state** — return a compact JSON summary of the current session's Blender scene. Accepts the MCP Context (session ID extracted via ctx.client_id). Loads the session's session.blend file via a short-lived headless Blender subprocess (60 s timeout) using scripts/_bpy_get_scene_state_inner.py as the inner script. The inner script iterates bpy.data.objects and collects, for each object, its name (str), type (str — one of MESH, CAMERA, LIGHT, ARMATURE, EMPTY, CURVE, etc.), and material slot names (list of str or null for empty slots). Returns a JSON string {"objects": [{name, type, materials}]}. When the scene is empty, returns {"objects": []}. On error returns {"objects": [], "error": "..."}. The result reflects the Blender state after the most recent execute_bpy call in this session — different sessions are fully isolated. The session.blend file is passed as the positional Blender argument before --background; if it does not exist yet (no execute_bpy calls in this session) Blender starts with the default scene (Cube, Camera, Light). Output is trimmed to MCP_OUTPUT_LIMIT characters.

US-30 through US-32 (complete) filled in the real tool implementations; US-33 wires the FastAPI
agent loop to connect to this server as an MCP client. The server holds no persistent state:
killing and restarting it leaves no leftover connections or socket files. A fresh MCP client can
connect immediately after restart.

Blender connectivity check. When the MCP server starts, main() calls check_blender()
(app/mcp/blender.py) before entering the serve loop. check_blender() runs
blender --version with a 10 s timeout and logs the result at INFO (reachable) or ERROR
(not reachable). The server does not exit when Blender is missing: each tool call returns
its own structured JSON error ("Blender binary not found. Set BLENDER_BIN=...") so the
model can surface it to the user. Use make blender-check to verify connectivity from the
command line at any time.

### Agent loop endpoint

The agent loop endpoint `POST /api/v1/agent/run` accepts a numbered step list (strings) and an
optional `max_iterations` override. It drives the local generation model (qwen2.5-coder:7b via
Ollama `/api/chat`) through a write-run-fix loop by acting as an MCP client connected to the
standalone MCP server.

Each iteration: the endpoint calls Ollama `/api/chat` (non-streaming, `stream: false`) with the
full message history and the MCP tool manifest; the model selects a tool and arguments; the
endpoint calls that tool via the MCP `ClientSession`; the full tool result is appended to the
message history before the next iteration. The model operates in tool-use mode: `tool_calls` in
the response trigger another iteration; a response with no `tool_calls` is the final answer and
terminates the loop.

Termination conditions: (1) the model produces a message with no `tool_calls` (final answer
reached, typically after `execute_bpy` succeeds), or (2) the iteration count reaches the cap
(`MAX_AGENT_ITERATIONS`, default 10). Condition 2 returns HTTP 200 with
`iteration_limit_reached: true` and `answer: null`. MCP connection failure returns HTTP 503
with a descriptive error. Ollama failure returns HTTP 503 with a descriptive error.

The MCP client connection is opened per-request using `mcp.client.sse.sse_client` and
`mcp.ClientSession`. It is not a long-lived lifespan resource. The MCP server URL is
`MCP_SERVER_URL` (default `http://localhost:3000/sse`).

Every iteration is logged at INFO level with the pattern:
`agent iteration=N tool=NAME arguments=... status=success|error|ok`. This makes the full
observe-act trace readable in the server log without instrumenting individual tool
implementations.

#### Error surfacing contract

Every tool failure is surfaced to the model verbatim and logged at WARNING level. The contract has three rules:

**Raw response body, not a summary.** When a tool returns a failure — `execute_bpy` with status `"error"`, or any tool with an `"error"` key in its JSON response — the full JSON body is included unchanged in the model's next context turn. The loop never replaces the body with a shorter message or a generic "tool failed" string.

**Distinguishable prefix.** Tool failure messages are prepended with `"[TOOL ERROR]\n"` before being appended to the model context (role `"tool"`). Tool success messages are appended without a prefix. The model uses this marker to decide whether to retry or conclude.

**Mid-session transport exceptions.** If `session.call_tool()` itself raises (for example, because the MCP server crashed between iterations), the loop catches the exception, synthesises a `"[TOOL ERROR]\nMCP transport error calling <tool>: <exc>"` message, and appends it to the model context before the next iteration. This means no mid-session failure silently becomes a 503 — the model is always informed.

Logging level: INFO for successful tool calls, WARNING for all error iterations (including synthesised transport errors). The `detail=` field in WARNING records contains the first 200 characters of the error text.

Response shape: `{ "answer": str | null, "iterations": [{"iteration": int, "tool": str, "arguments": {...}, "status": str}], "iteration_limit_reached": bool, "total_iterations": int }`.

### End-to-end generate endpoint (US-36)

The end-to-end generate endpoint `POST /api/v1/agent/generate` is the unified entry point that
stitches Phase 1 RAG retrieval with the Phase 3 agent loop. It accepts a free-text task
description (and the Blender version to select the right Qdrant collection) rather than a
pre-authored step list.

Flow:

1. `hybrid_search` (`app/retrieval/service.py`) retrieves the top-k bpy documentation chunks for
   the task description from Qdrant. Raises HTTP 404 if the collection for the requested version
   does not exist (caller must run `make index` first).
2. `build_context_block` assembles the chunks into a token-budgeted context string
   (`settings.ollama_context_window - 1024` tokens maximum).
3. `_build_rag_messages` constructs the initial model context: a system prompt instructing the
   model to produce a working bpy script, and a user message containing the documentation block
   followed by the task description.
4. The same MCP client loop as `/agent/run` iterates: model selects a tool, endpoint calls the
   tool via MCP, full result re-enters context, repeat.
5. The loop additionally tracks: `winning_iteration` (first iteration where `execute_bpy`
   returned `"success"`), `blender_output` (the `"output"` field from that winning
   `execute_bpy` call), and `last_error_output` (the `"output"` field from the most recent
   `execute_bpy` error).
6. On final answer (model produces no `tool_calls`): returns `script`, `blender_output`, and
   `winning_iteration`.
7. On cap: returns `iteration_limit_reached=True`, `last_error` set,
   `script`/`blender_output`/`winning_iteration` all `None`.

Response shape: `{ "script": str | null, "blender_output": str | null,
"winning_iteration": int | null, "last_error": str | null,
"iterations": [...], "iteration_limit_reached": bool, "total_iterations": int }`.

### Volume persistence

| Volume          | Contents                          |
|-----------------|-----------------------------------|
| `qdrant_data`   | Vector index — application state  |
| `redis_data`    | Job queue — application state     |
| `ollama_models` | Downloaded model weights          |

Use `docker compose down` to stop containers without losing data. Use `docker compose down -v`
only when a clean-slate rebuild is needed (wipes all three volumes).

## Models

| Role       | Name                | Disk / VRAM at Q4  | Purpose                              |
|------------|---------------------|--------------------|--------------------------------------|
| Embedding  | nomic-embed-text    | ~300 MB            | Dense vector encoding for Qdrant     |
| Generation | qwen2.5-coder:7b    | ~5 GB              | Code-aware token generation          |

Both models are pulled into the `ollama_models` volume by `scripts/pull_models.sh`
(`make pull-models`). `OLLAMA_MAX_LOADED_MODELS=2` keeps both resident in VRAM simultaneously.
The combined load (~5.3 GB) fits within the 8 GB VRAM budget.

The same embedding model must be used at index time and query time. Swapping the model
silently invalidates the Qdrant collection — vectors become incommensurable.

Before writing any ingestion or retrieval code, run `make smoke-embed` to verify the
embedding model is resident and returning non-empty vectors. The script sends a fixed bpy
probe string to `POST /api/embed` and prints model name, vector dimensions, and a sample of
values. Exit non-zero means either Ollama is not running or the model has not been pulled.

Run `make smoke-gen` to verify the generation model is resident and returning a non-empty
text response. The script sends a one-line bpy question to `POST /api/generate` with the
context window capped at 8192 tokens and prints the model name returned by Ollama alongside
the first 200 characters of the response. Running both smoke tests back to back and observing
that the two printed model names differ confirms that `OLLAMA_MAX_LOADED_MODELS=2` is working
and both models fit within the VRAM budget.

## Corpus pipeline (offline, P1)

| Step | Script | Make target | Output |
|------|--------|-------------|--------|
| 1. Inventory | `scripts/inventory.py` | `make inventory` | Plain-text report to stdout |
| 2. Normalisation | `scripts/normalize.py` | `make normalize` | `../cleaned_docs/` |
| 3. Classification | `scripts/classify.py` | `make classify` | `../classifications.json` |
| 4. Enrichment | `scripts/enrich.py` | `make enrich` | `../enriched_metadata.json` |
| 5. Chunking | `scripts/chunk.py` | `make chunk` | `../chunks.json` |

See `docs/ai/CORPUS_PIPELINE.md` for full details on each step.

## Ingestion endpoint

`POST /api/v1/ingestion/jobs` accepts a JSON body with `paths` (non-empty list of absolute file
paths) and `collection` (Qdrant collection name). It validates that every path exists on disk —
if any path is missing the request is rejected with HTTP 400 and no job is enqueued for any
document in the batch (all-or-nothing). On success it enqueues a single `ingest_documents` arq
job and returns HTTP 202 with a JSON body containing `job_id` (the arq job identifier string)
and `enqueued` (count of paths submitted).

The caller receives a job ID immediately; actual embedding and upsert happen asynchronously in
the worker process. An empty `paths` list is rejected with HTTP 422 (Pydantic validation).

`GET /api/v1/ingestion/jobs/{job_id}` returns the current lifecycle state of an enqueued job.
Callers poll this endpoint at their own pace; there is no push notification.

## Job lifecycle states

Jobs created by `POST /api/v1/ingestion/jobs` pass through four observable states:

| State      | Meaning                                                            |
|------------|--------------------------------------------------------------------|
| `queued`   | Job is waiting in the Redis queue; the worker has not started it   |
| `running`  | Worker is actively embedding chunks and upserting to Qdrant        |
| `complete` | All chunks were embedded and upserted successfully                 |
| `failed`   | The worker raised an unhandled exception; the job will not retry   |

**How states are determined.** The endpoint calls `arq.jobs.Job.status()` to get the arq-level
lifecycle value. arq uses four internal values: `queued`, `deferred`, `in_progress`, and
`complete`. Both `queued` and `deferred` map to the `queued` state returned by the API.
A finished job is always `complete` at the arq level regardless of success or failure; the
`success` boolean in `arq.jobs.JobResult` distinguishes a successful completion from a failure.

**Real-time progress for running jobs.** When the worker begins processing a job it writes a
Redis hash at key `arq:job_progress:{job_id}` with fields `total` (total chunk count in the
batch) and `processed` (chunks completed so far). The hash is set with a TTL of 7200 seconds.
The status endpoint reads this hash atomically with `HGETALL` for any job in the `in_progress`
state and returns `processed` and `total` in the response.

**Response shape per state.**

```
queued:   { status: "queued",   processed: 0,    total: null, error: null, chunks_indexed: null }
running:  { status: "running",  processed: N,    total: M,    error: null, chunks_indexed: null }
complete: { status: "complete", processed: null, total: null, error: null, chunks_indexed: N    }
failed:   { status: "failed",   processed: null, total: null, error: "…",  chunks_indexed: null }
```

**Polling model.** Callers poll `GET /api/v1/ingestion/jobs/{job_id}` at their own cadence.
There is no push notification or webhook. A 404 response means the job ID was never enqueued
or the arq result key has expired (arq keeps results for `keep_result` seconds after completion;
the default is 3600 seconds).

## Ingestion data flow

```
scraped txt + manual docs
  → inventory / normalise / classify / enrich (corpus pipeline)
  → chunk (symbol-boundary split → chunks.json)
  → introspection merge against pinned Blender bpy module
  → embed with bounded concurrency (asyncio.Semaphore)
  → upsert to Qdrant with original text + metadata (chunks.json is the input)
```

Runs as arq background jobs; the API is not blocked during ingestion.

## SSE event schema for /api/v1/ask

The endpoint returns `Content-Type: text/event-stream`. Three event types are emitted.

`event: token`   `data: {"text": "<one or more characters>"}`
— One event per non-empty token received from Ollama. Emitted before generation finishes.
  Time-to-first-token is the round-trip for retrieval plus the time to the first Ollama token.

`event: done`    `data: {"citations": [{"chunk_id": "...", "symbol_name": "...", "source_url": "..."}]}`
— Emitted once after all tokens are received. Contains the full citation list for chunks
  that fit within the token budget. Always the last event on a successful generation path.

`event: not_found`   `data: {}`
— Emitted when hybrid_search returns no results. No LLM call is made. The stream closes
  immediately after this event.

## Query data flow

```
user question
  → sparse search (BM25) dispatched as asyncio.Task (no vector dependency)
  → embed query with Ollama nomic-embed-text
  → dense search (Qdrant HNSW) + sparse Task joined via asyncio.gather
  → reciprocal-rank-fusion (RRF) merge
  → cross-encoder re-rank of top-k candidates
  → assemble grounded prompt (hard token budget, no background knowledge)
  → stream POST /api/generate (Ollama qwen2.5-coder:7b, stream=True)
  → yield SSE event: token for each token as it arrives
  → after stream done: yield SSE event: done with citations list
  → found=False path: yield SSE event: not_found immediately, no LLM call
```

## Key decisions

**Domain layout** — packages are by pipeline stage (`ingestion/`, `retrieval/`, `agent/`), not
by layer. Each domain owns its full slice: route, service, schema. Adding a new pipeline stage
never requires touching another domain's files.

**Lifespan DI** — Ollama client, Qdrant client, Redis pool, and HTTP session are opened once
at startup in the FastAPI `lifespan` context manager, stored on `app.state`, and injected via
`Depends()`. Closed on shutdown. This avoids per-request overhead and ensures clean teardown.

**Hybrid retrieval (dense + sparse + RRF)** — dense search misses exact keyword matches (e.g.
`bpy.ops.mesh.primitive_cube_add`); sparse BM25 misses semantic similarity. RRF merges both
ranked lists without needing a trained combiner or shared score scale.

**Cross-encoder re-rank** — the bi-encoder used for retrieval is fast but approximate.
Applying a cross-encoder to the top-k (query, chunk) pairs improves precision at acceptable
added latency.

**Sandboxed bpy execution** — model-generated scripts run in a throwaway headless Blender
subprocess. The host file system and any real `.blend` files are never in scope. The
PreToolUse hook blocks direct bpy invocations that bypass this path.

**Local Ollama inference** — no API keys, no egress, models stay resident in VRAM via
`OLLAMA_MAX_LOADED_MODELS=2` (see Models section above). Concurrency is bounded by a
semaphore initialised in lifespan. Context window is capped at `OLLAMA_CONTEXT_WINDOW=8192`
tokens to stay within the VRAM budget. `POST /api/v1/ask` uses `stream=True` and returns a
`StreamingResponse` with `Content-Type: text/event-stream`, delivering tokens to the client
as they arrive rather than buffering the full response.

**Concurrent hybrid retrieval (asyncio.create_task + asyncio.gather)** — keyword search
has no dependency on the query embedding vector, so it is scheduled as an asyncio Task
before _embed_query is awaited. Once the vector is ready, _dense_search is dispatched
and asyncio.gather joins both in-flight coroutines. The wall-clock cost drops from
time_embed + time_dense + time_keyword to approximately
max(time_embed + time_dense, time_keyword). Observed improvement on a local stack with
nomic-embed-text: avg seq_ms 175, avg con_ms 45, improvement +74.2%. Results are
identical between sequential and concurrent paths for every tested query (verified by
scripts/benchmark_retrieval.py).

**Bounded embedding concurrency (asyncio.Semaphore)** — the worker creates a single
asyncio.Semaphore(embed_concurrency) in startup() and stores it in the arq worker context.
ingest_chunks() fans out all embedding coroutines with asyncio.gather but each acquires
the semaphore before calling Ollama, capping in-flight requests at EMBED_CONCURRENCY.
The semaphore is held only for the duration of the HTTP request; response parsing and
Redis progress updates happen outside the critical section. Setting EMBED_CONCURRENCY=1
is equivalent to the previous sequential loop and produces an identical Qdrant index.
Setting it higher than Ollama's own queue depth (default 4) causes requests to pile up
inside Ollama rather than in the semaphore; the recommended starting value is therefore 4.

**Symbol-boundary chunking** — chunks align to the 80-char `=` separator that Blender's own
documentation system places between every class, operator group, and module entry. This is the
same boundary a developer would draw manually: one symbol, one chunk. Fixed-size and
sliding-window approaches are rejected because they cut symbol definitions at arbitrary
character counts. Semantic chunking is rejected because it creates a circular dependency with
the embedding model used at index time. The separator-based approach is deterministic,
reversible, and requires no external model at pipeline time.

**One version per index** — each Qdrant collection is pinned to a single Blender version.
Mixing versions reproduces the API-drift problem the project exists to solve.

**Blender connectivity check on MCP startup** — check_blender() runs blender --version
before the serve loop rather than probing with a full --background --python session.
blender --version exits in under one second and does not require Python or a scene load,
making it suitable as a startup health probe. A full Python probe would add several
seconds to every mcp-server restart. The server does not abort when Blender is missing
because tool calls already have individual "binary not found" error paths; a crash on
startup would give a worse diagnostic than the structured errors the tools already emit.

## Performance

### Ingestion throughput benchmark

The ingestion pipeline has three measurable stages:

1. **Parse** — reading and JSON-parsing `chunks.json` from disk (single-threaded, I/O bound).
2. **Embed** — calling Ollama's `/api/embed` endpoint once per chunk (network/GPU bound, parallelisable via `EMBED_CONCURRENCY`).
3. **Index** — upserting all `PointStruct` objects to Qdrant in a single batched call (network bound).

The `EMBED_CONCURRENCY` setting (default 4) controls how many embed requests are in-flight
simultaneously. It is implemented as an `asyncio.Semaphore` held only for the duration of each
HTTP POST to Ollama; response parsing and result assignment happen outside the critical section.

**Observed bottleneck**: embedding dominates total wall-clock time in both sequential and
concurrent passes. Parse and index times are stable across runs and account for a small fraction
of total time.

**Recommended setting for RTX 3070 + Ollama**: `EMBED_CONCURRENCY=4`. Setting it higher than
Ollama's own request queue depth (default 4) causes requests to pile up inside Ollama rather
than in the semaphore, yielding diminishing returns.

**Benchmark results** (RTX 3070 Laptop GPU, 8 GB VRAM, 32 GB RAM, nomic-embed-text,
200-chunk sample via `--limit 200`, EMBED_CONCURRENCY=4):

```
----------------------------------------------------------------------
stage         sequential_ms  concurrent_ms    speedup
----------------------------------------------------------------------
parse                    55             55       1.0x
embed                  8675           2847       3.0x
index                   104             93       1.1x
total                  8833           2995       2.9x
----------------------------------------------------------------------
bottleneck (sequential): embed
bottleneck (concurrent): embed
```

Raising to `EMBED_CONCURRENCY=8` gives marginal additional gain (~2 %) because Ollama's
internal request queue saturates at roughly 4 concurrent embed requests.

**Note**: the `EMBED_CONCURRENCY` lever only has a visible effect when Ollama is using the
GPU. In CPU-only mode Ollama serialises all requests internally, so concurrency has no
effect on throughput. Ensure the Ollama Docker service has `deploy.resources.reservations`
configured (see `docker-compose.yml`).

To reproduce: `make benchmark-ingestion` (stack must be running, `chunks.json` present).

## Phase 4 framework layer (LangGraph)

Phase 4 re-implements the Phase 3 hand-rolled write-run-fix loop (`app/agent/loop.py`,
`POST /api/v1/agent/run`) as a LangGraph `StateGraph` with named nodes, explicit typed state,
and conditional edges. The hand-rolled loop is **not removed** — both implementations run in
parallel during Phase 4 for behaviour parity testing (US-40). The LangGraph graph will be
exposed at a new endpoint `POST /api/v1/agent/graph/run` (added in US-39); existing endpoints
are not modified.

### Installed packages (US-37)

| Package                    | Resolved version | Constraint in pyproject.toml |
|----------------------------|-----------------|------------------------------|
| `langgraph`                | 1.2.6           | `>=1.2.6,<1.3.0`             |
| `langchain-mcp-adapters`   | 0.3.0           | `>=0.3.0,<0.4.0`             |
| `langchain-ollama`         | 1.1.0           | `>=1.1.0,<1.2.0`             |

Versions are pinned to the resolved minor to protect the `StateGraph.compile()` and
`ChatOllama` interfaces used in US-39. Patch releases within each minor are allowed.

### Relationship to the existing MCP server

LangGraph nodes will connect to the same standalone MCP server (`make mcp-server`, port 3000)
using `langchain-mcp-adapters`. The adapter calls `list_tools` on the MCP `ClientSession` and
wraps each MCP tool as a LangChain `BaseTool` object with the same name, description, and JSON
Schema parameters. No changes are made to `app/mcp/server.py`; the tools `execute_bpy`,
`introspect_api`, and `get_scene_state` are reused without duplication.

### Relationship to FastAPI

The LangGraph graph will be exposed as a new FastAPI endpoint at
`POST /api/v1/agent/graph/run` added in US-39. It will live in the `agent/` domain package
alongside the existing hand-rolled loop. No existing routes or schemas are modified.

### Relationship to Ollama

`ChatOllama` from `langchain-ollama` replaces the direct `httpx` calls to Ollama `/api/chat`
that the hand-rolled loop uses. It wraps the same Ollama service at `OLLAMA_BASE_URL`, keeping
the same model (`qwen2.5-coder:7b`) and context window constraints.

### US-37 scope

US-37 only installs and validates the dependency layer. A minimal single-node echo graph is
compiled and invoked in `scripts/verify_langgraph.py` and in six unit tests in
`tests/unit/test_langgraph_env.py`. No FastAPI routes, no MCP connections, and no Ollama calls
are added in this story. Graph logic (model-call node, tool-dispatch node, conditional loop
edge) arrives in US-38 and US-39.

### US-38: MCP tool binding layer

US-38 adds `app/agent/graph_tools.py`, which provides the `mcp_tools_session` async context
manager. It opens one MCP SSE connection per call (using the same `sse_client` +
`ClientSession` transport already used by the hand-rolled loop), calls
`langchain_mcp_adapters.tools.load_mcp_tools(session)` to convert the MCP tool manifest into
LangChain `BaseTool` objects, yields the list, and closes the connection on exit.

The three tools — `execute_bpy`, `introspect_api`, and `get_scene_state` — are returned with
their names and descriptions taken directly from the Phase 3 MCP server's tool manifest. No
tool logic is duplicated or re-implemented. `app/mcp/server.py` is not modified.

The connection is opened once per `async with mcp_tools_session(url)` block. Tools share the
same `ClientSession` for all calls within that block; a new connection is not opened on every
tool invocation.

`scripts/bind_mcp_tools.py` is a runnable verification script (analogous to
`scripts/verify_langgraph.py`) that connects to the MCP server, prints the loaded tool names
and descriptions, and invokes `execute_bpy` with `print("hello")` to confirm end-to-end
execution parity.

US-39 imports `mcp_tools_session` from this module to bind tools to the LangGraph
tool-dispatch node.

### US-39: LangGraph write-run-fix graph (POST /api/v1/agent/graph-run)

US-39 adds `app/agent/graph.py`, which re-implements the Phase 3 write-run-fix loop as a
LangGraph `StateGraph`. The graph exposes two named nodes and two conditional routing functions:

**Graph state (`GraphState` TypedDict):**

| Field | Type | Description |
|-------|------|-------------|
| `messages` | `Annotated[list[Any], add_messages]` | Accumulated message history; `add_messages` reducer appends on each update |
| `iteration_count` | `int` | Number of completed tool dispatches (0 at entry) |
| `iteration_cap` | `int` | Maximum allowed dispatches for this request |
| `iteration_logs` | `list[dict[str, Any]]` | Serialised `IterationLog` entries, one per dispatch |
| `success_flag` | `bool` | True once `execute_bpy` returns `"success"` in any iteration |
| `iteration_limit_reached` | `bool` | True when `iteration_count >= iteration_cap` |

**Nodes:**

- `model_call` — calls `ChatOllama.ainvoke` with the current message history. Logs
  `node=model_call iteration=N messages_in_context=M` at INFO level on every invocation.
- `tool_dispatch` — extracts the first tool call from the last AIMessage, calls the tool via
  its LangChain `BaseTool.ainvoke`, appends a `ToolMessage` (with `[TOOL ERROR]\n` prefix on
  error), and updates `iteration_count`, `iteration_logs`, `success_flag`, and
  `iteration_limit_reached`. Logs `node=tool_dispatch iteration=N tool=NAME status=S` at INFO
  (success/ok) or WARNING (error).

**Conditional edges:**

- After `model_call`: if `last_message` is an `AIMessage` with `tool_calls` → `tool_dispatch`;
  otherwise → `END` (final answer reached).
- After `tool_dispatch`: if `iteration_limit_reached` → `END`; otherwise → `model_call`.

**`run_graph_loop(request, settings)`** builds the graph per-request inside
`async with mcp_tools_session(url)`, constructs the `ChatOllama` model, invokes
`graph.ainvoke(initial_state)`, and maps the final graph state to `AgentRunResponse`. Uses
the same `MAX_AGENT_ITERATIONS` cap and `MCP_SERVER_URL` as the Phase 3 hand-rolled loop.

**ChatOllama per-request note:** `ChatOllama` is a LangChain wrapper that manages its own HTTP
connection internally — it does not hold a persistent pool like `httpx.AsyncClient`. Creating
it per-request (inside `run_graph_loop`) is therefore acceptable and does not violate the
lifespan DI rule in `CLAUDE.md`; it is the idiomatic LangChain pattern for wrapper models.

The endpoint `POST /api/v1/agent/graph-run` accepts `AgentRunRequest` and returns
`AgentRunResponse` — the same input/output contract as `POST /api/v1/agent/run`. Both
implementations run in parallel during Phase 4 for behaviour parity testing (US-40).

Every iteration produces exactly two log lines readable without inspecting the response:
`node=model_call iteration=N messages_in_context=M` and
`node=tool_dispatch iteration=N tool=NAME status=S`.

### Evaluation pipeline (Phase 5)

The Phase 5 evaluation layer sits above the agent loop and uses the same headless Blender subprocess infrastructure already in place. It adds no new runtime services. The golden task set (`eval/golden/*.yaml`) is a fixed, repeatable collection of bpy tasks with known-correct outcomes; each task file contains a numbered step list, expected assertions, and a `reference_script` that prints `GOLDEN_OK` and exits 0 when all assertions pass. `make eval-golden-check` (backed by `scripts/validate_golden.py`) validates that every task file has all required fields and exits non-zero if any task is malformed. The full evaluation pipeline design — executable script runner (US-43), hallucination checker (US-44), RAGAS metrics (US-45), and full-stack E2E (US-46) — is documented in `docs/eval/ARCHITECTURE.md`.

### Behavior parity test (US-40)

Both `/api/v1/agent/run` (Phase 3, hand-rolled) and `/api/v1/agent/graph-run` (Phase 4,
LangGraph) are registered on the same FastAPI router in `app/agent/router.py` and share the
same `mcp_server_url`, `max_agent_iterations`, and `generation_model` settings. No
configuration change is required to reach both simultaneously.

Run `make parity-test` to invoke `scripts/parity_test.py` against the running stack. The
script submits the same step list to both endpoints and compares `status_code`,
`iteration_limit_reached`, `total_iterations`, and `tool_sequence`. Any difference is printed
to stdout as a `PARITY DIFF` entry. Exit 0 means parity is confirmed; exit 1 means the
endpoints diverged.

**Framework tradeoff analysis (US-41).** The concrete tradeoffs between this LangGraph
implementation and the Phase 3 hand-rolled loop — lines of orchestration code, what explicit
`GraphState` bought over a plain accumulating list, what LangGraph made harder to debug, and a
recommendation on when to use each approach — are documented in `docs/ai/PHASE4_TRADEOFFS_.md`.
Every claim in that document references a specific node, edge condition, or code path from
`app/agent/loop.py` and `app/agent/graph.py`. Run `make tradeoffs` to reproduce the parity
comparison referenced in the document.
