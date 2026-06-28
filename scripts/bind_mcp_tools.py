from __future__ import annotations

import asyncio
import sys

from app.agent.graph_tools import mcp_tools_session
from app.core.config import get_settings


async def main() -> None:
    settings = get_settings()
    url = settings.mcp_server_url
    print(f"Connecting to MCP server at {url} ...")
    try:
        async with mcp_tools_session(url) as tools:
            print(f"Loaded {len(tools)} tool(s):")
            for tool in tools:
                print(f"  {tool.name}: {tool.description[:80]}")
            print()
            execute_tool = next((t for t in tools if t.name == "execute_bpy"), None)
            if execute_tool is None:
                print("ERROR: execute_bpy not found in tool list")
                sys.exit(1)
            print('Invoking execute_bpy with print("hello") ...')
            result = await execute_tool.ainvoke({"code": 'print("hello")'})
            print(f"Result: {result}")
            print()
            print("Tool binding verified successfully.")
    except Exception as exc:
        print(
            f"ERROR: Could not load MCP tools from {url}.\n"
            f"Is the MCP server running? Start it with: make mcp-server\n"
            f"Detail: {exc}"
        )
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())
