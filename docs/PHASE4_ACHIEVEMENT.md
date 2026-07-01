# Phase 4 — What Was Built

Phase 4 (user stories US-37 through US-41, plus bug fixes BUG-10 and BUG-11) re-implemented
the Phase 3 hand-rolled write-run-fix agent loop as a LangGraph `StateGraph`, added a parallel
graph-based endpoint, validated behavioral parity between both implementations, and documented
the architectural tradeoffs of the framework choice. The hand-rolled loop (`app/agent/loop.py`)
was not removed; both paths run in parallel and are covered by a dedicated parity test script.

Design decisions and their rationale are in [PHASE4_DESIGN_DECISIONS.md](PHASE4_DESIGN_DECISIONS.md).

---

## What was delivered

### LangGraph environment (US-37)

Three packages were added to `pyproject.toml` as a named Phase 4 group, with versions pinned
to the resolved minor to protect the interfaces used in US-39:

| Package                  | Constraint             | Resolved |
|--------------------------|------------------------|----------|
| `langgraph`              | `>=1.2.6,<1.3.0`       | 1.2.6    |
| `langchain-mcp-adapters` | `>=0.3.0,<0.4.0`       | 0.3.0    |
| `langchain-ollama`       | `>=1.1.0,<1.2.0`       | 1.1.0    |

A minimal single-node echo graph was compiled and invoked in `scripts/verify_langgraph.py` to
confirm the dependency layer resolves and that `StateGraph.compile()` and `graph.ainvoke()`
work in the project's Python 3.13 environment. Six unit tests in
`tests/unit/test_langgraph_env.py` cover compilation, invocation, `add_messages` reducer
semantics, and missing-node error handling.

No FastAPI routes, no MCP connections, and no Ollama calls were added in this story — only the
dependency and smoke-verification layer.

---

### MCP tool binding layer (US-38)

`app/agent/graph_tools.py` provides `mcp_tools_session`, an async context manager that:

1. Opens one MCP SSE connection using the same `sse_client` + `ClientSession` transport already
   used by the Phase 3 hand-rolled loop.
2. Calls `langchain_mcp_adapters.tools.load_mcp_tools(session)` to convert the live MCP tool
   manifest into a list of LangChain `BaseTool` objects.
3. Yields the tool list for use within the `async with` block.
4. Closes the SSE connection on exit.

The three existing tools — `execute_bpy`, `introspect_api`, and `get_scene_state` — are
returned as-is, with names and descriptions taken from the Phase 3 MCP server's manifest.
No tool logic is duplicated or re-implemented; `app/mcp/server.py` is not modified.

One SSE connection is opened per `mcp_tools_session` call. All tool invocations within that
block share the same `ClientSession` — a new connection is not opened for every tool call.

`scripts/bind_mcp_tools.py` is a runnable verification script that connects to the live MCP
server, prints the loaded tool names and descriptions, and invokes `execute_bpy` with
`print("hello")` to confirm end-to-end execution.

---

### Write-run-fix graph (US-39)

`app/agent/graph.py` implements the write-run-fix loop as a LangGraph `StateGraph` and exposes
it at `POST /api/v1/agent/graph-run`.

**GraphState TypedDict** (lines 34–40) holds all loop state explicitly:

| Field | Type | Purpose |
|-------|------|---------|
| `messages` | `Annotated[list[Any], add_messages]` | Accumulated conversation; `add_messages` reducer handles append automatically |
| `iteration_count` | `int` | Current iteration number; incremented by `tool_dispatch_node` |
| `iteration_cap` | `int` | Maximum iterations allowed; set from request or `MAX_AGENT_ITERATIONS` |
| `iteration_logs` | `list[dict[str, Any]]` | Accumulated `IterationLog` entries for the response |
| `success_flag` | `bool` | True once `execute_bpy` returns `"success"` at least once |
| `iteration_limit_reached` | `bool` | Set to True by `tool_dispatch_node` when `iteration_count >= iteration_cap` |

**Graph structure** (built in `build_write_run_fix_graph`):

```
[model_call] ──has tool_calls──► [tool_dispatch] ──cap not reached──► [model_call]
     │                                   │
     │ no tool_calls                     │ cap reached
     ▼                                   ▼
   [END]                               [END]
```

- `model_call_node` invokes `ChatOllama.ainvoke(messages)` with tools bound via
  `model.bind_tools(tools)`. Logs `node=model_call iteration=N messages_in_context=M`.
