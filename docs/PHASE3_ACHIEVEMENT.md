# Phase 3 — What Was Built

Phase 3 (user stories US-29 through US-36, plus bug fix BUG-09) added the entire agentic
execution layer to the assistant: an MCP server exposing three Blender tools, a hand-rolled
agent loop that drives the local model through a write-run-fix cycle, and an end-to-end
endpoint that combines Phase 1 RAG retrieval with that loop to produce a verified, working bpy
script from a plain-text task description.

Design decisions and their rationale are in [PHASE3_DESIGN_DECISIONS.md](PHASE3_DESIGN_DECISIONS.md).

---

## What was delivered

### MCP server skeleton (US-29)

A standalone process (`make mcp-server`) built on the official MCP Python SDK
(`mcp.server.fastmcp.FastMCP`). It starts on SSE transport at `MCP_HOST:MCP_PORT` (default
`0.0.0.0:3000`), probes the Blender binary on startup, logs a confirmation or a structured
warning, and advertises a tool manifest of exactly three tools: `execute_bpy`,
`introspect_api`, and `get_scene_state`.

Key properties:

- **Process isolation** — the MCP server is a separate OS process from the FastAPI API.
  Killing and restarting it leaves no leftover state; a fresh client can reconnect immediately.
- **Official SDK** — uses `FastMCP` decorators, not a hand-rolled wire protocol. Tool
  registration is a `@mcp.tool()` decorator on an async function; schema inference is automatic.
- **Graceful Blender-absent startup** — if Blender is not reachable, the server logs a startup
  `ERROR` naming the missing binary but does not crash. Tool calls return structured error JSON
  until Blender is configured.

New modules: `app/mcp/__init__.py`, `app/mcp/server.py`, `app/mcp/blender.py`,
`app/mcp/session.py`.

---

### execute_bpy tool (US-30)

Runs a Python code string in a sandboxed headless Blender subprocess and returns captured
stdout, stderr, and any traceback.

Execution model:

1. The tool resolves the Blender binary via a three-stage probe: `settings.blender_bin` →
   `BLENDER_BIN` env var → `shutil.which("blender")` → fixed candidates
   (`/usr/bin/blender`, `/usr/local/bin/blender`).
2. It writes the user code to a temp file and a second temp file for the result JSON, then
   launches `blender [session.blend] --background --python scripts/_bpy_execute_inner.py --
   <code_path> <blend_save_path> <result_path>`.
3. `_bpy_execute_inner.py` runs inside the Blender interpreter. It compiles and `exec`-es the
   code with stdout/stderr redirected to `StringIO`, then saves the scene back to
   `<blend_save_path>` via `bpy.ops.wm.save_as_mainfile`. The result JSON `{status, output}`
   is written to `<result_path>` before the subprocess exits.
4. The outer caller reads the result JSON, trims output to `mcp_output_limit` characters, and
   returns `{"status": "success"|"error", "output": "..."}`.

Session persistence: each MCP client connection maps to a `BlenderSession` (in
`app/mcp/session.py`). The session owns a temp directory containing `session.blend`. Each
`execute_bpy` call loads that file at the start of the Blender invocation (if it exists) and
saves back to it after execution. Objects created by an earlier call are visible to later calls
in the same session. Different sessions have separate temp directories and cannot observe each
other's scene.

The subprocess call is blocking. It is dispatched via `asyncio.to_thread` so it never holds
the MCP server's event loop.

The tool description warns explicitly against `bpy.ops` operators — they require a UI context
and raise `RuntimeError` headless — and steers callers toward `bpy.data`.

---

### introspect_api tool (US-31)

Returns the live bpy API surface for a given symbol path, scoped to the installed Blender
version.

The tool launches `blender --background --python scripts/_bpy_introspect_api_inner.py -- <symbol> <result_path>`.
The inner script imports `bpy` inside the running Blender interpreter and resolves the symbol
via a hierarchical dispatcher:

