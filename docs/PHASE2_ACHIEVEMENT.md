# Phase 2 — What Was Built

Phase 2 (user stories US-22 through US-28, plus bug fix BUG-08) converted the synchronous,
blocking ingestion and generation paths from Phase 1 into a fully asynchronous, production-shaped
system: ingestion runs as background jobs in a dedicated worker process, retrieval dispatches its
two search paths concurrently, and generation streams tokens to the client as they arrive.

Design decisions and their rationale are in [PHASE2_DESIGN_DECISIONS.md](PHASE2_DESIGN_DECISIONS.md).

---

## What was delivered

### Background ingestion worker (US-22)

A standalone arq worker process (`make worker`) that runs independently of the FastAPI API.
The worker connects to Redis on startup and polls for queued `ingest_documents` and
`ingest_chunks` jobs.

Key properties:

- **Process isolation** — the worker is a separate OS process, not a thread inside the API.
  API responsiveness is unaffected by long-running indexing work.
- **Crash recovery** — arq tracks job state in Redis. If the worker dies mid-job, arq
  re-queues the job after `job_timeout` seconds. Because Qdrant upsert is idempotent (same
  point ID → overwrite), a restarted job produces no duplicate vectors.
- **Single-command startup** — `make worker` is the only entry point. Worker startup logs
  confirm Redis connectivity before entering the poll loop.
- **Configuration module** — `app/worker/settings.py` holds the arq `WorkerSettings` class
  with `functions`, `on_startup`, `on_shutdown`, `redis_settings`, `max_jobs`, `job_timeout`,
  and `keep_result`. Nothing lives inline in `app/main.py`.

New modules: `app/worker/__init__.py`, `app/worker/settings.py`, `app/worker/tasks.py`.

---

### Ingestion job submission API (US-23)

`POST /api/v1/ingestion/jobs` accepts a list of file paths and a Qdrant collection name,
validates all paths, enqueues one `ingest_documents` arq job, and returns HTTP 202 before
any embedding or upsert begins.

Response contract:

```json
{ "job_id": "<arq job id string>", "enqueued": <number of paths> }
```

Error handling:

| Condition | Response |
|-----------|----------|
| Empty `paths` list | HTTP 422 (Pydantic validation) |
| Any path not found on disk | HTTP 400; no jobs enqueued (all-or-nothing) |
| Redis unavailable | HTTP 500 |

Integration tests cover the happy path (HTTP 202, correct response shape) and both error
paths without requiring a running worker process.

---

### Job status and progress tracking (US-24)

`GET /api/v1/ingestion/jobs/{job_id}` returns the current lifecycle state of a job in
real time.

Four observable states:

| State | Meaning |
|-------|---------|
| `queued` | Job is waiting in the Redis queue; the worker has not started it |
| `running` | Worker is actively embedding chunks and upserting to Qdrant |
| `complete` | All chunks were embedded and upserted successfully |
| `failed` | The worker raised an unhandled exception |

Progress tracking for running jobs is implemented via a Redis hash at key
`arq:job_progress:{job_id}` with fields `total` and `processed`. The worker writes this
hash at job start and increments `processed` after each chunk is embedded. The status
endpoint reads the hash with `HGETALL` and returns the live counts in the response.

Unknown job IDs return HTTP 404. arq keeps results for 3600 seconds after completion;
expired results also return 404.

---

### BUG-08: Collection existence guard before retrieval

Before Phase 2 the retrieval service (`app/retrieval/service.py`) would surface a raw
Qdrant exception when queried against a non-existent collection. BUG-08 added an explicit
`qdrant.collection_exists(collection)` check at the top of `hybrid_search`, returning
HTTP 404 with a clear action message (`"Run make index first"`) instead of a 500 stack
trace.

---

### Bounded-concurrency embedding (US-25)

The worker fans out all embedding calls for a job using `asyncio.gather`, but each call
must acquire an `asyncio.Semaphore` before issuing the HTTP request to Ollama. This caps
in-flight Ollama requests at `EMBED_CONCURRENCY` (default 4, configured via `.env`).

Semaphore lifecycle:

- Created once in `startup()` with `asyncio.Semaphore(settings.embed_concurrency)` and
  stored in the arq worker context dict.
- Injected into every job invocation via `ctx["embed_semaphore"]`.
- Held only for the duration of the Ollama HTTP POST; response parsing and Redis progress
  updates happen outside the critical section.
- When the semaphore is at capacity, each additional embedding coroutine logs a warning
  before blocking on `async with semaphore`.

Setting `EMBED_CONCURRENCY=1` restores fully sequential behaviour and produces an
identical Qdrant index, verified by tests.

---

### Concurrent hybrid retrieval (US-26)

Before US-26, `hybrid_search` ran three steps sequentially: embed query → dense search →
keyword search. The keyword search has no dependency on the query vector, so it can be
dispatched immediately.

The new implementation:

1. Dispatches `_keyword_search` as an `asyncio.Task` (starts immediately in the
   background).
2. Awaits `_embed_query` to get the query vector.
3. Calls `asyncio.gather(_dense_search(...), keyword_task)` to join both in-flight
   operations.

Wall-clock cost drops from `time_embed + time_dense + time_keyword` to approximately
`max(time_embed + time_dense, time_keyword)`.

Observed improvement on local stack with `nomic-embed-text`:

| Mode | Avg latency |
|------|-------------|
| Sequential | ~175 ms |
| Concurrent | ~45 ms |
| Improvement | −74 % |

Results are identical between sequential and concurrent paths for all tested queries
(verified by `scripts/benchmark_retrieval.py`, runnable via `make benchmark-retrieval`).

