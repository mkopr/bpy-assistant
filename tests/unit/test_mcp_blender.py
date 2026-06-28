from __future__ import annotations

import subprocess
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from app.core.config import Settings
from app.mcp.blender import (
    ExecutionResult,
    _resolve_blender,
    _run_blender_sync,
    _run_get_scene_state_sync,
    _run_introspect_api_sync,
    check_blender,
    run_get_scene_state,
    run_in_blender,
    run_introspect_api,
)
from scripts.inventory import BLENDER_VERSION


def _make_settings(
    blender_bin: str = "",
    mcp_output_limit: int = 2000,
) -> Settings:
    s = MagicMock(spec=Settings)
    s.blender_bin = blender_bin
    s.mcp_output_limit = mcp_output_limit
    return s  # type: ignore[return-value]


# ---------------------------------------------------------------------------
# check_blender
# ---------------------------------------------------------------------------


def test_check_blender_returns_false_when_binary_not_found() -> None:
    with patch("app.mcp.blender._resolve_blender", return_value=None):
        reachable, message = check_blender(_make_settings())
    assert reachable is False
    assert "not found" in message.lower()


def test_check_blender_returns_true_with_version_line_when_blender_exits_zero(
    tmp_path: Path,
) -> None:
    dummy = tmp_path / "blender"
    dummy.touch()
    mock_proc = MagicMock()
    mock_proc.returncode = 0
    mock_proc.stdout = "Blender 5.1.0 (hash)\n"
    mock_proc.stderr = ""
    with (
        patch("app.mcp.blender._resolve_blender", return_value=dummy),
        patch("app.mcp.blender.subprocess.run", return_value=mock_proc),
    ):
        reachable, message = check_blender(_make_settings())
    assert reachable is True
    assert "5.1.0" in message


def test_check_blender_returns_false_on_nonzero_exit_code(tmp_path: Path) -> None:
    dummy = tmp_path / "blender"
    dummy.touch()
    mock_proc = MagicMock()
    mock_proc.returncode = 1
    mock_proc.stdout = ""
    mock_proc.stderr = "crash"
    with (
        patch("app.mcp.blender._resolve_blender", return_value=dummy),
        patch("app.mcp.blender.subprocess.run", return_value=mock_proc),
    ):
        reachable, message = check_blender(_make_settings())
    assert reachable is False
    assert "failed" in message.lower() or "crash" in message.lower()


def test_check_blender_returns_false_on_timeout(tmp_path: Path) -> None:
    dummy = tmp_path / "blender"
    dummy.touch()
    with (
        patch("app.mcp.blender._resolve_blender", return_value=dummy),
        patch(
            "app.mcp.blender.subprocess.run",
            side_effect=subprocess.TimeoutExpired("blender", 10),
        ),
    ):
        reachable, message = check_blender(_make_settings())
    assert reachable is False
    assert "timed out" in message.lower()


def test_check_blender_returns_false_on_unexpected_exception(tmp_path: Path) -> None:
    dummy = tmp_path / "blender"
    dummy.touch()
    with (
        patch("app.mcp.blender._resolve_blender", return_value=dummy),
        patch(
            "app.mcp.blender.subprocess.run",
            side_effect=RuntimeError("unexpected"),
        ),
    ):
        reachable, message = check_blender(_make_settings())
    assert reachable is False
    assert "error" in message.lower()


def test_check_blender_uses_first_stdout_line_as_version(tmp_path: Path) -> None:
    dummy = tmp_path / "blender"
    dummy.touch()
    mock_proc = MagicMock()
    mock_proc.returncode = 0
    mock_proc.stdout = "Blender 5.1.0 (abc)\nBuild date: 2025-01-01\n"
    mock_proc.stderr = ""
    with (
        patch("app.mcp.blender._resolve_blender", return_value=dummy),
        patch("app.mcp.blender.subprocess.run", return_value=mock_proc),
    ):
        reachable, message = check_blender(_make_settings())
    assert reachable is True
    assert message == "Blender 5.1.0 (abc)"


