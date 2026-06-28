"""Unit tests for scripts/eval_run.py — no services, no Blender binary required."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from scripts.eval_run import (
    TaskResult,
    build_summary,
    classify_result,
    resolve_blender,
    run_task,
    task_result_to_dict,
)


def _make_task_data() -> dict[str, Any]:
    return {
        "id": "task_001",
        "title": "Add cube",
        "difficulty": "simple",
        "blender_version": "4.2",
        "bpy_symbols": ["bpy.ops.mesh.primitive_cube_add"],
        "steps": ["1. Add cube."],
        "assertions": [
            {
                "step": 1,
                "description": "Cube exists",
                "expression": "len(bpy.data.objects) == 1",
            }
        ],
        "reference_script": "import bpy\nimport sys\nprint('GOLDEN_OK')\nsys.exit(0)\n",
    }


def _make_task_result(status: str = "pass") -> TaskResult:
    return TaskResult(
        task_id="task_001",
        title="Add cube",
        difficulty="simple",
        status=status,  # type: ignore[arg-type]
        duration_ms=123.0,
        exit_code=0 if status == "pass" else 1,
        stdout="GOLDEN_OK" if status == "pass" else "",
        stderr="",
        exception_message=None,
        assertions=[],
    )


# ---------------------------------------------------------------------------
# classify_result
# ---------------------------------------------------------------------------


def test_classify_result_pass() -> None:
    assert classify_result(0, "Blender 4.2\nGOLDEN_OK\n", "") == "pass"


def test_classify_result_pass_golden_ok_in_stderr() -> None:
    assert classify_result(0, "", "GOLDEN_OK") == "pass"


def test_classify_result_exit_zero_no_golden_ok() -> None:
    assert classify_result(0, "", "") == "error"


def test_classify_result_fail_assertion_in_stderr() -> None:
    # Blender exits 0 even on Python exception; AssertionError in output → fail
    assert classify_result(0, "", "AssertionError: Expected one Cube") == "fail"


def test_classify_result_fail_assertion_in_stdout() -> None:
    assert classify_result(0, "AssertionError", "") == "fail"


def test_classify_result_fail_assertion_nonzero_exit() -> None:
    # Also classified as fail when exit is non-zero with AssertionError
    assert classify_result(1, "", "AssertionError: condition false") == "fail"


def test_classify_result_error_syntax() -> None:
    assert classify_result(1, "", "SyntaxError: invalid syntax") == "error"


def test_classify_result_error_blender_crash() -> None:
    assert classify_result(1, "", "Segmentation fault") == "error"


def test_classify_result_timeout() -> None:
    assert classify_result(None, "", "") == "error"


# ---------------------------------------------------------------------------
# build_summary
# ---------------------------------------------------------------------------


def _results_n(statuses: list[str]) -> list[TaskResult]:
    return [_make_task_result(s) for s in statuses]


def test_build_summary_all_pass() -> None:
    results = _results_n(["pass"] * 10)
    summary = build_summary(results, "20260101_120000")
    assert summary["pass_rate"] == 1.0
    assert summary["passed"] == 10
    assert summary["failed"] == 0
    assert summary["errors"] == 0


def test_build_summary_all_fail() -> None:
    results = _results_n(["fail"] * 10)
    summary = build_summary(results, "20260101_120000")
    assert summary["pass_rate"] == 0.0
    assert summary["passed"] == 0
    assert summary["failed"] == 10


def test_build_summary_mixed() -> None:
    results = _results_n(["pass"] * 7 + ["fail"] * 2 + ["error"] * 1)
    summary = build_summary(results, "20260101_120000")
    assert summary["pass_rate"] == pytest.approx(0.7)
    assert summary["passed"] == 7
    assert summary["failed"] == 2
    assert summary["errors"] == 1


def test_build_summary_by_difficulty() -> None:
    results = [
        TaskResult("t1", "A", "simple", "pass", 10.0, 0, "GOLDEN_OK", "", None, []),
        TaskResult(
            "t2", "B", "simple", "fail", 10.0, 1, "", "AssertionError", None, []
        ),
        TaskResult("t3", "C", "medium", "pass", 10.0, 0, "GOLDEN_OK", "", None, []),
        TaskResult(
            "t4", "D", "complex", "error", 10.0, 1, "", "SyntaxError", "msg", []
        ),
    ]
    summary = build_summary(results, "20260101_120000")
    by_diff = summary["by_difficulty"]
    assert by_diff["simple"]["total"] == 2
    assert by_diff["simple"]["passed"] == 1
    assert by_diff["simple"]["failed"] == 1
    assert by_diff["medium"]["passed"] == 1
    assert by_diff["complex"]["errors"] == 1


def test_build_summary_run_timestamp_present() -> None:
    results = _results_n(["pass"])
    summary = build_summary(results, "20260628_153045")
    assert summary["run_timestamp"] == "20260628_153045"


def test_build_summary_task_list_length() -> None:
    results = _results_n(["pass"] * 5 + ["fail"] * 3)
    summary = build_summary(results, "20260101_120000")
    assert len(summary["tasks"]) == 8


# ---------------------------------------------------------------------------
# task_result_to_dict
# ---------------------------------------------------------------------------


def test_task_result_to_dict_has_required_keys() -> None:
    result = _make_task_result("pass")
    d = task_result_to_dict(result)
    for key in (
        "task_id",
        "status",
        "duration_ms",
        "exit_code",
        "stdout",
        "stderr",
        "exception_message",
        "assertions",
    ):
        assert key in d, f"Missing key: {key}"


# ---------------------------------------------------------------------------
# run_task
# ---------------------------------------------------------------------------


@patch("scripts.eval_run.subprocess.run")
def test_run_task_pass(mock_run: MagicMock, tmp_path: Path) -> None:
    mock_run.return_value = MagicMock(returncode=0, stdout="GOLDEN_OK\n", stderr="")
    result = run_task(_make_task_data(), tmp_path / "blender", 60)
    assert result.status == "pass"


@patch("scripts.eval_run.subprocess.run")
def test_run_task_fail(mock_run: MagicMock, tmp_path: Path) -> None:
    mock_run.return_value = MagicMock(
        returncode=1, stdout="", stderr="AssertionError: condition false"
    )
    result = run_task(_make_task_data(), tmp_path / "blender", 60)
    assert result.status == "fail"
    assert result.exception_message is not None


@patch("scripts.eval_run.subprocess.run")
def test_run_task_error(mock_run: MagicMock, tmp_path: Path) -> None:
    mock_run.return_value = MagicMock(
        returncode=1, stdout="", stderr="SyntaxError: unexpected token"
    )
    result = run_task(_make_task_data(), tmp_path / "blender", 60)
    assert result.status == "error"


@patch("scripts.eval_run.subprocess.run")
def test_run_task_timeout(mock_run: MagicMock, tmp_path: Path) -> None:
    mock_run.side_effect = subprocess.TimeoutExpired(cmd=["blender"], timeout=60)
    result = run_task(_make_task_data(), tmp_path / "blender", 60)
    assert result.status == "error"
    assert result.exception_message is not None
    assert "timed out" in result.exception_message


@patch("scripts.eval_run.subprocess.run")
def test_run_task_cleans_up_temp_file(mock_run: MagicMock, tmp_path: Path) -> None:
    import tempfile as tf

    mock_run.return_value = MagicMock(returncode=0, stdout="GOLDEN_OK", stderr="")
    captured: list[str] = []
    real_ntf = tf.NamedTemporaryFile

    def capturing_ntf(**kwargs: object) -> object:
        fh = real_ntf(**kwargs)
        captured.append(fh.name)
        return fh

    target = "scripts.eval_run.tempfile.NamedTemporaryFile"
    with patch(target, side_effect=capturing_ntf):
        run_task(_make_task_data(), tmp_path / "blender", 60)

    for name in captured:
        assert not Path(name).exists(), f"Temp file not cleaned up: {name}"


@patch("scripts.eval_run.subprocess.run")
def test_run_task_respects_timeout_argument(
    mock_run: MagicMock, tmp_path: Path
) -> None:
    mock_run.return_value = MagicMock(returncode=0, stdout="GOLDEN_OK", stderr="")
    run_task(_make_task_data(), tmp_path / "blender", 42)
    _, kwargs = mock_run.call_args
    assert kwargs.get("timeout") == 42


# ---------------------------------------------------------------------------
# resolve_blender
# ---------------------------------------------------------------------------


def test_resolve_blender_env_var_set(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fake_blender = tmp_path / "blender"
    fake_blender.write_text("#!/bin/sh\n")
    fake_blender.chmod(0o755)
    monkeypatch.setenv("BLENDER_BIN", str(fake_blender))
    assert resolve_blender() == fake_blender


def test_resolve_blender_returns_none_when_not_found(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("BLENDER_BIN", raising=False)
    with patch("scripts.eval_run.shutil.which", return_value=None):
        with patch("scripts.eval_run.Path.exists", return_value=False):
            result = resolve_blender()
    assert result is None
