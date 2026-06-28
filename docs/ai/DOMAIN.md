# Domain glossary

**bpy** — the Python API bundled with Blender for scripting scenes, meshes, materials, and
operators. Only valid inside a Blender process; `import bpy` in plain Python raises
`ModuleNotFoundError`.

**chunk** — a text fragment produced by splitting a documentation page, sized to fit the
embedding model's context window. Large pages are sub-split; small ones inherit parent symbol
context so the model can resolve FQ names.

**embedding** — a fixed-length float vector produced by the embedding model (`nomic-embed-text`)
encoding semantic meaning. Vectors for similar concepts cluster together in high-dimensional
space. The same model must be used at index time and query time.

**dense search / vector search** — nearest-neighbour lookup in Qdrant's HNSW index over
embedding vectors. Fast and semantically aware but can miss exact keyword or symbol matches.

**sparse search / BM25 search** — keyword-frequency-based retrieval using the BM25 algorithm.
Complements dense search for exact symbol names (`bpy.ops.mesh.primitive_cube_add`) and
version-specific terms that may not have strong semantic neighbours.

**RRF (Reciprocal Rank Fusion)** — a score-free method for merging ranked lists from multiple
retrievers. Each document's final score is the sum of `1 / (rank + k)` across lists. Requires
no trained weights and handles incompatible score scales.

**cross-encoder re-ranking** — a second-pass model that scores each `(query, chunk)` pair
jointly, more accurately than the bi-encoder used for retrieval. Applied to the top-k
candidates after RRF to improve precision at acceptable added latency.

**RAG (Retrieval-Augmented Generation)** — the pattern of retrieving relevant chunks,
inserting them as context in the prompt, and generating an answer grounded in those chunks.
Keeps the model from hallucinating version-specific bpy API details.

**MCP (Model Context Protocol)** — a protocol for exposing tools, resources, and prompts to a
model. Transports: stdio (subprocess) and HTTP/SSE (network). This project's MCP server
exposes `execute_bpy`, `introspect_api`, and `get_scene_state`.

**MCP server** — the standalone Python process (`make mcp-server`) that exposes Blender tools to
any MCP-compatible client via the SSE transport. It registers the tool manifest on startup and holds
no persistent state between client connections. Separate from the FastAPI API process.

**tool manifest** — the list of tools returned by the MCP server in response to a `list_tools` call.
Each entry carries a name, a human-readable description (taken from the function docstring), and a
JSON Schema parameter definition (derived from the function signature). Clients use the manifest to
discover what operations the server supports before invoking any tool.

**MCP Python SDK** — the official Anthropic SDK for building MCP servers and clients (PyPI package:
`mcp`). This project uses `FastMCP` from `mcp.server.fastmcp`, a high-level wrapper that derives
tool names, descriptions, and schemas from decorated Python functions automatically.

**lifespan** — FastAPI's async context manager (`@asynccontextmanager`) for startup/shutdown
logic. Resources opened in the `yield`'s before-clause are guaranteed to be closed in the
after-clause even if a startup error occurs.

**HNSW / ANN** — Hierarchical Navigable Small World graph; the approximate nearest-neighbour
index structure used by Qdrant. Trades a small accuracy loss for sub-millisecond query latency
at scale.

**faithfulness** — a RAG evaluation metric measuring whether the generated answer contains
only claims that are supported by the retrieved context. The opposite of hallucination.

**golden set** — a curated set of `(question, expected-answer)` pairs used to evaluate
retrieval and generation quality repeatedly without manual review on every run.

**headless Blender** — a Blender instance launched without a GUI (`blender --background`).
Model-generated bpy runs inside this isolated subprocess; the host file system and real
`.blend` files are not accessible to the script.

**sandboxed execution** — the practice of running model-generated Python code only inside a
throwaway headless Blender subprocess with no access to the host file system or any real `.blend`
files. The subprocess is created fresh for each `execute_bpy` call; a non-zero exit or missing
result JSON causes a clean error return rather than an exception in the MCP server.

**session context** — the persistent Blender scene state shared across `execute_bpy` calls within
the same MCP SSE connection. Each connection gets a temp directory with `session.blend`; Blender
loads this file at the start of each call and saves it back after execution. The `session_id` is
derived from the MCP `Context` object (`ctx.client_id`) and defaults to a process-unique ID if
unavailable.

**scene state** — the set of objects, cameras, lights, and materials present in the session's
Blender scene at a point in time. Queried by the `get_scene_state` MCP tool, which runs a
short-lived headless Blender subprocess against the session's `session.blend` file. The scene
state changes whenever `execute_bpy` adds, removes, or renames objects. Represented as a compact
JSON object: `{"objects": [{"name": "...", "type": "...", "materials": [...]}]}`.

