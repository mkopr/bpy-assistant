"""Unit tests for scripts/e2e.py — no Docker, no Blender, no network required."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import httpx
import pytest
import yaml

from scripts.e2e import (
    SmokeQueryResult,
    _build_e2e_summary,
    _call_generate,
    _load_smoke_queries,
    _print_failure_summary,
    _run_smoke_query,
)
from scripts.eval_hallucination import HallucinatedSymbol, ScriptVerdict
from scripts.eval_run import TaskResult


def _make_smoke_result(
    status: str = "pass",
    failure_stage: str | None = None,
    failure_detail: str | None = None,
) -> SmokeQueryResult:
    return SmokeQueryResult(
        task_id="task_001",
        title="Add cube",
        query="1. Add cube.",
        status=status,  # type: ignore[arg-type]
        failure_stage=failure_stage,
        failure_detail=failure_detail,
        blender_status="pass" if status == "pass" else "error",  # type: ignore[arg-type]
        hallucination_count=0,
        generated_script_len=42,
        blender_output_len=100,
    )


def _make_task_data(task_id: str = "task_001") -> dict[str, Any]:
    return {
        "id": task_id,
        "title": "Add cube",
        "difficulty": "simple",
        "blender_version": "4.2",
        "steps": ["1. Add cube."],
        "assertions": [],
        "reference_script": "import bpy\nprint('GOLDEN_OK')\n",
    }


_PASS_RESPONSE: dict[str, Any] = {
    "script": "import bpy\nprint('GOLDEN_OK')\n",
    "blender_output": "GOLDEN_OK",
    "winning_iteration": 1,
    "last_error": None,
    "iterations": [],
    "iteration_limit_reached": False,
    "total_iterations": 1,
}

_CLEAN_VERDICT = ScriptVerdict(task_id="task_001", status="clean", hallucinations=())

_PASS_TASK_RESULT = TaskResult(
    task_id="task_001",
    title="Add cube",
    difficulty="simple",
    status="pass",
    duration_ms=100.0,
    exit_code=0,
    stdout="GOLDEN_OK",
    stderr="",
    exception_message=None,
    assertions=[],
)


# ---------------------------------------------------------------------------
# _build_e2e_summary
# ---------------------------------------------------------------------------


def test__build_e2e_summary_all_pass() -> None:
    results = [_make_smoke_result("pass") for _ in range(5)]
    summary = _build_e2e_summary(results, "20260101_120000")
    assert summary["pass_rate"] == 1.0
    assert summary["passed"] == 5
    assert summary["failed"] == 0
    assert summary["errors"] == 0


def test__build_e2e_summary_mixed() -> None:
    results = [_make_smoke_result("pass") for _ in range(3)] + [
        _make_smoke_result("fail", "blender") for _ in range(2)
    ]
    summary = _build_e2e_summary(results, "20260101_120000")
    assert summary["pass_rate"] == pytest.approx(0.6)
    assert summary["passed"] == 3
    assert summary["failed"] == 2


def test__build_e2e_summary_has_required_keys() -> None:
    summary = _build_e2e_summary([_make_smoke_result("pass")], "20260101_120000")
    for key in (
        "run_timestamp",
        "total",
        "passed",
        "failed",
        "errors",
        "pass_rate",
        "failure_stages",
        "tasks",
    ):
        assert key in summary, f"Missing key: {key}"


def test__build_e2e_summary_failure_stages_counts() -> None:
    results = [
        _make_smoke_result("fail", "blender"),
        _make_smoke_result("fail", "hallucination"),
        _make_smoke_result("pass"),
    ]
    summary = _build_e2e_summary(results, "20260101_120000")
    assert summary["failure_stages"]["blender"] == 1
    assert summary["failure_stages"]["hallucination"] == 1


def test__build_e2e_summary_tasks_list_length() -> None:
    results = [_make_smoke_result("pass") for _ in range(7)]
    summary = _build_e2e_summary(results, "20260101_120000")
    assert len(summary["tasks"]) == 7


# ---------------------------------------------------------------------------
# _load_smoke_queries
# ---------------------------------------------------------------------------


def test__load_smoke_queries_returns_task_list(tmp_path: Path) -> None:
    task_data = {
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
        "reference_script": "import bpy\nprint('GOLDEN_OK')\n",
    }
    (tmp_path / "task_001.yaml").write_text(yaml.dump(task_data), encoding="utf-8")
    result = _load_smoke_queries(tmp_path)
    assert len(result) == 1
    assert result[0]["id"] == "task_001"


def test__load_smoke_queries_raises_if_dir_missing(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError):
        _load_smoke_queries(tmp_path / "nonexistent")


def test__load_smoke_queries_raises_if_no_yaml_files(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError):
        _load_smoke_queries(tmp_path)


# ---------------------------------------------------------------------------
# _call_generate
# ---------------------------------------------------------------------------


def test__call_generate_returns_dict_on_200() -> None:
    mock_client = MagicMock()
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = dict(_PASS_RESPONSE)
    mock_client.post.return_value = mock_resp
    result = _call_generate("add cube", "4.2", mock_client)
    assert "script" in result


def test__call_generate_raises_on_http_error() -> None:
    mock_client = MagicMock()
    mock_resp = MagicMock()
    mock_resp.status_code = 503
    mock_resp.text = "Service Unavailable"
    mock_client.post.return_value = mock_resp
    with pytest.raises(RuntimeError):
        _call_generate("add cube", "4.2", mock_client)


def test__call_generate_raises_on_timeout() -> None:
    mock_client = MagicMock()
    mock_client.post.side_effect = httpx.TimeoutException("timeout")
    with pytest.raises(RuntimeError) as exc_info:
        _call_generate("add cube", "4.2", mock_client)
    assert "timed out" in str(exc_info.value)


# ---------------------------------------------------------------------------
# _run_smoke_query
# ---------------------------------------------------------------------------


def test__run_smoke_query_pass(tmp_path: Path) -> None:
    mock_client = MagicMock()
    with (
        patch("scripts.e2e._call_generate", return_value=_PASS_RESPONSE),
        patch("scripts.e2e.check_script", return_value=_CLEAN_VERDICT),
        patch("scripts.e2e.run_task", return_value=_PASS_TASK_RESULT),
    ):
        result = _run_smoke_query(
            _make_task_data(),
            mock_client,
            frozenset(["bpy.ops.mesh.primitive_cube_add"]),
            tmp_path / "blender",
        )
    assert result.status == "pass"
    assert result.failure_stage is None


def test__run_smoke_query_generate_failure(tmp_path: Path) -> None:
    mock_client = MagicMock()
    with patch(
        "scripts.e2e._call_generate",
        side_effect=RuntimeError("generate timed out"),
    ):
        result = _run_smoke_query(
            _make_task_data(),
            mock_client,
            frozenset(),
            tmp_path / "blender",
        )
    assert result.status == "error"
    assert result.failure_stage == "generate"


def test__run_smoke_query_empty_script(tmp_path: Path) -> None:
    mock_client = MagicMock()
    with patch(
        "scripts.e2e._call_generate",
        return_value={"script": None, "blender_output": ""},
    ):
        result = _run_smoke_query(
            _make_task_data(),
            mock_client,
            frozenset(),
            tmp_path / "blender",
        )
    assert result.status == "error"
    assert result.failure_stage == "generate"
    assert result.failure_detail is not None
    assert "empty script" in result.failure_detail


def test__run_smoke_query_hallucination_failure(tmp_path: Path) -> None:
    mock_client = MagicMock()
    hallucinated_verdict = ScriptVerdict(
        task_id="task_001",
        status="hallucinated",
        hallucinations=(
            HallucinatedSymbol(
                symbol="bpy.ops.fake.thing", line=12, task_id="task_001"
            ),
        ),
    )
    with (
        patch("scripts.e2e._call_generate", return_value=_PASS_RESPONSE),
        patch("scripts.e2e.check_script", return_value=hallucinated_verdict),
        patch("scripts.e2e.run_task", return_value=_PASS_TASK_RESULT),
    ):
        result = _run_smoke_query(
            _make_task_data(),
            mock_client,
            frozenset(),
            tmp_path / "blender",
        )
    assert result.status == "fail"
    assert result.failure_stage == "hallucination"


def test__run_smoke_query_blender_failure(tmp_path: Path) -> None:
    mock_client = MagicMock()
    blender_error = TaskResult(
        task_id="task_001",
        title="Add cube",
        difficulty="simple",
        status="error",
        duration_ms=100.0,
        exit_code=1,
        stdout="",
        stderr="SyntaxError: invalid syntax",
        exception_message="SyntaxError: invalid syntax",
        assertions=[],
    )
    with (
        patch("scripts.e2e._call_generate", return_value=_PASS_RESPONSE),
        patch("scripts.e2e.check_script", return_value=_CLEAN_VERDICT),
        patch("scripts.e2e.run_task", return_value=blender_error),
    ):
        result = _run_smoke_query(
            _make_task_data(),
            mock_client,
            frozenset(),
            tmp_path / "blender",
        )
    assert result.status == "fail"
    assert result.failure_stage == "blender"


# ---------------------------------------------------------------------------
# _print_failure_summary
# ---------------------------------------------------------------------------


def test__print_failure_summary_no_output_on_all_pass(
    capsys: pytest.CaptureFixture[str],
) -> None:
    _print_failure_summary([])
    assert capsys.readouterr().out == ""


def test__print_failure_summary_prints_failed_tasks(
    capsys: pytest.CaptureFixture[str],
) -> None:
    results = [_make_smoke_result("fail", "blender", "blender execution failed")]
    _print_failure_summary(results)
    out = capsys.readouterr().out
    assert "task_001" in out
    assert "blender" in out
