SETUP

Prerequisites beyond Docker Compose

The MCP server (make mcp-server) and the execute_bpy, introspect_api, and get_scene_state
tools require a host Blender installation. Docker Compose does not include Blender; it must
be installed separately on the developer machine.

Installing Blender

Download Blender 5.1 from https://www.blender.org/download/. Extract the archive to a
stable location such as /opt/blender-5.1/ or ~/blender-5.1/. Do not install via a package
manager (apt, snap) unless you can confirm the binary supports --background mode and the
bpy Python module is intact -- packaged builds sometimes strip bpy.

Configuring BLENDER_BIN

Add the following line to .env in the bpy-assistant/ directory:

  BLENDER_BIN=/path/to/blender-5.1/blender

Replace /path/to/blender-5.1/blender with the absolute path to the blender executable
inside the extracted archive. Leave the value empty to rely on PATH lookup
(shutil.which("blender") is the fallback).

Verifying the installation

Run:

  make blender-check

Expected output on success (version string may differ):

  Blender 5.1.0 (hash ...)

Exit code is 0. If Blender is not found or the binary fails, the command prints an ERROR
line to stderr and exits non-zero.

Sandbox boundary

The MCP server never accesses the user's personal Blender files or preferences. Each MCP
SSE session gets an isolated temporary directory (created by Python's tempfile module) that
holds a session-specific session.blend file. No path from the host user's home directory,
the Blender user preferences directory (~/.config/blender/), or any real project .blend file
is ever passed to the sandboxed Blender subprocess. The --background flag further suppresses
Blender's UI, preventing any window-system interaction.

Starting the MCP server

Ensure Blender is reachable (make blender-check exits 0), then:

  make mcp-server

The server logs one of two messages before entering the serve loop:

  INFO  app.mcp.server  Blender reachable -- Blender 5.1.0 (...)
or
  ERROR app.mcp.server  Blender not reachable -- <reason> -- MCP tools will fail until Blender is configured

In the error case the server still starts and accepts MCP connections; each tool call will
return a structured JSON error explaining that the Blender binary was not found.