**material slot** — a placeholder on a Blender object that can hold a reference to a material.
An object can have zero or more slots. A slot may be empty (material is null) or occupied
(material has a name). The `get_scene_state` tool reports each object's slot names as a list;
null entries indicate empty slots. Material slots are distinct from the material itself — the
same material can occupy slots on multiple objects.

**introspection merge** — the ingestion step that queries the pinned Blender instance's `bpy`
module to augment chunk metadata with verified symbol signatures and availability flags.
Ensures indexed metadata reflects the actual API at that version.

**arq worker** — a standalone Python process that connects to Redis on startup, polls for queued
jobs, and executes them by calling Ollama for embedding and Qdrant for storage. Started with
`make worker`. Runs independently of the FastAPI API process and shares no in-process state
with it.

**background job** — a unit of ingestion work (a batch of chunks with a target collection name)
enqueued in Redis by the API and processed asynchronously by the arq worker. The submitter
receives a confirmation immediately; processing happens after the API response returns.

**bpy.ops context trap** — `bpy.ops` operators require a UI context (window, area, region) and
raise `RuntimeError` when called headless. File I/O operators such as `bpy.ops.wm.save_as_mainfile`
and `bpy.ops.wm.open_mainfile` are exceptions: they work headless. All other `bpy.ops` usage in
scripts passed to `execute_bpy` will fail. Prefer `bpy.data` API calls (`bpy.data.meshes.new`,
`bpy.data.objects.new`, etc.) for headless scripting.

**job queue** — the Redis-backed list of pending and in-progress ingestion jobs managed by the
arq library. The API writes to the queue; the worker reads from it. Redis persistence ensures
jobs survive both API and worker restarts.

**job lifecycle** — an ingestion job transitions through four states observable via
`GET /api/v1/ingestion/jobs/{job_id}`: `queued` (waiting in Redis), `running` (worker is
embedding chunks), `complete` (all chunks indexed successfully), and `failed` (worker raised
an unhandled exception). The state is derived from arq's `Job.status()` for the lifecycle
value and `Job.result_info().success` to distinguish complete from failed. Running progress
(chunks done vs. total) is stored in the Redis hash `arq:job_progress:{job_id}` with a 7200 s
TTL and read atomically by the status endpoint.

**SSE (Server-Sent Events)** — a browser-native protocol for one-way server-to-client push over a
single long-lived HTTP connection. The wire format is plain text: each event is an `event: TYPE`
line followed by a `data: JSON` line followed by a blank line. Content-Type is `text/event-stream`.
In this project SSE is used on `POST /api/v1/ask` to stream generation tokens to the client as
they arrive from Ollama.

**throughput** — the number of chunks the ingestion pipeline can process per second end-to-end,
including embedding and Qdrant upsert. Bounded primarily by Ollama's embedding throughput at
a given `EMBED_CONCURRENCY`. Measured by `make benchmark-ingestion`.

**time-to-first-token** — the elapsed wall-clock time from the moment the client sends the `POST
/api/v1/ask` request until it receives the first `event: token` event. For this project the
dominant components are hybrid retrieval latency (concurrent dense + sparse via asyncio.gather,
typically 45 ms on a local stack) plus Ollama's prefill latency (time to process the full
prompt before generating the first output token, proportional to prompt token count).
Streaming generation makes this metric observable; in the non-streaming path it was hidden
inside total response latency.

**wall-clock time** — the elapsed real time from the start to the finish of a pipeline stage or
operation, as measured by `time.perf_counter()`. Used in benchmark scripts to identify
bottlenecks. Distinct from CPU time, which excludes waiting for I/O or other processes.

**bpy introspection (MCP)** — the `introspect_api` tool queries the live `bpy` module inside a
headless Blender subprocess and returns a compact JSON summary of a symbol's properties, methods,
and type information. Unlike the Qdrant-backed RAG index, introspection always reflects the exact
Blender version installed on the host. The inner script (`scripts/_bpy_introspect_api_inner.py`)
resolves the dotted symbol path via `getattr` traversal and `bl_rna` / `get_rna_type()` queries
inside the running Blender process.

**live API surface** — the set of attributes, properties, and method signatures exposed by a `bpy`
symbol at runtime, obtained by querying `bpy.types.X.bl_rna` and `bpy.ops.X.get_rna_type()`
inside a running Blender process. Distinct from documentation, which may describe a different
version. The `introspect_api` MCP tool returns this live surface as compact JSON; results are
bounded to 100 members per list and trimmed to `MCP_OUTPUT_LIMIT` characters.

**agent loop** — the iterative observe-act cycle implemented in `app/agent/loop.py` and exposed
at `POST /api/v1/agent/run`. Each iteration the local model selects an MCP tool, the endpoint
calls that tool, and the full result re-enters the model context before the next iteration. The
loop terminates when the model stops calling tools (final answer) or when the iteration cap is
reached.

