# Phase 1 — Design Decisions

Fourteen decisions made during Phase 1 (US-12 – US-21), each with the reasoning and
alternatives considered.  See [PHASE1_ACHIEVEMENT.md](PHASE1_ACHIEVEMENT.md) for what
was built and the overall architecture.

---

### 1 — Domain layout: by pipeline stage, not by layer

Packages are `ingestion/`, `retrieval/`, `agent/`.  Each owns its full slice: router,
service, schema.

**Why:** Adding a new pipeline stage or a new Blender version endpoint never requires
touching another domain's files.  A layered `routers/ + services/ + models/` layout
forces cross-cutting edits for every new feature; the domain layout keeps each change
local.

---

### 2 — Symbol-boundary chunking

Files are split on the 80-character `=` separator that Blender's own documentation
authoring system inserts between every class, operator group, and module entry.  Thin
segments (< 50 estimated tokens) are merged forward; thick segments (> 800 tokens) are
split at paragraph then line boundaries.

**Why:** Queries are symbol-specific (`"what parameters does bpy.ops.mesh.primitive_cube_add accept?"`).
One symbol per chunk means a retrieval hit delivers the exact reference entry.  The
separator is structural signal from the authoring system, not a heuristic — it is
authoritative and deterministic.

**Alternatives rejected:**

| Alternative | Reason |
|-------------|--------|
| Fixed-size / sliding-window | Cuts symbol definitions at arbitrary character counts |
| Semantic chunking | Requires the embedding model at pipeline time — circular dependency with indexing |
| Sentence splitter | API docs are not grammatical prose; parameter lists must not be split |
| RecursiveCharacterTextSplitter | Ignores the authoritative separator already in the text |

Token estimate: `len(text) // 4` (standard char/4 approximation for BERT-style tokenizers).
Intentionally conservative so the max-tokens guard does not fire on large-but-embeddable
chunks.

---

### 3 — One version per Qdrant collection

Each collection is named `bpy-{version}` (e.g. `bpy-5-1`).  Mixing versions in one
collection is explicitly forbidden.

**Why:** Blender releases frequently rename, remove, and reparam APIs.  A mixed collection
would silently return stale results from an older version without any retrieval-time
signal that the answer is wrong.  Versioned collections make API drift visible at query
time: the caller specifies a version; if no collection exists for it, a 404 is returned
with a clear action message (`"Run make index first"`).

---

### 4 — Re-index strategy: drop and recreate

`scripts/index.py` always drops the collection before recreating it.

**Why:** For 6 000–8 000 chunks a full rebuild takes seconds.  Diff-tracking logic (detect
which chunks changed, update only those) adds significant complexity for zero practical
benefit at this scale.  Drop-and-recreate also guarantees no orphaned entries from a
previous index run with different parameters.

---

### 5 — Deterministic point IDs

Point IDs in Qdrant are `uuid5(NAMESPACE_DNS, chunk_id)`.

**Why:** `chunk_id` is deterministic (derived from `section_slug` and the per-file index).
Using a derived UUID means the same chunk always maps to the same point ID across re-index
runs.  This matters for future incremental upsert strategies and for debugging: given a
point ID in Qdrant you can reconstruct the source chunk\_id without querying the payload.

---

### 6 — Vector size probing

Before creating the Qdrant collection `index.py` embeds a single probe text and reads the
embedding dimension dynamically.

**Why:** Hard-coding `768` (or any other dimension) would break silently if the embedding
model changes.  The probe makes the code forward-compatible with any future model change
without a source edit.

---

### 7 — Hybrid retrieval: dense + keyword + RRF

Dense HNSW search (semantic similarity) and BM25 keyword search (exact token matching)
are run concurrently and merged with Reciprocal Rank Fusion.

**Why:** Each mode has a blind spot:
- Dense search misses exact symbol names (`bpy.ops.mesh.primitive_cube_add` is not well
  served by cosine similarity alone).
- Keyword search misses paraphrase and synonym queries (`"how to create a cube"` will not
  match `bpy.ops.mesh.primitive_cube_add`).

RRF combines both ranked lists without needing a shared score scale or a trained combiner.
`k=60` is the standard default from the original RRF paper.

---