# ---------------------------------------------------------------------------
# _resolve_blender
# ---------------------------------------------------------------------------


def test_resolve_blender_uses_settings_blender_bin(tmp_path: Path) -> None:
    dummy = tmp_path / "blender"
    dummy.touch()
    settings = _make_settings(blender_bin=str(dummy))
    result = _resolve_blender(settings)
    assert result == dummy


def test_resolve_blender_uses_env_var(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dummy = tmp_path / "blender_env"
    dummy.touch()
    monkeypatch.setenv("BLENDER_BIN", str(dummy))
    settings = _make_settings(blender_bin="")
    result = _resolve_blender(settings)
    assert result == dummy


def test_resolve_blender_falls_back_to_which(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("BLENDER_BIN", raising=False)
    with (
        patch("app.mcp.blender.shutil.which", return_value="/usr/bin/blender"),
        patch("app.mcp.blender.Path.exists", return_value=True),
    ):
        settings = _make_settings(blender_bin="")
        result = _resolve_blender(settings)
    assert result == Path("/usr/bin/blender")


def test_resolve_blender_returns_none_when_not_found(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("BLENDER_BIN", raising=False)
    with (
        patch("app.mcp.blender.shutil.which", return_value=None),
        patch.object(Path, "exists", return_value=False),
    ):
        settings = _make_settings(blender_bin="")
        result = _resolve_blender(settings)
    assert result is None


@pytest.mark.asyncio
async def test_run_in_blender_returns_error_when_no_blender(tmp_path: Path) -> None:
    settings = _make_settings()
    with patch("app.mcp.blender._resolve_blender", return_value=None):
        result = await run_in_blender(
            code="print(1)",
            blend_path=tmp_path / "session.blend",
            settings=settings,
        )
    assert result.success is False
    assert "not found" in result.output.lower()


@pytest.mark.asyncio
async def test_run_in_blender_parses_success_result(tmp_path: Path) -> None:
    settings = _make_settings()
    fake_result = ExecutionResult(success=True, output="3.6.0")
    blender_path = tmp_path / "blender"
    blender_path.touch()

    with (
        patch("app.mcp.blender._resolve_blender", return_value=blender_path),
        patch("app.mcp.blender.asyncio.to_thread", return_value=fake_result),
    ):
        result = await run_in_blender(
            code="import bpy; print(bpy.app.version_string)",
            blend_path=tmp_path / "session.blend",
            settings=settings,
        )
    assert result.success is True
    assert result.output == "3.6.0"


@pytest.mark.asyncio
async def test_run_in_blender_parses_error_result(tmp_path: Path) -> None:
    settings = _make_settings()
    fake_result = ExecutionResult(
        success=False, output="Traceback (most recent call last)..."
    )
    blender_path = tmp_path / "blender"
    blender_path.touch()

    with (
        patch("app.mcp.blender._resolve_blender", return_value=blender_path),
        patch("app.mcp.blender.asyncio.to_thread", return_value=fake_result),
    ):
        result = await run_in_blender(
            code="raise RuntimeError('boom')",
            blend_path=tmp_path / "session.blend",
            settings=settings,
        )
    assert result.success is False
    assert "Traceback" in result.output


def test_output_trimmed_to_limit(tmp_path: Path) -> None:
    settings = _make_settings(mcp_output_limit=100)
    blender_path = tmp_path / "blender"
    blender_path.touch()

    long_output = "x" * 5000

    def fake_run(cmd: list[str], **kwargs: object) -> MagicMock:
        result_path = Path(cmd[-1])
        result_path.write_text(
            '{"status": "success", "output": "' + long_output + '"}',
            encoding="utf-8",
        )
        m = MagicMock()
        m.returncode = 0
        return m

    with patch("app.mcp.blender.subprocess.run", side_effect=fake_run):
        result = _run_blender_sync(
            code="print('hi')",
            blend_path=tmp_path / "session.blend",
            settings=settings,
            blender=blender_path,
        )

    assert len(result.output) <= 100


def test_timeout_returns_error_result(tmp_path: Path) -> None:
    settings = _make_settings()
    blender_path = tmp_path / "blender"
    blender_path.touch()

    with patch(
        "app.mcp.blender.subprocess.run",
        side_effect=subprocess.TimeoutExpired("blender", 120),
    ):
        result = _run_blender_sync(
            code="import time; time.sleep(9999)",
            blend_path=tmp_path / "session.blend",
            settings=settings,
            blender=blender_path,
        )

    assert result.success is False
    assert "timed out" in result.output.lower()


# ---------------------------------------------------------------------------
# run_introspect_api (async)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_run_introspect_api_returns_error_json_when_no_blender() -> None:
    import json

    with patch("app.mcp.blender._resolve_blender", return_value=None):
        result = await run_introspect_api(symbol="", settings=_make_settings())

    parsed = json.loads(result)
    assert parsed["found"] is False
    assert "error" in parsed
    assert "not found" in parsed["error"].lower()


@pytest.mark.asyncio
async def test_run_introspect_api_returns_string_on_success(tmp_path: Path) -> None:
    import json

    expected = json.dumps(
        {
            "found": True,
            "symbol": "bpy",
            "version": BLENDER_VERSION,
            "namespaces": ["bpy.data"],
        }
    )
    blender_path = tmp_path / "blender"
    blender_path.touch()

    with (
        patch("app.mcp.blender._resolve_blender", return_value=blender_path),
        patch("app.mcp.blender.asyncio.to_thread", return_value=expected),
    ):
        result = await run_introspect_api(symbol="", settings=_make_settings())

    assert result == expected


# ---------------------------------------------------------------------------
# _run_introspect_api_sync (sync)
# ---------------------------------------------------------------------------


def test_run_introspect_api_sync_timeout_returns_not_found_json(
    tmp_path: Path,
) -> None:
    import json

    blender_path = tmp_path / "blender"
    blender_path.touch()

    with patch(
        "app.mcp.blender.subprocess.run",
        side_effect=subprocess.TimeoutExpired("blender", 60),
    ):
        result = _run_introspect_api_sync(
            symbol="bpy.types.Mesh",
            settings=_make_settings(),
            blender=blender_path,
        )

    parsed = json.loads(result)
    assert parsed["found"] is False
    assert "timed out" in parsed["error"].lower()


def test_run_introspect_api_sync_blender_crash_returns_error_json(
    tmp_path: Path,
) -> None:
    import json

    blender_path = tmp_path / "blender"
    blender_path.touch()

    mock_proc = MagicMock()
    mock_proc.returncode = 1
    mock_proc.stderr = ""
    mock_proc.stdout = ""

    with patch("app.mcp.blender.subprocess.run", return_value=mock_proc):
        result = _run_introspect_api_sync(
            symbol="bpy.types.Mesh",
            settings=_make_settings(),
            blender=blender_path,
        )

    parsed = json.loads(result)
    assert parsed["found"] is False
    assert "error" in parsed


def test_run_introspect_api_sync_happy_path_reads_result(tmp_path: Path) -> None:
    import json

    blender_path = tmp_path / "blender"
    blender_path.touch()

    payload = {
        "found": True,
        "symbol": "bpy",
        "version": BLENDER_VERSION,
        "namespaces": ["bpy.data"],
    }

    def fake_run(cmd: list[str], **kwargs: object) -> MagicMock:
        Path(cmd[-1]).write_text(json.dumps(payload), encoding="utf-8")
        m = MagicMock()
        m.returncode = 0
        return m

    with patch("app.mcp.blender.subprocess.run", side_effect=fake_run):
        result = _run_introspect_api_sync(
            symbol="",
            settings=_make_settings(),
            blender=blender_path,
        )

    parsed = json.loads(result)
    assert parsed["found"] is True
    assert parsed["symbol"] == "bpy"


def test_run_introspect_api_sync_trims_to_output_limit(tmp_path: Path) -> None:

    blender_path = tmp_path / "blender"
    blender_path.touch()
    settings = _make_settings(mcp_output_limit=50)

    def fake_run(cmd: list[str], **kwargs: object) -> MagicMock:
        Path(cmd[-1]).write_text("x" * 5000, encoding="utf-8")
        m = MagicMock()
        m.returncode = 0
        return m

    with patch("app.mcp.blender.subprocess.run", side_effect=fake_run):
        result = _run_introspect_api_sync(
            symbol="",
            settings=settings,
            blender=blender_path,
        )

    assert len(result) <= 50


def test_run_introspect_api_sync_exception_returns_error_json(
    tmp_path: Path,
) -> None:
    import json

    blender_path = tmp_path / "blender"
    blender_path.touch()

    with patch(
        "app.mcp.blender.subprocess.run",
        side_effect=RuntimeError("unexpected"),
    ):
        result = _run_introspect_api_sync(
            symbol="",
            settings=_make_settings(),
            blender=blender_path,
        )

    parsed = json.loads(result)
    assert parsed["found"] is False
    assert "Executor error" in parsed["error"]


# ---------------------------------------------------------------------------
# run_get_scene_state (async)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_run_get_scene_state_returns_error_json_when_no_blender(
    tmp_path: Path,
) -> None:
    import json

    with patch("app.mcp.blender._resolve_blender", return_value=None):
        result = await run_get_scene_state(
            blend_path=tmp_path / "session.blend",
            settings=_make_settings(),
        )

    parsed = json.loads(result)
    assert parsed["objects"] == []
    assert "error" in parsed
    assert "not found" in parsed["error"].lower()


@pytest.mark.asyncio
async def test_run_get_scene_state_returns_string_on_success(tmp_path: Path) -> None:
    import json

    expected = json.dumps(
        {"objects": [{"name": "Cube", "type": "MESH", "materials": []}]}
    )
    blender_path = tmp_path / "blender"
    blender_path.touch()

    with (
        patch("app.mcp.blender._resolve_blender", return_value=blender_path),
        patch("app.mcp.blender.asyncio.to_thread", return_value=expected),
    ):
        result = await run_get_scene_state(
            blend_path=tmp_path / "session.blend",
            settings=_make_settings(),
        )

    assert result == expected


# ---------------------------------------------------------------------------
# _run_get_scene_state_sync (sync)
# ---------------------------------------------------------------------------


def test_run_get_scene_state_sync_happy_path_reads_result(tmp_path: Path) -> None:
    import json

    blender_path = tmp_path / "blender"
    blender_path.touch()

    payload = {"objects": [{"name": "Cube", "type": "MESH", "materials": []}]}

    def fake_run(cmd: list[str], **kwargs: object) -> MagicMock:
        Path(cmd[-1]).write_text(json.dumps(payload), encoding="utf-8")
        m = MagicMock()
        m.returncode = 0
        return m

    with patch("app.mcp.blender.subprocess.run", side_effect=fake_run):
        result = _run_get_scene_state_sync(
            blend_path=tmp_path / "session.blend",
            settings=_make_settings(),
            blender=blender_path,
        )

    parsed = json.loads(result)
    assert parsed["objects"][0]["name"] == "Cube"


def test_run_get_scene_state_sync_empty_scene(tmp_path: Path) -> None:
    import json

    blender_path = tmp_path / "blender"
    blender_path.touch()

    def fake_run(cmd: list[str], **kwargs: object) -> MagicMock:
        Path(cmd[-1]).write_text(json.dumps({"objects": []}), encoding="utf-8")
        m = MagicMock()
        m.returncode = 0
        return m

    with patch("app.mcp.blender.subprocess.run", side_effect=fake_run):
        result = _run_get_scene_state_sync(
            blend_path=tmp_path / "session.blend",
            settings=_make_settings(),
            blender=blender_path,
        )

    parsed = json.loads(result)
    assert parsed["objects"] == []


def test_run_get_scene_state_sync_timeout_returns_error_json(tmp_path: Path) -> None:
    import json

    blender_path = tmp_path / "blender"
    blender_path.touch()

    with patch(
        "app.mcp.blender.subprocess.run",
        side_effect=subprocess.TimeoutExpired("blender", 60),
    ):
        result = _run_get_scene_state_sync(
            blend_path=tmp_path / "session.blend",
            settings=_make_settings(),
            blender=blender_path,
        )

    parsed = json.loads(result)
    assert parsed["objects"] == []
    assert "timed out" in parsed["error"].lower()


def test_run_get_scene_state_sync_blender_crash_returns_error_json(
    tmp_path: Path,
) -> None:
    import json

    blender_path = tmp_path / "blender"
    blender_path.touch()

    mock_proc = MagicMock()
    mock_proc.returncode = 1
    mock_proc.stderr = "Blender crashed"
    mock_proc.stdout = ""

    with patch("app.mcp.blender.subprocess.run", return_value=mock_proc):
        result = _run_get_scene_state_sync(
            blend_path=tmp_path / "session.blend",
            settings=_make_settings(),
            blender=blender_path,
        )

    parsed = json.loads(result)
    assert parsed["objects"] == []
    assert "error" in parsed


def test_run_get_scene_state_sync_includes_blend_path_when_exists(
    tmp_path: Path,
) -> None:
    blender_path = tmp_path / "blender"
    blender_path.touch()
    blend_path = tmp_path / "session.blend"
    blend_path.touch()

    captured_cmd: list[list[str]] = []

    def fake_run(cmd: list[str], **kwargs: object) -> MagicMock:
        captured_cmd.append(list(cmd))
        Path(cmd[-1]).write_text('{"objects":[]}', encoding="utf-8")
        m = MagicMock()
        m.returncode = 0
        return m

    with patch("app.mcp.blender.subprocess.run", side_effect=fake_run):
        _run_get_scene_state_sync(
            blend_path=blend_path,
            settings=_make_settings(),
            blender=blender_path,
        )

    assert str(blend_path) in captured_cmd[0]


def test_run_get_scene_state_sync_omits_blend_path_when_missing(
    tmp_path: Path,
) -> None:
    blender_path = tmp_path / "blender"
    blender_path.touch()
    blend_path = tmp_path / "session.blend"

    captured_cmd: list[list[str]] = []

    def fake_run(cmd: list[str], **kwargs: object) -> MagicMock:
        captured_cmd.append(list(cmd))
        Path(cmd[-1]).write_text('{"objects":[]}', encoding="utf-8")
        m = MagicMock()
        m.returncode = 0
        return m

    with patch("app.mcp.blender.subprocess.run", side_effect=fake_run):
        _run_get_scene_state_sync(
            blend_path=blend_path,
            settings=_make_settings(),
            blender=blender_path,
        )

    assert str(blend_path) not in captured_cmd[0]


def test_run_get_scene_state_sync_trims_to_output_limit(tmp_path: Path) -> None:
    blender_path = tmp_path / "blender"
    blender_path.touch()
    settings = _make_settings(mcp_output_limit=50)

    def fake_run(cmd: list[str], **kwargs: object) -> MagicMock:
        Path(cmd[-1]).write_text("x" * 5000, encoding="utf-8")
        m = MagicMock()
        m.returncode = 0
        return m

    with patch("app.mcp.blender.subprocess.run", side_effect=fake_run):
        result = _run_get_scene_state_sync(
            blend_path=tmp_path / "session.blend",
            settings=settings,
            blender=blender_path,
        )

    assert len(result) <= 50


def test_run_get_scene_state_sync_exception_returns_error_json(tmp_path: Path) -> None:
    import json

    blender_path = tmp_path / "blender"
    blender_path.touch()

    with patch(
        "app.mcp.blender.subprocess.run",
        side_effect=RuntimeError("unexpected"),
    ):
        result = _run_get_scene_state_sync(
            blend_path=tmp_path / "session.blend",
            settings=_make_settings(),
            blender=blender_path,
        )

    parsed = json.loads(result)
    assert parsed["objects"] == []
    assert "Executor error" in parsed["error"]