**observe-act cycle** — the fundamental structure of one agent loop iteration: observe (receive
the accumulated message history including prior tool results), act (select a tool and arguments),
call the tool, and append the result to the context. Borrowed from reinforcement learning
terminology; in this project the "observation" is the Blender output and the "action" is the
next MCP tool call.

**iteration cap** — the maximum number of Ollama `/api/chat` calls the agent loop makes before
stopping. Controlled by `MAX_AGENT_ITERATIONS` (default 10) with a per-request override via the
`max_iterations` field on `AgentRunRequest`. Reaching the cap returns a partial result with
`iteration_limit_reached: true`, not a server error. The cap is checked at the top of every
iteration as required by `.claude/rules/agent.md`.

**tool error surfacing** — the practice of forwarding a failed MCP tool response to the model context unchanged, rather than summarising or replacing it. In bpy-assistant this means the full JSON body (including the raw stderr and Python traceback captured by the Blender subprocess) is the content of the next `"role: tool"` context message. Surfacing verbatim errors is what enables the model to read the exact failure and emit a corrected script rather than guessing.

**traceback propagation** — the path a Python exception takes from inside the headless Blender subprocess back to the model context: the inner script (`_bpy_execute_inner.py`) captures stdout and stderr via `io.StringIO`, includes the traceback in the `"output"` field of the result JSON, `execute_bpy` returns that JSON as its tool response, and the agent loop prepends `"[TOOL ERROR]\n"` and appends the full JSON to the message history. The model receives the exact traceback text on its next call to Ollama `/api/chat`.

**LangGraph** — a Python framework for building stateful, multi-step agent workflows as directed graphs. Each node is a Python function that reads from and writes to a typed state dict; edges (including conditional edges) control which node runs next. In this project LangGraph re-implements the Phase 3 write-run-fix loop as a graph with explicit nodes for model-call and tool-dispatch, making the control flow inspectable and the state schema explicit.

**langchain-mcp-adapters** — a bridge library that connects the Model Context Protocol to the LangChain tool interface. Given an MCP `ClientSession`, it calls `list_tools` and wraps each MCP tool as a LangChain `BaseTool` object with the same name, description, and JSON Schema parameters. In this project it allows LangGraph nodes to invoke `execute_bpy`, `introspect_api`, and `get_scene_state` through the existing MCP server without duplicating the tool definitions.

**graph node** — a named Python function in a LangGraph `StateGraph` that receives the current graph state, performs one unit of work, and returns a partial state update dict. Nodes are registered with `builder.add_node(name, fn)`. In the Phase 4 write-run-fix graph, nodes correspond to model-call (ask Ollama for the next action) and tool-dispatch (call the selected MCP tool).

**graph edge** — a directed connection between two nodes in a `StateGraph` that controls execution order. Unconditional edges (`add_edge`) always proceed from one node to the next. Conditional edges (`add_conditional_edges`) select the next node based on a function that inspects the current state — used to implement the loop-continue vs. terminate decision in the Phase 4 write-run-fix graph.

**graph state** — the typed dictionary (`GraphState` TypedDict) that is threaded through every node of the LangGraph write-run-fix graph. Fields: `messages` (accumulated message history with `add_messages` reducer), `iteration_count` (completed tool dispatches), `iteration_cap` (maximum dispatches for this request), `iteration_logs` (serialised `IterationLog` entries), `success_flag` (True once `execute_bpy` succeeds), and `iteration_limit_reached` (True when count reaches cap). Each node receives the full state and returns a partial update dict; LangGraph merges updates using per-field reducers before passing state to the next node.

**conditional edge** — a LangGraph routing function that reads the current graph state and returns the name of the next node (or `END`). In the Phase 4 write-run-fix graph there are two: `_route_after_model` (routes to `tool_dispatch` if the last message has tool calls, else `END`) and `_route_after_tool` (routes to `model_call` if the iteration cap has not been reached, else `END`). Conditional edges make the loop-continue vs. terminate decision explicit and inspectable without relying on control flow inside a node.

**node transition** — the event that occurs when LangGraph finishes executing a node and evaluates its outgoing edge to determine which node runs next. In the write-run-fix graph, every node transition is logged: `model_call` logs before invoking the model, and `tool_dispatch` logs after receiving the tool result. Reading the server log in order gives the complete execution path through the graph — iteration numbers, tool names, and status values — without inspecting the response body.

**behavior parity** — the property of two agent loop implementations (Phase 3 hand-rolled loop and Phase 4 LangGraph graph) that produce equivalent observable outcomes for the same input: both succeed or both hit the iteration cap, with the same total tool call count and the same tool sequence. Verified by running `make parity-test`. Parity does not require identical internal message histories; it requires identical externally observable `AgentRunResponse` fields.
