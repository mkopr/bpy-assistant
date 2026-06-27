from __future__ import annotations

import inspect
import typing

import pytest

from app.mcp.server import execute_bpy, get_scene_state, introspect_api


def test_execute_bpy_requires_code_parameter() -> None:
    sig = inspect.signature(execute_bpy)
    hints = typing.get_type_hints(execute_bpy)
    assert "code" in sig.parameters
    assert hints["code"] is str
    assert sig.parameters["code"].default is inspect.Parameter.empty


def test_introspect_api_symbol_has_empty_default() -> None:
    sig = inspect.signature(introspect_api)
    assert "symbol" in sig.parameters
    assert sig.parameters["symbol"].default == ""


def test_get_scene_state_has_no_parameters() -> None:
    sig = inspect.signature(get_scene_state)
    assert len(sig.parameters) == 0


@pytest.mark.asyncio
async def test_execute_bpy_is_stub() -> None:
    with pytest.raises(NotImplementedError):
        await execute_bpy(code="import bpy")


@pytest.mark.asyncio
async def test_introspect_api_is_stub() -> None:
    with pytest.raises(NotImplementedError):
        await introspect_api()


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
