# Phase 4 — Design Decisions

Seven decisions made during Phase 4 (US-37 – US-41, BUG-10, BUG-11), each with reasoning and
alternatives considered. See [PHASE4_ACHIEVEMENT.md](PHASE4_ACHIEVEMENT.md) for what was built
and the overall architecture. The detailed quantitative tradeoff comparison between the two
agent loop implementations is in [docs/ai/PHASE4_TRADEOFFS_.md](ai/PHASE4_TRADEOFFS_.md).

---

### 1 — Keep the hand-rolled loop running alongside LangGraph rather than replacing it

The Phase 3 hand-rolled loop (`app/agent/loop.py`, `POST /api/v1/agent/run`) was not removed.
Both the hand-rolled loop and the new LangGraph graph (`app/agent/graph.py`,
`POST /api/v1/agent/graph-run`) run in parallel and are covered by `make parity-test`.

**Why:** The RAG-grounded generation endpoint (`POST /api/v1/agent/generate`) uses
`run_generate_loop` from `loop.py`, which tracks `last_success_iteration`, `last_success_output`,
and `last_error_output` as local state — fields that `GraphState` does not carry. Replacing the
hand-rolled loop entirely would require extending `GraphState` with those three fields, extending
`tool_dispatch_node` to update them on every `execute_bpy` call, and re-testing the generate
endpoint against the graph. That scope belongs to a future story. Keeping both paths running
provides a concrete behavioral comparison, a parity gate (`make parity-test`), and a fallback
if the graph implementation diverges in production.

**Alternative rejected:** Migrate `/agent/generate` to LangGraph in the same phase. Rejected
because it doubled the scope of US-39 without delivering additional observable value — the graph
endpoint only needs to match the behavior of `/agent/run`, not `/agent/generate`.

---

### 2 — `langchain-mcp-adapters` as the MCP-to-LangChain bridge rather than a bespoke wrapper

The binding layer (`app/agent/graph_tools.py`) uses `langchain_mcp_adapters.tools.load_mcp_tools`
to convert the MCP tool manifest into LangChain `BaseTool` objects. No manual `BaseTool`
subclass is written.

**Why:** `load_mcp_tools` reads the tool manifest directly from a live `ClientSession` and
produces `BaseTool` objects with the correct name, description, and JSON Schema. The schema is
the same one the MCP server advertises — there is no risk of it drifting from the server's
actual parameters. Writing a bespoke wrapper would require duplicating the schema conversion
logic and keeping it in sync with the MCP server's type annotations manually.

The adapter connects to the same MCP server process that the Phase 3 client already uses
(`app/mcp/server.py`). No tool logic is duplicated; the MCP server is the single source of
truth for tool names, descriptions, and schemas.

**Alternative rejected:** Manually subclass `BaseTool` for each of the three tools
(`execute_bpy`, `introspect_api`, `get_scene_state`). Rejected because each subclass would
need to maintain its own schema definition alongside the one in `server.py`, creating three
additional files that must be updated whenever a tool signature changes.

---

### 3 — Pin LangGraph and related packages to the resolved minor, not a lower bound only

`pyproject.toml` specifies `langgraph>=1.2.6,<1.3.0`, `langchain-mcp-adapters>=0.3.0,<0.4.0`,
and `langchain-ollama>=1.1.0,<1.2.0` rather than open lower bounds like `>=1.2.6`.

**Why:** LangGraph's `StateGraph.compile()` interface and `ChatOllama`'s `bind_tools` signature
have changed between minor versions of their respective packages. A `>=1.2.6` constraint would
allow `uv` to resolve `langgraph==1.3.x` on a future `make install`, silently breaking
`build_write_run_fix_graph` with no error at import time — only at runtime. Pinning to
`<1.3.0` makes the resolution deterministic and the breakage explicit: if a future phase
requires `1.3.x`, the constraint must be deliberately relaxed, which is the right forcing
function for a compatibility review.

`uv.lock` records the exact resolved versions. `pyproject.toml` constraints define the allowed
range for `uv lock --upgrade`; the lock file is what CI builds against.

**Alternative rejected:** Pin to exact versions (`==1.2.6`). Rejected because patch releases
within the minor typically fix bugs and security issues. Blocking patch updates requires
explicitly bumping the pinned version for every patch release, adding maintenance overhead
without stability benefit.

---

### 4 — `ChatOllama` constructed per-request, not shared in lifespan

`run_graph_loop` constructs a new `ChatOllama` instance on every call to
`POST /api/v1/agent/graph-run` rather than creating one at application startup in the FastAPI
lifespan and injecting it via `Depends()`.

