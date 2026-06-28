"""Unit tests for app/agent/graph.py — pure Python, no real services."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import BaseTool

from app.agent.graph import GraphState, build_write_run_fix_graph, run_graph_loop
from app.agent.schemas import AgentRunRequest
from app.core.config import Settings


def _make_settings() -> Settings:
    return Settings(  # type: ignore[call-arg]
        _env_file=None,
        qdrant_url="http://localhost:6333",
        ollama_base_url="http://localhost:11434",
    )


def _make_lc_tool(
    name: str,
    return_value: str = '{"status": "success", "output": "ok"}',
) -> MagicMock:
    tool: MagicMock = MagicMock(spec=BaseTool)
    tool.name = name
    tool.description = f"{name} tool"
    tool.ainvoke = AsyncMock(return_value=return_value)
    return tool


def _make_ai_message_with_tool(
    tool_name: str,
    args: dict,  # type: ignore[type-arg]
    tool_id: str = "call_1",
) -> AIMessage:
    return AIMessage(
        content="",
        tool_calls=[
            {"name": tool_name, "args": args, "id": tool_id, "type": "tool_call"}
        ],
    )


def _make_ai_message_final(content: str = "Here is the final answer.") -> AIMessage:
    return AIMessage(content=content)


def _make_mock_model(responses: list) -> MagicMock:  # type: ignore[type-arg]
    mock_model: MagicMock = MagicMock()
    mock_bound: MagicMock = MagicMock()
    mock_model.bind_tools.return_value = mock_bound
    mock_bound.ainvoke = AsyncMock(side_effect=responses)
    return mock_model


def _patch_chat_ollama(mock_model: MagicMock) -> MagicMock:  # type: ignore[return]
    return patch("app.agent.graph.ChatOllama", return_value=mock_model)


def _make_mcp_session_patch(tools: list) -> MagicMock:  # type: ignore[type-arg, return]
    mock_cm: MagicMock = MagicMock()
    mock_cm.__aenter__ = AsyncMock(return_value=tools)
    mock_cm.__aexit__ = AsyncMock(return_value=False)
    return patch("app.agent.graph.mcp_tools_session", return_value=mock_cm)


def _make_base_state(cap: int = 5) -> GraphState:
    return GraphState(
        messages=[SystemMessage(content="sys"), HumanMessage(content="human")],
        iteration_count=0,
        iteration_cap=cap,
        iteration_logs=[],
        success_flag=False,
        iteration_limit_reached=False,
    )


# ── graph node tests (no real services) ─────────────────────────────────────


@pytest.mark.asyncio
async def test_graph_final_answer_on_first_call() -> None:
    tool = _make_lc_tool("execute_bpy")
    mock_model = _make_mock_model([_make_ai_message_final("Done.")])
    graph = build_write_run_fix_graph(mock_model, [tool])

    final_state = await graph.ainvoke(_make_base_state(cap=5))

    assert final_state["iteration_limit_reached"] is False
    assert final_state["iteration_count"] == 0
    assert final_state["iteration_logs"] == []
    last = final_state["messages"][-1]
    assert isinstance(last, AIMessage)
    assert last.content == "Done."


@pytest.mark.asyncio
async def test_graph_one_tool_call_then_answer() -> None:
    tool = _make_lc_tool(
        "execute_bpy", return_value='{"status": "success", "output": "cube added"}'
    )
    mock_model = _make_mock_model(
        [
            _make_ai_message_with_tool("execute_bpy", {"code": "import bpy"}),
            _make_ai_message_final("Script complete."),
        ]
    )
    graph = build_write_run_fix_graph(mock_model, [tool])

    final_state = await graph.ainvoke(_make_base_state())

    assert final_state["iteration_count"] == 1
    assert len(final_state["iteration_logs"]) == 1
    assert final_state["iteration_logs"][0]["status"] == "success"
    assert final_state["iteration_logs"][0]["tool"] == "execute_bpy"
    last = final_state["messages"][-1]
    assert isinstance(last, AIMessage)
    assert last.content == "Script complete."


@pytest.mark.asyncio
async def test_graph_error_does_not_terminate_loop() -> None:
    tool = _make_lc_tool(
        "execute_bpy", return_value='{"status": "error", "output": "NameError"}'
    )
    mock_model = _make_mock_model(
        [
            _make_ai_message_with_tool("execute_bpy", {"code": "bad code"}),
            _make_ai_message_final("Fixed."),
        ]
    )
    graph = build_write_run_fix_graph(mock_model, [tool])

    final_state = await graph.ainvoke(_make_base_state())

    assert final_state["iteration_logs"][0]["status"] == "error"
    assert final_state["iteration_limit_reached"] is False
    last = final_state["messages"][-1]
    assert isinstance(last, AIMessage)
    assert last.content == "Fixed."


@pytest.mark.asyncio
async def test_graph_error_prefixes_tool_error_in_message() -> None:
    tool = _make_lc_tool(
        "execute_bpy", return_value='{"status": "error", "output": "NameError: x"}'
    )
    mock_model = _make_mock_model(
        [
            _make_ai_message_with_tool("execute_bpy", {"code": "bad"}),
            _make_ai_message_final("Fixed."),
        ]
    )
    graph = build_write_run_fix_graph(mock_model, [tool])

    final_state = await graph.ainvoke(_make_base_state())

    tool_messages = [m for m in final_state["messages"] if isinstance(m, ToolMessage)]
    assert len(tool_messages) == 1
    assert tool_messages[0].content.startswith("[TOOL ERROR]\n")


@pytest.mark.asyncio
async def test_graph_reaches_cap_returns_limit_reached() -> None:
    tool = _make_lc_tool(
        "execute_bpy", return_value='{"status": "error", "output": "err"}'
    )
    mock_model = _make_mock_model(
        [
            _make_ai_message_with_tool("execute_bpy", {"code": "bad"}, tool_id=f"c{i}")
            for i in range(3)
        ]
    )
    graph = build_write_run_fix_graph(mock_model, [tool])

    final_state = await graph.ainvoke(_make_base_state(cap=2))

    assert final_state["iteration_limit_reached"] is True
    assert final_state["iteration_count"] == 2
    assert len(final_state["iteration_logs"]) == 2


@pytest.mark.asyncio
async def test_graph_per_request_cap_override_stops_early() -> None:
    tool = _make_lc_tool(
        "execute_bpy", return_value='{"status": "error", "output": "err"}'
    )
    mock_model = _make_mock_model(
        [
            _make_ai_message_with_tool("execute_bpy", {"code": "bad"}, tool_id=f"c{i}")
            for i in range(3)
        ]
    )
    graph = build_write_run_fix_graph(mock_model, [tool])

    final_state = await graph.ainvoke(_make_base_state(cap=1))

    assert final_state["iteration_count"] == 1
    assert final_state["iteration_limit_reached"] is True
    assert len(final_state["iteration_logs"]) == 1


@pytest.mark.asyncio
async def test_graph_tool_dispatch_exception_continues() -> None:
    tool = _make_lc_tool("execute_bpy")
    tool.ainvoke = AsyncMock(side_effect=RuntimeError("socket closed"))
    mock_model = _make_mock_model(
        [
            _make_ai_message_with_tool("execute_bpy", {"code": "pass"}),
            _make_ai_message_final("Recovered."),
        ]
    )
    graph = build_write_run_fix_graph(mock_model, [tool])

    final_state = await graph.ainvoke(_make_base_state())

    assert final_state["iteration_logs"][0]["status"] == "error"
    assert final_state["iteration_limit_reached"] is False
    last = final_state["messages"][-1]
    assert isinstance(last, AIMessage)
    assert last.content == "Recovered."


@pytest.mark.asyncio
async def test_graph_success_flag_set_on_execute_bpy_success() -> None:
    tool = _make_lc_tool(
        "execute_bpy", return_value='{"status": "success", "output": "ok"}'
    )
    mock_model = _make_mock_model(
        [
            _make_ai_message_with_tool("execute_bpy", {"code": "pass"}),
            _make_ai_message_final("Done."),
        ]
    )
    graph = build_write_run_fix_graph(mock_model, [tool])

    final_state = await graph.ainvoke(_make_base_state())

    assert final_state["success_flag"] is True


@pytest.mark.asyncio
async def test_graph_success_flag_not_set_for_other_tools() -> None:
    tool = _make_lc_tool("introspect_api", return_value='{"found": true}')
    mock_model = _make_mock_model(
        [
            _make_ai_message_with_tool(
                "introspect_api", {"symbol": "bpy.types.Object"}
            ),
            _make_ai_message_final("Done."),
        ]
    )
    graph = build_write_run_fix_graph(mock_model, [tool])

    final_state = await graph.ainvoke(_make_base_state())

    assert final_state["success_flag"] is False


# ── content-fallback: model writes tool call as JSON text in content ─────────


@pytest.mark.asyncio
async def test_graph_dispatches_tool_when_model_writes_json_in_content() -> None:
    """Phase 4: when model returns tool call in content field, loop still dispatches."""
    tool = _make_lc_tool(
        "execute_bpy", return_value='{"status": "success", "output": "cube added"}'
    )
    json_content = '{"name": "execute_bpy", "arguments": {"code": "import bpy"}}'
    # First response: no tool_calls, but content has the JSON blob
    ai_with_content = AIMessage(content=json_content)
    mock_model = _make_mock_model(
        [
            ai_with_content,
            _make_ai_message_final("Script complete."),
        ]
    )
    graph = build_write_run_fix_graph(mock_model, [tool])

    final_state = await graph.ainvoke(_make_base_state())

    assert final_state["iteration_count"] == 1
    assert len(final_state["iteration_logs"]) == 1
    assert final_state["iteration_logs"][0]["status"] == "success"
    assert final_state["iteration_logs"][0]["tool"] == "execute_bpy"
    last = final_state["messages"][-1]
    assert isinstance(last, AIMessage)
    assert last.content == "Script complete."


# ── run_graph_loop integration tests (patched) ──────────────────────────────


@pytest.mark.asyncio
async def test_run_graph_loop_happy_path() -> None:
    tool = _make_lc_tool("execute_bpy")
    mock_model = _make_mock_model([_make_ai_message_final("All done.")])

    with _make_mcp_session_patch([tool]), _patch_chat_ollama(mock_model):
        result = await run_graph_loop(
            AgentRunRequest(steps=["1. add a cube"]),
            _make_settings(),
        )

    assert result.answer == "All done."
    assert result.iteration_limit_reached is False
    assert result.total_iterations == 1
    assert result.iterations == []


@pytest.mark.asyncio
async def test_run_graph_loop_cap_reached() -> None:
    tool = _make_lc_tool(
        "execute_bpy", return_value='{"status": "error", "output": "err"}'
    )
    mock_model = _make_mock_model(
        [
            _make_ai_message_with_tool("execute_bpy", {"code": "bad"}, tool_id=f"c{i}")
            for i in range(3)
        ]
    )

    with _make_mcp_session_patch([tool]), _patch_chat_ollama(mock_model):
        result = await run_graph_loop(
            AgentRunRequest(steps=["1. do something"], max_iterations=2),
            _make_settings(),
        )

    assert result.iteration_limit_reached is True
    assert result.answer is None
    assert result.total_iterations == 2


@pytest.mark.asyncio
async def test_run_graph_loop_mcp_connection_error_raises_503() -> None:
    with patch(
        "app.agent.graph.mcp_tools_session", side_effect=OSError("connection refused")
    ):
        with pytest.raises(HTTPException) as exc_info:
            await run_graph_loop(
                AgentRunRequest(steps=["1. do something"]),
                _make_settings(),
            )

    assert exc_info.value.status_code == 503
    assert "MCP connection failed" in exc_info.value.detail


@pytest.mark.asyncio
async def test_run_graph_loop_steps_in_initial_human_message() -> None:
    tool = _make_lc_tool("execute_bpy")
    mock_model = _make_mock_model([_make_ai_message_final("Done.")])

    with _make_mcp_session_patch([tool]), _patch_chat_ollama(mock_model):
        await run_graph_loop(
            AgentRunRequest(steps=["1. add cube", "2. verify"]),
            _make_settings(),
        )

    mock_bound = mock_model.bind_tools.return_value
    first_call_args = mock_bound.ainvoke.call_args_list[0][0][0]
    human_message = first_call_args[1]
    assert "1. add cube" in human_message.content
    assert "2. verify" in human_message.content


@pytest.mark.asyncio
async def test_run_graph_loop_settings_cap_used_when_no_override() -> None:
    settings = _make_settings()
    assert settings.max_agent_iterations == 10

    tool = _make_lc_tool(
        "execute_bpy", return_value='{"status": "error", "output": "err"}'
    )
    mock_model = _make_mock_model(
        [
            _make_ai_message_with_tool("execute_bpy", {"code": "bad"}, tool_id=f"c{i}")
            for i in range(11)
        ]
    )

    with _make_mcp_session_patch([tool]), _patch_chat_ollama(mock_model):
        result = await run_graph_loop(
            AgentRunRequest(steps=["1. do something"]),
            settings,
        )

    assert result.iteration_limit_reached is True
    assert result.total_iterations == settings.max_agent_iterations