---

### Streaming generation via SSE (US-27)

`POST /api/v1/ask` now returns `Content-Type: text/event-stream` instead of a buffered
JSON body. The first token reaches the client before Ollama finishes generating the full
answer.

The service layer was split into two functions:

| Function | Responsibility |
|----------|---------------|
| `prepare_generation` | Retrieval, context building, citation list construction. Can raise `HTTPException` before the stream opens. |
| `generate_stream` | Async generator: streams Ollama tokens as SSE `token` events, then emits a final `done` event with the citation list. |

SSE event schema:

| Event | Data |
|-------|------|
| `token` | `{"text": "<one or more characters>"}` |
| `done` | `{"citations": [{chunk_id, symbol_name, source_url}, …]}` |
| `not_found` | `{}` — emitted when retrieval returns no results; no LLM call is made |

Client disconnect is handled by catching `asyncio.CancelledError` inside `generate_stream`
and returning cleanly without a stack trace.

---

### Ingestion throughput benchmark (US-28)

`scripts/benchmark_ingestion.py` runs a fixed corpus slice through both sequential
(`EMBED_CONCURRENCY=1`) and concurrent (`EMBED_CONCURRENCY` from env) ingestion and
records per-stage wall-clock times.

Three stages measured:

| Stage | Description |
|-------|-------------|
| parse | Read and JSON-parse `chunks.json` from disk |
| embed | Call Ollama `/api/embed` once per chunk (parallelised by semaphore) |
| index | Upsert all `PointStruct` objects to Qdrant in a single batched call |

`make benchmark-ingestion` runs the script and prints a summary table. Results are also
saved to `docs/benchmark_ingestion_findings.md` with hardware context and concurrency
settings.

Benchmark results (RTX 3070 Laptop GPU, 8 GB VRAM, 200-chunk sample, EMBED_CONCURRENCY=4):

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

The GPU device reservation was added to the Ollama service in `docker-compose.yml`
(`deploy.resources.reservations`) to ensure Ollama uses the GPU during benchmark runs.

---

## Architecture overview

```
┌──────────────── online ingestion path ──────────────────────────┐
│                                                                  │
│  POST /api/v1/ingestion/jobs                                     │
│      │ validate paths (400 on any missing)                       │
│      ▼ enqueue ingest_documents job → Redis                      │
│      ▼ HTTP 202 { job_id, enqueued }         ← caller returns    │
│                                                                  │
│  arq worker (separate process)                                   │
│      │ poll Redis                                                 │
│      ▼ ingest_documents(paths, collection)                       │
│         │ load chunks.json, filter by filename                   │
│         │ write arq:job_progress:{job_id} → Redis (total=N)      │
│         ▼ ingest_chunks(chunks, collection)                      │
│            │ asyncio.gather(embed_one(c) for c in chunks)        │
│            │   each embed_one: asyncio.Semaphore → Ollama /embed │
│            │   increment arq:job_progress processed counter      │
│            ▼ qdrant.upsert(points, wait=True)                    │
│                                                                  │
│  GET /api/v1/ingestion/jobs/{job_id}                             │
│      ▼ arq Job.status() + HGETALL arq:job_progress:{job_id}      │
│      ▼ { status, processed, total, chunks_indexed, error }       │
└──────────────────────────────────────────────────────────────────┘

┌──────────────── online query path ──────────────────────────────┐
│                                                                  │
│  POST /api/v1/ask                                                │
│      ▼ prepare_generation                                        │
│         │ asyncio.Task(_keyword_search)   ← starts immediately  │
│         ▼ _embed_query (Ollama nomic-embed-text)                 │
│         ▼ asyncio.gather(_dense_search, keyword_task)            │
│         ▼ _rrf_merge → BM25 re-rank                              │
│         ▼ build_context_block (token budget)                     │
│         ▼ citations list                                         │
│      ▼ StreamingResponse(generate_stream(...))                   │
│         │ ollama.stream POST /api/generate (stream=True)         │
│         │ yield SSE "token" per Ollama chunk                     │
│         ▼ yield SSE "done" { citations }                         │
│         (found=False path: yield SSE "not_found", no LLM call)   │
└──────────────────────────────────────────────────────────────────┘
```

---

## Runtime service topology

| Service | Port | Image | Stateful |
|---------|------|-------|----------|
| FastAPI API | 8000 | Built from `Dockerfile` | No |
| Qdrant | 6333 | `qdrant/qdrant:v1.13.6` | Yes (`qdrant_data` volume) |
| Redis | 6379 | `redis:7.4-alpine` | Yes (`redis_data` volume) |
| Ollama | 11434 | `ollama/ollama:latest` | Yes (`ollama_models` volume) |
| arq worker | n/a | `make worker` | No |

The arq worker requires Redis (`make up` first). It shares the Ollama and Qdrant clients
but opens its own connections in `startup()` rather than using the API's lifespan instances.

---

## Key invariants

| Invariant | Consequence of violation |
|-----------|-------------------------|
| Same embedding model at index time and query time | Vectors become incommensurable; retrieval returns nonsense silently |
| `EMBED_CONCURRENCY` ≤ Ollama's internal queue depth (~4) | Requests pile up inside Ollama with no throughput gain |
| Ollama Docker service has GPU reservation configured | `EMBED_CONCURRENCY` semaphore has no effect; CPU-only Ollama serialises all requests |
| arq `keep_result` window (3600 s) | Job status polling returns 404 after result expiry |
| `asyncio.Semaphore` created in `startup()`, not per-job | Per-job semaphore would not bound cross-job concurrency |