**Why:** LangChain model wrappers like `ChatOllama` manage their own HTTP connection state
internally. Unlike the `httpx.AsyncClient` used by the Phase 3 loop — which was explicitly
designed for reuse across requests — `ChatOllama` does not expose a lifecycle interface for
connection pooling or reuse. Sharing one `ChatOllama` instance across concurrent requests
risks connection state entanglement. Constructing per-request is the documented usage pattern
for LangChain wrapper models.

The construction cost (an `httpx.AsyncClient` built internally) is amortised across the agent
loop's multiple model calls within a single request. The overhead is negligible relative to the
per-call Ollama inference latency.

**Contrast with Phase 3:** The hand-rolled loop in `loop.py` uses the shared `httpx.AsyncClient`
from `app.state.http` (injected via `Depends(get_http_client)`). This is correct because
`httpx.AsyncClient` is explicitly designed for reuse. LangChain wrappers are not.

---

### 5 — `GraphState` TypedDict over a plain dict or dataclass

The graph state schema is a `TypedDict` named `GraphState` rather than a plain `dict[str, Any]`
or a Pydantic `BaseModel`.

**Why:** LangGraph requires its state to be either a `TypedDict` or a Python `dataclass`. A
plain `dict` has no field declarations, so mypy under `--strict` cannot check that nodes return
the expected keys. A Pydantic `BaseModel` is not natively supported by LangGraph's state
machinery — it would require a custom serialiser/deserialiser for the `graph.ainvoke` call.
`TypedDict` gives mypy full static field visibility with zero runtime overhead, and LangGraph
treats it natively.

The `Annotated[list[Any], add_messages]` annotation on the `messages` field is a LangGraph
reducer declaration: the framework merges message lists returned by nodes using the `add_messages`
function rather than replacing the field. This eliminates the explicit `messages.append(...)`
calls that appear at multiple sites in the Phase 3 `run_agent_loop`.

---

### 6 — Two conditional edges (`_route_after_model`, `_route_after_tool`) over a single routing function

The graph uses two separate conditional edge functions — one attached to the `model_call` node
and one attached to the `tool_dispatch` node — rather than a single routing function at a
convergence node.

**Why:** The two decisions are logically independent and read different state:
- `_route_after_model` reads `messages[-1].tool_calls` — a property of the model's output.
- `_route_after_tool` reads `iteration_limit_reached` — a boolean updated by the tool node.

A single convergence node would need to distinguish whether it was reached from `model_call` or
from `tool_dispatch` — either via a state flag or via an additional "last node" field — to
apply the correct routing logic. Two conditional edges keep each decision at its natural site
and make the graph topology self-documenting: after `model_call`, "did the model want a tool?";
after `tool_dispatch`, "has the cap been reached?".

This structure also means each routing function is a pure three-line function that reads one
field from state. Both can be tested in isolation without constructing a full graph.

---

### 7 — Content-fallback handled in both implementations, not only in the graph

BUG-11 added `_try_parse_content_tool_call` to `app/agent/loop.py` and integrated the fallback
into both `run_agent_loop` (Phase 3) and `model_call_node` (Phase 4).

**Why:** The content-fallback behavior is a characteristic of the model (`qwen2.5-coder:7b`),
not of the orchestration framework. If the fallback were added only to the graph, the Phase 3
endpoint would silently diverge on inputs that trigger the model's content-response pattern,
breaking `make parity-test`. Adding it to both implementations preserves parity and means the
bug is genuinely fixed rather than worked around at the framework level.

The integration differs by framework necessity:
- Phase 3 replaces `tool_calls` in the local dict before the dispatch block — plain dict
  manipulation using the existing Ollama response format.
- Phase 4 synthesizes a replacement `AIMessage` with a fabricated `tool_calls` list including
  a `"content_fallback_0"` id and `"type": "tool_call"` key — required because the LangGraph
  message state is typed and the `_route_after_model` edge reads `message.tool_calls`, a
  LangChain property on the `AIMessage` object, not a raw dict key.

The fabricated `id` field (`"content_fallback_0"`) is stable across calls. It is not used for
deduplication; it is only present because `ToolMessage.tool_call_id` must match an `AIMessage`
tool call id for LangChain's message validation to pass.

**Alternative rejected:** A pre-processing step before `graph.ainvoke` that normalises model
responses into canonical tool-call format before inserting them into the graph. Rejected because
it would require intercepting the Ollama API response before LangChain's model wrapper sees it,
which means bypassing `ChatOllama` and losing the `bind_tools` abstraction. Handling the
fallback inside `model_call_node` keeps all model-output normalisation inside the node where
the response is produced.
