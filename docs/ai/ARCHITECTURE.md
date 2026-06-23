# Architecture

## Service topology

| Service               | Port        | Role                                              | Stateful            |
|-----------------------|-------------|---------------------------------------------------|---------------------|
| FastAPI API           | 8000        | HTTP API + agent loop                             | No                  |
| Qdrant                | 6333        | Vector store                                      | Yes (named volume)  |
| Redis                 | 6379        | arq job broker                                    | Yes (named volume)  |
| Ollama                | 11434       | Embedding + generation models                     | Host/external       |
| MCP server            | stdio/SSE   | `execute_bpy`, `introspect_api`, `get_scene_state`| No                  |
| Headless Blender sandbox | n/a (subprocess) | Isolated bpy executor                    | No                  |

## Ingestion data flow

```
scraped txt + manual docs
  → metadata enrichment (FQ symbol, Blender version, source URL, content type)
  → chunking (sub-split large pages; attach parent symbol context to small ones)
  → introspection merge against pinned Blender bpy module
  → embed with bounded concurrency (asyncio.Semaphore)
  → upsert to Qdrant with original text + metadata
```

Runs as arq background jobs; the API is not blocked during ingestion.

## Query data flow

```
user question
  → embed with same model used at index time
  → fan out: dense search (Qdrant HNSW) || sparse search (BM25) — concurrent
  → reciprocal-rank-fusion (RRF) merge
  → cross-encoder re-rank of top-k candidates
  → assemble prompt: system / retrieved context (hard token budget) / question
  → stream tokens to caller over SSE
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
`OLLAMA_MAX_LOADED_MODELS=2`. Concurrency is bounded by a semaphore initialised in lifespan.

**One version per index** — each Qdrant collection is pinned to a single Blender version.
Mixing versions reproduces the API-drift problem the project exists to solve.
