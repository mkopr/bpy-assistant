"""Standalone probe: verify the configured Blender binary is reachable.

Mirrors the pattern in scripts/smoke_embed.py — stdlib only, no app/ imports,
reads BLENDER_BIN from the environment, exits non-zero on any failure.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path


def _resolve() -> Path | None:
    env_val = os.environ.get("BLENDER_BIN", "").strip()
    if env_val:
        p = Path(env_val)
        if p.exists():
            return p
        print(f"ERROR: Blender not found at BLENDER_BIN={env_val}", file=sys.stderr)
        return None

    which_result = shutil.which("blender")
    if which_result:
        return Path(which_result)

    for candidate in (Path("/usr/bin/blender"), Path("/usr/local/bin/blender")):
        if candidate.exists():
            return candidate

    return None


def main() -> None:
    blender = _resolve()
    if blender is None:
        print(
            "ERROR: Blender not found. "
            "Set BLENDER_BIN=/path/to/blender in .env or ensure blender is in PATH.",
            file=sys.stderr,
        )
        sys.exit(1)

    try:
        proc = subprocess.run(
            [str(blender), "--version"],
            capture_output=True,
            text=True,
            timeout=10,
        )
    except FileNotFoundError:
        print(
            f"ERROR: Blender binary not found at '{blender}'",
            file=sys.stderr,
        )
        sys.exit(1)
    except subprocess.TimeoutExpired:
        print(
            f"ERROR: Blender check timed out after 10 s (binary: {blender})",
            file=sys.stderr,
        )
        sys.exit(1)

    if proc.returncode != 0:
        error = (proc.stderr or proc.stdout or "no output").strip()
        print(
            f"ERROR: Blender process failed (exit {proc.returncode}): {error[:200]}",
            file=sys.stderr,
        )
        sys.exit(1)

    version_line = (proc.stdout.splitlines()[0] if proc.stdout else "").strip()
    print(version_line or str(blender))


if __name__ == "__main__":
    main()
