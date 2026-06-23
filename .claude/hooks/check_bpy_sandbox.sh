#!/usr/bin/env bash
# Blocks direct bpy invocations that bypass the MCP execute_bpy sandbox.
# Claude Code passes tool input as JSON on stdin.

input=$(cat)
command=$(echo "$input" | python3 -c "import sys,json; d=json.load(sys.stdin); print(d.get('command',''))" 2>/dev/null)

if [ -z "$command" ]; then
  exit 0
fi

# Detect: python -c "import bpy" or python ... with bpy import
if echo "$command" | grep -qE 'python[0-9.]* .*-c.*import bpy|python[0-9.]* .*-c.*"[^"]*import bpy'; then
  echo "SANDBOX VIOLATION: Direct 'import bpy' outside the MCP execute_bpy sandbox is forbidden." >&2
  echo "Route bpy execution through the MCP server's execute_bpy tool." >&2
  exit 2
fi

# Detect: blender --python targeting a file (not the MCP subprocess)
if echo "$command" | grep -qE 'blender[[:space:]].*--python[[:space:]]'; then
  # Allow only if routed through the known sandbox wrapper path
  sandbox_path="/home/kpr/code/bpy_asist/bpy-assistant/app/mcp"
  if ! echo "$command" | grep -q "$sandbox_path"; then
    echo "SANDBOX VIOLATION: 'blender --python' outside the MCP sandbox path is forbidden." >&2
    echo "Route bpy execution through the MCP server's execute_bpy tool." >&2
    exit 2
  fi
fi

exit 0
