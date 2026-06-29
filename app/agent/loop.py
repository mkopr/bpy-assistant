from __future__ import annotations

import json
import logging
from typing import Any

import httpx
from fastapi import HTTPException
from mcp import ClientSession
from mcp.client.sse import sse_client
from qdrant_client import AsyncQdrantClient

from app.agent.schemas import (
    AgentGenerateRequest,
    AgentGenerateResponse,
    AgentRunRequest,
    AgentRunResponse,
    IterationLog,
)
from app.agent.service import build_context_block
from app.core.config import Settings
from app.retrieval.service import hybrid_search

logger = logging.getLogger(__name__)

_AGENT_SYSTEM_PROMPT = (
    "Your goal is to produce a Python bpy script that executes "
    "in Blender without errors. "
    "You have access to MCP tools: execute_bpy to run bpy code "
    "in a sandboxed headless Blender instance, "
    "introspect_api to look up live bpy symbol signatures for "
    "the installed Blender version, and "
    "get_scene_state to inspect the current scene objects and materials. "
    "Use these tools iteratively: write a script, execute it, "
    "read any errors, and fix them. "
    "When execute_bpy returns a success status and you are "
    "satisfied the script is correct, "
    "provide your final answer as plain text with no further tool calls."
)


_GENERATE_SYSTEM_PROMPT = (
    "You are a Blender Python scripting assistant. "
    "Your task is to write a working Python script using the bpy module and "
    "verify it executes successfully in Blender.\n\n"
    "You have access to these MCP tools:\n"
    "- execute_bpy(code: str) — executes a COMPLETE Python script in headless "
    "Blender and returns JSON with 'status' ('success' or 'error') and 'output'.\n"
    "- introspect_api(symbol: str) — looks up the signature of a bpy symbol.\n"
    "- get_scene_state() — returns the current Blender scene contents.\n\n"
    "CRITICAL: execute_bpy takes a complete Python script as a string argument. "
    "Always write a full script (starting with 'import bpy') and pass it to "
    "execute_bpy — do NOT pass individual bpy function calls as tool arguments.\n\n"
    "Workflow: "
    "(1) Write a complete Python script. "
    "(2) Call execute_bpy with that script as the 'code' argument. "
    "(3) If status=error, read the error, fix the script, call execute_bpy again. "
    "(4) Once execute_bpy returns status=success, output ONLY the raw Python "
    "source — no markdown fences, no explanations, no further tool calls."
)


def _build_rag_messages(task: str, context_block: str) -> list[dict[str, Any]]:
    return [
        {"role": "system", "content": _GENERATE_SYSTEM_PROMPT},
        {
            "role": "user",
            "content": (
                "Documentation reference:\n\n" + context_block + "\n\nTask: " + task
            ),
        },
    ]


def _strip_markdown_fences(text: str) -> str:
    """Extract code from a ```python ... ``` block, or strip leading/trailing prose."""
    stripped = text.strip()
    if "```" not in stripped:
        return stripped
    lines = stripped.splitlines()
    in_block = False
    code_lines: list[str] = []
    for line in lines:
        if line.strip().startswith("```") and not in_block:
            in_block = True
            continue
        if line.strip() == "```" and in_block:
            break
        if in_block:
            code_lines.append(line)
    return "\n".join(code_lines).strip() if code_lines else stripped


def _extract_python_from_content(content: str) -> str | None:
    """Return Python code from content if it looks like a bpy script, else None."""
    code = _strip_markdown_fences(content.strip())
    indicators = ("import bpy", "bpy.ops.", "bpy.data.", "bpy.context.")
    if any(ind in code for ind in indicators):
        return code
    return None


def _extract_bpy_output(result_text: str) -> str:
    try:
        parsed = json.loads(result_text)
        return str(parsed.get("output", ""))
    except (json.JSONDecodeError, AttributeError):
        return result_text


def _mcp_tools_to_ollama(tools: list[Any]) -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {
                "name": tool.name,
                "description": tool.description or "",
                "parameters": tool.inputSchema,
            },
        }
        for tool in tools
    ]


def _try_parse_content_tool_call(content: str) -> dict[str, Any] | None:
    """Return an Ollama-format tool_call dict when content is a JSON tool call.

    Some models (e.g. qwen2.5-coder:7b) write the intended tool call as a
    JSON blob in the content field instead of populating tool_calls.  Handles
    content wrapped in a markdown code block (```json ... ```) and arguments
    serialised as a nested JSON string.
    """
    if not content:
        return None
    stripped = content.strip()
    if stripped.startswith("```"):
        lines = stripped.splitlines()
        if len(lines) >= 2 and lines[-1].strip() == "```":
            stripped = "\n".join(lines[1:-1]).strip()
        else:
            return None
    try:
        parsed = json.loads(stripped)
    except json.JSONDecodeError:
        return None
    if not isinstance(parsed, dict):
        return None
    name = parsed.get("name")
    arguments = parsed.get("arguments")
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments)
        except json.JSONDecodeError:
            return None
    if isinstance(name, str) and isinstance(arguments, dict):
        return {"function": {"name": name, "arguments": arguments}}
    return None


