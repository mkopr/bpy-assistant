# Phase 1 — What Was Built

Phase 1 (user stories US-12 through US-21, plus bug fixes BUG04–BUG06) delivered the
complete data pipeline and retrieval stack that turns raw Blender API documentation into
a grounded, citation-bearing question-answering service.

Design decisions and their rationale are in [PHASE1_DESIGN_DECISIONS.md](PHASE1_DESIGN_DECISIONS.md).

---

## What was delivered

### Corpus pipeline (US-12 – US-18)

Seven offline scripts run in sequence to prepare raw scraped text for the vector store:

| Step | Script | Output |
|------|--------|--------|
| Inventory | `scripts/inventory.py` | Stdout report (nothing written) |
| Normalisation | `scripts/normalize.py` | `../cleaned_docs/` |
| Classification | `scripts/classify.py` | `../classifications.json` |
| Enrichment | `scripts/enrich.py` | `../enriched_metadata.json` |
| Chunking | `scripts/chunk.py` | `../chunks.json` |
| Live introspection | `scripts/introspect.py` | `../introspected_chunks.json` |
| Knowledge base storage | `scripts/index.py` | Qdrant collection `bpy-{version}` |

The pipeline is strictly offline.  No web request, no model call, and no running service is
required until the final `index` step.  Each script is idempotent and re-runnable without
side-effects on the previous step's output.

### Hybrid retrieval (US-19 – US-20)

The `POST /search` endpoint:
1. Embeds the query with `nomic-embed-text` (the same model used at index time).
2. Runs dense HNSW search and BM25 keyword search concurrently against Qdrant.
3. Merges both ranked lists with Reciprocal Rank Fusion (RRF, k=60).
4. Applies a BM25 cross-encoder re-rank over the merged top-k candidates (US-20).
5. Returns `ChunkResult` objects with chunk text, metadata, score, and the retrieval path
   that contributed the hit (`["dense"]`, `["keyword"]`, or `["dense", "keyword"]`).

### Grounded generation (US-21)

The `POST /ask` endpoint:
1. Calls `hybrid_search` to retrieve the best chunks.
2. Builds a hard-budget context block (7 168 tokens max, `num_ctx` − 1 024 reserved for the
   answer).
3. Sends the prompt to Ollama `qwen2.5-coder:7b` with `stream=False`.
4. Returns `AskResponse`: `answer`, `citations` (chunk\_id, symbol\_name, source\_url),
   and `found`.  When the search result set is empty the service returns the `DECLINE`
   phrase immediately without an LLM call.

---

## Architecture overview

```
┌──────────────── offline corpus pipeline ────────────────────┐
│                                                              │
│  scrapped_docs/                                              │
│      │                                                       │
│      ▼ normalize     → cleaned_docs/                         │
│      ▼ classify      → classifications.json                  │
│      ▼ enrich        → enriched_metadata.json                │
│      ▼ chunk         → chunks.json                           │
│                                                              │
│  Blender binary                                              │
│      ▼ introspect    → introspected_chunks.json              │
│                                                              │
│  both files → index  → Qdrant collection bpy-{version}       │
└──────────────────────────────────────────────────────────────┘

┌──────────────── online query path ──────────────────────────┐
│                                                              │
│  POST /ask                                                   │
│      │                                                       │
│      ▼ POST /search (hybrid_search)                          │
│         │                                                    │
│         ├─ embed query (Ollama nomic-embed-text)             │
│         ├─ dense search  (Qdrant HNSW)  ─┐                   │
│         ├─ keyword search (Qdrant BM25) ─┤ RRF merge         │
│         └─ BM25 re-rank (rank-bm25)      │                   │
│                                          │                   │
│      ▼ build context block (token budget)                    │
│      ▼ POST /api/generate (Ollama qwen2.5-coder:7b)          │
│      ▼ AskResponse { answer, citations, found }              │
└──────────────────────────────────────────────────────────────┘
```

---

## Runtime service topology

| Service | Port | Image | Stateful |
|---------|------|-------|----------|
| FastAPI API | 8000 | Built from `Dockerfile` | No |
| Qdrant | 6333 | `qdrant/qdrant:v1.13.6` | Yes (`qdrant_data` volume) |
| Redis | 6379 | `redis:7.4-alpine` | Yes (`redis_data` volume) |
| Ollama | 11434 | `ollama/ollama:latest` | Yes (`ollama_models` volume) |

`make up` starts all four services and polls health checks every 5 seconds for up to
5 minutes, printing live status at each interval.

---

## Key invariants

These are the constraints that, if violated, cause silent failures without error messages:

| Invariant | Consequence of violation |
|-----------|-------------------------|
| Same embedding model at index time and query time | Vectors become incommensurable; retrieval returns nonsense silently |
| One Blender version per Qdrant collection | Mixed-version results returned without any indication they are stale |
| `make index` drops and recreates the collection | If skipped: orphaned vectors from a previous run contaminate results |
| `OLLAMA_MAX_LOADED_MODELS=2` in `.env` | Both models evicted from VRAM on each request; severe latency spike |
| `introspect-` prefix on introspected chunk IDs | Without it: ID collision with scraped chunks silently overwrites data |
