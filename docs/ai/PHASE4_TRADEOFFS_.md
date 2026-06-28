# Phase 4 Framework Tradeoff Analysis: LangGraph vs Hand-Rolled Loop

This document captures the concrete tradeoffs between the Phase 3 hand-rolled agent
implementation (`app/agent/loop.py`) and the Phase 4 LangGraph implementation
(`app/agent/graph.py`). Every claim references a specific function name, line range,
node, or edge condition from the actual code. Run `make tradeoffs` or `make parity-test`
to reproduce the behavioral comparison referenced in the final section.

---

## 1. Lines of Orchestration Code

The Phase 3 `run_agent_loop` function in `app/agent/loop.py` spans lines 157–291 (135 lines).
That single function contains the entire orchestration contract: it opens the MCP SSE
connection via `sse_client` + `ClientSession`, calls `session.initialize()`, lists tools,
converts them to Ollama format with `_mcp_tools_to_ollama`, builds the initial message list
with `_build_initial_messages`, runs `for i in range(1, cap + 1)`, calls
`httpx.AsyncClient.post("/api/chat")`, extracts `tool_calls` from the response dict,
dispatches via `session.call_tool`, extracts status with `_extract_tool_status`, appends
`role:assistant` and `role:tool` dicts to `messages`, and returns `AgentRunResponse` on
final answer or cap exhaustion.

The Phase 4 equivalent in `app/agent/graph.py` is distributed across three components:
`GraphState` TypedDict (lines 34–40, 7 lines), `build_write_run_fix_graph` (lines 43–157,
115 lines), and `run_graph_loop` (lines 160–218, 59 lines), totalling **181 lines**.
`run_graph_loop` also imports four helpers from `loop.py` — `_AGENT_SYSTEM_PROMPT`,
`_extract_tool_status`, `_format_tool_content`, `_try_parse_content_tool_call` — rather
than duplicating them. Those 156 shared lines remain in the codebase regardless.

Net result: the LangGraph implementation is **46 lines longer** for equivalent single-loop
behavior. It does not reduce line count; it redistributes responsibility from one imperative
function into named graph components. What the extra lines bought is the subject of the
next section.

---

## 2. What Explicit Graph State Bought

The Phase 3 loop uses a plain Python list named `messages` (loop.py line 175) and four
implicit local scalars — `i` (loop variable), `tool_name`, `status`, and
`last_success_iteration` in `run_generate_loop`. These are invisible outside the for-loop
scope. A reader must trace control flow to determine what state the loop holds at any
given point in execution.

`GraphState` (graph.py lines 34–40) names every piece of loop state explicitly as a
TypedDict field:

- `messages: Annotated[list[Any], add_messages]` — the `add_messages` reducer handles
  append semantics automatically. LangGraph merges returned message lists during state
  updates, so no node needs to manually accumulate the list. Phase 3 requires explicit
  `messages.append(...)` calls at lines 265–278 of loop.py.
- `iteration_count: int` — always a named integer rather than `i`, which is scoped to
  the `for range(1, cap + 1)` block and disappears after the loop.
- `iteration_logs: list[dict[str, Any]]` — an explicit accumulating list rather than a
  local list that is only inspectable once the function returns.
- `success_flag: bool` — makes the first-`execute_bpy`-success condition a named boolean
  rather than a conditional buried in local variable assignments.
- `iteration_limit_reached: bool` — makes the cap condition a named boolean that both
  `_route_after_tool` (lines 138–140) and the response-mapping block (lines 203–217) read
  directly from state, rather than recomputing from the loop index.

The practical gain: any node or routing function can read the full loop state via
`state["field"]` without being inside the for-loop scope. This made `_route_after_tool`
(lines 138–140) a three-line pure function that reads one boolean:

```python
def _route_after_tool(state: GraphState) -> str:
    if state["iteration_limit_reached"]:
        return END
    return "model_call"
```

The equivalent Phase 3 condition is implicit in for-loop exhaustion: the loop ends and the
`return` at line 280 is reached when `range(1, cap + 1)` is exhausted. There is no named
boolean to query; the cap is only observable by the fact that execution reached line 280.

---

## 3. What LangGraph Made Harder to Inspect or Debug

Three concrete cases from this implementation:

**Case 1: Mid-loop exceptions and early returns.**
Phase 3 can raise `HTTPException` at any point inside the for-loop: line 192–193 on Ollama
`httpx.HTTPStatusError`, and lines 287–291 on MCP transport failure. The exception
propagates directly through FastAPI's exception middleware and yields HTTP 503. In Phase 4,
`model_call_node` and `tool_dispatch_node` return dicts; they cannot raise `HTTPException`
from inside graph execution in a way that FastAPI intercepts normally. Exceptions raised
inside a node propagate as Python exceptions through `graph.ainvoke` and are caught in the
outer `try/except` block in `run_graph_loop` (lines 194–199). The distinction matters: in
Phase 3 the 503 response is constructed by the node itself at the raise site; in Phase 4 it
is constructed by the `run_graph_loop` outer handler, one call frame removed. A developer
adding a new failure mode must understand this boundary — otherwise they may expect an
HTTPException raised inside a node to propagate to FastAPI, and it will not.