def _build_initial_messages(steps: list[str]) -> list[dict[str, Any]]:
    return [
        {"role": "system", "content": _AGENT_SYSTEM_PROMPT},
        {
            "role": "user",
            "content": "Complete the following plan step by step "
            "using the available tools:\n\n" + "\n".join(steps),
        },
    ]


def _extract_tool_status(tool_name: str, result_text: str) -> str:
    """Return 'error' when the tool response signals failure, else 'ok' or 'success'."""
    try:
        parsed = json.loads(result_text)
        if tool_name == "execute_bpy":
            return str(parsed.get("status", "ok"))
        if "error" in parsed:
            return "error"
    except (json.JSONDecodeError, AttributeError):
        pass
    return "ok"


def _format_tool_content(status: str, result_text: str) -> str:
    """Prefix error results with [TOOL ERROR] so the model distinguishes failures."""
    if status == "error":
        return f"[TOOL ERROR]\n{result_text}"
    return result_text


async def run_agent_loop(
    request: AgentRunRequest,
    ollama: httpx.AsyncClient,
    settings: Settings,
) -> AgentRunResponse:
    cap = (
        request.max_iterations
        if request.max_iterations is not None
        else settings.max_agent_iterations
    )

    try:
        async with sse_client(settings.mcp_server_url) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools_result = await session.list_tools()
                ollama_tools = _mcp_tools_to_ollama(tools_result.tools)

                messages = _build_initial_messages(request.steps)
                iteration_logs: list[IterationLog] = []

                for i in range(1, cap + 1):
                    try:
                        response = await ollama.post(
                            "/api/chat",
                            json={
                                "model": settings.generation_model,
                                "messages": messages,
                                "tools": ollama_tools,
                                "stream": False,
                                "options": {"num_ctx": settings.ollama_context_window},
                            },
                        )
                        response.raise_for_status()
                    except httpx.HTTPStatusError as exc:
                        raise HTTPException(
                            status_code=503, detail=f"Model call failed: {exc}"
                        )

                    data = response.json()
                    message = data["message"]
                    tool_calls = message.get("tool_calls") or []

                    if not tool_calls:
                        fallback = _try_parse_content_tool_call(
                            message.get("content", "")
                        )
                        if fallback:
                            logger.debug(
                                "agent iteration=%d content-fallback detected", i
                            )
                            tool_calls = [fallback]

                    if not tool_calls:
                        return AgentRunResponse(
                            answer=message.get("content", ""),
                            iterations=iteration_logs,
                            iteration_limit_reached=False,
                            total_iterations=i,
                        )

                    tool_call = tool_calls[0]
                    tool_name: str = tool_call["function"]["name"]
                    raw_args: Any = tool_call["function"]["arguments"]
                    args: dict[str, Any] = (
                        json.loads(raw_args) if isinstance(raw_args, str) else raw_args
                    )

                    try:
                        call_result = await session.call_tool(tool_name, arguments=args)
                        result_text: str = (
                            getattr(call_result.content[0], "text", "")
                            if call_result.content
                            else ""
                        )
                        status = _extract_tool_status(tool_name, result_text)
                    except Exception as exc:
                        result_text = f"MCP transport error calling {tool_name}: {exc}"
                        status = "error"

                    if status == "error":
                        logger.warning(
                            "agent iteration=%d tool=%s arguments=%r"
                            " status=%s detail=%r",
                            i,
                            tool_name,
                            args,
                            status,
                            result_text[:200],
                        )
                    else:
                        logger.info(
                            "agent iteration=%d tool=%s arguments=%r status=%s",
                            i,
                            tool_name,
                            args,
                            status,
                        )

                    iteration_logs.append(
                        IterationLog(
                            iteration=i,
                            tool=tool_name,
                            arguments=args,
                            status=status,
                        )
                    )

                    messages.append(
                        {
                            "role": "assistant",
                            "content": message.get("content", ""),
                            "tool_calls": tool_calls,
                        }
                    )
                    messages.append(
                        {
                            "role": "tool",
                            "content": _format_tool_content(status, result_text),
                            "name": tool_name,
                        }
                    )

                return AgentRunResponse(
                    answer=None,
                    iterations=iteration_logs,
                    iteration_limit_reached=True,
                    total_iterations=cap,
                )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=503, detail=f"MCP connection failed: {exc}"
        ) from exc