| Input | Returns |
|-------|---------|
| `""` or `"bpy"` | Top-level namespaces (`bpy.data`, `bpy.types`, `bpy.ops`, …) |
| `"bpy.types"` | All RNA type names (up to 100, with `truncated` flag if more) |
| `"bpy.types.Mesh"` | RNA properties and functions with types and descriptions |
| `"bpy.ops"` | All operator submodules |
| `"bpy.ops.mesh"` | All operators in the submodule |
| `"bpy.ops.mesh.primitive_cube_add"` | Operator description and parameters |
| `"bpy.props"` | All property factory names |
| `"bpy.utils"` | All callable utility names |
| non-existent symbol | `{"found": false, "symbol": "...", "version": "..."}` |

Results reflect the pinned Blender version, not documentation snapshots. Non-existent symbols
return a `found: false` result; the server does not crash or surface a Python exception.

---

### get_scene_state tool (US-32)

Returns a compact JSON summary of the current session's Blender scene.

The tool loads `session.blend` (if it exists) in a headless Blender subprocess and runs
`scripts/_bpy_get_scene_state_inner.py`, which iterates `bpy.data.objects` and collects each
object's name, type (`MESH`, `CAMERA`, `LIGHT`, etc.), and the names of materials in each
material slot. The result is `{"objects": [{"name": "...", "type": "...", "materials": [...]}]}`.

When the scene is empty the tool returns `{"objects": []}` — not an error. An empty slot is
represented as `null` in the materials list. The state reflects the most recent `execute_bpy`
call in the same session, because both tools operate on the same `session.blend` file.

---

### Hand-rolled agent loop (US-33)

`POST /api/v1/agent/run` accepts a list of plan steps and an optional iteration cap and drives
the local model through an observe-act cycle using the MCP tools.

Loop mechanics:

1. The endpoint connects to the MCP server via `sse_client(settings.mcp_server_url)` and
   fetches the live tool manifest with `session.list_tools()`.
2. The manifest is converted to Ollama tool-call format (`_mcp_tools_to_ollama`).
3. The model is primed with a system prompt and an initial user message containing the step list.
4. Each iteration: the endpoint calls `ollama.post("/api/chat", tools=..., stream=False)`.
   - If the model returns tool calls, the endpoint dispatches the first call via
     `session.call_tool(tool_name, arguments=args)`, inspects the result for a status, logs the
     outcome, and appends both an `assistant` message (with `tool_calls`) and a `tool` message
     (with the full result text) to the conversation.
   - If the model returns no tool calls (a plain text response), the loop exits with the model's
     content as the final answer.
5. If the iteration cap is reached with no final answer, the response sets
   `iteration_limit_reached: true`.

The default cap is `MAX_AGENT_ITERATIONS` (env var, default 10). A per-request `max_iterations`
overrides it. Reaching the cap returns a partial result — not a server error. Every iteration
logs tool name, arguments, and status.

A failed `execute_bpy` call does not terminate the loop. The full error text is appended to the
model's context so the model can read the traceback and attempt a fix on the next iteration.

---

### Verbatim error surfacing (US-34)

Tool errors are returned to the model unchanged so the model can read the exact failure.

Two mechanisms:

1. **`[TOOL ERROR]` prefix** — `_format_tool_content(status, result_text)` prepends
   `[TOOL ERROR]\n` to any tool response where `status == "error"`. This makes the error
   visually and lexically distinguishable from a success result in the model's context without
   hiding the original content.
2. **MCP transport errors** — if `session.call_tool(...)` raises, the exception is caught and
   `result_text` is set to `f"MCP transport error calling {tool_name}: {exc}"` with
   `status = "error"`. The loop continues to the next iteration.

No error is silently swallowed. A `logger.warning` fires for every error status, carrying the
tool name, arguments, status, and the first 200 characters of the result.

---

### Blender installation and connection (US-35)

