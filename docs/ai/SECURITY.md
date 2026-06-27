SECURITY — Sandbox boundary

All model-generated Python code is executed only in a headless Blender subprocess
launched as a child process of the MCP server. The subprocess has no special
capabilities beyond those of the MCP server process itself.

What the sandbox isolates:
  - The bpy module is only importable inside Blender. A script that tries to
    read or write host files via Python's stdlib can do so (subprocess.run,
    open, etc.) but cannot call bpy against real project files because there
    is no real Blender project loaded — only session.blend in a temp directory.
  - Session state is scoped to a temp directory created by the MCP server. The
    temp directory path is not exposed to the executed code.
  - Different agent sessions receive different temp directories; one session's
    session.blend is not readable or writable by another session's code.

What the sandbox does NOT isolate:
  - Filesystem access: executed code can read and write arbitrary files
    accessible to the MCP server process. Do not run execute_bpy with
    untrusted code on a host with sensitive data accessible to the server user.
  - Network access: executed code can open sockets and make HTTP requests.
  - Process creation: executed code can call subprocess.run or os.system.

Production hardening (out of scope for Phase 3):
  - Run the MCP server as a dedicated low-privilege OS user with restricted
    filesystem permissions.
  - Use a container or VM boundary to provide stronger isolation.
  - Apply seccomp or AppArmor profiles to restrict syscalls available to
    the Blender subprocess.
