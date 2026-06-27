from __future__ import annotations

import pytest

import app.mcp.session as session_module
from app.mcp.session import cleanup, get_or_create


@pytest.fixture(autouse=True)
def _clear_sessions() -> None:
    session_module._sessions.clear()
    yield  # type: ignore[misc]
    session_module._sessions.clear()


def test_get_or_create_creates_temp_dir() -> None:
    s = get_or_create("session-abc")
    assert s._dir.exists()
    assert s._dir.is_dir()
    assert s.blend_path.parent == s._dir
    assert s.blend_path.name == "session.blend"
    s.cleanup()


def test_get_or_create_idempotent() -> None:
    s1 = get_or_create("session-abc")
    s2 = get_or_create("session-abc")
    assert s1._dir == s2._dir


def test_different_ids_isolated() -> None:
    s1 = get_or_create("session-one")
    s2 = get_or_create("session-two")
    assert s1._dir != s2._dir
    s1.cleanup()
    s2.cleanup()


def test_cleanup_removes_dir() -> None:
    s = get_or_create("session-del")
    d = s._dir
    assert d.exists()
    cleanup("session-del")
    assert not d.exists()


def test_cleanup_removes_from_store() -> None:
    s1 = get_or_create("session-rm")
    d1 = s1._dir
    cleanup("session-rm")
    s2 = get_or_create("session-rm")
    assert s2._dir != d1


def test_cleanup_nonexistent_session_is_noop() -> None:
    cleanup("session-never-existed")
