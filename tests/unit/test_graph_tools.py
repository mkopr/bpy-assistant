from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from langchain_core.tools import BaseTool

from app.agent.graph_tools import mcp_tools_session


def _make_base_tool(name: str, description: str = "a tool") -> MagicMock:
    tool = MagicMock(spec=BaseTool)
    tool.name = name
    tool.description = description
    return tool


def _make_mcp_patches(
    session_mock: MagicMock,
) -> tuple[MagicMock, MagicMock]:
    mock_sse_cm = MagicMock()
    mock_sse_cm.__aenter__ = AsyncMock(return_value=(AsyncMock(), AsyncMock()))
    mock_sse_cm.__aexit__ = AsyncMock(return_value=False)
    mock_sse = MagicMock(return_value=mock_sse_cm)

    mock_cs_cm = MagicMock()
    mock_cs_cm.__aenter__ = AsyncMock(return_value=session_mock)
    mock_cs_cm.__aexit__ = AsyncMock(return_value=False)
    mock_cs = MagicMock(return_value=mock_cs_cm)

    return mock_sse, mock_cs


def _make_session() -> MagicMock:
    session = MagicMock()
    session.initialize = AsyncMock()
    return session


_THREE_TOOLS = ["execute_bpy", "introspect_api", "get_scene_state"]


@pytest.mark.asyncio
async def test_mcp_tools_session_yields_list_of_tools() -> None:
    session = _make_session()
    fake_tools = [_make_base_tool(n) for n in _THREE_TOOLS]
    mock_sse, mock_cs = _make_mcp_patches(session)
    with (
        patch("app.agent.graph_tools.sse_client", mock_sse),
        patch("app.agent.graph_tools.ClientSession", mock_cs),
        patch(
            "app.agent.graph_tools.load_mcp_tools",
            new_callable=AsyncMock,
            return_value=fake_tools,
        ),
    ):
        async with mcp_tools_session("http://localhost:3000/sse") as tools:
            assert isinstance(tools, list)
            assert len(tools) == 3


@pytest.mark.asyncio
async def test_mcp_tools_session_yields_all_three_bpy_tools() -> None:
    session = _make_session()
    fake_tools = [_make_base_tool(n) for n in _THREE_TOOLS]
    mock_sse, mock_cs = _make_mcp_patches(session)
    with (
        patch("app.agent.graph_tools.sse_client", mock_sse),
        patch("app.agent.graph_tools.ClientSession", mock_cs),
        patch(
            "app.agent.graph_tools.load_mcp_tools",
            new_callable=AsyncMock,
            return_value=fake_tools,
        ),
    ):
        async with mcp_tools_session("http://localhost:3000/sse") as tools:
            names = {t.name for t in tools}
            assert "execute_bpy" in names
            assert "introspect_api" in names
            assert "get_scene_state" in names


@pytest.mark.asyncio
async def test_mcp_tools_session_preserves_tool_descriptions() -> None:
    session = _make_session()
    fake_tools = [_make_base_tool("execute_bpy", "Execute Python code in Blender")]
    mock_sse, mock_cs = _make_mcp_patches(session)
    with (
        patch("app.agent.graph_tools.sse_client", mock_sse),
        patch("app.agent.graph_tools.ClientSession", mock_cs),
        patch(
            "app.agent.graph_tools.load_mcp_tools",
            new_callable=AsyncMock,
            return_value=fake_tools,
        ),
    ):
        async with mcp_tools_session("http://localhost:3000/sse") as tools:
            assert tools[0].description == "Execute Python code in Blender"


@pytest.mark.asyncio
async def test_mcp_tools_session_initializes_session_exactly_once() -> None:
    session = _make_session()
    fake_tools = [_make_base_tool("execute_bpy")]
    mock_sse, mock_cs = _make_mcp_patches(session)
    with (
        patch("app.agent.graph_tools.sse_client", mock_sse),
        patch("app.agent.graph_tools.ClientSession", mock_cs),
        patch(
            "app.agent.graph_tools.load_mcp_tools",
            new_callable=AsyncMock,
            return_value=fake_tools,
        ),
    ):
        async with mcp_tools_session("http://localhost:3000/sse"):
            pass
    session.initialize.assert_awaited_once()


@pytest.mark.asyncio
async def test_mcp_tools_session_calls_load_mcp_tools_with_session() -> None:
    session = _make_session()
    fake_tools = [_make_base_tool("execute_bpy")]
    mock_sse, mock_cs = _make_mcp_patches(session)
    mock_load = AsyncMock(return_value=fake_tools)
    with (
        patch("app.agent.graph_tools.sse_client", mock_sse),
        patch("app.agent.graph_tools.ClientSession", mock_cs),
        patch("app.agent.graph_tools.load_mcp_tools", mock_load),
    ):
        async with mcp_tools_session("http://localhost:3000/sse"):
            pass
    mock_load.assert_awaited_once_with(session)


@pytest.mark.asyncio
async def test_mcp_tools_session_sse_client_called_once_per_context_entry() -> None:
    session = _make_session()
    fake_tools = [_make_base_tool("execute_bpy")]
    mock_sse, mock_cs = _make_mcp_patches(session)
    with (
        patch("app.agent.graph_tools.sse_client", mock_sse),
        patch("app.agent.graph_tools.ClientSession", mock_cs),
        patch(
            "app.agent.graph_tools.load_mcp_tools",
            new_callable=AsyncMock,
            return_value=fake_tools,
        ),
    ):
        async with mcp_tools_session("http://localhost:3000/sse") as tools:
            assert tools is not None
    mock_sse.assert_called_once()


@pytest.mark.asyncio
async def test_mcp_tools_session_propagates_connection_refused_error() -> None:
    mock_sse_cm = MagicMock()
    mock_sse_cm.__aenter__ = AsyncMock(
        side_effect=ConnectionRefusedError("connection refused")
    )
    mock_sse_cm.__aexit__ = AsyncMock(return_value=False)
    mock_sse = MagicMock(return_value=mock_sse_cm)
    with patch("app.agent.graph_tools.sse_client", mock_sse):
        with pytest.raises(ConnectionRefusedError):
            async with mcp_tools_session("http://localhost:3000/sse"):
                pass


@pytest.mark.asyncio
async def test_mcp_tools_session_propagates_error_when_server_not_running() -> None:
    mock_sse_cm = MagicMock()
    mock_sse_cm.__aenter__ = AsyncMock(side_effect=OSError("network unreachable"))
    mock_sse_cm.__aexit__ = AsyncMock(return_value=False)
    mock_sse = MagicMock(return_value=mock_sse_cm)
    with patch("app.agent.graph_tools.sse_client", mock_sse):
        with pytest.raises(Exception):
            async with mcp_tools_session("http://localhost:3000/sse"):
                pass


def test_graph_tools_module_imports_without_error() -> None:
    import app.agent.graph_tools  # noqa: F401
