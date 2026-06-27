from __future__ import annotations

import inspect
import json
import typing
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.mcp.blender import ExecutionResult
from app.mcp.server import execute_bpy, get_scene_state, introspect_api
from scripts.inventory import BLENDER_VERSION


def test_execute_bpy_requires_code_parameter() -> None:
    sig = inspect.signature(execute_bpy)
    hints = typing.get_type_hints(execute_bpy)
    assert "code" in sig.parameters
    assert hints["code"] is str
    assert sig.parameters["code"].default is inspect.Parameter.empty


def test_execute_bpy_signature_accepts_ctx() -> None:
    from mcp.server.fastmcp import Context

    sig = inspect.signature(execute_bpy)
    assert "ctx" in sig.parameters
    hint = typing.get_type_hints(execute_bpy).get("ctx")
    assert hint is not None
    # Accept both bare Context and parameterised Context[Any, Any, ...]
    origin = typing.get_origin(hint) or hint
    assert origin is Context or issubclass(origin, Context)


def test_introspect_api_symbol_has_empty_default() -> None:
    sig = inspect.signature(introspect_api)
    assert "symbol" in sig.parameters
    assert sig.parameters["symbol"].default == ""


def test_get_scene_state_has_no_parameters() -> None:
    sig = inspect.signature(get_scene_state)
    assert len(sig.parameters) == 0


@pytest.mark.asyncio
async def test_execute_bpy_returns_success_json() -> None:
    mock_ctx = MagicMock()
    mock_ctx.client_id = "test-session-id"

    mock_session = MagicMock()
    mock_session.blend_path = Path("/tmp/fake/session.blend")

    with (
        patch(
            "app.mcp.server.run_in_blender",
            new=AsyncMock(
                return_value=ExecutionResult(success=True, output=f"Blender {BLENDER_VERSION}.2")
            ),
        ),
        patch("app.mcp.server.get_or_create", return_value=mock_session),
    ):
        result = await execute_bpy(code="print('hi')", ctx=mock_ctx)

    parsed = json.loads(result)
    assert parsed["status"] == "success"
    assert parsed["output"] == f"Blender {BLENDER_VERSION}.2"


@pytest.mark.asyncio
async def test_execute_bpy_returns_error_json() -> None:
    mock_ctx = MagicMock()
    mock_ctx.client_id = "test-session-id"

    mock_session = MagicMock()
    mock_session.blend_path = Path("/tmp/fake/session.blend")

    with (
        patch(
            "app.mcp.server.run_in_blender",
            new=AsyncMock(
                return_value=ExecutionResult(
                    success=False, output="Traceback (most recent call last):\n  ..."
                )
            ),
        ),
        patch("app.mcp.server.get_or_create", return_value=mock_session),
    ):
        result = await execute_bpy(code="raise RuntimeError('boom')", ctx=mock_ctx)

    parsed = json.loads(result)
    assert parsed["status"] == "error"
    assert "Traceback" in parsed["output"]


@pytest.mark.asyncio
async def test_execute_bpy_uses_session_id_from_ctx() -> None:
    mock_ctx = MagicMock()
    mock_ctx.client_id = "unique-id-xyz"

    mock_session = MagicMock()
    mock_session.blend_path = Path("/tmp/fake/session.blend")
    mock_get_or_create = MagicMock(return_value=mock_session)

    with (
        patch(
            "app.mcp.server.run_in_blender",
            new=AsyncMock(return_value=ExecutionResult(success=True, output="")),
        ),
        patch("app.mcp.server.get_or_create", mock_get_or_create),
    ):
        await execute_bpy(code="pass", ctx=mock_ctx)

    mock_get_or_create.assert_called_once_with("unique-id-xyz")


@pytest.mark.asyncio
async def test_execute_bpy_falls_back_when_client_id_missing() -> None:
    mock_ctx = MagicMock(spec=[])

    mock_session = MagicMock()
    mock_session.blend_path = Path("/tmp/fake/session.blend")
    mock_get_or_create = MagicMock(return_value=mock_session)

    with (
        patch(
            "app.mcp.server.run_in_blender",
            new=AsyncMock(return_value=ExecutionResult(success=True, output="")),
        ),
        patch("app.mcp.server.get_or_create", mock_get_or_create),
    ):
        await execute_bpy(code="pass", ctx=mock_ctx)

    mock_get_or_create.assert_called_once()
    called_id = mock_get_or_create.call_args[0][0]
    assert isinstance(called_id, str)
    assert len(called_id) > 0


@pytest.mark.asyncio
async def test_introspect_api_calls_run_introspect_api() -> None:
    expected_return = json.dumps(
        {"found": True, "symbol": "bpy", "version": BLENDER_VERSION, "namespaces": ["bpy.data"]}
    )
    mock_settings = MagicMock()
    with (
        patch(
            "app.mcp.server.run_introspect_api",
            new=AsyncMock(return_value=expected_return),
        ) as mock_run,
        patch("app.mcp.server.get_settings", return_value=mock_settings),
    ):
        result = await introspect_api(symbol="")
    assert result == expected_return
    mock_run.assert_called_once_with(symbol="", settings=mock_settings)


@pytest.mark.asyncio
async def test_introspect_api_passes_symbol_through() -> None:
    with (
        patch(
            "app.mcp.server.run_introspect_api",
            new=AsyncMock(return_value="{}"),
        ) as mock_run,
        patch("app.mcp.server.get_settings", return_value=MagicMock()),
    ):
        await introspect_api(symbol="bpy.types.Mesh")
    mock_run.assert_called_once()
    assert mock_run.call_args[1]["symbol"] == "bpy.types.Mesh"


def test_introspect_api_default_symbol_is_empty_string() -> None:
    sig = inspect.signature(introspect_api)
    assert sig.parameters["symbol"].default == ""


def test_introspect_api_description_mentions_blender_version() -> None:
    assert introspect_api.__doc__ is not None
    doc = introspect_api.__doc__
    assert (
        "Blender version" in doc
        or "installed Blender" in doc
        or "pinned Blender" in doc
    )


@pytest.mark.asyncio
async def test_get_scene_state_is_stub() -> None:
    with pytest.raises(NotImplementedError):
        await get_scene_state()


def test_execute_bpy_has_nonempty_description() -> None:
    assert execute_bpy.__doc__ is not None
    assert len(execute_bpy.__doc__.strip()) > 0


def test_introspect_api_has_nonempty_description() -> None:
    assert introspect_api.__doc__ is not None
    assert len(introspect_api.__doc__.strip()) > 0


def test_get_scene_state_has_nonempty_description() -> None:
    assert get_scene_state.__doc__ is not None
    assert len(get_scene_state.__doc__.strip()) > 0


def test_all_three_tool_functions_exported() -> None:
    import app.mcp.server as server_module

    expected = {"execute_bpy", "introspect_api", "get_scene_state"}
    found = expected & set(dir(server_module))
    assert found == expected


def test_mcp_server_module_imports_without_starting_server() -> None:
    from app.mcp import server  # noqa: F401