`make blender-check` runs `app/mcp/blender.py:check_blender(settings)` from a script entry
point. The function calls `blender --version` with a 10-second timeout and returns
`(True, version_line)` on success or `(False, error_message)` on any failure. The make target
exits 0 on success and non-zero on failure.

The MCP server `main()` function calls `check_blender` synchronously before entering the event
loop. If the check fails, it logs a startup `ERROR` but continues; tool calls will return
structured `{"found": false, "error": "..."}` responses until Blender is configured.

`BLENDER_BIN` in `.env` is the primary configuration point. The probe falls back to `PATH` and
known system paths. The MCP server never accesses the user's personal `.blend` files; the only
`.blend` files it touches are those in the session temp directories created by `BlenderSession`.

---

### End-to-end bpy script generation (US-36)

`POST /api/v1/agent/generate` accepts a plain-text task description and returns a bpy script
that has been confirmed to run in Blender without errors.

The endpoint combines the Phase 1 RAG retrieval pipeline with the agent loop:

1. `hybrid_search` is called with the task string and the requested Blender version. The
   returned chunks are packed into a context block via `build_context_block` (token-budget
   trimmed to `ollama_context_window - 1024`).
2. The model is primed with a generation-specific system prompt and a user message containing
   both the documentation context and the task.
3. The agent loop runs exactly as in `/agent/run`, but it also tracks:
   - `last_success_iteration` — the iteration at which `execute_bpy` last returned `"success"`.
   - `last_success_output` — the Blender stdout from that iteration.
   - `last_error_output` — the most recent `execute_bpy` error output.
4. When the loop exits (model produces a final answer or cap is reached), the response includes:
   `script`, `blender_output`, `winning_iteration`, `last_error`, `iterations`,
   `iteration_limit_reached`, `total_iterations`.

If the cap is reached before a clean run, `script` and `blender_output` are `null` and
`last_error` contains the most recent failure output.

---

### BUG-09 — Centralise Blender version

All 17 files that hard-coded a Blender version string (test fixtures, benchmark scripts,
normalisation patterns) were updated to derive the version from a single `BLENDER_VERSION`
constant in the test configuration. Separately, the `normalize.py` boilerplate-stripping regex
was corrected to match the actual header format produced by the current Blender version.

---

## Architecture overview

