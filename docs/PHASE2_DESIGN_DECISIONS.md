# Phase 2 — Design Decisions

Seven decisions made during Phase 2 (US-22 – US-28), each with reasoning and alternatives
considered. See [PHASE2_ACHIEVEMENT.md](PHASE2_ACHIEVEMENT.md) for what was built and the
overall architecture.

---

### 1 — arq over Celery / RQ for the background worker

arq (async Redis queue) was chosen as the job queue rather than Celery or RQ.

**Why:** The entire application stack is `async def`. arq is natively async — job functions
are `async def` coroutines and the worker runs an asyncio event loop. Celery is
synchronous at its core; wiring it into an async codebase requires `asyncio.run()` bridges
or the `celery[gevent]` workaround, both of which reintroduce blocking. RQ shares the same
problem. arq was designed for exactly this use case: a small async FastAPI service with a
Redis queue already in the stack.

**Alternatives rejected:**

| Alternative | Reason |
|-------------|--------|
| Celery | Synchronous worker model; requires non-trivial shims for async tasks |
| RQ | Same synchronous limitation as Celery |
| FastAPI `BackgroundTasks` | Runs inside the API process; a long embed job blocks the API event loop |
| `asyncio.create_task` in-process | Same problem as BackgroundTasks; ties job lifetime to the API process |

---

### 2 — Separate worker process, not a thread

The arq worker is a separate OS process (`make worker`), not a thread or coroutine running
inside the FastAPI process.

**Why:** Embedding 6 000+ chunks against a local Ollama instance takes tens of seconds.
Running that work in-process with the API, even in a thread, risks starving the event loop
or saturating the connection pool shared with query-time retrieval. Process separation gives
the worker its own event loop, its own connection instances, and its own memory space. A
crashed worker never brings down the API.

The tradeoff is operational overhead: two processes must be started instead of one. The
`make worker` target makes this a single command; `CLAUDE.md` documents it alongside the
other make targets.

---

### 3 — Idempotent upsert for crash recovery

Qdrant point IDs are derived deterministically from `chunk_id` (via `uuid5(NAMESPACE_DNS,
chunk_id)`, established in Phase 1). The worker uses `qdrant.upsert(..., wait=True)` for
all points.

**Why:** arq does not checkpoint progress mid-job. If the worker dies after embedding 3 000
of 6 000 chunks, arq will re-run the entire job from the start after `job_timeout` seconds.
Because Qdrant upsert overwrites existing points with the same ID, re-running produces no
duplicates and no orphaned vectors. This gives exactly-once semantics at the index level
without requiring the worker to track which chunks have already been written.

**Alternative rejected:** Checkpoint-and-resume (tracking completed chunk IDs in Redis)
would reduce redundant embed calls but adds significant complexity. At the current corpus
size (< 10 000 chunks) re-embedding 3 000 chunks takes under 10 seconds — not worth the
added code surface.

---

### 4 — Real-time progress via a Redis hash, not arq job metadata

Running-job progress is stored in a Redis hash at `arq:job_progress:{job_id}` with fields
`total` and `processed`, written and incremented by the worker task itself.

**Why:** arq does not expose a progress callback or a mid-job result update mechanism. The
only built-in state arq tracks is lifecycle status (queued / in_progress / complete). To
give callers a meaningful `processed / total` counter during a long embed run, the worker
must write its own progress record. Redis is already in the stack and accessed by the
worker on every chunk; writing a hash field there adds negligible latency and no new
dependency.

The hash is set with a TTL of 7200 seconds so it is cleaned up automatically even if the
status endpoint is never polled.

**Alternative rejected:** Polling the arq job result mid-run is not possible; arq only
writes the result when the function returns. Storing progress in a PostgreSQL table or a
separate service would add a new dependency for a feature that is read-only and
best-effort.

---

### 5 — Semaphore held only for the Ollama HTTP request

The `asyncio.Semaphore` in the worker bounds in-flight Ollama requests, but it is acquired
immediately before `ollama.post(...)` and released as soon as the response is received.
Response parsing (JSON decode, vector extraction) and Redis progress updates happen outside
the critical section.

**Why:** Holding the semaphore across the full per-chunk pipeline (embed + parse + progress
update) would reduce effective parallelism without protecting any shared resource beyond
the Ollama connection. The only resource that needs bounding is the number of simultaneous
HTTP connections to Ollama. Releasing the semaphore as soon as the response arrives lets
the next waiting coroutine begin its Ollama call while this coroutine processes the
response.

This is documented in `docs/ai/CONVENTIONS.md` as the bounded-concurrency pattern for
calls to local models.

---

### 6 — Keyword search dispatched before query embedding

In `hybrid_search`, `_keyword_search` is scheduled as an `asyncio.Task` before `_embed_query`
is awaited. Once the vector is ready, `asyncio.gather` joins `_dense_search` and the
already-running `keyword_task`.

**Why:** Keyword search (Qdrant scroll with text/symbol filters) has zero dependency on the
query embedding vector. Starting it immediately means it runs in parallel with the embed
round-trip rather than waiting for it to complete. On a local stack where embedding takes
~120 ms and keyword search takes ~25 ms, the concurrent path reduces total retrieval
latency from ~175 ms to ~45 ms — a 74 % reduction.

The keyword task is cancelled in the `except` blocks that handle embedding failures, so a
failed embed call never leaves a zombie task.

**Alternative rejected:** Running both paths with `asyncio.gather` from the start would
require restructuring `_embed_query` to be non-blocking before the task is created, or
dispatching all three operations simultaneously and structuring the code around awaiting
all three. The current approach — start keyword task, then await embed, then gather dense +
keyword — is the minimal change that achieves full concurrency with the least refactor.

---

### 7 — SSE over WebSocket for streaming generation

`POST /api/v1/ask` returns `text/event-stream` (Server-Sent Events) rather than a WebSocket
connection or a chunked transfer-encoded response.

**Why:** Generation is unidirectional: the server streams tokens to the client; the client
sends nothing after the initial request. SSE is the correct HTTP primitive for
unidirectional server-push over an existing HTTP/1.1 or HTTP/2 connection. FastAPI's
`StreamingResponse` with an async generator is the standard implementation; no extra
library is needed.

WebSocket would add bidirectional overhead and require a separate connection upgrade — more
complexity for no benefit when the client never sends mid-stream messages.

Chunked transfer encoding (without SSE framing) would work at the bytes level but loses the
named event types (`token`, `done`, `not_found`) that let callers handle citation delivery
separately from token streaming without string parsing.

The generation service was split into `prepare_generation` and `generate_stream` so that
retrieval errors (collection not found, embed failure) raise `HTTPException` before the SSE
stream opens, keeping error responses as normal JSON 4xx/5xx replies. Once streaming has
started, an `asyncio.CancelledError` on client disconnect is caught and the generator
returns cleanly — no stack trace, no hanging connection.
