# Corpus pipeline (P1 US12–US15)

Four offline scripts that prepare raw scraped documentation for ingestion into
the knowledge base. They run in sequence and each produces the input for the next.

```
scrapped_docs/      → inventory  → cleaned_docs/  → classify  → classifications.json  → enrich  → enriched_metadata.json
 (raw .txt files)    (report)     (normalised)      (metadata)                          (symbols/URLs)
```

All four are invoked via make targets from inside `bpy-assistant/`.

---

## What it is

| Step | Script | Make target | Output |
|------|--------|-------------|--------|
| 1. Inventory | `scripts/inventory.py` | `make inventory` | Plain-text report to stdout |
| 2. Normalisation | `scripts/normalize.py` | `make normalize` | `../cleaned_docs/` directory |
| 3. Classification | `scripts/classify.py` | `make classify` | `../classifications.json` |
| 4. Enrichment | `scripts/enrich.py` | `make enrich` | `../enriched_metadata.json` |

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

---

## How to use

Run from `bpy-assistant/` with services up and the venv activated (`make install`
should already have done this):

```bash
# Step 1 — inspect what is in the corpus (stdout only, nothing written)
make inventory

# Step 2 — clean the corpus (reads ../scrapped_docs/, writes ../cleaned_docs/)
make normalize

# Step 3 — classify cleaned files (reads ../cleaned_docs/, writes ../classifications.json)
make classify

# Step 4 — enrich classifications (reads ../classifications.json, writes ../enriched_metadata.json)
make enrich
```

Each step is independent and can be re-run at any time without side-effects on
the others (inventory is read-only; normalize is idempotent; classify overwrites
the JSON).

### Passing custom paths

All three scripts accept `--help` for the full option list.  Common overrides:

```bash
# Inventory a non-default corpus directory
uv run python scripts/inventory.py --docs-dir /path/to/scrapped_docs

# Normalize into a custom output location
uv run python scripts/normalize.py --docs-dir /path/to/scrapped_docs --output-dir /path/to/cleaned

# Classify from a custom cleaned dir and write JSON elsewhere
uv run python scripts/classify.py --docs-dir /path/to/cleaned_docs --output /path/to/out.json
```

### Tests

Unit tests cover all three scripts and do not require running services:

```bash
make test-unit
# or individually
uv run pytest tests/unit/test_inventory.py tests/unit/test_normalize.py tests/unit/test_classify.py tests/unit/test_enrich.py -v
```
