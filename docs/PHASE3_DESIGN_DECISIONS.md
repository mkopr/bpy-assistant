# Phase 3 — Design Decisions

Eight decisions made during Phase 3 (US-29 – US-36), each with reasoning and alternatives
considered. See [PHASE3_ACHIEVEMENT.md](PHASE3_ACHIEVEMENT.md) for what was built and the
overall architecture.

---

### 1 — Official MCP Python SDK (FastMCP) over a custom wire protocol

The MCP server is built on `mcp.server.fastmcp.FastMCP` rather than a hand-rolled HTTP API
that the agent loop calls directly.

**Why:** The assistant's primary value proposition is compatibility with any MCP-compatible
client, not just the agent loop in this codebase. Using the official SDK means the tools are
discoverable via the standard `list_tools` call, parameters are schema-validated by the SDK
before the handler runs, and any MCP client (Claude Desktop, other agents, debugging tools)
can connect without bespoke integration. FastMCP's `@mcp.tool()` decorator also infers the
JSON schema from the function's type annotations and docstring, eliminating a class of
schema/implementation drift bugs.

**Alternatives rejected:**

| Alternative | Reason |
|-------------|--------|
| Hand-rolled REST endpoints called directly by the loop | No standard discoverability; tight coupling between agent loop and tool implementations |
| JSON-RPC over stdio | Correct for local desktop use but not suitable for a FastAPI-hosted server process that must serve multiple concurrent clients |
| gRPC | Heavy dependency for a three-tool server; no MCP ecosystem compatibility |

---

### 2 — Subprocess per tool call, not a persistent Blender process

Each `execute_bpy`, `introspect_api`, and `get_scene_state` call spawns a fresh Blender
subprocess. Blender exits after completing the inner script; no Blender process is kept alive
between calls.

**Why:** Blender 5.x does not expose a stable IPC socket or REPL mode that an external
process can drive reliably. Attempts to keep a single Blender process running and push code
into it via stdin hit documented limitations: `bpy.ops` operators that require event processing
never return, the interpreter's main loop state becomes inconsistent after unhandled exceptions,
and there is no supported way to interrupt a hung script without killing the process. A
fresh subprocess per call is the approach used by the Phase 1 corpus introspection pipeline
(`scripts/introspect.py`) and it has proven reliable across the entire corpus.

The cost is subprocess startup time (~1-2 s per call). This is acceptable for a tool-calling
agent loop where each iteration involves a model inference call that already takes several
seconds.

**Alternative rejected:** A persistent Blender process managed via a socket or file-based
queue. Prototyped during US-30 discovery; abandoned because Blender's Python interpreter does
not support being interrupted from outside, making timeout and error recovery unreliable.

---

### 3 — Session state via `.blend` file save/load

Session persistence for `execute_bpy` and `get_scene_state` is achieved by having the inner
Blender script save the scene back to `session.blend` at the end of each call and loading that
file at the start of the next call.

**Why:** Given the subprocess-per-call architecture, the only reliable mechanism for carrying
scene state across calls is the `.blend` file. Blender's `.blend` format is the canonical
representation of a complete scene: objects, meshes, materials, modifiers, animations. Saving
and loading it is a single built-in operator call on each side (`bpy.ops.wm.save_as_mainfile`
/ the file is passed as the first positional argument to the Blender command). No serialisation
code is needed; the format handles everything bpy can represent.

Each `BlenderSession` owns a temp directory so sessions are isolated at the filesystem level.
The blend file is empty before the first call; it accumulates state from subsequent
`execute_bpy` calls.

**Alternative rejected:** Serialising scene state to JSON between calls. This would require
deciding which parts of the scene to serialise, writing a custom serialiser, and
deserialising back into bpy objects on the next call. The `.blend` approach is complete by
definition and requires no bespoke serialisation code.

---

### 4 — `asyncio.to_thread` for all subprocess dispatch

All three tool implementations delegate the blocking `subprocess.run` call to
`asyncio.to_thread`. The async MCP tool handler awaits the thread and returns.

**Why:** FastMCP runs on an asyncio event loop. A blocking `subprocess.run` call inside a
`@mcp.tool()` handler — even one that takes only a few seconds — would freeze the event loop
for the duration of the call. During that window, SSE heartbeats are not sent, other tool
calls cannot start, and the FastAPI API (if it shares the process) cannot handle requests.
`asyncio.to_thread` offloads the blocking work to the default thread pool executor, keeping
the event loop responsive.

