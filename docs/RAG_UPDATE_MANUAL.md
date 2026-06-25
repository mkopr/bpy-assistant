# RAG Update Manual — Indexing a New Blender Version

This manual explains how to build and index a knowledge base for a new version of the
Blender Python API.  It covers every step from downloading documentation through testing
the live question-answering endpoint.  The instructions assume you are starting fresh with
a new Blender version (e.g., upgrading from 5.1 to 5.2).

---

## Table of contents

1. [Prerequisites](#1-prerequisites)
2. [Project layout](#2-project-layout)
3. [Environment setup](#3-environment-setup)
4. [Step 1 — Scrape the new documentation](#4-step-1--scrape-the-new-documentation)
5. [Step 2 — Inventory the corpus](#5-step-2--inventory-the-corpus)
6. [Step 3 — Normalise raw docs](#6-step-3--normalise-raw-docs)
7. [Step 4 — Classify cleaned docs](#7-step-4--classify-cleaned-docs)
8. [Step 5 — Enrich metadata](#8-step-5--enrich-metadata)
9. [Step 6 — Chunk the corpus](#9-step-6--chunk-the-corpus)
10. [Step 7 — Live Blender introspection (optional but recommended)](#10-step-7--live-blender-introspection-optional-but-recommended)
11. [Step 8 — Start the stack](#11-step-8--start-the-stack)
12. [Step 9 — Pull models](#12-step-9--pull-models)
13. [Step 10 — Embed and index into Qdrant](#13-step-10--embed-and-index-into-qdrant)
14. [Step 11 — Verify the index](#14-step-11--verify-the-index)
15. [Step 12 — Test retrieval and generation](#15-step-12--test-retrieval-and-generation)
16. [Troubleshooting](#16-troubleshooting)
17. [Quick-reference cheat sheet](#17-quick-reference-cheat-sheet)

---

## 1. Prerequisites

Before starting, ensure the following are available on your machine:

| Requirement | Minimum version | Check |
|-------------|-----------------|-------|
| Docker + Docker Compose | Docker 25 / Compose v2 | `docker compose version` |
| Python | 3.13 | `python3 --version` |
| uv (Python package manager) | 0.4 | `uv --version` |
| 8 GB VRAM (GPU) | — | Ollama requires this for both models to remain resident simultaneously |
| ~6 GB free disk (models) | — | `nomic-embed-text` (~300 MB) + `qwen2.5-coder:7b` Q4 (~5 GB) |
| Blender binary (optional) | Matching target version | `blender --version` — only needed for live introspection (Step 7) |

Install `uv` if not present:

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

---

## 2. Project layout

```
bpy_asist/                        ← top-level workspace (not a git repo)
├── scrapped_docs/                ← raw scraped .txt files (INPUT to pipeline)
├── cleaned_docs/                 ← normalised .txt files (written by Step 3)
├── classifications.json          ← content-type map (written by Step 4)
├── enriched_metadata.json        ← with symbol names and URLs (written by Step 5)
├── chunks.json                   ← embedding-ready chunks (written by Step 6)
├── introspected_chunks.json      ← live-introspected chunks (written by Step 7)
└── bpy-assistant/                ← git repo / application
    ├── scripts/                  ← corpus pipeline scripts
    ├── app/                      ← FastAPI application
    ├── tests/                    ← unit + integration tests
    ├── docs/                     ← this manual lives here
    ├── Makefile                  ← all entry points
    ├── docker-compose.yml
    ├── .env.example
    └── pyproject.toml
```

All `make` commands must be run from inside `bpy-assistant/`.  All pipeline output files
are written one directory up (`../`) relative to `bpy-assistant/`.

---

## 3. Environment setup

### 3a. Clone / enter the project

```bash
cd bpy_asist/bpy-assistant
```

### 3b. Install Python dependencies

```bash
make install
```

This runs `uv sync --python 3.13 --extra dev` and creates `.venv/`.  All subsequent
`make` targets call `uv run` which automatically uses this venv.

### 3c. Create the `.env` file

```bash
cp .env.example .env
```

Open `.env` and verify these values (the defaults work for a local single-machine setup):

```dotenv
# Qdrant — use service name when the API runs in Docker
QDRANT_URL=http://qdrant:6333

# Ollama — use service name when the API runs in Docker
OLLAMA_BASE_URL=http://ollama:11434

# Keep both models resident in VRAM simultaneously
OLLAMA_MAX_LOADED_MODELS=2

# Must match the model used at index time (never change after first index)
EMBEDDING_MODEL=nomic-embed-text

# Generation model
GENERATION_MODEL=qwen2.5-coder:7b

# Context window — stay within your VRAM budget
OLLAMA_CONTEXT_WINDOW=8192
```

> **CRITICAL:** `EMBEDDING_MODEL` must be identical at index time and query time.
> Changing it after indexing silently invalidates all stored vectors.  If you change
> the model you must re-run Steps 6–10 from scratch.

---

## 4. Step 1 — Scrape the new documentation

The corpus pipeline reads from `../scrapped_docs/` (one level up from `bpy-assistant/`).
Files must follow the naming convention:

```
blender-{version}-api-{section}.txt
```

Examples for Blender 5.2:

```
blender-5.2-api-bpy-types.txt
blender-5.2-api-bpy-ops.txt
blender-5.2-api-bpy-props.txt
blender-5.2-api-bpy-utils.txt
blender-5.2-api-bpy-app.txt
blender-5.2-api-bmesh.txt
blender-5.2-api-mathutils.txt
blender-5.2-api-gpu.txt
blender-5.2-api-shaders.txt
blender-5.2-api-geometry-nodes.txt
blender-5.2-api-compositor-nodes.txt
blender-5.2-api-nodes-all.txt
blender-5.2-api-info.txt
```

The recognised section slugs are: `bmesh`, `bpy-app`, `bpy-ops`, `bpy-props`, `bpy-types`,
`bpy-utils`, `compositor-nodes`, `geometry-nodes`, `gpu`, `info`, `mathutils`, `nodes-all`,
`shaders`.

Files whose names do not match the pattern, or whose section slug is not in this list,
are flagged by the inventory step but do not stop the pipeline.

### How to obtain documentation pages

The Blender API reference is published at:

```
https://docs.blender.org/api/{version}/
```

Each section corresponds to one HTML page.  Scrape each page to plain text, strip all
HTML, and write to a `.txt` file.  The scraper must prepend a 4-line header so the
normalisation script can strip it:

```
================================================================================
blender-{version}-api-{section}.txt
Generated: {date}
Source: https://docs.blender.org/api/{version}/{path}.html
================================================================================
```

> If you update the scraper and it no longer writes this header, update
> `scripts/normalize.py` accordingly (the header-strip logic is in `_remove_header()`).

Place all scraped `.txt` files in `../scrapped_docs/` before proceeding.

---

## 5. Step 2 — Inventory the corpus

```bash
make inventory
```

This runs `scripts/inventory.py` and prints a table to stdout.  Nothing is written to
disk.

**What to look for:**

- Every expected section file appears in the table with a non-zero word count.
- The version string shown matches the new version (e.g., `5.2` not `5.1`).
- The **Flagged** section at the bottom is empty.  If files appear there, fix their names
  before continuing.
- Byte sizes are roughly comparable across sections of similar scope.  A section with
  0 bytes means the scraper produced an empty file.

```
example output:

Version   Section              Bytes     Words
5.2       bpy-types            3 421 044  512 340
5.2       bpy-ops              2 108 991  318 442
...
Flagged: none
```

---

## 6. Step 3 — Normalise raw docs

```bash
make normalize
```

Reads `../scrapped_docs/`, writes cleaned versions to `../cleaned_docs/`.  Original files
are never modified.  The script is idempotent — running it twice produces byte-for-byte
identical output.

**What it does:**

1. Removes the 4-line scraper header.
2. Removes shared boilerplate sections that appear identically in every file (e.g.
   "Quickstart", "API Overview", "Best Practice", "Change Log").
3. Collapses runs of more than two consecutive blank lines to a single blank line.

**What to check after running:**

```bash
ls -lh ../cleaned_docs/
```

Confirm one `.txt` file per scraped file.  File sizes should be meaningfully smaller than
the originals (the header and boilerplate are significant).

If you have **new boilerplate sections** that the script does not strip, add them to the
`BOILERPLATE_SECTIONS` list in `scripts/normalize.py` and re-run.

---

## 7. Step 4 — Classify cleaned docs

```bash
make classify
```

Reads `../cleaned_docs/`, writes `../classifications.json`.

Each file is classified as one of:

| Type | Meaning |
|------|---------|
| `api_reference` | Formal class / function / operator entries |
| `conceptual` | Explanatory prose (rationale, usage patterns, gotchas) |
| `usage_example` | Code-centric tutorials |

Classification is deterministic by section-slug mapping — no inference is run.  The `info`
section maps to `conceptual`; all other sections map to `api_reference`.

**What to check:**

```bash
python3 -c "import json; d=json.load(open('../classifications.json')); print(len(d), 'entries')"
```

Should print one entry per cleaned doc file.

If you add a new section that is tutorial/example-heavy, update `_SECTION_CLASSIFICATIONS`
in `scripts/classify.py` to map it to `usage_example`.

---

## 8. Step 5 — Enrich metadata

```bash
make enrich
```

Reads `../classifications.json`, writes `../enriched_metadata.json`.

Adds two derived fields per entry:

- **`symbol_name`** — the canonical dotted Python name for the section
  (e.g. `bpy.types`, `mathutils`, `gpu.types`).
- **`source_url`** — a versioned stable URL using the version string from the filename
  (e.g. `https://docs.blender.org/api/5.2/bpy.types.html`).

**Important:** entries with any missing field are **rejected** and the script exits with
code 1.  Check stdout for the pass/reject report.

If you added a new section, you must add it to `SECTION_SYMBOL_NAMES` and
`SECTION_URL_PATHS` in `scripts/enrich.py` before running this step.  The script will
otherwise reject that section's entry.

**What to check:**

```bash
python3 -c "import json; d=json.load(open('../enriched_metadata.json')); \
  print(len(d), 'entries'); \
  print(d[0])"
```

Confirm the `version` field shows the new version and `source_url` contains it too.

---

## 9. Step 6 — Chunk the corpus

```bash
make chunk
```

Reads `../cleaned_docs/` and `../enriched_metadata.json`, writes `../chunks.json`.

**How chunking works:**

Each cleaned file contains section separators — exactly 80 `=` characters on a line.
These come from Blender's own documentation authoring system and delimit one class, one
operator group, or one concept.  The script splits on this separator, then:

- Merges consecutive segments shorter than 50 estimated tokens (forward merge).
- Splits segments longer than 800 estimated tokens at paragraph then line boundaries.

Each chunk record carries: `chunk_id`, `text`, `token_estimate`, `symbol_name`, `version`,
`source_url`, `content_type`, `section_slug`, `filename`, `chunk_index`, `chunked_at`.

**What to check:**

The script prints a token distribution report to stdout:

```
Corpus Chunking — Blender API Documentation

Total chunks:     4 712
Files processed:  13
Files skipped:    0

Token distribution:
  Min:    52
  Median: 287
  Max:    799

Size histogram:
  [0, 100)         312  ###
  [100, 300)      2 891  ##############################
  [300, 600)      1 234  ############
  [600, 800)       275  ##
  [800+)             0
```

- `Files skipped` should be 0.
- `Max` should be ≤ 800 (or just above, within the char/4 approximation margin).
- `Total chunks` should be in the 4 000–6 000 range for the standard 13-section corpus.
  A much lower number means the separator pattern was not found (check that the
  normalisation step ran correctly).

**To adjust chunk size parameters:**

```bash
uv run python scripts/chunk.py --min-tokens 30 --max-tokens 600 --output ../chunks.json
```

Lower `--max-tokens` produces more, smaller chunks (better precision for narrow queries);
higher values produce fewer, larger chunks (better for contextual questions).  Re-run
`make index` after any parameter change.

---

## 10. Step 7 — Live Blender introspection (optional but recommended)

This step requires the Blender binary for the target version to be installed and accessible.

```bash
# Auto-detect Blender in PATH
make introspect

# Or specify the binary explicitly
BLENDER_BIN=/opt/blender-5.2/blender make introspect
```

Writes `../introspected_chunks.json`.

**Why this step matters:**

Scraped HTML docs may lag the actual installed binary.  The introspection script runs
inside the Blender process itself and reads type information directly from the RNA API —
every entry is guaranteed to match the binary on disk.  The introspected chunks are merged
into the index alongside the scraped chunks.

**What it introspects:**

| Section | Expected count (Blender 5.x) |
|---------|------------------------------|
| `introspect-bpy-types` | 700–900 |
| `introspect-bpy-ops` | 1 000–1 200 |
| `introspect-bpy-props` | ~10 |
| `introspect-bpy-utils` | 40–60 |
| **Total** | **> 1 500** |

**What to check:**

```bash
python3 -c "import json; d=json.load(open('../introspected_chunks.json')); \
  print(len(d), 'introspected chunks'); \
  print('version:', d[0]['version'])"
```

Confirm the `version` field matches the target Blender version.

**If Blender is not available:** skip this step.  `make index` will print a notice and
continue with the scraped chunks only.

---

## 11. Step 8 — Start the stack

```bash
make up
```

Starts four Docker services (FastAPI API, Qdrant, Redis, Ollama) in detached mode.  The
command polls health checks every 5 seconds and exits when all services are healthy, or
after 5 minutes with an error.

```
--- polling health checks (every 5 s, timeout 300 s) ---
[0 s]
NAME                STATUS               PORTS
bpy-qdrant          Up (healthy)         0.0.0.0:6333->6333/tcp
bpy-ollama          Up (healthy)         0.0.0.0:11434->11434/tcp
bpy-redis           Up (healthy)         0.0.0.0:6379->6379/tcp
bpy-api             Up (healthy)         0.0.0.0:8000->8000/tcp

--- all services healthy ---
```

If a service stays in `starting` or `unhealthy` state: run `make logs-tail` to inspect
container logs.

**To stop the stack without losing data:**

```bash
make down
```

**To wipe all data and start clean (use only when intentional):**

```bash
docker compose down -v
```

---

## 12. Step 9 — Pull models

This step is needed only on first run, or when upgrading the model.  Models are stored in
the `ollama_models` Docker volume and survive `make down`.

```bash
make pull-models
```

Pulls:
- `nomic-embed-text` (~300 MB) — dense embedding model
- `qwen2.5-coder:7b` (~5 GB Q4) — code-aware generation model

The pull can take several minutes depending on your download speed.  It is idempotent:
running it again when models are already present is safe and fast.

**Verify both models are working:**

```bash
make smoke-embed    # embeds a probe string; prints vector dimension
make smoke-gen      # generates a one-line answer; prints first 200 chars
```

Both must exit 0 before proceeding.  If `smoke-embed` exits non-zero, the embedding model
is not loaded and `make index` will fail.

---

## 13. Step 10 — Embed and index into Qdrant

```bash
make index
```

Reads `../chunks.json` (required) and `../introspected_chunks.json` (optional), embeds
each chunk in batches of 32, and upserts all points into a Qdrant collection named
`bpy-{version}`.

```
probing vector size for model 'nomic-embed-text' ...
vector size: 768
creating collection 'bpy-5-2' ...
indexed 32/5312 ...
indexed 64/5312 ...
...
indexed 5312/5312 ...
Collection: bpy-5-2
  written:  5312
```

**Expected duration:** approximately 5–15 minutes for a 5 000-chunk corpus, depending on
GPU speed.

**What to check:**

- `written` should equal the total chunk count (no skipped batches).
- Exit code 0.  If any batches were skipped the script exits with code 1 and prints the
  skip count.  A skipped batch means Ollama returned an error for that batch — check
  `make logs-tail` for GPU memory or timeout errors.
- The collection name must match the version of the scraped docs.  If you see `bpy-5-1`
  when you expected `bpy-5-2`, the `version` field in `chunks.json` is still set to the
  old version — re-run Steps 1–6 with the new docs.

**To use a custom collection name:**

```bash
OLLAMA_BASE_URL=http://localhost:11434 QDRANT_URL=http://localhost:6333 \
  uv run python scripts/index.py --collection bpy-5-2-rc1
```

---

## 14. Step 11 — Verify the index

Check the collection exists and contains the expected number of points:

```bash
curl -s http://localhost:6333/collections/bpy-5-2 | python3 -m json.tool | grep -E 'status|points_count'
```

Expected output:

```json
"status": "green",
"points_count": 5312,
```

If `points_count` is 0 or the collection does not exist, re-run `make index`.

**Run the unit tests** to confirm the pipeline logic is intact:

```bash
make test-unit
```

All unit tests run without a running stack and should pass in under 30 seconds.

**Run integration tests** with the stack up:

```bash
make test-integration
```

The integration tests exercise the health endpoint, lifespan startup, and the search
endpoint against the live Qdrant collection.

---

## 15. Step 12 — Test retrieval and generation

### Test the search endpoint

```bash
curl -s -X POST http://localhost:8000/search \
  -H "Content-Type: application/json" \
  -d '{"query": "how to create a mesh", "version": "5.2", "limit": 3}' \
  | python3 -m json.tool
```

A healthy response looks like:

```json
{
  "query": "how to create a mesh",
  "results": [
    {
      "chunk_id": "bpy-ops-0042",
      "text": "# bpy.ops.mesh.primitive_cube_add ...",
      "symbol_name": "bpy.ops",
      "source_url": "https://docs.blender.org/api/5.2/bpy.ops.html",
      "content_type": "api_reference",
      "score": 0.0214,
      "sources": ["dense", "keyword"]
    },
    ...
  ],
  "rerank_latency_ms": 12.4,
  "pre_rank_ids": ["bpy-ops-0042", "bpy-ops-0113", ...]
}
```

Check:
- `results` is non-empty.
- `source_url` shows the new version number.
- `sources` lists at least one of `dense` or `keyword` per result.

### Test the question-answering endpoint

```bash
curl -s -X POST http://localhost:8000/ask \
  -H "Content-Type: application/json" \
  -d '{"query": "what parameters does bpy.ops.mesh.primitive_cube_add accept", "version": "5.2"}' \
  | python3 -m json.tool
```

A healthy response:

```json
{
  "query": "what parameters does bpy.ops.mesh.primitive_cube_add accept",
  "answer": "The operator bpy.ops.mesh.primitive_cube_add accepts ... [bpy-ops-0042]",
  "citations": [
    {
      "chunk_id": "bpy-ops-0042",
      "symbol_name": "bpy.ops",
      "source_url": "https://docs.blender.org/api/5.2/bpy.ops.html"
    }
  ],
  "found": true
}
```

Check:
- `found` is `true`.
- `answer` contains inline chunk ID citations (e.g. `[bpy-ops-0042]`).
- `citations` lists the cited chunks with correct `source_url` for the new version.

### Evaluate re-ranking quality

```bash
make eval-rerank
```

Runs 5 fixed probe queries against the index and prints the top-5 results before and
after re-ranking side by side.  Inspect whether re-ranking moves the most relevant chunks
to position 1–2.

---

## 16. Troubleshooting

### `make up` stalls at "starting"

```bash
make logs-tail
```

Check for:
- **Qdrant** — port 6333 conflict with another process: `lsof -i :6333`
- **Ollama** — GPU not detected: ensure Docker has access to the GPU (check
  `docker-compose.yml` for the `deploy.resources.reservations.devices` section)
- **API** — Python import error: run `make install` again

---

### `make smoke-embed` exits non-zero

Ollama is running but the model is not pulled, or was pulled but evicted from VRAM.

```bash
make pull-models
```

Then retry `make smoke-embed`.

---

### `make index` exits with `skipped: N`

Some embedding batches failed.  Check Ollama logs:

```bash
make logs-tail
```

Common causes:
- Out-of-VRAM: reduce `--batch-size` (e.g., `--batch-size 8`)
- Timeout: increase `httpx.Client` timeout in `scripts/index.py` (default is 120 s)
- Model not loaded: run `make smoke-embed` first

---

### Search returns results from the wrong version

The client is querying the old collection.  Confirm the `version` parameter in your
`POST /search` or `POST /ask` request body matches the new collection:

```json
{ "version": "5.2" }
```

If you omit `version` or pass `"5.1"`, the API will query the old `bpy-5-1` collection
(if it still exists) or return a 404 (`"Collection for version '5.1' not found"`).

---

### `enrich` exits with rejected entries

One or more sections in `classifications.json` do not have a mapping in
`scripts/enrich.py`.  Open `scripts/enrich.py` and add the missing section to both
`SECTION_SYMBOL_NAMES` and `SECTION_URL_PATHS`, then re-run `make enrich`.

---

### Introspection finds 0 entries

```bash
blender --version                       # confirm the binary is the right version
BLENDER_BIN=/path/to/blender make introspect
```

If Blender exits immediately with an error, the binary may not have a complete Python
environment.  Use a full Blender installation (not a portable/stripped version).

---

### `make index` creates the wrong collection name

The collection name is derived from the `version` field of the first chunk in
`chunks.json`.  If the scraped files are named with version `5.1` the collection will be
`bpy-5-1` regardless of what you expect.  Fix the filenames in `../scrapped_docs/` and
re-run the pipeline from Step 2.

---

## 17. Quick-reference cheat sheet

Run all commands from `bpy-assistant/`:

```bash
# 1. One-time setup
make install
cp .env.example .env          # edit .env

# 2. Corpus pipeline (offline, no stack needed)
make inventory                # inspect what is in scrapped_docs/
make normalize                # write cleaned_docs/
make classify                 # write classifications.json
make enrich                   # write enriched_metadata.json
make chunk                    # write chunks.json
BLENDER_BIN=/path/to/blender make introspect   # write introspected_chunks.json

# 3. Stack + models (first time or after docker compose down -v)
make up                       # start all four services
make pull-models              # download Ollama models (~5.3 GB total)
make smoke                    # verify embedding and generation work

# 4. Index
make index                    # embed + upsert into Qdrant

# 5. Verify
make test-unit                # no stack needed
make test-integration         # stack must be running
make eval-rerank              # manual quality check

# 6. Query
curl -s -X POST http://localhost:8000/ask \
  -H "Content-Type: application/json" \
  -d '{"query": "YOUR QUESTION", "version": "5.2"}' \
  | python3 -m json.tool
```

**Complete pipeline for a new version in one block:**

```bash
# Prerequisites: scrapped_docs/ populated, Blender binary available, stack running, models pulled

cd bpy_asist/bpy-assistant
make normalize && make classify && make enrich && make chunk
BLENDER_BIN=/path/to/blender make introspect
make index
make test-unit && make eval-rerank
```

---

## Appendix — chunk schema reference

Each record in `chunks.json` and `introspected_chunks.json` has these fields:

| Field | Type | Description |
|-------|------|-------------|
| `chunk_id` | string | Unique ID: `{section_slug}-{NNNN}` or `introspect-{section}-{NNNN}` |
| `filename` | string | Source file (or `"live_introspection"` for introspected entries) |
| `chunk_index` | int | Position within the source file |
| `text` | string | The chunk text stored as a Qdrant payload and used for BM25 |
| `token_estimate` | int | `len(text) // 4` |
| `symbol_name` | string | Dotted Python name (e.g. `bpy.types`) |
| `version` | string | Blender version string (e.g. `"5.2"`) |
| `source_url` | string | Versioned docs URL (empty string for introspected entries) |
| `content_type` | string | `api_reference`, `conceptual`, or `usage_example` |
| `section_slug` | string | Filename-derived slug (e.g. `bpy-types`) |
| `chunked_at` | string | ISO 8601 UTC timestamp of chunk creation |