### 8 — BM25 re-rank as a second pass (US-20)

After RRF merges the lists, a second BM25 pass is applied using `rank-bm25`.  Final score
is `0.4 × rrf_norm + 0.6 × bm25_norm`.

**Why:** The bi-encoder (nomic-embed-text) used for dense retrieval is trained for recall,
not precision.  A lightweight re-rank step improves the ordering of the top-k results at
negligible added latency (pure Python, no model call).  The BM25 weight is higher (0.6)
because for API documentation queries keyword precision is a stronger signal than semantic
smoothing.

---

### 9 — Hard token budget in the context block

`build_context_block` packs chunks greedily up to `num_ctx − 1 024` tokens.  Chunks that
would exceed the budget are silently dropped.

**Why:** Ollama's generation model has a hard context window.  Exceeding it produces a
silent truncation in the worst case or an API error in the best case.  Reserving 1 024
tokens for the answer leaves headroom even for verbose answers.  The `char/4` estimate
is consistently conservative, so the budget guard is safe.

---

### 10 — Grounded prompt: no background knowledge

The system prompt explicitly instructs the model:
> "Answer strictly from the documentation chunks provided below. Do NOT use any knowledge
> outside these chunks."

A specific decline phrase is defined and returned verbatim when there are no search
results.  The `found` boolean in `AskResponse` lets callers distinguish "no information"
from "information found but uncertain" without parsing the answer string.

**Why:** The project exists to answer questions about a specific Blender version.  Free
LLM hallucination is worse than a clean decline because it silently gives the user wrong
API information.

---

### 11 — Two-phase Blender introspection

`scripts/introspect.py` calls Blender as a subprocess.  The inner script
`_bpy_introspect_inner.py` runs inside the Blender process, walks `bpy.types`, `bpy.ops`,
`bpy.props`, and `bpy.utils` via the RNA API, and dumps results to a temp JSON file.  The
outer orchestrator reads that file and formats entries into the standard chunk schema.

**Why:** The only way to guarantee that the indexed API matches the installed Blender
binary is to introspect it live.  Scraped HTML docs lag the binary by the time between a
release and the documentation build.  The two-phase design is required because the inner
script must run inside the Blender Python environment (which is isolated and cannot share
the outer virtualenv); stdout/JSON handoff is the minimal, reliable IPC channel.

The introspected output is kept in a separate file (`introspected_chunks.json`) and the
`"introspect-"` prefix on every `chunk_id` and `section_slug` is the discriminator that
prevents silent collision when `index.py` merges both files.

---

### 12 — Lifespan dependency injection

Ollama HTTP client, Qdrant async client, Redis pool, and the asyncio `Semaphore` bounding
Ollama concurrency are all opened once in the FastAPI `lifespan` context manager, stored
on `app.state`, and injected into route handlers via `Depends()`.

**Why:** Per-request client construction creates connection overhead, prevents connection
pooling, and leaks resources if a request errors before teardown.  The lifespan pattern
ensures exactly-once open, exactly-once close, and zero per-request construction overhead.
This also makes the concurrency semaphore effective: a module-level semaphore would be
garbage-collected before it could bound anything.

---

### 13 — Payload indices in Qdrant

After collection creation, keyword indices are created on `symbol_name`, `version`,
`content_type`, `section_slug`, `filename`, and a full-text index on `text`.

**Why:** Qdrant's default scroll-based keyword search is a sequential scan without an
index.  Keyword indices make exact-match metadata filters (e.g., `symbol_name == "bmesh"`)
run as an indexed lookup rather than a table scan, which matters at 6 000–8 000 points and
becomes critical if the corpus grows.

---

### 14 — CI gate: format → lint → typecheck → test

`make ci` runs ruff auto-format, then ruff lint (read-only), then mypy strict, then the
full test suite.  Format is always first and always succeeds; lint and typecheck are
read-only gates that fail fast.

**Why:** Separating auto-fix from gate (BUG05) means the developer's local flow is
`make ci` once; if it fails, the failure is always a genuine problem, never a style issue
that auto-format would have fixed.  mypy strict (`--explicit-package-bases`) catches
type errors across the entire `app/` tree without false positives from duplicate module
names.