```
┌──────────────── agent execution path ───────────────────────────────┐
│                                                                      │
│  POST /api/v1/agent/run   (FastAPI, port 8000)                       │
│      │ build initial messages (system + step list)                   │
│      │ connect to MCP server via sse_client(MCP_SERVER_URL)          │
│      │ list_tools() → convert to Ollama tool format                  │
│      │                                                               │
│      │ ┌── iteration loop (up to MAX_AGENT_ITERATIONS) ──────────┐  │
│      │ │  ollama POST /api/chat {messages, tools, stream=False}   │  │
│      │ │      │ tool_calls present?                               │  │
│      │ │      ├── yes: session.call_tool(name, args) via MCP SSE  │  │
│      │ │      │       append [assistant] + [tool] messages        │  │
│      │ │      │       log tool, args, status                      │  │
│      │ │      └── no:  return AgentRunResponse(answer=...)        │  │
│      │ └─────────────────────────────────────────────────────────┘  │
│      │ cap reached → AgentRunResponse(iteration_limit_reached=True)  │
│                                                                      │
│  POST /api/v1/agent/generate  (FastAPI, port 8000)                   │
│      │ hybrid_search(task, version) → context_block                  │
│      │ build RAG messages (system + docs + task)                     │
│      └── same iteration loop as /agent/run ──────────────────────── │
│          tracks winning_iteration / last_error_output                │
└──────────────────────────────────────────────────────────────────────┘

┌──────────────── MCP server (port 3000, SSE transport) ──────────────┐
│                                                                      │
│  execute_bpy(code, ctx)                                              │
│      │ get_or_create(session_id) → BlenderSession (temp dir)         │
│      │ asyncio.to_thread(_run_blender_sync, ...)                     │
│      │     │ write code → /tmp/.../code_XXXX.py                      │
│      │     │ blender [session.blend] --background                    │
│      │     │         --python _bpy_execute_inner.py                  │
│      │     │         -- code_path blend_save_path result_path        │
│      │     │ _bpy_execute_inner.py (inside Blender):                 │
│      │     │     exec(code) with captured stdout/stderr              │
│      │     │     save scene → session.blend                          │
│      │     │     write {status, output} → result.json                │
│      │     └── read result.json → trim to mcp_output_limit           │
│      └── return {"status": "success"|"error", "output": "..."}       │
│                                                                      │
│  introspect_api(symbol)                                              │
│      │ asyncio.to_thread(_run_introspect_api_sync, ...)              │
│      │     blender --background --python _bpy_introspect_api_inner.py│
│      │     │ _resolve(bpy, symbol) — hierarchical dispatcher         │
│      │     │ bpy.types.X → RNA properties + functions                │
│      │     │ bpy.ops.M.op → operator params via get_rna_type()       │
│      │     └── write compact JSON → result.json                      │
│      └── return JSON string (found/not-found)                        │
│                                                                      │
│  get_scene_state(ctx)                                                │
│      │ get_or_create(session_id) → blend_path                        │
│      │ asyncio.to_thread(_run_get_scene_state_sync, ...)             │
│      │     blender [session.blend] --background                      │
│      │         --python _bpy_get_scene_state_inner.py                │
│      │     iterate bpy.data.objects → {name, type, materials}        │
│      └── return {"objects": [...]}                                   │
└──────────────────────────────────────────────────────────────────────┘

┌──────────────── session isolation ──────────────────────────────────┐
│                                                                      │
│  _sessions: dict[session_id, BlenderSession]                         │
│      BlenderSession._dir = tempfile.mkdtemp(prefix=bpy_session_...)  │
│      BlenderSession.blend_path = _dir / session.blend                │
│                                                                      │
│  Session A: /tmp/bpy_session_abc12345_/session.blend                 │
│  Session B: /tmp/bpy_session_def67890_/session.blend                 │
│  (fully isolated — no shared file, no shared scene)                  │
└──────────────────────────────────────────────────────────────────────┘
```

---

## Runtime service topology

| Service | Port | Entry point | Stateful |
|---------|------|-------------|----------|
| FastAPI API | 8000 | `make up` | No |
| MCP server | 3000 | `make mcp-server` | Yes (in-memory session map) |
| Qdrant | 6333 | `make up` | Yes (`qdrant_data` volume) |
| Redis | 6379 | `make up` | Yes (`redis_data` volume) |
| Ollama | 11434 | `make up` | Yes (`ollama_models` volume) |
| arq worker | n/a | `make worker` | No |

The MCP server and the FastAPI API are independent processes. The API connects to the MCP
server as a client via SSE on each `/agent/run` or `/agent/generate` request; the connection
lasts for the duration of the agent loop and is closed when the loop exits.

---

## Key invariants

| Invariant | Consequence of violation |
|-----------|-------------------------|
| `session.blend` is only written by `_bpy_execute_inner.py` via `bpy.ops.wm.save_as_mainfile` | Scene state does not persist across `execute_bpy` calls; later calls see the default scene |
| Blender subprocess is killed / exits before the result JSON is read | Temp files may be incomplete; `_run_blender_sync` handles the empty-file case explicitly |
| `asyncio.to_thread` for all subprocess calls | Blocking Blender subprocess holds the MCP server event loop; SSE heartbeats and other tool calls hang |
| `MCP_SERVER_URL` is reachable from the FastAPI process | `/agent/run` and `/agent/generate` raise HTTP 503 with `"MCP connection failed"` |
| `mcp_output_limit` (default 2000 chars) | Full Blender output re-entered into the model context overflows the context window silently |
| Same session_id derived from `ctx.client_id` or `id(ctx.request_context)` across calls | Each tool call in a session creates a new `BlenderSession` with a fresh empty temp dir |
