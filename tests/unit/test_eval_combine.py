"""Unit tests for scripts/eval_combine.py — pure function tests, no services."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from scripts.eval_combine import (
    build_combined_summary,
    find_latest_run_dir,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_eval_run_summary() -> dict[str, Any]:
    return {
        "run_timestamp": "20260101_120000",
        "total": 3,
        "passed": 3,
        "failed": 0,
        "errors": 0,
        "pass_rate": 1.0,
        "by_difficulty": {},
        "tasks": [],
    }


def _make_ragas_summary() -> dict[str, Any]:
    return {
        "run_timestamp": "20260101_120000",
        "total": 3,
        "mean_context_recall": 0.9,
        "mean_faithfulness": 0.85,
        "mean_response_relevancy": 0.8,
        "diagnostic_split": {
            "pass": 3,
            "retrieval_gap": 0,
            "generation_error": 0,
            "both_gaps": 0,
        },
        "tasks": [
            {
                "task_id": "task_001",
                "title": "A",
                "difficulty": "simple",
                "diagnostic": "pass",
                "context_recall": 0.9,
                "faithfulness": 0.85,
                "response_relevancy": 0.8,
                "retrieved_chunk_count": 3,
            },
            {
                "task_id": "task_002",
                "title": "B",
                "difficulty": "medium",
                "diagnostic": "pass",
                "context_recall": 0.9,
                "faithfulness": 0.85,
                "response_relevancy": 0.8,
                "retrieved_chunk_count": 3,
            },
            {
                "task_id": "task_003",
                "title": "C",
                "difficulty": "complex",
                "diagnostic": "pass",
                "context_recall": 0.9,
                "faithfulness": 0.85,
                "response_relevancy": 0.8,
                "retrieved_chunk_count": 3,
            },
        ],
    }


def _make_hallucination_result(clean: int = 3, total: int = 3) -> dict[str, Any]:
    return {
        "total": total,
        "clean": clean,
        "hallucinated_tasks": [] if clean == total else ["task_001"],
    }


# ---------------------------------------------------------------------------
# find_latest_run_dir
# ---------------------------------------------------------------------------


def test_find_latest_run_dir_returns_latest(tmp_path: Path) -> None:
    (tmp_path / "run_20260101_120000").mkdir()
    (tmp_path / "run_20260628_210000").mkdir()
    result = find_latest_run_dir(tmp_path, "run_")
    assert result is not None
    assert result.name == "run_20260628_210000"


def test_find_latest_run_dir_returns_none_when_empty(tmp_path: Path) -> None:
    result = find_latest_run_dir(tmp_path, "run_")
    assert result is None


def test_find_latest_run_dir_ignores_wrong_prefix(tmp_path: Path) -> None:
    (tmp_path / "ragas_20260628_120000").mkdir()
    (tmp_path / "run_20260628_210000").mkdir()
    result = find_latest_run_dir(tmp_path, "run_")
    assert result is not None
    assert result.name == "run_20260628_210000"


def test_find_latest_run_dir_ragas_prefix(tmp_path: Path) -> None:
    (tmp_path / "ragas_20260628_120000").mkdir()
    result = find_latest_run_dir(tmp_path, "ragas_")
    assert result is not None
    assert result.name == "ragas_20260628_120000"


# ---------------------------------------------------------------------------
# build_combined_summary
# ---------------------------------------------------------------------------


def test_build_combined_summary_structure() -> None:
    combined = build_combined_summary(
        _make_eval_run_summary(),
        _make_hallucination_result(),
        _make_ragas_summary(),
        "20260101_120000",
    )
    for key in (
        "combined_timestamp",
        "eval_run",
        "eval_hallucination",
        "eval_ragas",
        "all_checks_passed",
    ):
        assert key in combined, f"Missing key: {key}"


def test_build_combined_summary_all_pass_is_true() -> None:
    combined = build_combined_summary(
        _make_eval_run_summary(),
        _make_hallucination_result(),
        _make_ragas_summary(),
        "ts",
    )
    assert combined["all_checks_passed"] is True


def test_build_combined_summary_eval_run_none_is_false() -> None:
    combined = build_combined_summary(
        None,
        _make_hallucination_result(),
        _make_ragas_summary(),
        "ts",
    )
    assert combined["all_checks_passed"] is False


def test_build_combined_summary_ragas_none_is_false() -> None:
    combined = build_combined_summary(
        _make_eval_run_summary(),
        _make_hallucination_result(),
        None,
        "ts",
    )
    assert combined["all_checks_passed"] is False


def test_build_combined_summary_hallucination_failure_is_false() -> None:
    combined = build_combined_summary(
        _make_eval_run_summary(),
        _make_hallucination_result(clean=2, total=3),
        _make_ragas_summary(),
        "ts",
    )
    assert combined["all_checks_passed"] is False
