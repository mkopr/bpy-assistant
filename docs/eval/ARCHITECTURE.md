# Evaluation Pipeline Architecture

Phase 5 adds a structured evaluation layer above the existing agent loop. The pipeline uses the same headless Blender infrastructure already in place and adds no new runtime services.

## Overview

```
eval/golden/*.yaml          fixed task set (US-42)
        │
        ▼
scripts/validate_golden.py  schema validation (make eval-golden-check)
        │
        ▼
scripts/eval_run.py         executable script evaluation (make eval-run, US-43)
        │
        ▼
scripts/eval_hallucination.py  hallucination check (make eval-hallucination, US-44)
        │                      static analysis; reads introspected_chunks.json
        │                      reports unknown bpy.ops/types/props/utils symbols
        ▼
eval results                per-task verdicts and summary written to eval/results/
```

All evaluation outputs go to `eval/results/` (created by each tool that writes results; not tracked in git by default). The golden set itself is tracked in git.

## Components

### Golden Task Set (US-42 — complete)

Fixed YAML task files in `eval/golden/`, one file per task. Each file contains the task's numbered step list, expected assertions, the exact bpy symbols it exercises, and a `reference_script` that can be run directly in headless Blender to confirm correctness.

Schema documented in `docs/eval/GOLDEN_SET.md`. Validated by `scripts/validate_golden.py` via `make eval-golden-check`. Unit tests in `tests/unit/test_validate_golden.py` and `tests/unit/test_golden_tasks.py`.

### Executable Script Evaluation (US-43 — complete)

`scripts/eval_run.py` iterates all golden tasks via `collect_task_files`, extracts `reference_script` from each YAML, writes it to a temp file, and runs `blender --background --python <tempfile>` directly (bypassing the MCP inner-script wrapper for simplicity). Classifies each result as one of three states:

- **pass** — exit code 0 **and** `GOLDEN_OK` appears in combined stdout+stderr.
- **fail** — non-zero exit **and** `AssertionError` appears in combined output (the assertion check ran but the condition was false).
- **error** — any other non-zero exit (syntax error, Blender crash, unhandled exception) or subprocess timeout.

A configurable per-task timeout (default 60 s) prevents a hung script from blocking the full suite. Per-task results are written to `eval/results/run_YYYYMMDD_HHMMSS/task_NNN.json`; a `summary.json` aggregates pass rate and per-difficulty breakdown. Make target: `make eval-run`. Running against the unmodified golden set produces 100% pass, establishing the baseline before any generated scripts are tested.

### Hallucination Check (US-44 — complete)

Static analysis; no Blender process launched. Reads `introspected_chunks.json` built by `make introspect` and parses each reference script with the Python `ast` module. Every dotted `bpy.*` reference in the `bpy.ops`, `bpy.types`, `bpy.props`, or `bpy.utils` namespace is looked up in the symbol index. Symbols absent from the index are reported as hallucinations with symbol name and source line. The `bpy.data` and `bpy.context` namespaces are excluded because they are runtime attribute bags not walked by the introspector. Runs in under five seconds per script with no network calls. Make target: `make eval-hallucination`. Running against the unmodified golden reference scripts produces zero hallucinations, confirming index and checker consistency.

### RAGAS Metrics (US-45 — planned)

Uses the `ragas` library to score retrieval and generation quality against the golden tasks as ground-truth queries. Metrics: context recall (retrieval), faithfulness (generation), answer relevancy (generation). Make target: `make eval-ragas` (planned).

### Full-Stack End-to-End (US-46 — planned)

`make e2e` runs a complete round-trip through all Docker services — POST to `/api/v1/agent/generate`, confirm `GOLDEN_OK` in the returned `blender_output` field — using a fixed set of smoke queries derived from the golden tasks. Requires the full stack running (`make up`).

## Result Storage

```
eval/
  golden/        task definitions (git-tracked)
  results/       eval run outputs (gitignored by default)
    run_YYYYMMDD_HHMMSS/
      task_001.json
      task_002.json
      ...
      summary.json
```

Each per-task result JSON contains: `task_id`, `title`, `difficulty`, `status` (`pass`, `fail`, or `error`), `stdout` excerpt, `stderr` excerpt, `exit_code`, `duration_ms`, `exception_message` (short error summary for non-pass tasks), and `assertions` (from the YAML). The summary JSON aggregates pass rate and per-difficulty breakdown.

## Relationship to Existing Infrastructure

The evaluation pipeline reuses:

- `execute_bpy` (MCP tool, `app/mcp/blender.py`) — the same subprocess harness used by the agent loop.
- `get_scene_state` (MCP tool) — scene shape that assertion expressions may reference.
- `scripts/` pattern — standalone Python scripts callable via `uv run python scripts/<name>.py` and invoked from Makefile targets.
- Qdrant collection — queried by the hallucination checker to validate symbol existence.

No new Docker services are required. The evaluation pipeline is purely offline tooling that wraps the existing Blender subprocess infrastructure.
