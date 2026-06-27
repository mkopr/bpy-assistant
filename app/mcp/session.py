"""Session-scoped Blender context management for the execute_bpy MCP tool.

Each MCP SSE connection corresponds to one BlenderSession. The session owns a
temporary directory containing session.blend. Blender loads this file at the
start of each call and saves it back after execution so state accumulates within
the session. Different sessions have separate temp directories and never share
scene state.
"""

from __future__ import annotations

import tempfile
from dataclasses import dataclass, field
from pathlib import Path

_sessions: dict[str, BlenderSession] = {}


@dataclass
class BlenderSession:
    session_id: str
    _dir: Path = field(init=False)
    blend_path: Path = field(init=False)

    def __post_init__(self) -> None:
        self._dir = Path(tempfile.mkdtemp(prefix=f"bpy_session_{self.session_id[:8]}_"))
        self.blend_path = self._dir / "session.blend"

    def cleanup(self) -> None:
        import shutil

        shutil.rmtree(self._dir, ignore_errors=True)


def get_or_create(session_id: str) -> BlenderSession:
    """Return the existing session for session_id or create a new one."""
    if session_id not in _sessions:
        _sessions[session_id] = BlenderSession(session_id=session_id)
    return _sessions[session_id]


def cleanup(session_id: str) -> None:
    """Remove session temp directory and drop the session entry."""
    session = _sessions.pop(session_id, None)
    if session is not None:
        session.cleanup()
