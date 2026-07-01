# Phase 5 — What Was Built

Phase 5 (user stories US-42 through US-46) added a structured evaluation layer to the assistant:
a fixed golden task set, an executable script evaluator, a static hallucination checker, ragas
retrieval and generation quality metrics, and a full-stack end-to-end acceptance gate. All five
components are wired together by `make eval-all` and `make e2e` (the Phase 5 acceptance gate).

Design decisions and their rationale are in [PHASE5_DESIGN_DECISIONS.md](PHASE5_DESIGN_DECISIONS.md).

---

## What was delivered

### Golden task set (US-42)

Ten YAML task files in `eval/golden/`, one file per task, covering three difficulty levels:

| Difficulty | Tasks | Example |
|------------|-------|---------|
| `simple`   | 4     | Add a default cube (`task_001`), UV sphere (`task_002`), empty (`task_003`), rename object (`task_006`) |
| `medium`   | 3     | Move object (`task_004`), scale object (`task_005`), two objects in one scene (`task_007`) |
| `complex`  | 3     | Add material (`task_008`), subdiv modifier (`task_009`), material color via node tree (`task_010`) |

Each task file contains eight required fields: `id`, `title`, `difficulty`, `blender_version`,
`bpy_symbols`, `steps`, `assertions`, and `reference_script`. `bpy_symbols` lists every
`bpy.*` symbol exercised, pinning the task to the introspected API for the stated Blender
version (`"4.2"` across the initial set).

`scripts/validate_golden.py` validates the schema of every task file — required fields,
`difficulty` enum, non-empty lists, assertion sub-schema — and exits non-zero on any error.
`make eval-golden-check` is the entry point.

Schema documented in `docs/eval/GOLDEN_SET.md`. Unit tests in
`tests/unit/test_validate_golden.py` and `tests/unit/test_golden_tasks.py`.

---

### Executable script evaluation (US-43)

`scripts/eval_run.py` iterates all golden tasks, extracts `reference_script` from each YAML,
writes it to a temp file, and runs:

```
blender --background --python <tempfile>
```

Results are classified into three states:

| Status | Condition |
|--------|-----------|
| `pass` | exit code 0 **and** `GOLDEN_OK` appears in combined stdout+stderr |
| `fail` | `AssertionError` appears in combined output (assertion ran but condition was false) |
| `error` | Any other outcome: syntax error, unhandled exception, subprocess timeout |

A configurable per-task timeout (default 60 s, `--timeout` flag) prevents a hung script from
blocking the full suite. Per-task results are written to
`eval/results/run_YYYYMMDD_HHMMSS/task_NNN.json`; `summary.json` aggregates pass rate and
per-difficulty breakdown. `make eval-run` is the entry point.

WSL2-aware path translation: when the Blender binary lives under `/mnt/` (a Windows-native
Blender accessed from WSL), `wslpath -w` converts the temp file path to a UNC path the Windows
process can open. Host-native Blender skips this step.

Running `make eval-run` against the unmodified golden set produces 100% pass, establishing the
baseline before any generated scripts are tested.

Unit tests in `tests/unit/test_eval_run.py`.

---

### `bpy` symbol hallucination check (US-44)

`scripts/eval_hallucination.py` performs static analysis on golden task reference scripts with
no Blender process launched.

Procedure:

1. Load `introspected_chunks.json` (built by `make introspect`) into a `frozenset[str]` of
   known symbol names. Raise `IndexNotBuiltError` (exit 2) if the file is absent.
2. Parse each reference script with `ast.parse`.
3. Walk the AST, collect every leaf `Attribute` node whose dotted path starts with `bpy.ops.`,
   `bpy.types.`, `bpy.props.`, or `bpy.utils.`. Inner nodes of chained attribute access are
   excluded so only the longest prefix at each use-site is checked.
4. Report any symbol absent from the index as a hallucination with its name and line number.

Output: a per-script verdict — `clean` or `hallucinated` — and a trailing count line.
`--output-format json` produces machine-readable output. `make eval-hallucination` is the
entry point.

Running against the unmodified golden reference scripts produces zero hallucinations,
confirming index and checker consistency. Runs in under five seconds per script.

Unit tests in `tests/unit/test_eval_hallucination.py`.

---

### ragas retrieval and generation quality metrics (US-45)

`scripts/eval_ragas.py` scores both halves of the pipeline against the golden tasks as
ground-truth queries. For each task:

1. Build a retrieval query by joining the task's `steps` list.
2. Call `hybrid_search` directly against Qdrant to retrieve chunks.
3. Post the query + retrieved chunks to Ollama to generate a bpy script.
4. Collect `(query, contexts, response, reference_script)` into `ragas.SingleTurnSample`.
5. Run `ragas.evaluate` with three metrics using `qwen2.5-coder:7b` as the local LLM judge
   via `langchain-ollama`:
   - `LLMContextRecall` — did retrieval surface the chunks needed to solve the task?
   - `Faithfulness` — does the generated script stay within what the retrieved context says?
   - `ResponseRelevancy` — is the generated script relevant to the task query?

