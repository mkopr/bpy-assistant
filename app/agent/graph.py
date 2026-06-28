from __future__ import annotations

import json
import logging
from typing import Annotated, Any

from fastapi import HTTPException
from langchain_core.messages import (
    AIMessage,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_core.tools import BaseTool
from langchain_ollama import ChatOllama
from langgraph.graph import END, StateGraph
from langgraph.graph.message import add_messages
from typing_extensions import TypedDict

from app.agent.graph_tools import mcp_tools_session
from app.agent.loop import (
    _AGENT_SYSTEM_PROMPT,
    _extract_tool_status,
    _format_tool_content,
    _try_parse_content_tool_call,
)
from app.agent.schemas import AgentRunRequest, AgentRunResponse, IterationLog
from app.core.config import Settings

logger = logging.getLogger(__name__)


class GraphState(TypedDict):
    messages: Annotated[list[Any], add_messages]
    iteration_count: int
    iteration_cap: int
    iteration_logs: list[dict[str, Any]]
    success_flag: bool
    iteration_limit_reached: bool


def build_write_run_fix_graph(model: ChatOllama, tools: list[BaseTool]) -> Any:
    bound_model = model.bind_tools(tools)
    tool_map: dict[str, BaseTool] = {t.name: t for t in tools}

    async def model_call_node(state: GraphState) -> dict[str, Any]:
        display_iteration = state["iteration_count"] + 1
        logger.info(
            "node=model_call iteration=%d messages_in_context=%d",
            display_iteration,
            len(state["messages"]),
        )
        response = await bound_model.ainvoke(state["messages"])
        if not response.tool_calls and isinstance(response.content, str):
            fallback = _try_parse_content_tool_call(response.content)
            if fallback:
                logger.debug(
                    "node=model_call iteration=%d content-fallback tool_call detected",
                    display_iteration,
                )
                response = AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": fallback["function"]["name"],
                            "args": fallback["function"]["arguments"],
                            "id": "content_fallback_0",
                            "type": "tool_call",
                        }
                    ],
                )
        return {"messages": [response]}

    async def tool_dispatch_node(state: GraphState) -> dict[str, Any]:
        last_message = state["messages"][-1]
        tc = last_message.tool_calls[0]
        tool_name: str = tc["name"]
        args: dict[str, Any] = tc["args"]
        tool_id: str = tc["id"]
        iteration = state["iteration_count"] + 1

        try:
            tool = tool_map[tool_name]
            raw = await tool.ainvoke(args)
            result_text = raw if isinstance(raw, str) else json.dumps(raw)
            status = _extract_tool_status(tool_name, result_text)
        except Exception as exc:
            result_text = f"MCP transport error calling {tool_name}: {exc}"
            status = "error"

        if status == "error":
            logger.warning(
                "node=tool_dispatch iteration=%d tool=%s status=%s detail=%r",
                iteration,
                tool_name,
                status,
                result_text[:200],
            )
        else:
            logger.info(
                "node=tool_dispatch iteration=%d tool=%s status=%s",
                iteration,
                tool_name,
                status,
            )

        tool_msg = ToolMessage(
            content=_format_tool_content(status, result_text),
            tool_call_id=tool_id,
            name=tool_name,
        )
        log_entry = IterationLog(
            iteration=iteration,
            tool=tool_name,
            arguments=args,
            status=status,
        ).model_dump()
        new_success = state["success_flag"] or (
            tool_name == "execute_bpy" and status == "success"
        )
        new_count = state["iteration_count"] + 1
        new_limit = new_count >= state["iteration_cap"]
        return {
            "messages": [tool_msg],
            "iteration_count": new_count,
            "iteration_logs": state["iteration_logs"] + [log_entry],
            "success_flag": new_success,
            "iteration_limit_reached": new_limit,
        }

    def _route_after_model(state: GraphState) -> str:
        last = state["messages"][-1]
        if isinstance(last, AIMessage) and last.tool_calls:
            return "tool_dispatch"
        return END

    def _route_after_tool(state: GraphState) -> str:
        if state["iteration_limit_reached"]:
            return END
        return "model_call"

    graph = StateGraph(GraphState)
    graph.add_node("model_call", model_call_node)
    graph.add_node("tool_dispatch", tool_dispatch_node)
    graph.set_entry_point("model_call")
    graph.add_conditional_edges(
        "model_call",
        _route_after_model,
        {"tool_dispatch": "tool_dispatch", END: END},
    )
    graph.add_conditional_edges(
        "tool_dispatch",
        _route_after_tool,
        {"model_call": "model_call", END: END},
    )
    return graph.compile()


async def run_graph_loop(
    request: AgentRunRequest,
    settings: Settings,
) -> AgentRunResponse:
    cap = (
        request.max_iterations
        if request.max_iterations is not None
        else settings.max_agent_iterations
    )
    try:
        async with mcp_tools_session(settings.mcp_server_url) as tools:
            model = ChatOllama(
                base_url=settings.ollama_base_url,
                model=settings.generation_model,
                num_ctx=settings.ollama_context_window,
            )
            graph = build_write_run_fix_graph(model, tools)
            steps_text = "\n".join(request.steps)
            initial_messages: list[BaseMessage] = [
                SystemMessage(content=_AGENT_SYSTEM_PROMPT),
                HumanMessage(
                    content="Complete the following plan step by step "
                    "using the available tools:\n\n" + steps_text
                ),
            ]
            initial_state: GraphState = {
                "messages": initial_messages,
                "iteration_count": 0,
                "iteration_cap": cap,
                "iteration_logs": [],
                "success_flag": False,
                "iteration_limit_reached": False,
            }
            final_state: GraphState = await graph.ainvoke(initial_state)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=503, detail=f"MCP connection failed: {exc}"
        ) from exc

    logs = [IterationLog(**entry) for entry in final_state["iteration_logs"]]

    if final_state["iteration_limit_reached"]:
        return AgentRunResponse(
            answer=None,
            iterations=logs,
            iteration_limit_reached=True,
            total_iterations=cap,
        )

    last_message = final_state["messages"][-1]
    answer = last_message.content if isinstance(last_message, AIMessage) else ""
    return AgentRunResponse(
        answer=str(answer) if answer else "",
        iterations=logs,
        iteration_limit_reached=False,
        total_iterations=final_state["iteration_count"] + 1,
    )
