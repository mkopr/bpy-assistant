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
eval results (US-43+)       per-task pass/fail written to eval/results/
```

All evaluation outputs go to `eval/results/` (created by each tool that writes results; not tracked in git by default). The golden set itself is tracked in git.

## Components

### Golden Task Set (US-42 — complete)

Fixed YAML task files in `eval/golden/`, one file per task. Each file contains the task's numbered step list, expected assertions, the exact bpy symbols it exercises, and a `reference_script` that can be run directly in headless Blender to confirm correctness.

Schema documented in `docs/eval/GOLDEN_SET.md`. Validated by `scripts/validate_golden.py` via `make eval-golden-check`. Unit tests in `tests/unit/test_validate_golden.py` and `tests/unit/test_golden_tasks.py`.

### Executable Script Evaluation (US-43 — planned)

Iterates all golden tasks via `collect_task_files`, extracts `reference_script` from each YAML, writes it to a temp file, and calls `execute_bpy` (or `blender --background --python` directly) to run it in headless Blender. Checks for `GOLDEN_OK` in stdout and exit code 0. Writes structured pass/fail results to `eval/results/`. Make target: `make eval-run` (planned).

### Hallucination Check (US-44 — planned)

Parses generated scripts statically, collects every `bpy.*` symbol referenced, and checks each one against the Qdrant knowledge base index. Reports symbols that appear in generated output but are not found in the index. Helps detect confabulated API calls. Make target: `make eval-hallucination` (planned).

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

Each per-task result JSON contains at minimum: `task_id`, `status` (`pass` or `fail`), `stdout` excerpt, `exit_code`, and `duration_ms`. The summary JSON aggregates pass rate and per-difficulty breakdown.

## Relationship to Existing Infrastructure

The evaluation pipeline reuses:

- `execute_bpy` (MCP tool, `app/mcp/blender.py`) — the same subprocess harness used by the agent loop.
- `get_scene_state` (MCP tool) — scene shape that assertion expressions may reference.
- `scripts/` pattern — standalone Python scripts callable via `uv run python scripts/<name>.py` and invoked from Makefile targets.
- Qdrant collection — queried by the hallucination checker to validate symbol existence.

No new Docker services are required. The evaluation pipeline is purely offline tooling that wraps the existing Blender subprocess infrastructure.