Each task is classified by diagnostic split:

| Diagnostic | Condition |
|------------|-----------|
| `pass` | All three scores ≥ 0.5 |
| `retrieval_gap` | `context_recall < 0.5` |
| `generation_error` | `faithfulness < 0.5` or `response_relevancy < 0.5` |
| `both_gaps` | Both retrieval and generation below threshold |

Per-task results are written to `eval/results/ragas_YYYYMMDD_HHMMSS/task_NNN.json`;
`summary.json` contains mean scores and the diagnostic split. `make eval-ragas` is the entry
point. Requires Qdrant + Ollama running and the index built (`make index`).

`ragas>=0.2.6,<0.3.0` added to `pyproject.toml` as a Phase 5 optional dependency group.

Metric interpretation documented in `docs/eval/RAGAS_METRICS.md`.
Unit tests in `tests/unit/test_eval_ragas.py`.

---

### Combined eval summary (eval-all)

`scripts/eval_combine.py` reads the most recent `run_*/summary.json` and
`ragas_*/summary.json` from `eval/results/`, runs the hallucination check inline against the
current golden set, and writes `eval/results/combined_YYYYMMDD_HHMMSS.json`.

`all_checks_passed` in the combined file is `true` only when:
- `eval_run.pass_rate == 1.0`
- `eval_hallucination.clean == eval_hallucination.total`
- Every task in `eval_ragas.tasks` has `diagnostic == "pass"`

`make eval-all` runs `eval-run`, `eval-hallucination`, and `eval-ragas` in sequence, then calls
`eval_combine.py`. Unit tests in `tests/unit/test_eval_combine.py`.

---

### Full-stack end-to-end validation (US-46)

`scripts/e2e.py` is the Phase 5 acceptance gate. `make e2e` runs the complete round-trip with
no mocks or stubs:

```
make e2e
  │
  ├─ docker compose up -d
  ├─ poll GET /health every 5 s (timeout 300 s)
  ├─ uv run python scripts/index.py  (drop-and-recreate; localhost URLs)
  │
  └─ for each task in eval/golden/*.yaml:
       │
       ├─ POST /api/v1/agent/generate
       │     hybrid_search(Qdrant) + generate(Ollama) + execute_bpy(Blender/MCP)
       │     → { script, blender_output, winning_iteration, ... }
       │
       ├─ hallucination check
       │     check_script(task_id, script, symbol_index)
       │     static AST walk against introspected_chunks.json
       │
       └─ headless Blender execution
             run_task({...task_data, reference_script: generated_script}, blender, timeout)
             looks for GOLDEN_OK in stdout+stderr
             → SmokeQueryResult { status, failure_stage, ... }
  │
  ├─ write eval/results/e2e_<timestamp>.json
  ├─ docker compose down --remove-orphans
  └─ exit non-zero + print FAILED QUERIES summary if any status != "pass"
```

Result fields per task: `task_id`, `title`, `query`, `status` (`pass`/`fail`/`error`),
`failure_stage` (`generate`/`hallucination`/`blender`/`null`), `failure_detail`,
`blender_status`, `hallucination_count`, `generated_script_len`, `blender_output_len`.

`make e2e` tears down all containers on exit regardless of pass or fail, making it safe to run
repeatedly in CI or locally. `--skip-teardown` preserves containers for debugging.

E2E documentation in `docs/eval/E2E.md`. Unit tests (no services required) in
`tests/unit/test_e2e.py`.

---

## Architecture overview

