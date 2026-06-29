"""Unit tests for app/agent/loop.py — pure Python, no real services."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException

from app.agent.loop import (
    _build_initial_messages,
    _build_rag_messages,
    _extract_bpy_output,
    _extract_tool_status,
    _format_tool_content,
    _mcp_tools_to_ollama,
    _strip_markdown_fences,
    _try_parse_content_tool_call,
    run_agent_loop,
    run_generate_loop,
)
from app.agent.schemas import AgentGenerateRequest, AgentRunRequest
from app.core.config import Settings
from app.retrieval.schemas import SearchResponse
from scripts.inventory import BLENDER_VERSION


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


# ── _try_parse_content_tool_call ─────────────────────────────────────────────


def test_try_parse_content_tool_call_valid() -> None:
    result = _try_parse_content_tool_call(
        '{"name": "execute_bpy", "arguments": {"code": "pass"}}'
    )
    assert result is not None
    assert result["function"]["name"] == "execute_bpy"
    assert result["function"]["arguments"] == {"code": "pass"}


def test_try_parse_content_tool_call_empty_string_returns_none() -> None:
    assert _try_parse_content_tool_call("") is None


def test_try_parse_content_tool_call_plain_text_returns_none() -> None:
    assert _try_parse_content_tool_call("Here is my final answer.") is None


def test_try_parse_content_tool_call_invalid_json_returns_none() -> None:
    assert _try_parse_content_tool_call("{not json}") is None


def test_try_parse_content_tool_call_missing_arguments_returns_none() -> None:
    assert _try_parse_content_tool_call('{"name": "execute_bpy"}') is None


def test_try_parse_content_tool_call_missing_name_returns_none() -> None:
    assert _try_parse_content_tool_call('{"arguments": {"code": "pass"}}') is None


def test_try_parse_content_tool_call_arguments_not_dict_returns_none() -> None:
    assert (
        _try_parse_content_tool_call('{"name": "execute_bpy", "arguments": "pass"}')
        is None
    )


def test_try_parse_content_tool_call_markdown_wrapped() -> None:
    content = '```json\n{"name": "execute_bpy", "arguments": {"code": "pass"}}\n```'
    result = _try_parse_content_tool_call(content)
    assert result is not None
    assert result["function"]["name"] == "execute_bpy"
    assert result["function"]["arguments"] == {"code": "pass"}


def test_try_parse_content_tool_call_markdown_no_language_tag() -> None:
    content = '```\n{"name": "execute_bpy", "arguments": {"code": "pass"}}\n```'
    result = _try_parse_content_tool_call(content)
    assert result is not None
    assert result["function"]["name"] == "execute_bpy"


def test_try_parse_content_tool_call_markdown_unclosed_returns_none() -> None:
    assert _try_parse_content_tool_call("```json\n{not closed}") is None


def test_try_parse_content_tool_call_arguments_as_json_string() -> None:
    content = '{"name": "execute_bpy", "arguments": "{\\"code\\": \\"pass\\"}"}'
    result = _try_parse_content_tool_call(content)
    assert result is not None
    assert result["function"]["arguments"] == {"code": "pass"}


def test_try_parse_content_tool_call_arguments_invalid_json_str_none() -> None:
    content = '{"name": "execute_bpy", "arguments": "not-json"}'
    assert _try_parse_content_tool_call(content) is None


# ── run_agent_loop — content-fallback tool dispatch ──────────────────────────


@pytest.mark.asyncio
async def test_run_agent_loop_dispatches_tool_when_model_writes_json_in_content() -> (
    None
):
    """Phase 3: model puts tool call in content field; loop should still dispatch."""
    session = _make_session()
    session.call_tool = AsyncMock(
        return_value=_make_tool_call_result('{"status":"success","output":"ok"}')
    )

    ollama = MagicMock()
    # First response: tool call as JSON text in content, tool_calls=[]
    ollama.post = AsyncMock(
        side_effect=[
            _make_ollama_response(
                content='{"name": "execute_bpy", "arguments": {"code": "pass"}}',
                tool_calls=[],
            ),
            _make_ollama_response(content="Done.", tool_calls=[]),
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

    session.call_tool.assert_awaited_once_with(
        "execute_bpy", arguments={"code": "pass"}
    )
    assert result.answer == "Done."
    assert len(result.iterations) == 1
    assert result.iterations[0].tool == "execute_bpy"


@pytest.mark.asyncio
async def test_run_generate_loop_dispatches_tool_from_content_fallback() -> None:
    """Phase 3 generate: model puts tool call in content field; loop dispatches."""
    session = _make_session()
    session.call_tool = AsyncMock(
        return_value=_make_tool_call_result('{"status":"success","output":"cube ok"}')
    )

    ollama = MagicMock()
    ollama.post = AsyncMock(
        side_effect=[
            _make_ollama_response(
                content='{"name": "execute_bpy", "arguments": {"code": "pass"}}',
                tool_calls=[],
            ),
            _make_ollama_response(content="import bpy", tool_calls=[]),
        ]
    )

    mock_sse, mock_cs = _make_mcp_patches(session)
    with (
        patch("app.agent.loop.sse_client", mock_sse),
        patch("app.agent.loop.ClientSession", mock_cs),
        patch(
            "app.agent.loop.hybrid_search",
            new_callable=AsyncMock,
            return_value=_make_search_response(),
        ),
    ):
        result = await run_generate_loop(
            AgentGenerateRequest(task="add a cube", version=BLENDER_VERSION),
            MagicMock(),
            ollama,
            _make_settings(),
        )

    session.call_tool.assert_awaited_once_with(
        "execute_bpy", arguments={"code": "pass"}
    )
    assert result.winning_iteration == 1
    assert result.blender_output == "cube ok"


# ── _extract_tool_status ─────────────────────────────────────────────────────


def test_extract_tool_status_execute_bpy_success() -> None:
    assert (
        _extract_tool_status("execute_bpy", '{"status":"success","output":""}')
        == "success"
    )


def test_extract_tool_status_execute_bpy_error() -> None:
    assert (
        _extract_tool_status(
            "execute_bpy", '{"status":"error","output":"Traceback..."}'
        )
        == "error"
    )


def test_extract_tool_status_introspect_api_with_error_key() -> None:
    assert (
        _extract_tool_status("introspect_api", '{"found":false,"error":"timed out"}')
        == "error"
    )


def test_extract_tool_status_introspect_api_not_found_no_error_key() -> None:
    # {"found": false} without "error" key is a normal not-found result, not a failure
    assert (
        _extract_tool_status(
            "introspect_api", '{"found":false,"symbol":"bpy.x","version":"5.1"}'
        )
        == "ok"
    )


def test_extract_tool_status_get_scene_state_with_error_key() -> None:
    assert (
        _extract_tool_status(
            "get_scene_state", '{"objects":[],"error":"Blender not found"}'
        )
        == "error"
    )


def test_extract_tool_status_get_scene_state_ok() -> None:
    assert (
        _extract_tool_status("get_scene_state", '{"objects":[{"name":"Cube"}]}') == "ok"
    )


def test_extract_tool_status_invalid_json_returns_ok() -> None:
    assert _extract_tool_status("execute_bpy", "not json") == "ok"


# ── _format_tool_content ─────────────────────────────────────────────────────


def test_format_tool_content_error_adds_prefix() -> None:
    out = _format_tool_content("error", '{"status":"error","output":"boom"}')
    assert out.startswith("[TOOL ERROR]\n")
    assert "boom" in out


def test_format_tool_content_ok_returns_unchanged() -> None:
    raw = '{"found":true}'
    assert _format_tool_content("ok", raw) == raw


def test_format_tool_content_success_returns_unchanged() -> None:
    raw = '{"status":"success","output":""}'
    assert _format_tool_content("success", raw) == raw


# ── run_agent_loop — error surfacing integration ─────────────────────────────


@pytest.mark.asyncio
async def test_run_agent_loop_introspect_api_error_gets_error_status() -> None:
    session = _make_session(tool_names=["introspect_api"])
    session.call_tool = AsyncMock(
        return_value=_make_tool_call_result('{"found":false,"error":"timed out"}')
    )
    tc = {"function": {"name": "introspect_api", "arguments": {"symbol": "bpy.bad"}}}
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
            AgentRunRequest(steps=["1. introspect bad symbol"]),
            ollama,
            _make_settings(),
        )
    assert result.iterations[0].status == "error"


@pytest.mark.asyncio
async def test_run_agent_loop_error_tool_message_has_prefix() -> None:
    session = _make_session()
    session.call_tool = AsyncMock(
        return_value=_make_tool_call_result(
            '{"status":"error","output":"NameError: x"}'
        )
    )
    tc = {"function": {"name": "execute_bpy", "arguments": {"code": "x"}}}
    ollama = MagicMock()
    captured_messages: list[dict] = []

    async def capture_post(url: str, **kwargs: object) -> MagicMock:
        msgs = kwargs.get("json", {}).get("messages", [])  # type: ignore[union-attr]
        captured_messages.extend(msgs)
        if len(captured_messages) < 4:
            return _make_ollama_response(tool_calls=[tc])
        return _make_ollama_response(content="fixed", tool_calls=[])

    ollama.post = AsyncMock(side_effect=capture_post)
    mock_sse, mock_cs = _make_mcp_patches(session)
    with (
        patch("app.agent.loop.sse_client", mock_sse),
        patch("app.agent.loop.ClientSession", mock_cs),
    ):
        await run_agent_loop(
            AgentRunRequest(steps=["1. run bad code"], max_iterations=2),
            ollama,
            _make_settings(),
        )
    tool_messages = [m for m in captured_messages if m.get("role") == "tool"]
    assert any("[TOOL ERROR]" in m["content"] for m in tool_messages)


@pytest.mark.asyncio
async def test_run_agent_loop_call_tool_exception_continues_loop() -> None:
    session = _make_session()
    session.call_tool = AsyncMock(side_effect=RuntimeError("connection dropped"))
    tc = {"function": {"name": "execute_bpy", "arguments": {"code": "pass"}}}
    ollama = MagicMock()
    ollama.post = AsyncMock(
        side_effect=[
            _make_ollama_response(tool_calls=[tc]),
            _make_ollama_response(content="recovered", tool_calls=[]),
        ]
    )
    mock_sse, mock_cs = _make_mcp_patches(session)
    with (
        patch("app.agent.loop.sse_client", mock_sse),
        patch("app.agent.loop.ClientSession", mock_cs),
    ):
        result = await run_agent_loop(
            AgentRunRequest(steps=["1. do something"]),
            ollama,
            _make_settings(),
        )
    assert result.iterations[0].status == "error"
    assert result.answer == "recovered"
    assert result.iteration_limit_reached is False


@pytest.mark.asyncio
async def test_run_agent_loop_error_iteration_logged_at_warning(
    caplog: pytest.LogCaptureFixture,
) -> None:
    import logging

    session = _make_session()
    session.call_tool = AsyncMock(
        return_value=_make_tool_call_result('{"status":"error","output":"SyntaxError"}')
    )
    tc = {"function": {"name": "execute_bpy", "arguments": {"code": "???"}}}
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
        with caplog.at_level(logging.WARNING, logger="app.agent.loop"):
            await run_agent_loop(
                AgentRunRequest(steps=["1. bad code"]),
                ollama,
                _make_settings(),
            )
    assert any(r.levelno == logging.WARNING for r in caplog.records)
    assert any(
        "execute_bpy" in r.message
        for r in caplog.records
        if r.levelno == logging.WARNING
    )


@pytest.mark.asyncio
async def test_run_agent_loop_success_iteration_not_logged_at_warning(
    caplog: pytest.LogCaptureFixture,
) -> None:
    import logging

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
        with caplog.at_level(logging.WARNING, logger="app.agent.loop"):
            await run_agent_loop(
                AgentRunRequest(steps=["1. good code"]),
                ollama,
                _make_settings(),
            )
    assert not any(r.levelno == logging.WARNING for r in caplog.records)


def _make_search_response(results: list | None = None) -> SearchResponse:
    return SearchResponse(query="task", results=results or [])


# ── _build_rag_messages ──────────────────────────────────────────────────────


def test_build_rag_messages_system_prompt_mentions_bpy_and_docs() -> None:
    messages = _build_rag_messages("add a cube", "chunk content here")
    assert messages[0]["role"] == "system"
    assert "bpy" in messages[0]["content"]
    assert "documentation" in messages[0]["content"].lower()


def test_build_rag_messages_user_message_contains_context_block_and_task() -> None:
    messages = _build_rag_messages("add a cube", "DOC BLOCK")
    user_content = messages[1]["content"]
    assert "DOC BLOCK" in user_content
    assert "add a cube" in user_content


# ── _extract_bpy_output ──────────────────────────────────────────────────────


def test_extract_bpy_output_returns_output_field() -> None:
    result = _extract_bpy_output('{"status":"error","output":"NameError: x"}')
    assert result == "NameError: x"


def test_extract_bpy_output_returns_raw_on_invalid_json() -> None:
    result = _extract_bpy_output("not json")
    assert result == "not json"


def test_extract_bpy_output_returns_empty_string_when_output_missing() -> None:
    result = _extract_bpy_output('{"status":"success"}')
    assert result == ""


# ── run_generate_loop ────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_run_generate_loop_happy_path_winning_iteration_is_set() -> None:
    session = _make_session()
    session.call_tool = AsyncMock(
        return_value=_make_tool_call_result(
            '{"status":"success","output":"Blender ran OK"}'
        )
    )
    tc = {"function": {"name": "execute_bpy", "arguments": {"code": "pass"}}}
    ollama = MagicMock()
    ollama.post = AsyncMock(
        side_effect=[
            _make_ollama_response(tool_calls=[tc]),
            _make_ollama_response(content="import bpy\n# script", tool_calls=[]),
        ]
    )
    mock_sse, mock_cs = _make_mcp_patches(session)
    search_response = _make_search_response()
    with (
        patch("app.agent.loop.sse_client", mock_sse),
        patch("app.agent.loop.ClientSession", mock_cs),
        patch(
            "app.agent.loop.hybrid_search",
            new_callable=AsyncMock,
            return_value=search_response,
        ),
    ):
        result = await run_generate_loop(
            AgentGenerateRequest(task="add a cube", version=BLENDER_VERSION),
            MagicMock(),
            ollama,
            _make_settings(),
        )

    assert result.script == "pass"
    assert result.blender_output == "Blender ran OK"
    assert result.winning_iteration == 1
    assert result.iteration_limit_reached is False
    assert result.last_error is None


@pytest.mark.asyncio
async def test_run_generate_loop_retries_after_execute_bpy_error() -> None:
    session = _make_session()
    session.call_tool = AsyncMock(
        side_effect=[
            _make_tool_call_result('{"status":"error","output":"NameError"}'),
            _make_tool_call_result('{"status":"success","output":"OK"}'),
        ]
    )
    tc = {"function": {"name": "execute_bpy", "arguments": {"code": "pass"}}}
    ollama = MagicMock()
    ollama.post = AsyncMock(
        side_effect=[
            _make_ollama_response(tool_calls=[tc]),
            _make_ollama_response(tool_calls=[tc]),
            _make_ollama_response(content="fixed script", tool_calls=[]),
        ]
    )
    mock_sse, mock_cs = _make_mcp_patches(session)
    with (
        patch("app.agent.loop.sse_client", mock_sse),
        patch("app.agent.loop.ClientSession", mock_cs),
        patch(
            "app.agent.loop.hybrid_search",
            new_callable=AsyncMock,
            return_value=_make_search_response(),
        ),
    ):
        result = await run_generate_loop(
            AgentGenerateRequest(task="fix it", version=BLENDER_VERSION),
            MagicMock(),
            ollama,
            _make_settings(),
        )

    assert result.winning_iteration == 2
    assert result.blender_output == "OK"
    assert result.last_error is None


@pytest.mark.asyncio
async def test_run_generate_loop_cap_reached_returns_last_error() -> None:
    session = _make_session()
    session.call_tool = AsyncMock(
        return_value=_make_tool_call_result('{"status":"error","output":"SyntaxError"}')
    )
    tc = {"function": {"name": "execute_bpy", "arguments": {"code": "bad"}}}
    ollama = MagicMock()
    ollama.post = AsyncMock(return_value=_make_ollama_response(tool_calls=[tc]))
    mock_sse, mock_cs = _make_mcp_patches(session)
    with (
        patch("app.agent.loop.sse_client", mock_sse),
        patch("app.agent.loop.ClientSession", mock_cs),
        patch(
            "app.agent.loop.hybrid_search",
            new_callable=AsyncMock,
            return_value=_make_search_response(),
        ),
    ):
        result = await run_generate_loop(
            AgentGenerateRequest(
                task="broken task", version=BLENDER_VERSION, max_iterations=2
            ),
            MagicMock(),
            ollama,
            _make_settings(),
        )

    assert result.iteration_limit_reached is True
    assert result.script is None
    assert result.winning_iteration is None
    assert result.blender_output is None
    assert result.last_error == "SyntaxError"


@pytest.mark.asyncio
async def test_run_generate_loop_empty_rag_results_proceeds_without_context() -> None:
    session = _make_session()
    session.call_tool = AsyncMock(
        return_value=_make_tool_call_result('{"status":"success","output":""}')
    )
    tc = {"function": {"name": "execute_bpy", "arguments": {"code": "pass"}}}
    ollama = MagicMock()
    ollama.post = AsyncMock(
        side_effect=[
            _make_ollama_response(tool_calls=[tc]),
            _make_ollama_response(content="script", tool_calls=[]),
        ]
    )
    mock_sse, mock_cs = _make_mcp_patches(session)
    with (
        patch("app.agent.loop.sse_client", mock_sse),
        patch("app.agent.loop.ClientSession", mock_cs),
        patch(
            "app.agent.loop.hybrid_search",
            new_callable=AsyncMock,
            return_value=_make_search_response(results=[]),
        ),
    ):
        result = await run_generate_loop(
            AgentGenerateRequest(task="task", version=BLENDER_VERSION),
            MagicMock(),
            ollama,
            _make_settings(),
        )

    assert result.script == "pass"
    assert result.iteration_limit_reached is False


@pytest.mark.asyncio
async def test_run_generate_loop_mcp_error_raises_503() -> None:
    mock_sse_cm = MagicMock()
    mock_sse_cm.__aenter__ = AsyncMock(side_effect=ConnectionRefusedError("refused"))
    mock_sse_cm.__aexit__ = AsyncMock(return_value=False)
    mock_sse = MagicMock(return_value=mock_sse_cm)

    with (
        patch("app.agent.loop.sse_client", mock_sse),
        patch(
            "app.agent.loop.hybrid_search",
            new_callable=AsyncMock,
            return_value=_make_search_response(),
        ),
    ):
        with pytest.raises(HTTPException) as exc_info:
            await run_generate_loop(
                AgentGenerateRequest(task="task", version=BLENDER_VERSION),
                MagicMock(),
                MagicMock(),
                _make_settings(),
            )

    assert exc_info.value.status_code == 503
    assert "MCP connection failed" in exc_info.value.detail


@pytest.mark.asyncio
async def test_run_generate_loop_rag_collection_missing_raises_404() -> None:
    with patch(
        "app.agent.loop.hybrid_search",
        new_callable=AsyncMock,
        side_effect=HTTPException(status_code=404, detail="Collection not found"),
    ):
        with pytest.raises(HTTPException) as exc_info:
            await run_generate_loop(
                AgentGenerateRequest(task="task", version="0.0.0"),
                MagicMock(),
                MagicMock(),
                _make_settings(),
            )

    assert exc_info.value.status_code == 404


# ── _strip_markdown_fences ───────────────────────────────────────────────────


def test_strip_markdown_fences_plain_code_unchanged() -> None:
    code = "import bpy\nbpy.ops.mesh.primitive_cube_add()"
    assert _strip_markdown_fences(code) == code


def test_strip_markdown_fences_python_fence() -> None:
    text = "```python\nimport bpy\nbpy.ops.mesh.primitive_cube_add()\n```"
    assert (
        _strip_markdown_fences(text) == "import bpy\nbpy.ops.mesh.primitive_cube_add()"
    )


def test_strip_markdown_fences_no_language_tag() -> None:
    text = "```\nimport bpy\n```"
    assert _strip_markdown_fences(text) == "import bpy"


def test_strip_markdown_fences_prose_around_block() -> None:
    text = "Here is the script:\n\n```python\nimport bpy\n```\n\nThis adds a cube."
    assert _strip_markdown_fences(text) == "import bpy"


def test_strip_markdown_fences_empty_string() -> None:
    assert _strip_markdown_fences("") == ""


def test_strip_markdown_fences_no_closing_fence_extracts_partial_block() -> None:
    text = "```python\nimport bpy"
    assert _strip_markdown_fences(text) == "import bpy"


@pytest.mark.asyncio
async def test_run_generate_loop_script_is_executed_code_not_prose_answer() -> None:
    """BUG14: script must be the code actually executed in Blender, not prose."""
    session = _make_session()
    executed_code = (
        "bpy.ops.mesh.primitive_cube_add(size=2.0, location=(0.0, 0.0, 0.0))"
    )
    session.call_tool = AsyncMock(
        return_value=_make_tool_call_result('{"status":"success","output":"OK"}')
    )
    tc = {"function": {"name": "execute_bpy", "arguments": {"code": executed_code}}}
    prose_answer = (
        "Here is a red cube script:\n\n"
        "```python\nimport bpy\n# Different — never executed\n"
        "bpy.ops.mesh.primitive_cube_add()\n```"
    )
    ollama = MagicMock()
    ollama.post = AsyncMock(
        side_effect=[
            _make_ollama_response(tool_calls=[tc]),
            _make_ollama_response(content=prose_answer, tool_calls=[]),
        ]
    )
    mock_sse, mock_cs = _make_mcp_patches(session)
    with (
        patch("app.agent.loop.sse_client", mock_sse),
        patch("app.agent.loop.ClientSession", mock_cs),
        patch(
            "app.agent.loop.hybrid_search",
            new_callable=AsyncMock,
            return_value=_make_search_response(),
        ),
    ):
        result = await run_generate_loop(
            AgentGenerateRequest(task="add a red cube", version=BLENDER_VERSION),
            MagicMock(),
            ollama,
            _make_settings(),
        )

    assert result.script == executed_code
    assert result.winning_iteration == 1


@pytest.mark.asyncio
async def test_run_generate_loop_script_is_executed_code_when_prose_matches() -> None:
    """Script is the executed code arg even when prose also contains valid code."""
    session = _make_session()
    executed_code = "import bpy\nbpy.ops.mesh.primitive_cube_add()"
    session.call_tool = AsyncMock(
        return_value=_make_tool_call_result('{"status":"success","output":"OK"}')
    )
    tc = {"function": {"name": "execute_bpy", "arguments": {"code": executed_code}}}
    ollama = MagicMock()
    ollama.post = AsyncMock(
        side_effect=[
            _make_ollama_response(tool_calls=[tc]),
            _make_ollama_response(content=executed_code, tool_calls=[]),
        ]
    )
    mock_sse, mock_cs = _make_mcp_patches(session)
    with (
        patch("app.agent.loop.sse_client", mock_sse),
        patch("app.agent.loop.ClientSession", mock_cs),
        patch(
            "app.agent.loop.hybrid_search",
            new_callable=AsyncMock,
            return_value=_make_search_response(),
        ),
    ):
        result = await run_generate_loop(
            AgentGenerateRequest(task="add a cube", version=BLENDER_VERSION),
            MagicMock(),
            ollama,
            _make_settings(),
        )

    assert result.script == executed_code
