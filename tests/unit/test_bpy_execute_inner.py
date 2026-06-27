"""Tests for scripts/_bpy_execute_inner.py.

bpy is not importable outside Blender, so we inject a mock into sys.modules
before importing the script. The autouse fixture applies to every test in this
module so the mock is always present.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest


@pytest.fixture(autouse=True)
def mock_bpy(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    bpy_mock = MagicMock()
    monkeypatch.setitem(sys.modules, "bpy", bpy_mock)
    return bpy_mock  # type: ignore[return-value]


def _run_inner(
    code: str,
    tmp_path: Path,
    bpy_mock: MagicMock,
    *,
    expect_save_called: bool = True,
) -> dict[str, str]:
    """Write code to a temp file, call main(), return parsed result JSON."""
    code_path = tmp_path / "code.py"
    blend_save = str(tmp_path / "session.blend")
    result_path = tmp_path / "result.json"

    code_path.write_text(code, encoding="utf-8")

    argv_backup = sys.argv[:]
    sys.argv = [
        "blender",
        "--background",
        "--",
        str(code_path),
        blend_save,
        str(result_path),
    ]
    try:
        import importlib
        import importlib.util

        spec = importlib.util.spec_from_file_location(
            "scripts._bpy_execute_inner",
            Path(__file__).resolve().parent.parent.parent
            / "scripts"
            / "_bpy_execute_inner.py",
        )
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)  # type: ignore[union-attr]
        mod.main()
    finally:
        sys.argv = argv_backup

    data: dict[str, str] = json.loads(result_path.read_text(encoding="utf-8"))
    return data


def test_inner_writes_success_status_to_result_file(
    tmp_path: Path, mock_bpy: MagicMock
) -> None:
    data = _run_inner("print('hello')", tmp_path, mock_bpy)
    assert data["status"] == "success"
    assert "hello" in data["output"]


def test_inner_writes_error_status_on_exception(
    tmp_path: Path, mock_bpy: MagicMock
) -> None:
    data = _run_inner("raise RuntimeError('boom')", tmp_path, mock_bpy)
    assert data["status"] == "error"
    assert "RuntimeError" in data["output"]


def test_inner_captures_stderr(tmp_path: Path, mock_bpy: MagicMock) -> None:
    data = _run_inner(
        "import sys; print('err_line', file=sys.stderr)", tmp_path, mock_bpy
    )
    assert "[stderr]" in data["output"]
    assert "err_line" in data["output"]


def test_inner_calls_save_as_mainfile(tmp_path: Path, mock_bpy: MagicMock) -> None:
    _run_inner("pass", tmp_path, mock_bpy)
    assert mock_bpy.ops.wm.save_as_mainfile.called
