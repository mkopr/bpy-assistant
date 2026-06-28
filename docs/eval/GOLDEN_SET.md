# Golden Task Set — Format Reference

Single source of truth for the `eval/golden/` task file schema. Read this before adding a new task or modifying an existing one.

## Purpose

The golden task set is a fixed, repeatable collection of Blender Python (bpy) tasks with known-correct outcomes. Each task defines what a correctly functioning agent should produce, providing a stable baseline for:

- **Regression detection** — run the same tasks across code changes and compare pass rates.
- **Executable evaluation (US-43)** — extract the `reference_script` from each task, run it in headless Blender via `execute_bpy`, and check for `GOLDEN_OK` in stdout.
- **Hallucination checking (US-44)** — compare bpy symbols used in generated scripts against the Qdrant index.
- **RAGAS metrics (US-45)** — score retrieval quality against the task descriptions as ground-truth queries.

Tasks are YAML files under `eval/golden/`. The set is validated with `make eval-golden-check`.

## Task File Schema

Every task is a single YAML file with **eight required top-level keys**.

| Key | Type | Constraints |
|-----|------|-------------|
| `id` | string | Unique snake_case identifier, e.g. `task_001` |
| `title` | string | Human-readable one-line description |
| `difficulty` | string | Exactly one of: `simple`, `medium`, `complex` |
| `blender_version` | string | Exact Blender version string, e.g. `"4.2"` |
| `bpy_symbols` | list of strings | Every `bpy.*` symbol the task exercises; non-empty |
| `steps` | list of strings | Numbered step list; each string begins with `"N. "`; non-empty |
| `assertions` | list of assertion objects | One or more assertion objects; non-empty |
| `reference_script` | string | Complete Python script; non-empty after stripping whitespace |

### Assertion Object Schema

Each item in the `assertions` list has three required keys:

| Key | Type | Description |
|-----|------|-------------|
| `step` | int | Which step number this assertion checks |
| `description` | string | Plain English description of the check |
| `expression` | string | Python expression evaluating to `True` when the assertion passes |

The `expression` field documents the assertion in executable form. The `reference_script` implements the same check inline. Both must be consistent with each other.

### Difficulty Level Definitions

| Level | Definition |
|-------|------------|
| `simple` | Single object creation — one `bpy.ops` call, one scene-state check |
| `medium` | Multi-step mesh manipulation — creation plus at least one property mutation (location, scale, name) or two simultaneous objects |
| `complex` | Material or modifier pipeline — requires `bpy.data.materials` or `bpy.types.*Modifier` in addition to mesh creation |

### Reference Script Contract

The `reference_script` field contains a complete Python script that can be passed directly to `blender --background --python`. It must:

1. Import `bpy` and `sys` at the top.
2. Clear the scene before performing the task steps (remove all objects; remove materials for tasks that create them).
3. Perform the exact steps listed in the `steps` field.
4. Evaluate the assertion `expression` from the `assertions` list (same logic, same expression).
5. Raise `AssertionError` with a descriptive message if the assertion fails.
6. Print `GOLDEN_OK` to stdout using `print()` as the penultimate statement.
7. Call `sys.exit(0)` as the final statement.

**`GOLDEN_OK` marker**: the US-43 executable evaluator checks for this string in Blender stdout to distinguish a passing run from a run that exited cleanly without actually reaching the assertion. An `AssertionError` causes Blender to exit non-zero and print a traceback, which the evaluator treats as failure.

**Headless Blender constraints**: `blender --background` does not have a display context. Operators that require a viewport (`bpy.ops.view3d.*`, UI area operators) will fail. Prefer `bpy.data` for persistent state changes. Mesh primitives (`bpy.ops.mesh.primitive_*`) and empty creation (`bpy.ops.object.empty_add`) work in headless mode.

**Scene-clearing patterns**:

```python
# Remove all objects
for obj in list(bpy.data.objects):
    bpy.data.objects.remove(obj, do_unlink=True)

# Remove all materials (for tasks that create them)
for mat in list(bpy.data.materials):
    bpy.data.materials.remove(mat)
```

## How to Add a New Task

1. Choose a unique sequential ID (e.g. `task_011`) and create `eval/golden/task_011_<short_description>.yaml`.
2. Set all eight required top-level keys. Use `blender_version: "4.2"` unless you are intentionally pinning to a different version (update all tasks if you change the version).
3. Classify the difficulty level using the table above.
4. List every `bpy.*` symbol the task exercises in `bpy_symbols`.
5. Write numbered `steps` strings. Start each with `"N. "`.
6. Write at least one assertion object with `step`, `description`, and `expression`.
7. Write a complete `reference_script` that clears the scene, performs the steps, checks the assertion, prints `GOLDEN_OK`, and calls `sys.exit(0)`.
8. Run `make eval-golden-check` to confirm the new task passes validation.
9. Optionally, extract and run the reference script in headless Blender to confirm it executes cleanly:

```bash
uv run python -c "
import yaml, sys
t = yaml.safe_load(open('eval/golden/task_011_<name>.yaml'))
open('/tmp/ref.py', 'w').write(t['reference_script'])
"
$BLENDER_BIN --background --python /tmp/ref.py 2>&1 | grep -E "GOLDEN_OK|Error|Traceback"
```

## Validation

```bash
make eval-golden-check
```

**Exit 0 — all tasks valid:**
```
OK: 10 task(s) validated
```

**Exit non-zero — one or more tasks malformed:**
```
FAIL: 2 error(s) across 10 file(s):
  task_011_foo.yaml: missing field 'difficulty'
  task_011_foo.yaml: bpy_symbols must be a non-empty list
```

The validator checks every required field, validates the `difficulty` value, and ensures list fields are non-empty. It does not execute the reference scripts — that is the job of the US-43 evaluator.
