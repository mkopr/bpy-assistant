# Full-Stack End-to-End Validation

`make e2e` is the Phase 5 acceptance gate. It proves every phase of bpy-assistant works together by driving real traffic through the full Docker stack — no mocks, no stubs.

## What make e2e covers

A single `make e2e` invocation:

1. Starts all Docker services (`docker compose up -d`) and waits for health checks to pass (up to 300 s).
2. Builds the Qdrant index from the scraped corpus (`scripts/index.py` with localhost URLs).
3. Submits each golden task as a smoke query to `POST /api/v1/agent/generate`.
4. For each response, runs two checks on the generated script:
   - **Hallucination check** — static AST analysis against `introspected_chunks.json` (reuses `check_script` from `scripts/eval_hallucination.py`).
   - **Blender execution** — runs the generated script in headless Blender (reuses `run_task` from `scripts/eval_run.py`) and looks for `GOLDEN_OK` in combined stdout+stderr.
5. Writes `eval/results/e2e_<timestamp>.json` with per-query verdicts and a pass-rate summary.
6. Tears down all containers (`docker compose down --remove-orphans`), whether or not any query failed.
7. Exits non-zero with a printed failure summary if any smoke query failed at any stage.

## Smoke query list

Smoke queries are derived automatically from all task YAML files in `eval/golden/`. Each task's numbered `steps` list is joined with spaces to form the query string. There is a single source of truth: adding a new golden task automatically adds it to the e2e smoke suite.

Current tasks exercised (10):

| Task ID    | Title                                    | Difficulty |
|------------|------------------------------------------|------------|
| task_001   | Add a default cube to an empty scene     | simple     |
| task_002   | Add a UV sphere to an empty scene        | simple     |
| task_003   | Add an empty object to an empty scene    | simple     |
| task_004   | Move an object to a specific location    | simple     |
| task_005   | Scale an object uniformly                | simple     |
| task_006   | Rename an object                         | simple     |
| task_007   | Add two objects and verify both exist    | medium     |
| task_008   | Add a material to a mesh object          | medium     |
| task_009   | Apply a subdivision surface modifier     | medium     |
| task_010   | Set a material's base color              | complex    |

## Round-trip stages

Each smoke query goes through three stages in order. A failure at any stage is recorded and the remaining stages still execute (except for `generate` failures, which return early since there is no script to check).

```
POST /api/v1/agent/generate
  │  hybrid_search (Qdrant) + generate (Ollama) + execute_bpy (Blender via MCP)
  ▼
AgentGenerateResponse.script
  │
  ├─ hallucination check (static AST + introspected_chunks.json)
  │
  └─ headless Blender execution (blender --background --python <tempfile>)
        ↓ GOLDEN_OK or AssertionError/exception
        ↓
SmokeQueryResult {status, failure_stage, hallucination_count, blender_status}
  │
  ▼
eval/results/e2e_<timestamp>.json
```

### Stage: generate

Calls `POST /api/v1/agent/generate` with the task query and `limit=5, rerank=true`. A `SmokeQueryResult.status` of `error` with `failure_stage="generate"` means:
- The API returned a non-200 response, or
- The request timed out (default 120 s per query), or
- The returned `script` field was empty or null.

### Stage: hallucination

Runs `check_script` from `scripts/eval_hallucination.py` on the generated script. Any `bpy.ops`, `bpy.types`, `bpy.props`, or `bpy.utils` symbol absent from `introspected_chunks.json` is a hallucination. A `failure_stage="hallucination"` result lists the offending symbols and their line numbers.

If `introspected_chunks.json` is absent (e.g., `make introspect` was never run), a warning is printed and this stage is skipped — the e2e run continues without hallucination checking.

### Stage: blender

Runs the generated script in headless Blender using `run_task` from `scripts/eval_run.py`. The `GOLDEN_OK` sentinel in combined stdout+stderr marks success; `AssertionError` marks a logic failure; any other non-zero exit or timeout is an error. A `failure_stage="blender"` result includes an excerpt of the exception message.

## Result format

`eval/results/e2e_<timestamp>.json`:

```json
{
  "run_timestamp": "20260629_143012",
  "total": 10,
  "passed": 9,
  "failed": 1,
  "errors": 0,
  "pass_rate": 0.9,
  "failure_stages": {
    "blender": 1
  },
  "tasks": [
    {
      "task_id": "task_001",
      "title": "Add a default cube to an empty scene",
      "query": "1. Remove all existing objects...",
      "status": "pass",
      "failure_stage": null,
      "failure_detail": null,
      "blender_status": "pass",
      "hallucination_count": 0,
      "generated_script_len": 312,
      "blender_output_len": 45
    }
  ]
}
```

## How to add smoke queries

Add a new YAML file to `eval/golden/` following the schema documented in `docs/eval/GOLDEN_SET.md`. The new task will be automatically included the next time `make e2e` runs. Run `make eval-golden-check` first to validate the new file.

## Prerequisites

- **Blender**: Must be configured before running `make e2e`. Set `BLENDER_BIN=/path/to/blender` in `.env`, or ensure `blender` is in `PATH`. Verify with `make blender-check`.
- **`.env` file**: Must exist (copy from `.env.example`). The e2e script overrides `QDRANT_URL` and `OLLAMA_BASE_URL` to `localhost` URLs for the index build step, so the values in `.env` do not need to be changed.
- **Docker**: Must be running. All services are started and stopped by the script itself.
- **`introspected_chunks.json`**: Optional but recommended. Without it, hallucination checks are skipped. Build with `make introspect`.

## Running twice in a row

`make e2e` is idempotent. Each run:
- Starts services from scratch (`docker compose up -d`).
- Rebuilds the index (drop-and-recreate strategy in `scripts/index.py`).
- Tears down all containers on exit.
- Named Docker volumes (`qdrant_data`, `redis_data`, `ollama_models`) are preserved across runs so models do not need to be re-pulled.

If a previous run left containers running (e.g., killed with Ctrl-C), run `make down` before the next `make e2e`.

## Debugging failures

Use `--skip-teardown` to keep containers running after a failure:

```bash
uv run python scripts/e2e.py --skip-teardown
```

Then inspect logs with `make logs` or `make logs-tail`, and clean up manually with `make down`.
