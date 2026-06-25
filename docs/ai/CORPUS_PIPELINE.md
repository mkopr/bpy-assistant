# Corpus pipeline (P1 US12–US17)

Five offline scripts that prepare raw scraped documentation for ingestion into
the knowledge base. They run in sequence and each produces the input for the next.

```
scrapped_docs/      → inventory  → cleaned_docs/  → classify  → classifications.json
 (raw .txt files)    (report)     (normalised)      (metadata)
                                                       ↓
                                                    enrich  → enriched_metadata.json
                                                       ↓
                                                    chunk   → chunks.json ──────────────────────────────────┐
                                                                                                             ├→ index → Qdrant collection bpy-{version}
Blender binary ─→ introspect ──────────────────────────────→ introspected_chunks.json (optional) ───────────┘
```

All scripts are invoked via make targets from inside `bpy-assistant/`.

---

## What it is

| Step | Script | Make target | Output |
|------|--------|-------------|--------|
| 1. Inventory | `scripts/inventory.py` | `make inventory` | Plain-text report to stdout |
| 2. Normalisation | `scripts/normalize.py` | `make normalize` | `../cleaned_docs/` directory |
| 3. Classification | `scripts/classify.py` | `make classify` | `../classifications.json` |
| 4. Enrichment | `scripts/enrich.py` | `make enrich` | `../enriched_metadata.json` |
| 5. Chunking | `scripts/chunk.py` | `make chunk` | `../chunks.json` |
| 6. Live introspection | `scripts/introspect.py` | `make introspect` | `../introspected_chunks.json` |
| 7. Knowledge base storage | `scripts/index.py` | `make index` | Qdrant collection `bpy-{version}` |

---

## What was done

### US-12 · Corpus inventory (`scripts/inventory.py`)

Scans `../scrapped_docs/` and prints one row per file showing version, module
section, byte size, and word count.  Files whose names do not match the
expected pattern `blender-<version>-api-<section>.txt` or whose section slug is
not in the known-sections table are listed separately under a **Flagged** section
so they can be reviewed before proceeding.

The known sections are: `bmesh`, `bpy-app`, `bpy-ops`, `bpy-props`, `bpy-types`,
`bpy-utils`, `compositor-nodes`, `geometry-nodes`, `gpu`, `info`, `mathutils`,
`nodes-all`, `shaders`.

### US-13 · Content normalisation (`scripts/normalize.py`)

Reads every file in `../scrapped_docs/` and writes a cleaned version to
`../cleaned_docs/` (directory is created if absent).  Original files are never
modified.

Cleaning steps applied to each file:
1. Removes the fixed 4-line scraper header (80-char rule, filename, Generated:,
   Source: lines).
2. Removes shared boilerplate sections that appear identically in every scraped
   file (e.g. "Quickstart", "API Overview", "Best Practice", "Change Log").
3. Collapses runs of more than two consecutive blank lines to a single blank line.

The script is idempotent: running it twice on the same corpus produces
byte-for-byte identical output.  A summary of files changed and noise categories
removed is printed to stdout.

### US-14 · Document type classification (`scripts/classify.py`)

Reads every file in `../cleaned_docs/` and writes `../classifications.json`
mapping each filename to one of three content types:

| Type | Meaning |
|------|---------|
| `api_reference` | Formal class / function / operator entries with parameter lists and type signatures |
| `conceptual` | Explanatory prose: design rationale, gotchas, usage patterns |
| `usage_example` | Code-centric tutorials and scripts showing end-to-end tasks |

Classification for this 13-file corpus is done by deterministic section-slug
mapping (no ML inference needed):

- `api_reference` — all sections except `info`
- `conceptual` — `info` (Blender manual / intro text)
- `usage_example` — reserved for future tutorial content; no files currently

The content type is stored in `classifications.json` as a separate attribute
alongside the filename; it is never embedded in the cleaned text itself.

### US-15 · Metadata enrichment (`scripts/enrich.py`)

Reads `../classifications.json` and extends each record with two derived fields
required for citation-quality retrieval:

- **`symbol_name`** — the dotted Python symbol name that most closely identifies
  the section (e.g. `bpy.types`, `mathutils`, `gpu.types.GPUShader`).  Derived
  from a static table (`SECTION_SYMBOL_NAMES`) with no inference.
- **`source_url`** — a versioned, stable URL to the relevant Blender API docs
  page, constructed as `https://docs.blender.org/api/{version}/{path}.html`
  using the version string extracted from the filename.  The explicit version
  (e.g. `5.1`) is used rather than the `current` alias so citations remain
  stable after a Blender upgrade.

Entries where any of the four required fields (`symbol_name`, `version`,
`source_url`, `content_type`) is missing are **rejected** and written to the
validation report but are **not** written to `enriched_metadata.json`.  This
follows the "fail fast at ingestion" principle — downstream vector stores do not
validate metadata on insert, so bad records must be caught here.