**Case 2: Content-fallback for qwen2.5-coder:7b.**
Phase 3 handles the content-fallback in loop.py lines 200–208 by replacing `tool_calls`
with the parsed result from `_try_parse_content_tool_call` in a local variable — the
fallback is a plain dict with `function.name` and `function.arguments` keys, exactly what
the Ollama API format already uses. Phase 4 must instead synthesize a new `AIMessage`
object with a manually constructed `tool_calls` list (graph.py lines 61–72), including a
fabricated `id` field with the value `"content_fallback_0"` and a `"type": "tool_call"`
field. Constructing this requires knowing the LangChain `AIMessage.tool_calls` schema; the
Phase 3 equivalent requires only knowledge of the Ollama HTTP response dict. If LangChain
changes the `AIMessage.tool_calls` schema in a future version, the fabricated dict may
silently fail to match, producing a no-op tool dispatch with no error message. The Phase 3
dict format is stable because it mirrors the Ollama API specification.

**Case 3: Intermediate state visibility.**
Phase 3 logs every iteration with a single `logger.info` or `logger.warning` call that
includes all fields inline (e.g., loop.py line 248–254: `"agent iteration=%d tool=%s
arguments=%r status=%s"`). Reading a log stream gives a complete picture of loop state at
each iteration. Phase 4 emits two log lines per iteration — one in `model_call_node`
(graph.py lines 49–52) and one in `tool_dispatch_node` (lines 92–106) — but the state
*between* node invocations is held inside the LangGraph executor and is not directly
accessible without calling `graph.get_state()` or configuring a checkpoint store. For this
project that is acceptable because there is no checkpointing configured and iteration count
is low. However, a developer who wants to inspect mid-loop state for a long-running or
multi-step task must add a `MemorySaver` (from `langgraph.checkpoint.memory`) or an
equivalent persistent checkpointer, which adds a dependency and a session-identity concern
(`thread_id`) that Phase 3 has no equivalent for.

---

## 4. Recommendation

**Use the hand-rolled loop (app/agent/loop.py pattern) when:**

- The loop is a single linear chain with no meaningful branching beyond a cap check.
- You need to raise domain-specific `HTTPException` mid-loop and have FastAPI intercept it
  directly at the raise site, not one frame up.
- You are already managing the Ollama HTTP client in lifespan and want to reuse it without
  introducing a LangChain wrapper model.
- The team is more comfortable reading imperative Python than dataflow graph topology.
- The model's tool-call format may deviate from the framework's expected schema (as
  `qwen2.5-coder:7b` does with content-fallback), and you prefer handling it with plain
  dict manipulation rather than synthesizing LangChain message objects.

**Use LangGraph (app/agent/graph.py pattern) when:**

- The control flow has multiple named states that benefit from being explicit — the
  six-field `GraphState` was worth the overhead once `iteration_logs`, `success_flag`, and
  `iteration_limit_reached` all needed to be independently readable outside the loop body.
- You want the graph topology to be introspectable via tooling (LangSmith, compiled graph
  visualization) without reading source code.
- The loop will later be extended with parallel branches — LangGraph handles branch
  fan-out through conditional edge routing with no control-flow change to existing nodes,
  whereas Phase 3 would require nested `if/else` inside the for-loop.
- Checkpointing or mid-run state inspection is a requirement (long-running tasks, resumable
  workflows).

**For this project specifically:** both implementations are kept in parallel rather than
replacing one with the other. The Phase 3 endpoint `/api/v1/agent/run` remains the primary
path for `run_generate_loop` (RAG-grounded generation), which has no Phase 4 equivalent;
the Phase 4 endpoint `/api/v1/agent/graph-run` covers only the `run_agent_loop` equivalent.
Anyone adding a graph-based generate flow would need to extend `GraphState` with
`winning_iteration`, `blender_output`, and `last_error_output` fields and extend
`tool_dispatch_node` to update them on `execute_bpy` success/failure — exactly mirroring
what `run_generate_loop` (loop.py lines 394–400) does with local variables. The additions
are straightforward; this analysis documents where they belong.

---

## Reproducibility

Run `make tradeoffs` (or `make parity-test`) to submit the same three scenarios
(success, fix, cap) to both `/api/v1/agent/run` and `/api/v1/agent/graph-run` and compare
`status_code`, `iteration_limit_reached`, `total_iterations`, and `tool_sequence`. Exit 0
confirms the implementations are behaviorally equivalent for those scenarios. Exit 1 means
they have diverged and the claim of parity in this document is no longer valid. The stack
(`make up`) and MCP server (`make mcp-server`) must be running for the parity test to
execute.
