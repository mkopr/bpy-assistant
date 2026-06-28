"""Unit tests for scripts/classify.py.

Pure functions only — no cleaned_docs/ access.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from scripts.classify import (
    CONTENT_TYPES,
    SECTION_CONTENT_TYPES,
    ClassificationEntry,
    _classify,
    _render,
    _scan,
    _write_json,
)
from scripts.inventory import BLENDER_VERSION, KNOWN_SECTIONS


def _stub_entry(
    *,
    filename: str = f"blender-{BLENDER_VERSION}-api-bpy-types.txt",
    content_type: str | None = "api_reference",
    flagged: bool = False,
    flag_reason: str = "",
) -> ClassificationEntry:
    return ClassificationEntry(
        filename=filename,
        version=BLENDER_VERSION if not flagged else None,
        section_slug="bpy-types" if not flagged else None,
        content_type=content_type,
        rule_applied="section_slug_mapping" if not flagged else "",
        classified_at="2026-01-01T00:00:00Z",
        flagged=flagged,
        flag_reason=flag_reason,
    )


def test_all_known_sections_classified() -> None:
    for slug in KNOWN_SECTIONS:
        assert slug in SECTION_CONTENT_TYPES, (
            f"slug '{slug}' missing from SECTION_CONTENT_TYPES"
        )


def test_content_types_are_valid_strings() -> None:
    for slug, ct in SECTION_CONTENT_TYPES.items():
        assert ct in CONTENT_TYPES, f"slug '{slug}' maps to unknown type '{ct}'"


def test_classify_returns_api_reference_for_bpy_types() -> None:
    ct, rule = _classify("bpy-types")
    assert ct == "api_reference"
    assert rule


def test_classify_returns_conceptual_for_info() -> None:
    ct, rule = _classify("info")
    assert ct == "conceptual"
    assert rule


def test_classify_raises_for_unknown_slug() -> None:
    with pytest.raises(ValueError):
        _classify("unknown-thing")


def test_scan_classifies_all_known_files(tmp_path: Path) -> None:
    for slug in KNOWN_SECTIONS:
        (tmp_path / f"blender-{BLENDER_VERSION}-api-{slug}.txt").write_text(
            "content", encoding="utf-8"
        )
    entries = _scan(tmp_path)
    assert len(entries) == len(KNOWN_SECTIONS)
    assert all(not e.flagged for e in entries)


def test_scan_flags_unrecognised_section(tmp_path: Path) -> None:
    (tmp_path / f"blender-{BLENDER_VERSION}-api-unknown-thing.txt").write_text(
        "content", encoding="utf-8"
    )
    entries = _scan(tmp_path)
    assert len(entries) == 1
    assert entries[0].flagged
    assert "unrecognised section" in entries[0].flag_reason


def test_scan_flags_bad_filename(tmp_path: Path) -> None:
    (tmp_path / "random_doc.txt").write_text("content", encoding="utf-8")
    entries = _scan(tmp_path)
    assert len(entries) == 1
    assert entries[0].flagged
    assert "does not match" in entries[0].flag_reason


def test_write_json_produces_valid_json(tmp_path: Path) -> None:
    entries = [
        _stub_entry(filename=f"blender-{BLENDER_VERSION}-api-bpy-types.txt"),
        _stub_entry(filename=f"blender-{BLENDER_VERSION}-api-gpu.txt"),
    ]
    out = tmp_path / "out.json"
    _write_json(entries, out)
    records = json.loads(out.read_text(encoding="utf-8"))
    assert len(records) == 2
    for record in records:
        required_keys = (
            "filename",
            "version",
            "section_slug",
            "content_type",
            "rule_applied",
            "classified_at",
        )
        for key in required_keys:
            assert key in record


def test_write_json_omits_flagged_entries(tmp_path: Path) -> None:
    normal = _stub_entry(filename=f"blender-{BLENDER_VERSION}-api-bpy-types.txt")
    bad = _stub_entry(
        filename="bad-file.txt",
        content_type=None,
        flagged=True,
        flag_reason="filename does not match expected pattern",
    )
    out = tmp_path / "out.json"
    _write_json([normal, bad], out)
    records = json.loads(out.read_text(encoding="utf-8"))
    assert len(records) == 1
    assert records[0]["filename"] == f"blender-{BLENDER_VERSION}-api-bpy-types.txt"


def test_render_contains_type_column(tmp_path: Path) -> None:
    entries = [
        _stub_entry(
            filename=f"blender-{BLENDER_VERSION}-api-bpy-types.txt",
            content_type="api_reference",
        ),
        ClassificationEntry(
            filename=f"blender-{BLENDER_VERSION}-api-info.txt",
            version=BLENDER_VERSION,
            section_slug="info",
            content_type="conceptual",
            rule_applied="section_slug_mapping",
            classified_at="2026-01-01T00:00:00Z",
            flagged=False,
            flag_reason="",
        ),
    ]
    report = _render(entries, tmp_path)
    assert "api_reference" in report
    assert "conceptual" in report


def test_render_flagged_section_present(tmp_path: Path) -> None:
    entries = [
        _stub_entry(
            filename="bad-file.txt",
            content_type=None,
            flagged=True,
            flag_reason="filename does not match expected pattern",
        )
    ]
    report = _render(entries, tmp_path)
    assert "Flagged" in report
    assert "bad-file.txt" in report
