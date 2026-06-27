"""Unit tests for scripts/normalize.py.

Pure functions only — no scrapped_docs/ access.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from scripts.inventory import BLENDER_VERSION
from scripts.normalize import (
    NormalizeResult,
    _collapse_blank_lines,
    _find_boilerplate_end,
    _has_intro_boilerplate,
    _render,
    _strip_header,
    _strip_intro_boilerplate,
    _write_output,
)

_SEP = "=" * 80

_VALID_HEADER = (
    f"{_SEP}\n"
    f"BLENDER {BLENDER_VERSION} PYTHON API REFERENCE\n"
    "Generated: 2026-06-23\n"
    "Source: docs.blender.org/api/current/\n"
    f"{_SEP}\n"
    "\n"
)


def test_strip_header_removes_block() -> None:
    text = _VALID_HEADER + f"{_SEP}\nBMesh Module (bmesh)\n{_SEP}\n"
    result, was_found = _strip_header(text)
    assert was_found is True
    assert f"BLENDER {BLENDER_VERSION} PYTHON API REFERENCE" not in result


def test_strip_header_idempotent() -> None:
    clean = f"{_SEP}\nBMesh Module (bmesh)\n{_SEP}\n"
    result, was_found = _strip_header(clean)
    assert was_found is False
    assert result == clean


def test_has_intro_boilerplate_true() -> None:
    text = (
        f"{_SEP}\nBlender 5.1 Python API Documentation\n{_SEP}\n\n"
        "Welcome to the API docs.\n"
    )
    assert _has_intro_boilerplate(text) is True


def test_has_intro_boilerplate_false() -> None:
    text = f"{_SEP}\nBMesh Module (bmesh)\n{_SEP}\n\nThis module provides bmesh.\n"
    assert _has_intro_boilerplate(text) is False


def test_find_boilerplate_end_finds_first_non_boilerplate_separator() -> None:
    lines = [
        _SEP,
        f"Blender {BLENDER_VERSION} Python API Documentation",
        _SEP,
        "",
        _SEP,
        "Quickstart",
        _SEP,
        "",
        _SEP,
        "CompositorNode(NodeInternal)",
    ]
    idx = _find_boilerplate_end(lines)
    assert idx == 8
    assert lines[idx + 1] == "CompositorNode(NodeInternal)"


def test_find_boilerplate_end_returns_len_for_all_boilerplate() -> None:
    lines = [
        _SEP,
        f"Blender {BLENDER_VERSION} Python API Documentation",
        _SEP,
        "",
        _SEP,
        "Quickstart",
        _SEP,
        "",
        _SEP,
        "Advanced",
        _SEP,
        "",
    ]
    assert _find_boilerplate_end(lines) == len(lines)


def test_strip_intro_boilerplate_preserves_info_style_file() -> None:
    text = (
        f"{_SEP}\nBlender 5.1 Python API Documentation\n{_SEP}\n\n"
        f"{_SEP}\nQuickstart\n{_SEP}\n\n"
    )
    result, count = _strip_intro_boilerplate(text)
    assert result == text
    assert count == 0


def test_strip_intro_boilerplate_removes_shared_intro() -> None:
    boilerplate = (
        f"{_SEP}\nBlender 5.1 Python API Documentation\n{_SEP}\n\nintro text\n\n"
    )
    real = f"{_SEP}\nCompositorNode(NodeInternal)\n{_SEP}\n\nreal API content\n"
    text = boilerplate + real
    result, count = _strip_intro_boilerplate(text)
    assert f"Blender {BLENDER_VERSION} Python API Documentation" not in result
    assert "CompositorNode(NodeInternal)" in result
    assert count > 0


def test_collapse_blank_lines_collapses_excess() -> None:
    text = "line_a\n\n\n\n\nline_b"
    result, collapsed = _collapse_blank_lines(text)
    assert "\n\n\n\n" not in result
    assert "\n\n\n" in result
    assert collapsed == 2


def test_collapse_blank_lines_idempotent() -> None:
    text = "line_a\n\n\nline_b"
    result, collapsed = _collapse_blank_lines(text)
    assert result == text
    assert collapsed == 0


def test_write_output_skips_identical_file(tmp_path: Path) -> None:
    out = tmp_path / "out.txt"
    content = "hello\nworld\n"
    out.write_text(content, encoding="utf-8")
    assert _write_output(content, out) is False


def test_write_output_writes_changed_content(tmp_path: Path) -> None:
    out = tmp_path / "subdir" / "out.txt"
    content = "new content\n"
    written = _write_output(content, out)
    assert written is True
    assert out.exists()
    assert out.read_text(encoding="utf-8") == content


def test_render_contains_summary_fields() -> None:
    results = [
        NormalizeResult(
            filename=f"blender-{BLENDER_VERSION}-api-bmesh.txt",
            lines_before=1000,
            lines_after=994,
            header_removed=True,
            boilerplate_lines_removed=0,
            blank_lines_collapsed=0,
            written=True,
        ),
        NormalizeResult(
            filename=f"blender-{BLENDER_VERSION}-api-bpy-ops.txt",
            lines_before=50000,
            lines_after=44938,
            header_removed=True,
            boilerplate_lines_removed=5056,
            blank_lines_collapsed=6,
            written=False,
        ),
    ]
    report = _render(results, Path("/fake/scrapped_docs"), Path("/fake/cleaned_docs"))
    assert "Files written:" in report
    assert "Header removed:" in report
    assert f"blender-{BLENDER_VERSION}-api-bmesh.txt" in report
    assert f"blender-{BLENDER_VERSION}-api-bpy-ops.txt" in report
