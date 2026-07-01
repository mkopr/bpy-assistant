# Phase 5 — Design Decisions

This document records the architectural and implementation choices made in Phase 5. Each
decision is followed by its alternatives and the concrete reason it was chosen.

Achievement summary is in [PHASE5_ACHIEVEMENT.md](PHASE5_ACHIEVEMENT.md).

---

## 1. GOLDEN_OK sentinel for pass detection

**Decision**: the reference script must print the literal string `GOLDEN_OK` to stdout as the
penultimate statement. The evaluator checks for this string in combined stdout+stderr to classify
a run as `pass`.

**Alternative**: rely solely on exit code 0.

**Reason**: `blender --background` exits 0 even when a Python script raises an unhandled
exception. The exception traceback appears in stderr, but the process exit code is always 0
unless Blender itself crashes. Relying on exit code 0 alone would misclassify every
Python-level error as a pass. The `GOLDEN_OK` sentinel is an explicit, process-produced signal
that execution reached the assertion, the assertion passed, and the script completed normally.

`AssertionError` anywhere in combined output is treated as `fail` (assertion ran, condition was
false); anything else without `GOLDEN_OK` is `error` (the script did not complete normally).

---

## 2. Tasks as self-contained YAML (steps + assertions + reference_script colocated)

**Decision**: all task data — step list, assertions, bpy symbols, and the reference script — are
stored together in one YAML file per task.

**Alternative**: separate the reference scripts into a `scripts/` sub-directory alongside the
YAML metadata files.

**Reason**: colocating all task data in a single file makes the task self-describing and
independently executable. A reader opening `task_008_add_material.yaml` can read the steps,
understand the assertion, and copy-paste the reference script into Blender without consulting any
other file. The `validate_golden.py` validator operates on one file at a time — no cross-file
references to track. The eval runner (`eval_run.py`) loads the YAML, extracts
`reference_script`, and writes it to a temp file: a single parse operation with no I/O beyond
the YAML file itself.

---

## 3. AST-based static hallucination check (no Blender process)

**Decision**: the hallucination checker (`eval_hallucination.py`) uses Python's `ast` module to
extract `bpy.*` references statically. No Blender process is launched; `introspected_chunks.json`
is the sole source of truth.

**Alternative**: execute the script in headless Blender with a monkey-patched `bpy` that records
attribute accesses at runtime.

**Reason**: the static approach runs in under five seconds for the entire golden set regardless
of Blender availability. It can be run in CI without a Blender binary, as a pre-flight check
before any execution step. The runtime monkey-patching alternative would require Blender,
introduce execution dependencies (a valid scene, operator context), and conflate execution errors
with hallucination errors.

The trade-off: the static check catches name errors but not semantic misuse. A symbol that
exists in the index but is called with wrong argument types, in the wrong operator context, or
on the wrong data type passes the hallucination check but may fail `eval-run`. This is
intentional and documented in `docs/eval/HALLUCINATION_CHECK.md`. The two checks are
complementary: hallucination checks symbol existence; `eval-run` checks runtime correctness.

**`bpy.data` and `bpy.context` excluded**: these are runtime attribute bags whose members are
populated by the running Blender instance. The introspector does not enumerate them
comprehensively; including them in the checked namespaces would produce false positives on every
task that reads or modifies scene data.

---

## 4. Direct `hybrid_search` call in `eval_ragas.py` (bypassing FastAPI)

**Decision**: `eval_ragas.py` imports `app.retrieval.service.hybrid_search` and calls it
directly with a `qdrant_client.AsyncQdrantClient` and an `httpx.AsyncClient`, bypassing the
FastAPI application layer entirely.

**Alternative**: make HTTP requests to `POST /api/v1/search` on the running FastAPI service.

**Reason**: the same pattern was established in Phase 2 (`scripts/benchmark_retrieval.py`) and
confirmed in Phase 2 design decisions. Calling the service function directly avoids the HTTP
stack overhead, removes the dependency on a running FastAPI process (only Qdrant and Ollama are
required), and gives the script full control over the client lifetimes and timeouts. The
`QDRANT_URL` and `OLLAMA_BASE_URL` env vars are read directly, matching the pattern established
by the benchmark scripts.

---

## 5. ragas 0.2.x with LangGraph 0.3+ VertexAI stub

**Decision**: `ragas>=0.2.6,<0.3.0` is pinned. At import time, `eval_ragas.py` injects a
lightweight stub module for `langchain_community.chat_models.vertexai` before importing ragas.

**Alternative**: upgrade to ragas 0.3.x which no longer has the VertexAI import.

**Reason**: ragas 0.3.x changed the `SingleTurnSample` / `evaluate()` API incompatibly.
Updating would require rewriting the evaluation loop. The VertexAI stub is a two-line shim that
allows ragas 0.2.x to import cleanly in an environment without Google Cloud dependencies. The
stub is injected in-process (not installed as a package), has no effect outside `eval_ragas.py`,
and is clearly documented in the code comment. Pinning to `<0.3.0` prevents a silent API
breakage on `uv sync`; the minor pin will be revisited when the ragas 0.3.x migration is
scheduled.

---

## 6. Evaluation scripts as standalone Python scripts under `scripts/`

**Decision**: all Phase 5 evaluation entry points are standalone Python scripts callable via
`uv run python scripts/<name>.py`, wired to `make` targets, not FastAPI endpoints or importable
package modules.

**Alternative**: expose evaluation as FastAPI endpoints or a dedicated evaluation package.