This pattern mirrors how the Phase 2 embedding worker uses `asyncio.Semaphore` to bound
in-flight Ollama requests without blocking the worker's event loop.

---

### 5 — Two separate processes (FastAPI + MCP server)

The MCP server runs as an independent process (`make mcp-server`), separate from the FastAPI
API (`make up`). The agent loop in the API connects to the MCP server as a client via HTTP SSE.

**Why:** The MCP specification describes the MCP server as a distinct service with its own
lifetime and connection model. Embedding the MCP server inside the FastAPI process
(e.g., as a mounted sub-application) would blur the process boundary and make the tooling
unavailable to external MCP clients. Running the MCP server separately means:

- It can be restarted independently of the API (Blender path change, tool update).
- Any MCP-compatible client can connect to it without going through the FastAPI API.
- The FastAPI process has no direct dependency on Blender; it only knows the MCP server URL.

**Operational consequence:** Two processes must be started. The CLAUDE.md documents both
`make mcp-server` and `make blender-check` alongside the existing make targets.

---

### 6 — SSE transport for the MCP server

The MCP server uses `mcp.run(transport="sse")`, which serves the MCP protocol over HTTP
Server-Sent Events rather than stdio.

**Why:** Stdio transport is the correct choice when the MCP server is a child process launched
by the client (the Claude Desktop pattern). In this project the MCP server is a long-running
service process that must accept connections from the FastAPI API running in a separate process
(or container). SSE over HTTP is the right transport for a server-mode MCP process:
the client connects to a URL, receives a persistent event stream, and sends JSON-RPC messages
back over the same HTTP connection. The FastAPI agent loop uses `mcp.client.sse.sse_client`
to connect, which is the SDK's official SSE client.

`MCP_SERVER_URL` (default `http://localhost:3000/sse`) is the only configuration point the
API needs to know about the MCP server.

---

### 7 — `[TOOL ERROR]` prefix for error differentiation, not a separate message role

Tool errors are surfaced to the model by prefixing the result text with `[TOOL ERROR]\n`
rather than using a different message role, a structured error field, or a separate
"error" event.

**Why:** Ollama's chat API uses the `tool` role for tool results. The API does not define a
separate role or field for distinguishing a failed tool result from a successful one — the
`content` field of a `tool` message is always a string. The `[TOOL ERROR]` prefix is a
lexical signal that the model can observe in the same content field where it reads successful
output. It is unambiguous (the model is told in the system prompt that tool errors are
prefixed this way) and adds no new message roles that the Ollama API does not support.

Full tracebacks are included unchanged. The model needs the exact error to diagnose and fix
the script; a summarised or sanitised error removes information the model would use.

The agent loop logs a `WARNING` for every error-status tool result, carrying the tool name,
arguments, and the first 200 characters of the result, so the complete error chain is
visible in the server log independently of the model's context.

---

### 8 — RAG-before-loop in `/agent/generate`, not retrieval-inside-loop

`POST /api/v1/agent/generate` runs `hybrid_search` once before the agent loop starts and
provides the retrieved documentation chunks as part of the initial model context. The model
does not call a search tool during the loop; it uses the documents as a fixed reference.

**Why:** Letting the model call retrieval tools during the loop adds loop iterations, increases
latency, and introduces a retrieval tool that must be wired through MCP. More importantly, the
RAG retrieval from Phase 1 is already accurate and fast (< 50 ms after Phase 2 concurrency
improvements). The model benefits most from seeing the relevant documentation before it writes
any code — not after it has already generated and run a wrong script. Grounding the model
upfront via the pre-built context block produces better first attempts and fewer fix iterations.

A token budget of `ollama_context_window - 1024` is reserved for the documentation context.
`build_context_block` fills the budget greedily, dropping chunks once the budget is exhausted.
This ensures the context block never overflows the model's context window regardless of how
many chunks retrieval returns.

**Alternative considered:** A `search_docs` MCP tool callable by the model mid-loop. Rejected
because it adds latency on every search call, requires the model to decide when to search
(which it often defers until after a failure), and duplicates the Phase 1 retrieval pipeline
in MCP tool form for no accuracy gain over a single pre-loop retrieval call.