```
┌─────────────────────── Phase 5 evaluation pipeline ──────────────────────────┐
│                                                                                │
│  eval/golden/*.yaml   (10 tasks: 4 simple, 3 medium, 3 complex)              │
│        │                                                                       │
│        ▼                                                                       │
│  validate_golden.py   schema validation     ← make eval-golden-check         │
│        │                                                                       │
│        ▼                                                                       │
│  eval_run.py          blender --background --python <ref_script>             │
│                       classifies: pass / fail / error                         │
│                       writes: eval/results/run_<ts>/                          │
│        │                                              ← make eval-run         │
│        ▼                                                                       │
│  eval_hallucination.py  ast.parse → bpy.* refs → frozenset lookup            │
│                         classifies: clean / hallucinated                      │
│                         reads: introspected_chunks.json                       │
│                                                       ← make eval-hallucination│
│        ▼                                                                       │
│  eval_ragas.py        hybrid_search(Qdrant) + generate(Ollama) + ragas       │
│                       scores: context_recall, faithfulness, relevancy        │
│                       classifies: pass / retrieval_gap / generation_error    │
│                       writes: eval/results/ragas_<ts>/                       │
│                                                       ← make eval-ragas       │
│        ▼                                                                       │
│  eval_combine.py      merge latest run + ragas + inline hallucination check  │
│                       writes: eval/results/combined_<ts>.json                │
│                       all_checks_passed: bool                                 │
│                                                       ← make eval-all         │
│                                                                                │
└────────────────────────────────────────────────────────────────────────────────┘

┌─────────────────── make e2e — full-stack acceptance gate ─────────────────────┐
│                                                                                │
│  docker compose up -d → health poll → scripts/index.py                       │
│        │                                                                       │
│        └─ for each golden task:                                               │
│               POST /api/v1/agent/generate                                     │
│                   FastAPI → hybrid_search(Qdrant) → Ollama → MCP/Blender     │
│               check_script()          (hallucination check)                  │
│               run_task()              (headless Blender execution)            │
│               → SmokeQueryResult                                              │
│        │                                                                       │
│  write eval/results/e2e_<ts>.json                                            │
│  docker compose down --remove-orphans                                         │
│  exit non-zero if any status != "pass"                                        │
└────────────────────────────────────────────────────────────────────────────────┘
```

---

## New modules

| Module | Purpose |
|--------|---------|
| `scripts/validate_golden.py` | Schema validator for `eval/golden/*.yaml`; `collect_task_files` shared utility |
| `scripts/eval_run.py` | Executable script evaluator; headless Blender subprocess per task |
| `scripts/eval_hallucination.py` | AST-based `bpy.*` hallucination checker against symbol index |
| `scripts/eval_ragas.py` | ragas context recall / faithfulness / relevancy metrics |
| `scripts/eval_combine.py` | Merge latest run + ragas + hallucination into combined summary |
| `scripts/e2e.py` | Full-stack acceptance gate: docker-compose orchestration + smoke queries |
| `eval/golden/task_001–010.yaml` | Ten golden task definitions |
| `tests/unit/test_validate_golden.py` | Schema validator unit tests |
| `tests/unit/test_golden_tasks.py` | Golden task file integration checks |
| `tests/unit/test_eval_run.py` | Executable evaluator unit tests |
| `tests/unit/test_eval_hallucination.py` | Hallucination checker unit tests |
| `tests/unit/test_eval_ragas.py` | ragas pipeline unit tests |
| `tests/unit/test_eval_combine.py` | Combined summary unit tests |
| `tests/unit/test_e2e.py` | E2E orchestration unit tests (no services required) |
| `docs/eval/GOLDEN_SET.md` | Task file schema reference and how-to for adding new tasks |
| `docs/eval/RUNNING_EVALS.md` | Step-by-step guide for running the evaluation suite |
| `docs/eval/HALLUCINATION_CHECK.md` | What the check covers, its limits, and how to rebuild the index |
| `docs/eval/RAGAS_METRICS.md` | Metric interpretation and diagnostic split guide |
| `docs/eval/E2E.md` | What `make e2e` covers, smoke query list, and how to add queries |
| `docs/eval/ARCHITECTURE.md` | Evaluation pipeline overview and component relationships |

---

## Result storage

```
eval/
  golden/          task definitions (git-tracked)
  results/         eval run outputs (gitignored by default)
    run_YYYYMMDD_HHMMSS/
      task_001.json … task_010.json
      summary.json
    ragas_YYYYMMDD_HHMMSS/
      task_001.json … task_010.json
      summary.json
    combined_YYYYMMDD_HHMMSS.json
    e2e_YYYYMMDD_HHMMSS.json
```

`eval/results/.gitignore` (`*\n!.gitignore`) is written by the first script that creates the
directory, ensuring run outputs are never accidentally committed.

---

## Key invariants

| Invariant | Consequence of violation |
|-----------|-------------------------|
| `reference_script` prints `GOLDEN_OK` before `sys.exit(0)` | `eval_run.py` classifies the run as `error` even if all assertions passed, because `GOLDEN_OK` is the unambiguous pass signal |
| `bpy.data` and `bpy.context` are excluded from hallucination checks | These are runtime attribute bags; the introspector does not enumerate their members, so checking them would produce false positives |
| `introspected_chunks.json` built before running `make eval-hallucination` or `make e2e` | `IndexNotBuiltError` is raised with an actionable message; the checker never silently skips symbols |
| `ragas>=0.2.6,<0.3.0` pinned | The `SingleTurnSample` / `evaluate()` API shape used in `eval_ragas.py` changed incompatibly in ragas 0.3.x |
| `docker compose down --remove-orphans` runs in `e2e.py`'s `finally` block | A second `make e2e` run always starts clean; no leftover containers or index state |
| `ChatOllama` constructed per-request in `run_graph_loop` (inherited from Phase 4) | Shared instances maintain HTTP connection state that becomes invalid across requests |