async def run_generate_loop(
    request: AgentGenerateRequest,
    qdrant: AsyncQdrantClient,
    ollama: httpx.AsyncClient,
    settings: Settings,
) -> AgentGenerateResponse:
    search_result = await hybrid_search(
        query=request.task,
        version=request.version,
        limit=request.limit,
        qdrant=qdrant,
        ollama=ollama,
        embedding_model=settings.embedding_model,
        rerank=request.rerank,
    )

    token_budget = settings.ollama_context_window - 1024
    context_block = build_context_block(search_result.results, token_budget)

    cap = (
        request.max_iterations
        if request.max_iterations is not None
        else settings.max_agent_iterations
    )

    try:
        async with sse_client(settings.mcp_server_url) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools_result = await session.list_tools()
                ollama_tools = _mcp_tools_to_ollama(tools_result.tools)

                messages = _build_rag_messages(request.task, context_block)
                iteration_logs: list[IterationLog] = []
                last_success_iteration: int | None = None
                last_success_output: str | None = None
                last_success_code: str | None = None
                last_error_output: str | None = None

                for i in range(1, cap + 1):
                    try:
                        response = await ollama.post(
                            "/api/chat",
                            json={
                                "model": settings.generation_model,
                                "messages": messages,
                                "tools": ollama_tools,
                                "stream": False,
                                "options": {"num_ctx": settings.ollama_context_window},
                            },
                        )
                        response.raise_for_status()
                    except httpx.HTTPStatusError as exc:
                        raise HTTPException(
                            status_code=503, detail=f"Model call failed: {exc}"
                        )

                    data = response.json()
                    message = data["message"]
                    tool_calls = message.get("tool_calls") or []

                    if not tool_calls:
                        content = message.get("content", "")
                        fallback = _try_parse_content_tool_call(content)
                        if fallback:
                            logger.debug(
                                "generate iteration=%d content-fallback detected", i
                            )
                            tool_calls = [fallback]

                    if not tool_calls:
                        content = message.get("content", "")
                        if last_success_code is None:
                            python_code = _extract_python_from_content(content)
                            if python_code:
                                logger.debug(
                                    "generate iteration=%d python-autoinjection detected",
                                    i,
                                )
                                tool_calls = [
                                    {
                                        "function": {
                                            "name": "execute_bpy",
                                            "arguments": {"code": python_code},
                                        }
                                    }
                                ]

                    if not tool_calls:
                        return AgentGenerateResponse(
                            script=last_success_code,
                            blender_output=last_success_output,
                            winning_iteration=last_success_iteration,
                            last_error=None,
                            iterations=iteration_logs,
                            iteration_limit_reached=False,
                            total_iterations=i,
                        )

                    tool_call = tool_calls[0]
                    tool_name: str = tool_call["function"]["name"]
                    raw_args: Any = tool_call["function"]["arguments"]
                    args: dict[str, Any] = (
                        json.loads(raw_args) if isinstance(raw_args, str) else raw_args
                    )

                    try:
                        call_result = await session.call_tool(tool_name, arguments=args)
                        result_text: str = (
                            getattr(call_result.content[0], "text", "")
                            if call_result.content
                            else ""
                        )
                        status = _extract_tool_status(tool_name, result_text)
                    except Exception as exc:
                        result_text = f"MCP transport error calling {tool_name}: {exc}"
                        status = "error"

                    if tool_name == "execute_bpy":
                        bpy_output = _extract_bpy_output(result_text)
                        if status == "success":
                            last_success_iteration = i
                            last_success_output = bpy_output
                            last_success_code = args.get("code", "")
                        else:
                            last_error_output = bpy_output

                    if status == "error":
                        logger.warning(
                            "agent iteration=%d tool=%s arguments=%r"
                            " status=%s detail=%r",
                            i,
                            tool_name,
                            args,
                            status,
                            result_text[:200],
                        )
                    else:
                        logger.info(
                            "agent iteration=%d tool=%s arguments=%r status=%s",
                            i,
                            tool_name,
                            args,
                            status,
                        )

                    iteration_logs.append(
                        IterationLog(
                            iteration=i,
                            tool=tool_name,
                            arguments=args,
                            status=status,
                        )
                    )

                    messages.append(
                        {
                            "role": "assistant",
                            "content": message.get("content", ""),
                            "tool_calls": tool_calls,
                        }
                    )
                    messages.append(
                        {
                            "role": "tool",
                            "content": _format_tool_content(status, result_text),
                            "name": tool_name,
                        }
                    )

                return AgentGenerateResponse(
                    script=None,
                    blender_output=None,
                    winning_iteration=None,
                    last_error=last_error_output,
                    iterations=iteration_logs,
                    iteration_limit_reached=True,
                    total_iterations=cap,
                )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=503, detail=f"MCP connection failed: {exc}"
        ) from exc