**Reason**: evaluation is offline tooling, not part of the request path. Making it FastAPI
endpoints would require the API service to be running and would conflate evaluation with serving.
The `scripts/` pattern (established in Phases 0–4 for corpus pipeline, ingestion benchmarks, and
parity tests) allows scripts to be invoked independently or in sequence from `make` targets
without a running server. Scripts can be imported by unit tests without any service dependencies.

---

## 7. e2e.py reuses `eval_hallucination.check_script` and `eval_run.run_task` directly

**Decision**: `scripts/e2e.py` imports `check_script` and `load_symbol_index` from
`eval_hallucination.py`, and `run_task` and `resolve_blender` from `eval_run.py`, rather than
re-implementing the same logic.

**Alternative**: `e2e.py` re-implements hallucination checking and Blender execution inline.

**Reason**: the Phase 5 scripts were designed to be importable as modules — `collect_task_files`
in `validate_golden.py` is already shared by four other scripts. Having `e2e.py` import the
verified checker and runner functions ensures: (a) the same classification logic (`GOLDEN_OK`,
`AssertionError`, timeout handling) is used in both standalone eval and full-stack validation,
(b) a bug fix in `eval_run.py` is automatically inherited by `e2e.py`, and (c) unit tests for
`check_script` and `run_task` cover the code paths exercised by `e2e.py` without requiring
service mocks.

---

## 8. WSL2-aware Blender path translation

**Decision**: `eval_run.py` (and by extension `e2e.py` via `run_task`) uses `wslpath -w` to
convert the temp file path to a UNC path when the Blender binary path starts with `/mnt/`.

**Alternative**: require users on WSL2 to always use a Linux-native Blender binary.

**Reason**: on WSL2, Windows-native Blender (installed to `C:\Program Files\Blender`) is
accessed from Linux as `/mnt/c/Program Files/Blender/blender.exe`. That process runs in the
Windows host context and cannot open Linux `/tmp` paths directly. `wslpath -w` translates
`/tmp/tmpXXX.py` to `\\wsl.localhost\Ubuntu\tmp\tmpXXX.py` — a UNC path that Windows can read
via the WSL virtual filesystem. The check is a simple path prefix test (`startswith("/mnt/")`),
adds no latency for native Linux paths, and is isolated to the path-construction helper
`_script_path_for_blender`.

---

## 9. Per-task timeout to prevent hung scripts

**Decision**: `eval_run.py` enforces a configurable per-task timeout (default 60 s) via
`subprocess.run(..., timeout=timeout)`. Timed-out tasks are classified as `error` with the
message `"Script execution timed out after N seconds"`.

**Alternative**: run all tasks without a timeout and accept that a single hung script can block
the full suite indefinitely.

**Reason**: headless Blender scripts can hang waiting for operator context (e.g.,
`bpy.ops.object.mode_set` with no active context) or in an infinite loop. Without a timeout,
one broken task makes `make eval-run` unusable. The 60 s default is generous for any script that
performs only data manipulation (the simple/medium tasks typically finish in under 5 s); it can
be overridden with `--timeout` for complex modifier pipelines that take longer.

---

## 10. `eval/results` gitignored, `eval/golden` tracked

**Decision**: `eval/results/` is covered by a per-directory `.gitignore` (`*\n!.gitignore`)
written by the first script that creates the directory. `eval/golden/` is tracked in git.

**Alternative**: track all evaluation results in git.

**Reason**: evaluation results are timestamped run outputs, not source artifacts. Committing them
would pollute git history with large binary-adjacent JSON blobs on every `make eval-run`
invocation. The golden task set, by contrast, is the repeatable baseline — it must be versioned
to make `make eval-golden-check` reproducible. When a ragas or eval-run result is considered a
milestone, it can be committed explicitly (by removing from `.gitignore` or copying to a
permanent location) rather than having every run auto-committed.

---

## 11. Diagnostic split threshold at 0.5

**Decision**: in `eval_ragas.py` and `eval_combine.py`, a score below 0.5 is considered a
failure for the purposes of the `retrieval_gap` / `generation_error` diagnostic split.
The threshold is a configurable argument (`--threshold`, default 0.5).

**Alternative**: use a higher threshold (0.7 or 0.8) to match typical ragas benchmarks.

**Reason**: 0.5 is the most conservative threshold that separates clearly passing from clearly
failing without over-penalising the local `qwen2.5-coder:7b` judge, which is known to produce
lower raw scores than cloud-based judges. The purpose of the diagnostic split is not to enforce
a quality floor but to distinguish retrieval failures from generation failures — a relative
comparison that works at any threshold value. The `--threshold` flag makes the split
reconfigurable without code changes.

---

## 12. e2e health poll interval and teardown guarantee

**Decision**: `e2e.py` polls `GET /health` every 5 seconds up to a configurable timeout (default
300 s) for the Docker Compose stack to become healthy. Container teardown (`docker compose down
--remove-orphans`) runs in a `try/finally` block so it executes even when the smoke queries
raise an unexpected exception.

**Alternative**: use `docker compose up --wait` (Docker Compose v2.1+).

**Reason**: `docker compose up --wait` depends on the health check configuration in
`docker-compose.yml` being correct and on a sufficiently recent Docker Compose version. The
poll loop gives the script full control over the timeout, the polling interval, and the health
signal (the FastAPI `/health` endpoint). It also provides visible progress output (`[Ns]
waiting...`) that `--wait` does not. The `finally`-block teardown ensures the containers are
removed whether the run succeeded, failed due to an assertion, or crashed with an unhandled
exception — a property `--skip-teardown` can override for debugging without restructuring the
control flow.