- `tool_dispatch_node` extracts the first tool call from the last AI message, invokes the
  corresponding `BaseTool.ainvoke(args)`, formats the result with `_format_tool_content`,
  appends a `ToolMessage`, and updates `iteration_count`, `iteration_logs`, `success_flag`,
  and `iteration_limit_reached`. Logs `node=tool_dispatch iteration=N tool=NAME status=S`.
- `_route_after_model` routes to `tool_dispatch` if the last message has tool calls, else `END`.
- `_route_after_tool` routes to `model_call` if the cap has not been reached, else `END`.

**`run_graph_loop`** opens an `mcp_tools_session`, constructs a `ChatOllama` instance
per-request, builds the graph, seeds the initial state with the system prompt and the plan
steps as a `HumanMessage`, calls `graph.ainvoke(initial_state)`, and maps the final state to
an `AgentRunResponse`. Any exception from graph execution is caught and re-raised as HTTP 503.

The endpoint accepts the same request body as `/api/v1/agent/run` and returns the same
`AgentRunResponse` shape. No existing routes or schemas are modified.

Unit test coverage: 363 lines in `tests/unit/test_agent_graph.py`, covering graph compilation,
model-call node routing, tool-dispatch node state updates, cap enforcement, success flag
propagation, and the full `run_graph_loop` function via mocked MCP and model dependencies.

---

### Behavior parity test (US-40)

`scripts/parity_test.py` submits the same three scenario step lists to both
`/api/v1/agent/run` (Phase 3) and `/api/v1/agent/graph-run` (Phase 4) and compares the
observable outcomes: `status_code`, `iteration_limit_reached`, `total_iterations`, and
`tool_sequence` (ordered list of tool names called across iterations). Any divergence is
printed as a `PARITY DIFF` entry; the script exits 0 if all scenarios match, 1 if any differ.

`make parity-test` is the entry point. The stack (`make up`) and MCP server (`make mcp-server`)
must be running. The target is also a prerequisite for `make tradeoffs`.

Unit tests in `tests/unit/test_parity.py` (89 lines) cover the comparison logic and diff
formatting in isolation; integration tests in `tests/integration/test_agent.py` (106 lines)
test both endpoints against the running stack.

The `MAX_AGENT_ITERATIONS` env var and `MCP_SERVER_URL` setting apply to both endpoints
without additional configuration.

---

### Framework tradeoff analysis (US-41)

`docs/ai/PHASE4_TRADEOFFS_.md` documents the concrete differences between the two
implementations, with every claim referencing a specific function, line range, node, or edge
condition:

1. **Lines of orchestration code** — the LangGraph implementation is 46 lines longer (181 vs
   135) for equivalent single-loop behavior. It redistributes responsibility from one
   imperative function into named graph components rather than reducing line count.

2. **What explicit graph state bought** — `GraphState` names every piece of loop state that
   was previously held as implicit local variables or scoped loop variables. The `add_messages`
   reducer eliminates manual list accumulation. Named booleans (`success_flag`,
   `iteration_limit_reached`) make routing decisions readable without tracing control flow.

3. **What LangGraph made harder** — three concrete cases: (a) mid-loop `HTTPException` now
   propagates through `run_graph_loop`'s outer handler rather than FastAPI's exception
   middleware directly; (b) the content-fallback for `qwen2.5-coder:7b` requires synthesizing
   a LangChain `AIMessage` with a fabricated `tool_calls` list, whereas Phase 3 manipulates a
   plain Ollama dict; (c) intermediate loop state is held inside the LangGraph executor and is
   not directly inspectable without configuring a checkpoint store.

4. **Recommendation** — explicit guidance on when to prefer each approach, with the conclusion
   that both implementations are kept in parallel: Phase 3's `/agent/run` remains the primary
   path for RAG-grounded generation; Phase 4's `/agent/graph-run` covers the plan-steps loop.

`make tradeoffs` runs `make parity-test` and then prints the path to the analysis document.
`tests/unit/test_phase4_tradeoffs.py` (44 lines) verifies that the document exists, that the
referenced source files exist, and that key section headings are present.

---

### BUG-10 — MCP service in Docker Compose; 503 host-validation fix

The MCP server was added as a named service (`mcp`) in `docker-compose.yml`. The service uses
the same `Dockerfile` as the API but runs `python -m app.mcp.server`. The Blender binary is
passed in via a bind-mount configured through `BLENDER_DIR` and `BLENDER_BIN` env vars in
`.env`; a `docker-compose.override.yml` block is documented in `.env.example`.

