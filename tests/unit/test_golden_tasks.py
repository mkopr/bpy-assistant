"""Structural tests for the actual eval/golden/ task files.

These are the living contract that the golden set meets the US-42 acceptance criteria.
No running services or Blender required.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts.eval_hallucination import check_script, load_symbol_index
from scripts.validate_golden import collect_task_files, validate_task_file

GOLDEN_DIR = Path(__file__).parent.parent.parent / "eval" / "golden"


def _load_all_tasks() -> list[dict[str, Any]]:
    tasks: list[dict[str, Any]] = []
    for path in collect_task_files(GOLDEN_DIR):
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                tasks.append(data)
        except Exception:
            pass
    return tasks


def test_golden_dir_exists() -> None:
    assert GOLDEN_DIR.exists()
    assert GOLDEN_DIR.is_dir()


def test_minimum_ten_tasks() -> None:
    tasks = collect_task_files(GOLDEN_DIR)
    assert len(tasks) >= 10, f"Expected >= 10 tasks, found {len(tasks)}"


def test_all_tasks_pass_validation() -> None:
    for path in collect_task_files(GOLDEN_DIR):
        errors = validate_task_file(path)
        assert errors == [], f"{path.name}: {errors}"


def test_difficulty_distribution_covers_all_three_levels() -> None:
    tasks = _load_all_tasks()
    difficulties = {t.get("difficulty") for t in tasks}
    assert "simple" in difficulties
    assert "medium" in difficulties
    assert "complex" in difficulties


def test_no_duplicate_task_ids() -> None:
    tasks = _load_all_tasks()
    ids = [t["id"] for t in tasks if "id" in t]
    assert len(ids) == len(set(ids)), "Duplicate task IDs found"


def test_blender_version_consistent_across_all_tasks() -> None:
    tasks = _load_all_tasks()
    versions = {t.get("blender_version") for t in tasks if "blender_version" in t}
    assert len(versions) == 1, (
        f"Multiple Blender versions in golden set: {versions}. Pin to one version."
    )


def test_each_task_has_at_least_one_assertion() -> None:
    tasks = _load_all_tasks()
    for task in tasks:
        assertions = task.get("assertions", [])
        assert isinstance(assertions, list) and len(assertions) >= 1, (
            f"Task {task.get('id')} has no assertions"
        )


def test_each_task_reference_script_contains_golden_ok() -> None:
    tasks = _load_all_tasks()
    for task in tasks:
        script = task.get("reference_script", "")
        assert isinstance(script, str) and "GOLDEN_OK" in script, (
            f"Task {task.get('id')} reference_script missing GOLDEN_OK"
        )


def test_each_task_reference_script_contains_sys_exit() -> None:
    tasks = _load_all_tasks()
    for task in tasks:
        script = task.get("reference_script", "")
        assert isinstance(script, str) and "sys.exit(0)" in script, (
            f"Task {task.get('id')} reference_script missing sys.exit(0)"
        )


_INDEX_FILE = Path(__file__).parent.parent.parent / "introspected_chunks.json"


@pytest.mark.skipif(
    not _INDEX_FILE.exists(),
    reason="introspected_chunks.json not built; run make introspect",
)
def test_golden_scripts_produce_zero_hallucinations() -> None:
    symbol_index = load_symbol_index(_INDEX_FILE)
    task_paths = collect_task_files(GOLDEN_DIR)
    all_hallucinations: list[str] = []
    for path in task_paths:
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(data, dict):
            continue
        task_id = str(data.get("id", path.stem))
        source = data.get("reference_script", "")
        if not isinstance(source, str):
            continue
        verdict = check_script(task_id, source, symbol_index)
        for h in verdict.hallucinations:
            all_hallucinations.append(f"{h.task_id} line {h.line}: {h.symbol}")
    assert len(all_hallucinations) == 0, (
        "Hallucinated symbols found in golden scripts:\n"
        + "\n".join(f"  {entry}" for entry in all_hallucinations)
    )
