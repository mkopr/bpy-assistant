"""Unit tests for scripts/inventory.py.

Pure functions only — no scrapped_docs/ access.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from scripts.inventory import (
    BLENDER_VERSION,
    _count_words,
    _parse_filename,
    _render,
    _scan,
)


def test_parse_filename_valid() -> None:
    version, section = _parse_filename(f"blender-{BLENDER_VERSION}-api-bpy-types.txt")
    assert version == BLENDER_VERSION
    assert section == "bpy-types"


def test_parse_filename_invalid() -> None:
    assert _parse_filename("random_file.txt") == (None, None)


def test_parse_filename_no_version() -> None:
    assert _parse_filename("blender-api-bpy-ops.txt") == (None, None)


def test_count_words(tmp_path: Path) -> None:
    f = tmp_path / "sample.txt"
    f.write_text("hello world foo", encoding="utf-8")
    assert _count_words(f) == 3


def test_scan_known_section(tmp_path: Path) -> None:
    f = tmp_path / f"blender-{BLENDER_VERSION}-api-bmesh.txt"
    f.write_text(" ".join(["word"] * 10), encoding="utf-8")
    entries = _scan(tmp_path)
    assert len(entries) == 1
    e = entries[0]
    assert not e.flagged
    assert e.module == "bmesh"
    assert e.word_count == 10


def test_scan_unknown_section(tmp_path: Path) -> None:
    f = tmp_path / f"blender-{BLENDER_VERSION}-api-unknown-thing.txt"
    f.write_text("some content here", encoding="utf-8")
    entries = _scan(tmp_path)
    assert len(entries) == 1
    e = entries[0]
    assert e.flagged
    assert "unrecognised section" in e.flag_reason


def test_scan_bad_filename(tmp_path: Path) -> None:
    f = tmp_path / "random_doc.txt"
    f.write_text("content", encoding="utf-8")
    entries = _scan(tmp_path)
    assert len(entries) == 1
    e = entries[0]
    assert e.flagged
    assert "does not match" in e.flag_reason


def test_render_contains_totals(tmp_path: Path) -> None:
    for slug in ("bmesh", "gpu"):
        f = tmp_path / f"blender-{BLENDER_VERSION}-api-{slug}.txt"
        f.write_text("word " * 5, encoding="utf-8")
    entries = _scan(tmp_path)
    report = _render(entries, tmp_path, "2026-01-01 00:00:00 UTC")
    assert "Totals:" in report
    assert "2 file(s)" in report
    assert "KB" in report


def test_render_flagged_section(tmp_path: Path) -> None:
    f = tmp_path / "weird_name.txt"
    f.write_text("content", encoding="utf-8")
    entries = _scan(tmp_path)
    report = _render(entries, tmp_path, "2026-01-01 00:00:00 UTC")
    assert "Flagged (ambiguous or unrecognised origin): 1 file(s)" in report