`MCP_SERVER_URL` default was changed from `http://localhost:3000/sse` to
`http://mcp:3000/sse` to match the Docker Compose service name. Local dev (both processes
on host) requires overriding to `http://localhost:3000/sse` in `.env`.

The Dockerfile was updated to copy the three Blender inner scripts
(`scripts/_bpy_execute_inner.py`, `_bpy_get_scene_state_inner.py`,
`_bpy_introspect_api_inner.py`) into the image so the containerised MCP server can reach them.

---

### BUG-11 — Content-fallback parser for qwen2.5-coder:7b

`qwen2.5-coder:7b` occasionally returns a tool call as a JSON blob in the `content` field
rather than in the `tool_calls` field. Without a fallback, the agent loop interprets this as
a final answer and exits, producing an incorrect response.

`_try_parse_content_tool_call(content)` (added to `app/agent/loop.py`) handles:
- Content wrapped in a ` ```json ... ``` ` markdown code block.
- Arguments serialised as a nested JSON string (double-encoded).

It returns an Ollama-format `{"function": {"name": ..., "arguments": {...}}}` dict on success,
`None` otherwise.

The fallback was integrated into both implementations:
- **Phase 3** (`app/agent/loop.py`): if `tool_calls` is empty after the Ollama response is
  parsed, `_try_parse_content_tool_call` is called on the `content` field. A successful parse
  replaces `tool_calls` with the parsed call and the loop continues normally.
- **Phase 4** (`app/agent/graph.py`): `model_call_node` calls the same function and, if the
  fallback succeeds, replaces the response with a new `AIMessage` carrying a synthesized
  `tool_calls` list with a fabricated `"content_fallback_0"` id.

158 lines of new unit tests in `tests/unit/test_agent_loop.py` and 31 lines in
`tests/unit/test_agent_graph.py` cover both paths.

---

## Architecture overview

```
┌──────────────── agent execution paths (Phase 3 + Phase 4, parallel) ─────────────────┐
│                                                                                        │
│  POST /api/v1/agent/run           (Phase 3 — hand-rolled loop)                         │
│      │ build initial messages (system + step list)                                     │
│      │ sse_client(MCP_SERVER_URL) → ClientSession → list_tools()                       │
│      │ _mcp_tools_to_ollama() → Ollama tool format                                    │
│      │                                                                                  │
│      │ ┌── for i in range(1, cap + 1) ────────────────────────────────┐               │
│      │ │  httpx.post("/api/chat", tools=..., stream=False)             │               │
│      │ │      │ tool_calls present? / content-fallback?                │               │
│      │ │      ├── yes: session.call_tool(name, args) via MCP SSE       │               │
│      │ │      │       append [assistant] + [tool] messages             │               │
│      │ │      └── no:  return AgentRunResponse(answer=...)             │               │
│      │ └───────────────────────────────────────────────────────────────┘              │
│                                                                                        │
│  POST /api/v1/agent/graph-run     (Phase 4 — LangGraph StateGraph)                     │
│      │ mcp_tools_session(MCP_SERVER_URL) → [BaseTool, ...]                             │
│      │ ChatOllama(base_url, model, num_ctx) — constructed per-request                 │
│      │ build_write_run_fix_graph(model, tools)                                         │
│      │                                                                                  │
│      │ ┌── StateGraph (compiled) ─────────────────────────────────────┐               │
│      │ │  [model_call] ──tool_calls──► [tool_dispatch] ──loop──► [model_call]         │
│      │ │       │ no tool_calls                │ cap reached                            │
│      │ │       ▼                              ▼                                        │
│      │ │     [END]                          [END]                                      │
│      │ └───────────────────────────────────────────────────────────────┘              │
│      │ graph.ainvoke(initial_state) → final_state → AgentRunResponse                  │
│                                                                                        │
│  POST /api/v1/agent/generate      (Phase 3 — RAG-grounded; no Phase 4 equivalent)      │
│      │ hybrid_search(task, version) → context_block                                   │
│      └── same hand-rolled loop as /agent/run, tracks winning_iteration                │
└────────────────────────────────────────────────────────────────────────────────────────┘

┌──────────────── MCP server (port 3000, SSE transport) ──────────────────────────────┐
│                                                                                      │
│  Phase 3 client: sse_client + ClientSession.call_tool(name, args)                   │
│  Phase 4 client: mcp_tools_session → load_mcp_tools → BaseTool.ainvoke(args)        │
│                                                                                      │
│  Both paths call the same three tools via the same server process                   │
│  (execute_bpy / introspect_api / get_scene_state). app/mcp/server.py unchanged.     │
└──────────────────────────────────────────────────────────────────────────────────────┘

┌──────────────── content-fallback (BUG-11) ──────────────────────────────────────────┐
│                                                                                      │
│  qwen2.5-coder:7b occasionally emits:                                                │
│    content: '{"name": "execute_bpy", "arguments": {"code": "..."}}'                 │
│    tool_calls: []                                                                    │
│                                                                                      │
│  _try_parse_content_tool_call(content) detects this pattern and returns an           │
│  Ollama-format tool_call dict. Phase 3 patches tool_calls in-place; Phase 4         │
│  synthesizes a replacement AIMessage with a fabricated tool_calls list.             │
└──────────────────────────────────────────────────────────────────────────────────────┘
```

