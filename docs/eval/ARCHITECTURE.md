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
scripts/eval_ragas.py       ragas quality metrics (make eval-ragas, US-45)
        │                   requires Qdrant + Ollama + index
        ▼
scripts/eval_combine.py     combined summary (called by make eval-all)
        │
        ▼
eval/results/               all outputs per run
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

### RAGAS Metrics (US-45 — complete)

`scripts/eval_ragas.py` scores retrieval and generation quality against the golden tasks as ground-truth queries. For each task, it:

1. Builds a retrieval query from the task's `steps` list via `format_steps_as_query`.
2. Calls `hybrid_search` directly against Qdrant to retrieve chunks (no FastAPI required).
3. Posts the query + retrieved chunks to Ollama to generate a bpy script.
4. Collects all (query, contexts, response, reference_script) tuples into a `ragas.EvaluationDataset`.
5. Calls `ragas.evaluate` with three metrics: `LLMContextRecall`, `Faithfulness`, `ResponseRelevancy` — using `qwen2.5-coder:7b` as the local LLM judge via `langchain-ollama`.

Per-task results are written to `eval/results/ragas_YYYYMMDD_HHMMSS/task_NNN.json`; `summary.json` contains mean scores and a diagnostic split. Each task is classified as one of: `pass`, `retrieval_gap`, `generation_error`, or `both_gaps` based on whether scores fall below the 0.5 threshold. Metric interpretation documented in `docs/eval/RAGAS_METRICS.md`. Make target: `make eval-ragas`. Requires Qdrant + Ollama running and the index built (`make index`).

### Full-Stack End-to-End (US-46 — complete)

`scripts/e2e.py` orchestrates the full-stack acceptance gate via `make e2e`. It starts all Docker services, waits for health checks, builds the Qdrant index, submits each golden task as a smoke query to `POST /api/v1/agent/generate`, and verifies the generated script through two independent checks before tearing down all containers.

**Complete pipeline:**

```
make e2e
  │
  ├─ docker compose up -d + health poll
  ├─ uv run python scripts/index.py  (drop-and-recreate, localhost URLs)
  │
  └─ for each task in eval/golden/*.yaml:
       │
       ├─ POST /api/v1/agent/generate
       │     hybrid_search(Qdrant) + generate(Ollama) + execute_bpy(Blender/MCP)
       │     → AgentGenerateResponse { script, blender_output, ... }
       │
       ├─ hallucination check
       │     check_script(task_id, script, symbol_index)  [scripts/eval_hallucination.py]
       │     static AST walk against introspected_chunks.json
       │
       └─ headless Blender execution
             run_task({...task_data, reference_script: script}, blender, timeout)
             [scripts/eval_run.py]
             looks for GOLDEN_OK in combined stdout+stderr
             → SmokeQueryResult { status, failure_stage, hallucination_count, blender_status }
  │
  ├─ write eval/results/e2e_<timestamp>.json
  ├─ docker compose down --remove-orphans
  └─ exit non-zero + print FAILED QUERIES summary if any status != "pass"
```

Result fields per task: `task_id`, `title`, `query`, `status` (pass/fail/error), `failure_stage` (generate/hallucination/blender/null), `failure_detail`, `blender_status`, `hallucination_count`, `generated_script_len`, `blender_output_len`.

Detailed documentation in `docs/eval/E2E.md`. Unit tests (no services required) in `tests/unit/test_e2e.py`.

## eval-all Combined Output

`make eval-all` runs `eval-run`, `eval-hallucination`, and `eval-ragas` in sequence, then calls `scripts/eval_combine.py` which writes `eval/results/combined_YYYYMMDD_HHMMSS.json`.

The combined file format:

```json
{
  "combined_timestamp": "20260629_120000",
  "eval_run": { ... full eval-run summary.json ... },
  "eval_hallucination": {
    "total": 10,
    "clean": 10,
    "hallucinated_tasks": []
  },
  "eval_ragas": { ... full ragas summary.json ... },
  "all_checks_passed": true
}
```

`all_checks_passed` is `true` only when:
- `eval_run.pass_rate == 1.0`
- `eval_hallucination.clean == eval_hallucination.total`
- All tasks in `eval_ragas.tasks` have `diagnostic == "pass"`

This file is the Phase 5 acceptance gate. US-46 (full-stack E2E) is unblocked once this gate passes consistently.

## Result Storage

```
eval/
  golden/        task definitions (git-tracked)
  results/       eval run outputs (gitignored by default)
    run_YYYYMMDD_HHMMSS/
      task_001.json
      ...
      summary.json
    ragas_YYYYMMDD_HHMMSS/
      task_001.json
      ...
      summary.json
    combined_YYYYMMDD_HHMMSS.json
```

Each per-task result JSON for `eval-run` contains: `task_id`, `title`, `difficulty`, `status` (`pass`, `fail`, or `error`), `stdout` excerpt, `stderr` excerpt, `exit_code`, `duration_ms`, `exception_message` (short error summary for non-pass tasks), and `assertions` (from the YAML). The summary JSON aggregates pass rate and per-difficulty breakdown.

Each per-task result JSON for `eval-ragas` contains: `task_id`, `title`, `difficulty`, `query`, `context_recall`, `faithfulness`, `response_relevancy`, `diagnostic`, and `retrieved_chunk_count`.

## Relationship to Existing Infrastructure

The evaluation pipeline reuses:

- `execute_bpy` (MCP tool, `app/mcp/blender.py`) — the same subprocess harness used by the agent loop.
- `get_scene_state` (MCP tool) — scene shape that assertion expressions may reference.
- `scripts/` pattern — standalone Python scripts callable via `uv run python scripts/<name>.py` and invoked from Makefile targets.
- Qdrant collection — queried by the hallucination checker to validate symbol existence, and by `eval_ragas.py` for retrieval quality measurement.
- `app/retrieval/service.hybrid_search` — called directly from `eval_ragas.py` without going through FastAPI (same pattern as `scripts/benchmark_retrieval.py`).

No new Docker services are required. The evaluation pipeline is purely offline tooling that wraps the existing Blender subprocess infrastructure.
