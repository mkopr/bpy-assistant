"""Async interface for running Python code in a sandboxed headless Blender subprocess.

Mirrors the two-phase pattern used by scripts/introspect.py: an outer async function
prepares temp files and dispatches subprocess.run via asyncio.to_thread; a separate
inner script (_bpy_execute_inner.py) runs inside Blender and writes results to a temp
JSON file that the outer function reads back.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from app.core.config import Settings

_INNER_SCRIPT = (
    Path(__file__).resolve().parent.parent.parent / "scripts" / "_bpy_execute_inner.py"
)

_INNER_INTROSPECT_API_SCRIPT: Path = (
    Path(__file__).resolve().parent.parent.parent
    / "scripts"
    / "_bpy_introspect_api_inner.py"
)

_INNER_SCENE_STATE_SCRIPT: Path = (
    Path(__file__).resolve().parent.parent.parent
    / "scripts"
    / "_bpy_get_scene_state_inner.py"
)


@dataclass
class ExecutionResult:
    success: bool
    output: str


def _resolve_blender(settings: Settings) -> Path | None:
    """Return Blender executable path.

    Uses the same probe order as scripts/introspect.py.
    """
    if settings.blender_bin:
        p = Path(settings.blender_bin)
        if p.exists():
            return p

    env_val = os.environ.get("BLENDER_BIN")
    if env_val:
        p = Path(env_val)
        if p.exists():
            return p

    which_result = shutil.which("blender")
    if which_result:
        return Path(which_result)

    for candidate in (Path("/usr/bin/blender"), Path("/usr/local/bin/blender")):
        if candidate.exists():
            return candidate

    return None


def check_blender(settings: Settings) -> tuple[bool, str]:
    """Run blender --version to confirm the binary is callable.

    Returns (True, version_line) on success or (False, error_message) on any failure.
    Intentionally blocking — called before the event loop starts.
    """
    blender = _resolve_blender(settings)
    if blender is None:
        return (
            False,
            "Blender binary not found. Set BLENDER_BIN=/path/to/blender in .env "
            "or ensure blender is in PATH.",
        )
    try:
        proc = subprocess.run(
            [str(blender), "--version"],
            capture_output=True,
            text=True,
            timeout=10,
        )
    except subprocess.TimeoutExpired:
        return (False, f"Blender check timed out after 10 s (binary: {blender})")
    except Exception as exc:
        return (False, f"Blender check error: {exc}")

    if proc.returncode != 0:
        error = (proc.stderr or proc.stdout or "no output").strip()[:200]
        return (False, f"Blender process failed (exit {proc.returncode}): {error}")

    version_line = (proc.stdout.splitlines()[0] if proc.stdout else "").strip()
    return (True, version_line or str(blender))


def _run_blender_sync(
    code: str,
    blend_path: Path,
    settings: Settings,
    blender: Path,
) -> ExecutionResult:
    """Blocking subprocess call; always run via asyncio.to_thread."""
    with (
        tempfile.NamedTemporaryFile(
            mode="w", suffix=".py", delete=False, encoding="utf-8"
        ) as code_fh,
        tempfile.NamedTemporaryFile(
            mode="w", suffix=".json", delete=False, encoding="utf-8"
        ) as result_fh,
    ):
        code_fh.write(code)
        code_path = Path(code_fh.name)
        result_path = Path(result_fh.name)

    try:
        cmd = [str(blender)]
        if blend_path.exists():
            cmd.append(str(blend_path))
        cmd += [
            "--background",
            "--python",
            str(_INNER_SCRIPT),
            "--",
            str(code_path),
            str(blend_path),
            str(result_path),
        ]

        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=120,
        )

        if proc.returncode != 0 and not result_path.stat().st_size:
            output = (
                proc.stderr or proc.stdout or "Blender process exited with no output"
            ).strip()
            output = output[: settings.mcp_output_limit]
            return ExecutionResult(success=False, output=output)

        raw = result_path.read_text(encoding="utf-8")
        data: dict[str, str] = json.loads(raw)
        success = data.get("status") == "success"
        output = data.get("output", "").strip()
        output = output[: settings.mcp_output_limit]
        return ExecutionResult(success=success, output=output)

    except subprocess.TimeoutExpired:
        return ExecutionResult(
            success=False, output="Blender process timed out after 120 s."
        )
    except Exception as exc:
        return ExecutionResult(success=False, output=f"Executor error: {exc}")
    finally:
        code_path.unlink(missing_ok=True)
        result_path.unlink(missing_ok=True)


async def run_in_blender(
    code: str,
    blend_path: Path,
    settings: Settings,
) -> ExecutionResult:
    """Execute code in a headless Blender subprocess without blocking the event loop."""
    blender = _resolve_blender(settings)
    if blender is None:
        return ExecutionResult(
            success=False,
            output=(
                "Blender binary not found. "
                "Set BLENDER_BIN=/path/to/blender in .env or ensure blender is in PATH."
            ),
        )
    return await asyncio.to_thread(
        _run_blender_sync, code, blend_path, settings, blender
    )


def _run_introspect_api_sync(symbol: str, settings: Settings, blender: Path) -> str:
    """Blocking subprocess call; always run via asyncio.to_thread."""
    with tempfile.NamedTemporaryFile(
        suffix=".json", delete=False, mode="w", encoding="utf-8"
    ) as result_fh:
        result_path = Path(result_fh.name)
    try:
        cmd = [
            str(blender),
            "--background",
            "--python",
            str(_INNER_INTROSPECT_API_SCRIPT),
            "--",
            symbol,
            str(result_path),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        if proc.returncode != 0 and not result_path.stat().st_size:
            error_text = (
                proc.stderr or proc.stdout or "Blender process exited with no output"
            ).strip()
            error_text = error_text[: settings.mcp_output_limit]
            return json.dumps({"found": False, "error": error_text})
        raw = result_path.read_text(encoding="utf-8")
        if len(raw) > settings.mcp_output_limit:
            raw = raw[: settings.mcp_output_limit]
        return raw
    except subprocess.TimeoutExpired:
        return json.dumps(
            {"found": False, "error": "Blender process timed out after 60 s."}
        )
    except Exception as exc:
        return json.dumps({"found": False, "error": f"Executor error: {exc}"})
    finally:
        result_path.unlink(missing_ok=True)


async def run_introspect_api(symbol: str, settings: Settings) -> str:
    """Return compact JSON describing the live bpy API surface for symbol."""
    blender = _resolve_blender(settings)
    if blender is None:
        return json.dumps(
            {
                "found": False,
                "error": (
                    "Blender binary not found. "
                    "Set BLENDER_BIN=/path/to/blender in .env "
                    "or ensure blender is in PATH."
                ),
            }
        )
    return await asyncio.to_thread(_run_introspect_api_sync, symbol, settings, blender)


def _run_get_scene_state_sync(
    blend_path: Path, settings: Settings, blender: Path
) -> str:
    """Blocking subprocess call; always run via asyncio.to_thread."""
    with tempfile.NamedTemporaryFile(
        suffix=".json", delete=False, mode="w", encoding="utf-8"
    ) as result_fh:
        result_path = Path(result_fh.name)
    try:
        cmd = [str(blender)]
        if blend_path.exists():
            cmd.append(str(blend_path))
        cmd += [
            "--background",
            "--python",
            str(_INNER_SCENE_STATE_SCRIPT),
            "--",
            str(result_path),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        if proc.returncode != 0 and not result_path.stat().st_size:
            error_text = (
                proc.stderr or proc.stdout or "Blender process exited with no output"
            ).strip()
            error_text = error_text[: settings.mcp_output_limit]
            return json.dumps({"objects": [], "error": error_text})
        raw = result_path.read_text(encoding="utf-8")
        if len(raw) > settings.mcp_output_limit:
            raw = raw[: settings.mcp_output_limit]
        return raw
    except subprocess.TimeoutExpired:
        return json.dumps(
            {"objects": [], "error": "Blender process timed out after 60 s."}
        )
    except Exception as exc:
        return json.dumps({"objects": [], "error": f"Executor error: {exc}"})
    finally:
        result_path.unlink(missing_ok=True)


async def run_get_scene_state(blend_path: Path, settings: Settings) -> str:
    """Return compact JSON describing all objects in the session's Blender scene."""
    blender = _resolve_blender(settings)
    if blender is None:
        return json.dumps(
            {
                "objects": [],
                "error": (
                    "Blender binary not found. "
                    "Set BLENDER_BIN=/path/to/blender in .env "
                    "or ensure blender is in PATH."
                ),
            }
        )
    return await asyncio.to_thread(
        _run_get_scene_state_sync, blend_path, settings, blender
    )