Accepted entries are written to `../enriched_metadata.json`.  The script exits
with code 1 if any entries are rejected and prints a report showing pass/reject
counts to stdout.

### US-16 · Symbol-boundary chunking (`scripts/chunk.py`)

Reads every `.txt` file in `../cleaned_docs/` together with `../enriched_metadata.json`
and writes `../chunks.json` — a JSON array of chunk records ready for ingestion into
the knowledge base (US-18).

**Why symbol-boundary chunking?**

Every cleaned file uses the 80-char `=` separator to delimit self-contained blocks.
This separator is authoritative: it comes from Blender's own documentation authoring
system, not from the normalisation script. Each block is one class, one operator group,
or one concept. Splitting on it produces chunks that are semantically complete without
any heuristic construction.

This strategy is correct for this corpus because:

- **Query alignment** — Blender assistant queries are symbol-specific ("what parameters
  does `bpy.ops.mesh.primitive_cube_add` accept?"). One symbol per chunk means a retrieval
  hit delivers the exact reference entry needed.
- **Metadata filtering** — `symbol_name` filtering (US-19) is meaningful only when chunk
  boundaries align to symbol boundaries.
- **No circular dependency** — the separator is structural signal; no embedding model is
  needed at chunking time.

**Alternatives rejected:**

| Alternative | Reason rejected |
|-------------|-----------------|
| Fixed-size / sliding-window | Cuts symbol definitions at arbitrary character counts |
| Semantic chunking | Requires the embedding model at pipeline time (circular dependency with US-18); non-deterministic |
| Sentence splitter | API docs are not grammatical prose; parameter lists must not be split |
| RecursiveCharacterTextSplitter | Ignores the authoritative separator already present in the text |

**Parameters (all CLI arguments):**

| Flag | Default | Meaning |
|------|---------|---------|
| `--cleaned-docs` | `../cleaned_docs` | Directory of cleaned `.txt` files |
| `--metadata` | `../enriched_metadata.json` | Enriched metadata JSON |
| `--output` | `../chunks.json` | Output JSON array |
| `--min-tokens` | `50` | Merge chunks below this estimated token count |
| `--max-tokens` | `800` | Split chunks above this estimated token count |

Token estimate formula: `len(text) // 4` (char/4 approximation for BERT-style tokenizers).

**Algorithm:**
1. Split each file on `\n================...================\n` (80 `=` chars).
2. Discard title-only segments (no `# ` heading); content segments already include the heading.
3. Merge consecutive thin segments (below `--min-tokens`) forward into the next segment.
4. Split thick segments (above `--max-tokens`) at paragraph (`\n\n`) boundaries; fall back to line boundaries if a paragraph sub-chunk is still too large.
5. Assign chunk IDs: `{section_slug}-{NNNN}` (zero-padded, per-file index).
6. Each chunk record carries: `chunk_id`, `filename`, `chunk_index`, `text`, `token_estimate`, and the five inherited metadata fields (`symbol_name`, `version`, `source_url`, `content_type`, `section_slug`), plus `chunked_at` (ISO 8601 UTC).

**Expected output for the 13-file corpus (default parameters):**
total ≈ 4 000–4 900 chunks, median ≈ 300 tokens, max < 2 000 tokens.

### US-17 · Live API introspection (`scripts/introspect.py`)

Two-phase design: an inner script (`scripts/_bpy_introspect_inner.py`) runs
inside a headless Blender process and walks `bpy.types`, `bpy.ops`, `bpy.props`,
and `bpy.utils` via the RNA API; an outer orchestrator calls Blender as a
subprocess, reads the raw dump, formats each entry into the chunk schema, and
writes `../introspected_chunks.json`.

This file is kept **separate from** `chunks.json` — the `"introspect-"` prefix
on every `chunk_id` and `section_slug` is the discriminator that prevents any
silent collision when US-18 loads both files.

**Why introspection is needed:** scraped docs may drift from the installed
Blender version. The inner script reads directly from `bpy.app.version_string`
and the live RNA metadata, so every entry is guaranteed to match the binary on
disk.

**Blender binary resolution (probe order):**
1. `--blender PATH` CLI argument
2. `BLENDER_BIN` environment variable
3. `which blender` (PATH search)
4. `/usr/bin/blender`
5. `/usr/local/bin/blender`

Exit code 1 with an actionable message if none are found.

**Parameters:**

| Flag | Default | Meaning |
|------|---------|---------|
| `--blender` | auto-detect | Path to Blender executable |
| `--output` | `../introspected_chunks.json` | Output file |
| `--min-tokens` | `50` | Merge thin entries (same as `chunk.py`) |
| `--max-tokens` | `800` | Split thick entries (same as `chunk.py`) |

**Chunk schema fields unique to introspected entries:**

| Field | Value |
|-------|-------|
| `filename` | `"live_introspection"` (synthetic) |
| `source_url` | `""` (no stable URL for live introspection) |
| `section_slug` | `"introspect-bpy-types"` / `"introspect-bpy-ops"` / etc. |
| `chunk_id` | `"introspect-bpy-types-0042"` etc. |
| `version` | Trimmed to `"X.Y"` from `bpy.app.version_string` |

**Expected entry counts (Blender 5.x full install):**

| Section | Expected |
|---------|----------|
| `introspect-bpy-types` | ~700–900 |
| `introspect-bpy-ops` | ~1 000–1 200 |
| `introspect-bpy-props` | ~10 |
| `introspect-bpy-utils` | ~40–60 |
| **Total** | **> 1 500** |

### US-18 · Knowledge base storage (`scripts/index.py`)

Reads `../chunks.json` (required) and `../introspected_chunks.json` (optional),
embeds each chunk via Ollama, and upserts all chunks into a Qdrant collection.

**Input files**

| File | Required | Source |
|------|----------|--------|
| `../chunks.json` | yes | `make chunk` |
| `../introspected_chunks.json` | no | `make introspect` |

If the introspected file is absent the script prints a notice to stderr and continues
with the scraped chunks only.

**Collection name derivation**

`_collection_name(version)` maps the `version` field of the first chunk to a Qdrant
collection name: `"5.1"` → `"bpy-5-1"`, `"4"` → `"bpy-4"`, `"5.1.2"` → `"bpy-5-1-2"`.
Override with `--collection` if needed.

**Re-index strategy**

Drop and recreate the collection from scratch on every run.  For 6000–8000 chunks this
completes in seconds, guarantees no orphaned entries, and eliminates all diff-tracking logic.

**Vector size probing**

Before creating the collection the script embeds a single probe text and reads
`len(embeddings[0])`.  This works with any future model change without touching source code.

**Payload indices**

After collection creation the script creates Qdrant keyword payload indices on
`symbol_name`, `version`, `content_type`, `section_slug`, and `filename`.  These enable
exact-match metadata filter queries (`symbol_name == "bmesh"`) without a vector similarity
step — the Qdrant-recommended approach for lookup-by-attribute retrieval.

**Batch size**

Default `--batch-size 32`.  Avoids per-chunk HTTP round-trips; 32 fits typical Ollama
memory limits.  On embed failure the batch is skipped and its chunks counted in `skipped`.

**Summary output**

Stdout: collection name, written count, skipped count (omitted when 0).
Stderr: one progress line per batch, then connection summary.
Exit code 1 if any chunks were skipped.

**Make target**

```bash
make index
```

Stack must be running (`make up`) and models pulled (`make pull-models`) before indexing.

---

## How to use

Run from `bpy-assistant/` with the venv activated (`make install` should already have done this):

```bash
# Step 1 — inspect what is in the corpus (stdout only, nothing written)
make inventory

# Step 2 — clean the corpus (reads ../scrapped_docs/, writes ../cleaned_docs/)
make normalize

# Step 3 — classify cleaned files (reads ../cleaned_docs/, writes ../classifications.json)
make classify

# Step 4 — enrich classifications (reads ../classifications.json, writes ../enriched_metadata.json)
make enrich

# Step 5 — chunk cleaned docs (reads ../cleaned_docs/ + ../enriched_metadata.json, writes ../chunks.json)
make chunk

# Step 6 — live introspection (requires Blender; writes ../introspected_chunks.json)
make introspect
# or with an explicit binary:
BLENDER_BIN=/path/to/blender make introspect

# Step 7 — embed and upsert into Qdrant (stack must be running and models pulled)
make index
```

Each step is independent and can be re-run at any time without side-effects on
the others (inventory is read-only; normalize is idempotent; classify/enrich/chunk
overwrite their output files; introspect is idempotent for a given Blender install).

### Passing custom paths

All scripts accept `--help` for the full option list.  Common overrides:

```bash
# Inventory a non-default corpus directory
uv run python scripts/inventory.py --docs-dir /path/to/scrapped_docs

# Normalize into a custom output location
uv run python scripts/normalize.py --docs-dir /path/to/scrapped_docs --output-dir /path/to/cleaned

# Classify from a custom cleaned dir and write JSON elsewhere
uv run python scripts/classify.py --docs-dir /path/to/cleaned_docs --output /path/to/out.json

# Chunk with non-default thresholds
uv run python scripts/chunk.py --min-tokens 30 --max-tokens 600 --output /path/to/chunks.json
```

### Tests

Unit tests cover all six scripts and do not require running services or Blender:

```bash
make test-unit
# or individually
uv run pytest tests/unit/test_inventory.py tests/unit/test_normalize.py \
    tests/unit/test_classify.py tests/unit/test_enrich.py tests/unit/test_chunk.py \
    tests/unit/test_introspect.py tests/unit/test_index.py -v
```