---

## Runtime service topology

| Service | Port | Entry point | Stateful |
|---------|------|-------------|----------|
| FastAPI API | 8000 | `make up` | No |
| MCP server | 3000 | `make up` (Docker) / `make mcp-server` (host) | Yes (in-memory session map) |
| Qdrant | 6333 | `make up` | Yes (`qdrant_data` volume) |
| Redis | 6379 | `make up` | Yes (`redis_data` volume) |
| Ollama | 11434 | `make up` | Yes (`ollama_models` volume) |
| arq worker | n/a | `make worker` | No |

After BUG-10, the MCP server is a first-class Docker Compose service (`mcp`) alongside the
existing four services. In Docker Compose mode no separate `make mcp-server` invocation is
needed; the service starts with `make up`. The API reaches the MCP server at
`http://mcp:3000/sse` (Docker service name). Local host-only development still uses
`make mcp-server` with `MCP_SERVER_URL=http://localhost:3000/sse`.

---

## New modules

| Module | Purpose |
|--------|---------|
| `app/agent/graph.py` | `GraphState`, `build_write_run_fix_graph`, `run_graph_loop` |
| `app/agent/graph_tools.py` | `mcp_tools_session` async context manager |
| `scripts/verify_langgraph.py` | Dependency smoke-test: compile and invoke a minimal echo graph |
| `scripts/bind_mcp_tools.py` | End-to-end tool binding verification against the live MCP server |
| `scripts/parity_test.py` | Submit same scenarios to both agent endpoints; compare outcomes |
| `tests/unit/test_langgraph_env.py` | 6 tests for LangGraph dependency layer |
| `tests/unit/test_agent_graph.py` | 363 lines covering graph nodes, routing, and `run_graph_loop` |
| `tests/unit/test_parity.py` | 89 lines covering parity comparison and diff logic |
| `tests/unit/test_phase4_tradeoffs.py` | 44 lines verifying tradeoff doc existence and structure |
| `tests/integration/test_agent.py` | Integration tests for both agent endpoints |
| `docs/ai/PHASE4_TRADEOFFS_.md` | Framework tradeoff analysis with line-level references |

---

## Key invariants

| Invariant | Consequence of violation |
|-----------|-------------------------|
| `ChatOllama` constructed per-request inside `run_graph_loop` | Shared `ChatOllama` instances maintain internal HTTP connection state that becomes invalid across requests |
| `mcp_tools_session` opens one SSE connection per call; all tool invocations share it | New connection per tool invocation adds per-call SSE handshake overhead and per-session Blender session fragmentation |
| `_route_after_model` returns `END` when `tool_calls` is empty | If the model produces no tool call and no final-answer content, the graph exits silently with an empty answer |
| Content-fallback runs before routing; `_try_parse_content_tool_call` never raises | An exception in the fallback parser would propagate as an unhandled graph error, bypassing the outer `run_graph_loop` handler |
| `tool_dispatch_node` increments `iteration_count` and updates `iteration_limit_reached` | The cap check in `_route_after_tool` reads a stale boolean; the graph runs past the cap |
| `MCP_SERVER_URL` uses the Docker service name `http://mcp:3000/sse` when running in Compose | Both the `api` and `mcp` services must be in the same Compose network; the API cannot reach `localhost:3000` from inside the container |
