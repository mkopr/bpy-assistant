from __future__ import annotations

import json
import logging
from typing import Any

from mcp.server.fastmcp import Context, FastMCP
from mcp.server.transport_security import TransportSecuritySettings

from app.core.config import get_settings
from app.mcp.blender import (
    check_blender,
    run_get_scene_state,
    run_in_blender,
    run_introspect_api,
)
from app.mcp.session import get_or_create

logger = logging.getLogger(__name__)

mcp: FastMCP = FastMCP("bpy-assistant")


@mcp.tool()
async def execute_bpy(code: str, ctx: Context[Any, Any]) -> str:
    """Execute Python code in a sandboxed headless Blender session.

    IMPORTANT: Prefer bpy.data over bpy.ops. The bpy.ops operators require a
    UI context (window, area, region) and raise RuntimeError when called headless.
    Use bpy.data.meshes.new(), bpy.data.objects.new(), etc. instead.

    Calls within the same session share a persistent Blender scene: objects
    created in an earlier call are visible to later calls. Different sessions
    are fully isolated — one session cannot observe another's scene.

    Returns a JSON string with keys "status" ("success" or "error") and
    "output" (captured stdout, stderr, and traceback if any).
    """
    session_id: str = getattr(ctx, "client_id", None) or str(
        id(getattr(ctx, "request_context", ctx))
    )
    session = get_or_create(session_id)
    settings = get_settings()

    result = await run_in_blender(
        code=code,
        blend_path=session.blend_path,
        settings=settings,
    )

    logger.info(
        "execute_bpy session=%s status=%s output_len=%d",
        session_id[:8],
        "success" if result.success else "error",
        len(result.output),
    )

    return json.dumps(
        {"status": "success" if result.success else "error", "output": result.output}
    )


@mcp.tool()
async def introspect_api(symbol: str = "") -> str:
    """Return the live bpy attribute surface for the given symbol path.

    Results are scoped to the installed Blender version. Pass an empty string
    or 'bpy' to list top-level namespaces. Pass a dotted path such as
    'bpy.types.Object' to receive its attributes, properties, and methods with
    their types. Results always reflect the pinned Blender version the server
    is running against — not documentation snapshots or cached data.

    Non-existent symbols return a not-found result rather than raising an error.
    """
    settings = get_settings()
    return await run_introspect_api(symbol=symbol, settings=settings)


@mcp.tool()
async def get_scene_state(ctx: Context[Any, Any]) -> str:
    """Return a compact summary of the current Blender scene.

    Lists every object in the session's scene with its name, type
    (MESH, CAMERA, LIGHT, etc.), and the names of materials assigned to
    each material slot (null for empty slots). Returns {"objects": []} when
    the scene is empty. Reflects the scene state as of the most recent
    execute_bpy call in this session — objects created or deleted by earlier
    calls are visible here. Different sessions are fully isolated.

    Returns a JSON string: {"objects": [{"name": "...", "type": "...",
    "materials": [...]}]}. On error returns {"objects": [], "error": "..."}.
    """
    session_id: str = getattr(ctx, "client_id", None) or str(
        id(getattr(ctx, "request_context", ctx))
    )
    session = get_or_create(session_id)
    settings = get_settings()

    result = await run_get_scene_state(
        blend_path=session.blend_path,
        settings=settings,
    )

    logger.info(
        "get_scene_state session=%s result_len=%d",
        session_id[:8],
        len(result),
    )

    return result


def main() -> None:
    settings = get_settings()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(name)s %(levelname)s %(message)s",
    )
    reachable, message = check_blender(settings)
    if reachable:
        logger.info("Blender reachable -- %s", message)
    else:
        logger.error(
            "Blender not reachable -- %s"
            " -- MCP tools will fail until Blender is configured",
            message,
        )
    mcp.settings.host = settings.mcp_host
    mcp.settings.port = settings.mcp_port
    mcp.settings.transport_security = TransportSecuritySettings(
        enable_dns_rebinding_protection=False,
    )
    logger.info(
        "MCP server ready -- accepting connections on %s:%d (SSE transport)",
        settings.mcp_host,
        settings.mcp_port,
    )
    mcp.run(transport="sse")


if __name__ == "__main__":
    main()
