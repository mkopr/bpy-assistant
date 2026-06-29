"""Combine results from eval-run, eval-hallucination, and eval-ragas into one summary.

Reads the most recent ragas_<timestamp>/ and run_<timestamp>/ directories from
eval/results/. Runs the hallucination check inline against the current golden set
and introspected_chunks.json.
Writes eval/results/combined_<timestamp>.json.

Run via: uv run python scripts/eval_combine.py
Make target: called by make eval-all after the three checks.
"""

from __future__ import annotations

import datetime
import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.eval_hallucination import (  # noqa: E402
    IndexNotBuiltError,
    _load_task_script,
    check_script,
    load_symbol_index,
)
from scripts.validate_golden import collect_task_files  # noqa: E402


def find_latest_run_dir(results_dir: Path, prefix: str) -> Path | None:
    candidates = (
        [d for d in results_dir.iterdir() if d.is_dir() and d.name.startswith(prefix)]
        if results_dir.exists()
        else []
    )
    if not candidates:
        return None
    return max(candidates, key=lambda d: d.name)


def read_summary(run_dir: Path) -> dict[str, Any] | None:
    summary_path = run_dir / "summary.json"
    if not summary_path.exists():
        return None
    try:
        return json.loads(summary_path.read_text(encoding="utf-8"))  # type: ignore[no-any-return]
    except (json.JSONDecodeError, OSError):
        return None


def run_hallucination_check_inline(
    golden_dir: Path,
    index_file: Path,
) -> dict[str, Any]:
    try:
        symbol_index = load_symbol_index(index_file)
    except IndexNotBuiltError:
        return {
            "total": 0,
            "clean": 0,
            "hallucinated_tasks": [],
            "error": "index not built — run make introspect",
        }

    task_files = collect_task_files(golden_dir)
    total = 0
    clean = 0
    hallucinated_tasks: list[str] = []
    for yaml_path in task_files:
        try:
            task_id, source = _load_task_script(yaml_path)
        except ValueError:
            continue
        verdict = check_script(task_id, source, symbol_index)
        total += 1
        if verdict.status == "clean":
            clean += 1
        else:
            hallucinated_tasks.append(task_id)

    return {"total": total, "clean": clean, "hallucinated_tasks": hallucinated_tasks}


def build_combined_summary(
    eval_run: dict[str, Any] | None,
    eval_hallucination_result: dict[str, Any],
    eval_ragas: dict[str, Any] | None,
    combined_timestamp: str,
) -> dict[str, Any]:
    all_checks_passed = (
        eval_run is not None
        and eval_run.get("pass_rate") == 1.0
        and eval_hallucination_result.get("clean")
        == eval_hallucination_result.get("total")
        and eval_ragas is not None
        and all(t["diagnostic"] == "pass" for t in eval_ragas.get("tasks", []))
    )
    return {
        "combined_timestamp": combined_timestamp,
        "eval_run": eval_run,
        "eval_hallucination": eval_hallucination_result,
        "eval_ragas": eval_ragas,
        "all_checks_passed": all_checks_passed,
    }


def main() -> None:
    results_dir = Path("eval/results")
    golden_dir = Path("eval/golden")
    index_file = Path("introspected_chunks.json")

    eval_run_dir = find_latest_run_dir(results_dir, "run_")
    eval_run = read_summary(eval_run_dir) if eval_run_dir else None

    ragas_dir = find_latest_run_dir(results_dir, "ragas_")
    eval_ragas = read_summary(ragas_dir) if ragas_dir else None

    eval_hallucination_result = run_hallucination_check_inline(golden_dir, index_file)

    combined_timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    combined = build_combined_summary(
        eval_run, eval_hallucination_result, eval_ragas, combined_timestamp
    )

    output_path = results_dir / f"combined_{combined_timestamp}.json"
    output_path.write_text(json.dumps(combined, indent=2), encoding="utf-8")
    print(f"Combined summary written to {output_path}")
    if not combined["all_checks_passed"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
