"""Unit tests for scripts/parity_test.py — pure logic, no services."""

from __future__ import annotations

import dataclasses

import pytest

from scripts.parity_test import EndpointResult, ParityDiff, compare_results, log_diff


def make_result(**overrides: object) -> EndpointResult:
    base = EndpointResult(
        endpoint="/api/v1/agent/run",
        status_code=200,
        answer="done",
        iteration_limit_reached=False,
        total_iterations=2,
        tool_sequence=["execute_bpy", "execute_bpy"],
        error_detail=None,
    )
    return dataclasses.replace(base, **overrides)


def test_compare_results_identical_returns_empty_list() -> None:
    p3 = make_result()
    p4 = make_result()
    assert compare_results(p3, p4) == []


def test_compare_results_different_status_code() -> None:
    p3 = make_result(status_code=200)
    p4 = make_result(status_code=503)
    diffs = compare_results(p3, p4)
    assert len(diffs) == 1
    assert diffs[0].field == "status_code"
    assert diffs[0].p3_value == 200
    assert diffs[0].p4_value == 503


def test_compare_results_different_iteration_limit_reached() -> None:
    p3 = make_result(iteration_limit_reached=False)
    p4 = make_result(iteration_limit_reached=True)
    diffs = compare_results(p3, p4)
    assert len(diffs) == 1
    assert diffs[0].field == "iteration_limit_reached"


def test_compare_results_different_total_iterations() -> None:
    p3 = make_result(total_iterations=2)
    p4 = make_result(total_iterations=5)
    diffs = compare_results(p3, p4)
    assert len(diffs) == 1
    assert diffs[0].field == "total_iterations"


def test_compare_results_different_tool_sequence() -> None:
    p3 = make_result(tool_sequence=["execute_bpy"])
    p4 = make_result(tool_sequence=["introspect_api", "execute_bpy"])
    diffs = compare_results(p3, p4)
    assert len(diffs) == 1
    assert diffs[0].field == "tool_sequence"


def test_compare_results_multiple_diffs() -> None:
    p3 = make_result(total_iterations=1, tool_sequence=["a"])
    p4 = make_result(total_iterations=3, tool_sequence=["a", "b"])
    assert len(compare_results(p3, p4)) == 2


def test_log_diff_parity_ok_prints_message(capsys: pytest.CaptureFixture[str]) -> None:
    log_diff([])
    captured = capsys.readouterr()
    assert "PARITY OK" in captured.out


def test_log_diff_differences_prints_all_fields(
    capsys: pytest.CaptureFixture[str],
) -> None:
    log_diff(
        [
            ParityDiff("total_iterations", 1, 3),
            ParityDiff("tool_sequence", ["a"], ["a", "b"]),
        ]
    )
    captured = capsys.readouterr()
    assert "total_iterations" in captured.out
    assert "tool_sequence" in captured.out
    assert "PARITY DIFF" in captured.out
