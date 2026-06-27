"""Unit tests for app/agent/loop.py — pure Python, no real services."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException

from app.agent.loop import (
    _build_initial_messages,
    _mcp_tools_to_ollama,
    run_agent_loop,
)
from app.agent.schemas import AgentRunRequest
from app.core.config import Settings


def _make_settings() -> Settings:
    return Settings(
        _env_file=None,
        qdrant_url="http://localhost:6333",
        ollama_base_url="http://localhost:11434",
    )  # type: ignore[call-arg]


def _make_mcp_tool(
    name: str,
    description: str = "desc",
    schema: dict | None = None,
) -> MagicMock:
    tool = MagicMock()
    tool.name = name
    tool.description = description
    tool.inputSchema = schema or {"type": "object", "properties": {}}
    return tool


def _make_ollama_response(
    content: str = "",
    tool_calls: list | None = None,
) -> MagicMock:
    mock_response = MagicMock()
    mock_response.json.return_value = {
        "message": {
            "role": "assistant",
            "content": content,
            "tool_calls": tool_calls or [],
        },
        "done": True,
    }
    mock_response.raise_for_status = MagicMock()
    return mock_response


def _make_tool_call_result(text: str) -> MagicMock:
    result = MagicMock()
    result.content = [MagicMock(text=text)]
    return result


def _make_mcp_patches(session_mock: MagicMock) -> tuple[MagicMock, MagicMock]:
    """Return (mock_sse_client, mock_ClientSession) as async context managers."""
    mock_sse_cm = MagicMock()
    mock_sse_cm.__aenter__ = AsyncMock(return_value=(AsyncMock(), AsyncMock()))
    mock_sse_cm.__aexit__ = AsyncMock(return_value=False)
    mock_sse = MagicMock(return_value=mock_sse_cm)

    mock_cs_cm = MagicMock()
    mock_cs_cm.__aenter__ = AsyncMock(return_value=session_mock)
    mock_cs_cm.__aexit__ = AsyncMock(return_value=False)
    mock_cs = MagicMock(return_value=mock_cs_cm)

    return mock_sse, mock_cs


def _make_session(tool_names: list[str] | None = None) -> MagicMock:
    session = MagicMock()
    session.initialize = AsyncMock()
    tools_result = MagicMock()
    tools_result.tools = [_make_mcp_tool(n) for n in (tool_names or ["execute_bpy"])]
    session.list_tools = AsyncMock(return_value=tools_result)
    return session


# ── _mcp_tools_to_ollama ─────────────────────────────────────────────────────


def test_mcp_tools_to_ollama_format() -> None:
    tools = [_make_mcp_tool("execute_bpy"), _make_mcp_tool("introspect_api")]
    result = _mcp_tools_to_ollama(tools)
    assert len(result) == 2
    for entry in result:
        assert entry["type"] == "function"
        assert "name" in entry["function"]
        assert "description" in entry["function"]
        assert "parameters" in entry["function"]


def test_mcp_tools_to_ollama_empty_description_uses_empty_string() -> None:
    tool = _make_mcp_tool("execute_bpy", description="")
    tool.description = None
    result = _mcp_tools_to_ollama([tool])
    assert result[0]["function"]["description"] == ""


# ── _build_initial_messages ──────────────────────────────────────────────────


def test_build_initial_messages_system_prompt_mentions_bpy() -> None:
    messages = _build_initial_messages(["1. add a cube", "2. verify"])
    assert messages[0]["role"] == "system"
    assert "bpy" in messages[0]["content"]
    assert "Blender" in messages[0]["content"]


def test_build_initial_messages_user_message_contains_all_steps() -> None:
    messages = _build_initial_messages(["1. add a cube", "2. verify"])
    assert messages[1]["role"] == "user"
    assert "add a cube" in messages[1]["content"]
    assert "verify" in messages[1]["content"]


# ── run_agent_loop ───────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_run_agent_loop_terminates_when_model_produces_final_answer() -> None:
    session = _make_session()
    session.call_tool = AsyncMock(
        return_value=_make_tool_call_result('{"status":"success","output":""}')
    )

    ollama = MagicMock()
    ollama.post = AsyncMock(
        side_effect=[
            _make_ollama_response(
                tool_calls=[
                    {"function": {"name": "execute_bpy", "arguments": {"code": "pass"}}}
                ]
            ),
            _make_ollama_response(content="Here is your script", tool_calls=[]),
        ]
    )

    mock_sse, mock_cs = _make_mcp_patches(session)
    with (
        patch("app.agent.loop.sse_client", mock_sse),
        patch("app.agent.loop.ClientSession", mock_cs),
    ):
        result = await run_agent_loop(
            AgentRunRequest(steps=["1. add a cube"]),
            ollama,
            _make_settings(),
        )

    assert result.answer == "Here is your script"
    assert result.iteration_limit_reached is False
    assert result.total_iterations == 2
    assert len(result.iterations) == 1
    assert result.iterations[0].tool == "execute_bpy"
    assert result.iterations[0].status == "success"


@pytest.mark.asyncio
async def test_run_agent_loop_continues_after_execute_bpy_failure() -> None:
    session = _make_session()
    session.call_tool = AsyncMock(
        side_effect=[
            _make_tool_call_result('{"status":"error","output":"NameError"}'),
            _make_tool_call_result('{"status":"success","output":""}'),
        ]
    )

    tc = {"function": {"name": "execute_bpy", "arguments": {"code": "pass"}}}
    ollama = MagicMock()
    ollama.post = AsyncMock(
        side_effect=[
            _make_ollama_response(tool_calls=[tc]),
            _make_ollama_response(tool_calls=[tc]),
            _make_ollama_response(content="Fixed", tool_calls=[]),
        ]
    )

    mock_sse, mock_cs = _make_mcp_patches(session)
    with (
        patch("app.agent.loop.sse_client", mock_sse),
        patch("app.agent.loop.ClientSession", mock_cs),
    ):
        result = await run_agent_loop(
            AgentRunRequest(steps=["1. fix the error"]),
            ollama,
            _make_settings(),
        )

    assert result.iteration_limit_reached is False
    assert len(result.iterations) == 2
    assert result.iterations[0].status == "error"
    assert result.iterations[1].status == "success"


@pytest.mark.asyncio
async def test_run_agent_loop_hits_iteration_cap() -> None:
    session = _make_session()
    session.call_tool = AsyncMock(
        return_value=_make_tool_call_result('{"status":"success","output":""}')
    )

    tc = {"function": {"name": "execute_bpy", "arguments": {"code": "pass"}}}
    ollama = MagicMock()
    ollama.post = AsyncMock(return_value=_make_ollama_response(tool_calls=[tc]))

    mock_sse, mock_cs = _make_mcp_patches(session)
    with (
        patch("app.agent.loop.sse_client", mock_sse),
        patch("app.agent.loop.ClientSession", mock_cs),
    ):
        result = await run_agent_loop(
            AgentRunRequest(steps=["1. do something"], max_iterations=3),
            ollama,
            _make_settings(),
        )

    assert result.iteration_limit_reached is True
    assert result.answer is None
    assert result.total_iterations == 3
    assert len(result.iterations) == 3


@pytest.mark.asyncio
async def test_run_agent_loop_per_request_override_overrides_settings_cap() -> None:
    settings = _make_settings()
    assert settings.max_agent_iterations == 10

    session = _make_session()
    session.call_tool = AsyncMock(
        return_value=_make_tool_call_result('{"status":"success","output":""}')
    )

    tc = {"function": {"name": "execute_bpy", "arguments": {"code": "pass"}}}
    ollama = MagicMock()
    ollama.post = AsyncMock(return_value=_make_ollama_response(tool_calls=[tc]))

    mock_sse, mock_cs = _make_mcp_patches(session)
    with (
        patch("app.agent.loop.sse_client", mock_sse),
        patch("app.agent.loop.ClientSession", mock_cs),
    ):
        result = await run_agent_loop(
            AgentRunRequest(steps=["1. do something"], max_iterations=2),
            ollama,
            settings,
        )

    assert result.total_iterations == 2


@pytest.mark.asyncio
async def test_run_agent_loop_mcp_connection_error_raises_503() -> None:
    mock_sse_cm = MagicMock()
    mock_sse_cm.__aenter__ = AsyncMock(side_effect=ConnectionRefusedError("refused"))
    mock_sse_cm.__aexit__ = AsyncMock(return_value=False)
    mock_sse = MagicMock(return_value=mock_sse_cm)

    ollama = MagicMock()

    with patch("app.agent.loop.sse_client", mock_sse):
        with pytest.raises(HTTPException) as exc_info:
            await run_agent_loop(
                AgentRunRequest(steps=["1. do something"]),
                ollama,
                _make_settings(),
            )

    assert exc_info.value.status_code == 503
    assert "MCP connection failed" in exc_info.value.detail


@pytest.mark.asyncio
async def test_run_agent_loop_logs_tool_name_and_status_each_iteration(
    caplog: pytest.LogCaptureFixture,
) -> None:
    session = _make_session()
    session.call_tool = AsyncMock(
        return_value=_make_tool_call_result('{"status":"success","output":""}')
    )

    tc = {"function": {"name": "execute_bpy", "arguments": {"code": "pass"}}}
    ollama = MagicMock()
    ollama.post = AsyncMock(
        side_effect=[
            _make_ollama_response(tool_calls=[tc]),
            _make_ollama_response(content="done", tool_calls=[]),
        ]
    )

    mock_sse, mock_cs = _make_mcp_patches(session)
    with (
        patch("app.agent.loop.sse_client", mock_sse),
        patch("app.agent.loop.ClientSession", mock_cs),
    ):
        import logging

        with caplog.at_level(logging.INFO, logger="app.agent.loop"):
            await run_agent_loop(
                AgentRunRequest(steps=["1. run it"]),
                ollama,
                _make_settings(),
            )

    assert any(
        "execute_bpy" in r.message and "success" in r.message for r in caplog.records
    )


@pytest.mark.asyncio
async def test_run_agent_loop_handles_string_encoded_arguments() -> None:
    session = _make_session()
    session.call_tool = AsyncMock(
        return_value=_make_tool_call_result('{"status":"success","output":""}')
    )

    tc = {"function": {"name": "execute_bpy", "arguments": '{"code": "pass"}'}}
    ollama = MagicMock()
    ollama.post = AsyncMock(
        side_effect=[
            _make_ollama_response(tool_calls=[tc]),
            _make_ollama_response(content="done", tool_calls=[]),
        ]
    )

    mock_sse, mock_cs = _make_mcp_patches(session)
    with (
        patch("app.agent.loop.sse_client", mock_sse),
        patch("app.agent.loop.ClientSession", mock_cs),
    ):
        result = await run_agent_loop(
            AgentRunRequest(steps=["1. run it"]),
            ollama,
            _make_settings(),
        )

    session.call_tool.assert_awaited_once_with(
        "execute_bpy", arguments={"code": "pass"}
    )
    assert result.answer == "done"


@pytest.mark.asyncio
async def test_run_agent_loop_non_execute_bpy_tool_has_ok_status() -> None:
    session = _make_session(tool_names=["introspect_api"])
    session.call_tool = AsyncMock(
        return_value=_make_tool_call_result('{"found": true, "attributes": []}')
    )

    tc = {"function": {"name": "introspect_api", "arguments": {"symbol": "bpy"}}}
    ollama = MagicMock()
    ollama.post = AsyncMock(
        side_effect=[
            _make_ollama_response(tool_calls=[tc]),
            _make_ollama_response(content="done", tool_calls=[]),
        ]
    )

    mock_sse, mock_cs = _make_mcp_patches(session)
    with (
        patch("app.agent.loop.sse_client", mock_sse),
        patch("app.agent.loop.ClientSession", mock_cs),
    ):
        result = await run_agent_loop(
            AgentRunRequest(steps=["1. introspect bpy"]),
            ollama,
            _make_settings(),
        )

    assert result.iterations[0].status == "ok"
