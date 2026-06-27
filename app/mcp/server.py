from __future__ import annotations

import logging

from mcp.server.fastmcp import FastMCP

from app.core.config import get_settings

logger = logging.getLogger(__name__)

mcp: FastMCP = FastMCP("bpy-assistant")


@mcp.tool()
async def execute_bpy(code: str) -> str:
    """Execute Python code in a sandboxed headless Blender session.

    Prefer bpy.data over bpy.ops — operators require a UI context and fail headless.
    """
    raise NotImplementedError("implemented in US-30")


@mcp.tool()
async def introspect_api(symbol: str = "") -> str:
    """Return the live bpy attribute surface for the given symbol path.

    Pass an empty string to list top-level namespaces; pass a dotted path such as
    'bpy.types.Object' to receive its attributes, properties, and methods.
    """
    raise NotImplementedError("implemented in US-31")


@mcp.tool()
async def get_scene_state() -> str:
    """Return a compact summary of the current Blender scene.

    Includes object names, types, and material slot counts; reflects the most
    recent state produced by execute_bpy within the current session.
    """
    raise NotImplementedError("implemented in US-32")


def main() -> None:
    settings = get_settings()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(name)s %(levelname)s %(message)s",
    )
    mcp.settings.host = settings.mcp_host
    mcp.settings.port = settings.mcp_port
    logger.info(
        "MCP server ready — accepting connections on %s:%d (SSE transport)",
        settings.mcp_host,
        settings.mcp_port,
    )
    mcp.run(transport="sse")


if __name__ == "__main__":
    main()
