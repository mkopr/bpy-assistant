# Running Evaluations

Step-by-step guide to running the golden task evaluation suite and interpreting results.

## Prerequisites

### 1. Blender reachable

The eval runner needs a working Blender binary. Confirm it with:

```bash
make blender-check
```

If Blender is not on PATH, set `BLENDER_BIN` in your `.env` file:

```
BLENDER_BIN=/path/to/blender
```

### 2. Golden tasks validated

Confirm all ten golden task YAML files are schema-valid before running:

```bash
make eval-golden-check
```

This should print `OK: 10 task(s) validated` and exit 0.

## Running the evaluator

```bash
make eval-run
```

Console output looks like:

```
Running eval-run: 10 golden tasks (timeout 60s each)
  [1/10] task_001 Add a default cube to an empty scene ...
      PASS (2341ms)
  [2/10] task_002 Add a UV sphere to an empty scene ...
      PASS (1987ms)
  ...

Summary: 10/10 passed (100.0%)
Results written to eval/results/run_20260628_153045
```

`make eval-run` exits 0 when all tasks pass, non-zero when any task fails — suitable as a CI gate.

### Custom options

The underlying script accepts flags:

```bash
uv run python scripts/eval_run.py --timeout 120 --golden-dir eval/golden --results-dir eval/results
```

## Interpreting the report

Results are written to a timestamped directory under `eval/results/`:

```
eval/results/run_YYYYMMDD_HHMMSS/
  task_001.json
  task_002.json
  ...
  summary.json
```

### summary.json

```json
{
  "run_timestamp": "20260628_153045",
  "total": 10,
  "passed": 10,
  "failed": 0,
  "errors": 0,
  "pass_rate": 1.0,
  "by_difficulty": {
    "simple": {"total": 4, "passed": 4, "failed": 0, "errors": 0},
    "medium": {"total": 4, "passed": 4, "failed": 0, "errors": 0},
    "complex": {"total": 2, "passed": 2, "failed": 0, "errors": 0}
  },
  "tasks": [...]
}
```

### Per-task JSON

Each `task_NNN.json` contains:

| Field | Description |
|-------|-------------|
| `task_id` | Task identifier (e.g., `task_001`) |
| `title` | Human-readable task title |
| `difficulty` | `simple`, `medium`, or `complex` |
| `status` | `pass`, `fail`, or `error` (see below) |
| `duration_ms` | Wall-clock time for the Blender subprocess |
| `exit_code` | Blender process exit code (`null` on timeout) |
| `stdout` | First 4000 chars of combined stdout |
| `stderr` | First 4000 chars of combined stderr |
| `exception_message` | Short error summary for `fail`/`error` tasks |
| `assertions` | The assertion list from the YAML task file |

### Status meanings

| Status | Meaning |
|--------|---------|
| `pass` | Exit code 0 **and** `GOLDEN_OK` appears in output |
| `fail` | Non-zero exit **and** `AssertionError` appears in output — the assertion check ran but the condition was false |
| `error` | Any other non-zero exit (syntax error, Blender crash, unhandled exception) **or** subprocess timeout |

`GOLDEN_OK` is printed by the reference script immediately before `sys.exit(0)` — its presence proves the assertion check reached the end.

## Deliberate failure testing

### Confirm fail classification (assertion mismatch)

Edit a reference_script in one golden YAML, change a passing assertion to a failing one. For example in `task_001_add_cube.yaml`, change:

```python
assert result, "Expected exactly one MESH object named Cube"
```

to:

```python
assert False, "Deliberate failure"
```

Run `make eval-run`. That task should appear as `FAIL` with `AssertionError` in `exception_message`. Restore the file afterward and confirm 100% pass.

### Confirm error classification (syntax error)

Add broken Python to a reference_script:

```python
def broken(
```

Run `make eval-run`. That task should appear as `ERROR`. Restore and re-run to confirm 100% pass.

### Confirm timeout classification

```bash
uv run python scripts/eval_run.py --timeout 0
```

All tasks should be classified as `ERROR` with `"timed out"` in `exception_message`.

## Adding new tasks

See [docs/eval/GOLDEN_SET.md](GOLDEN_SET.md) for the full task file schema and conventions. Place new YAML files in `eval/golden/` and run `make eval-golden-check` to validate before committing.
