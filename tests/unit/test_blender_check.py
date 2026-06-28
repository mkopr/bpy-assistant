from __future__ import annotations

import subprocess
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from scripts.blender_check import _resolve, main


def test_resolve_returns_path_from_blender_bin_env_when_file_exists(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dummy = tmp_path / "blender"
    dummy.touch()
    monkeypatch.setenv("BLENDER_BIN", str(dummy))
    result = _resolve()
    assert result == dummy


def test_resolve_returns_none_when_blender_bin_env_points_to_missing_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BLENDER_BIN", str(tmp_path / "nonexistent"))
    result = _resolve()
    assert result is None


def test_resolve_falls_back_to_which_when_env_not_set(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("BLENDER_BIN", raising=False)
    with (
        patch("scripts.blender_check.shutil.which", return_value="/usr/bin/blender"),
        patch("scripts.blender_check.Path.exists", return_value=True),
    ):
        result = _resolve()
    assert result == Path("/usr/bin/blender")


def test_resolve_returns_none_when_not_found_anywhere(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("BLENDER_BIN", raising=False)
    with (
        patch("scripts.blender_check.shutil.which", return_value=None),
        patch("scripts.blender_check.Path.exists", return_value=False),
    ):
        result = _resolve()
    assert result is None


def test_main_exits_nonzero_when_blender_not_found() -> None:
    with patch("scripts.blender_check._resolve", return_value=None):
        with pytest.raises(SystemExit) as exc_info:
            main()
    assert exc_info.value.code != 0


def test_main_prints_version_line_and_exits_zero_on_success(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    dummy = tmp_path / "blender"
    dummy.touch()
    mock_proc = MagicMock()
    mock_proc.returncode = 0
    mock_proc.stdout = "Blender 5.1.0 (hash)\n"
    mock_proc.stderr = ""
    with (
        patch("scripts.blender_check._resolve", return_value=dummy),
        patch("scripts.blender_check.subprocess.run", return_value=mock_proc),
    ):
        main()
    assert "5.1.0" in capsys.readouterr().out


def test_main_exits_nonzero_when_blender_process_fails(tmp_path: Path) -> None:
    dummy = tmp_path / "blender"
    dummy.touch()
    mock_proc = MagicMock()
    mock_proc.returncode = 1
    mock_proc.stdout = ""
    mock_proc.stderr = "crash"
    with (
        patch("scripts.blender_check._resolve", return_value=dummy),
        patch("scripts.blender_check.subprocess.run", return_value=mock_proc),
    ):
        with pytest.raises(SystemExit) as exc_info:
            main()
    assert exc_info.value.code != 0


def test_main_exits_nonzero_on_timeout(tmp_path: Path) -> None:
    dummy = tmp_path / "blender"
    dummy.touch()
    with (
        patch("scripts.blender_check._resolve", return_value=dummy),
        patch(
            "scripts.blender_check.subprocess.run",
            side_effect=subprocess.TimeoutExpired("blender", 10),
        ),
    ):
        with pytest.raises(SystemExit) as exc_info:
            main()
    assert exc_info.value.code != 0


def test_main_exits_nonzero_on_file_not_found(tmp_path: Path) -> None:
    dummy = tmp_path / "blender"
    dummy.touch()
    with (
        patch("scripts.blender_check._resolve", return_value=dummy),
        patch(
            "scripts.blender_check.subprocess.run",
            side_effect=FileNotFoundError(),
        ),
    ):
        with pytest.raises(SystemExit) as exc_info:
            main()
    assert exc_info.value.code != 0
