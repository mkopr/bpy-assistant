"""Unit tests for scripts/enrich.py.

Pure functions only — no corpus access required.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from scripts.enrich import (
    SECTION_SYMBOL_NAMES,
    SECTION_URL_PATHS,
    EnrichedEntry,
    _build_source_url,
    _derive_symbol_name,
    _enrich_all,
    _render,
    _validate_entry,
    _write_json,
)
from scripts.inventory import BLENDER_VERSION


def _stub_entry(
    *,
    filename: str = f"blender-{BLENDER_VERSION}-api-bpy-types.txt",
    symbol_name: str | None = "bpy.types",
    version: str | None = BLENDER_VERSION,
    source_url: str
    | None = f"https://docs.blender.org/api/{BLENDER_VERSION}/bpy.types.html",
    content_type: str | None = "api_reference",
    section_slug: str | None = "bpy-types",
    flagged: bool = False,
    flag_reason: str = "",
) -> EnrichedEntry:
    return EnrichedEntry(
        filename=filename,
        symbol_name=symbol_name,
        version=version,
        source_url=source_url,
        content_type=content_type,
        section_slug=section_slug,
        enriched_at="2026-01-01T00:00:00Z",
        flagged=flagged,
        flag_reason=flag_reason,
    )


def test_all_known_slugs_have_symbol_name() -> None:
    for slug, name in SECTION_SYMBOL_NAMES.items():
        assert name and "." in name or name.isidentifier(), (
            f"slug '{slug}' maps to invalid symbol name '{name}'"
        )
        assert len(name) > 0, f"slug '{slug}' maps to empty symbol name"


def test_all_known_slugs_have_url_path() -> None:
    for slug, path in SECTION_URL_PATHS.items():
        assert path, f"slug '{slug}' maps to empty URL path"
        assert isinstance(path, str), f"slug '{slug}' URL path is not a string"


def test_derive_symbol_name_returns_none_for_unknown() -> None:
    assert _derive_symbol_name("totally-unknown-slug") is None


def test_build_source_url_returns_versioned_url() -> None:
    url = _build_source_url(BLENDER_VERSION, "bpy-types")
    assert url is not None
    assert BLENDER_VERSION in url
    assert "bpy.types" in url
    assert url.startswith("https://docs.blender.org/api/")
    assert url.endswith(".html")


def test_build_source_url_returns_none_for_unknown() -> None:
    assert _build_source_url(BLENDER_VERSION, "totally-unknown-slug") is None


def test_validate_entry_accepts_complete_entry() -> None:
    entry = _stub_entry()
    ok, reason = _validate_entry(entry)
    assert ok is True
    assert reason == ""


def test_validate_entry_rejects_missing_symbol_name() -> None:
    entry = _stub_entry(symbol_name=None)
    ok, reason = _validate_entry(entry)
    assert ok is False
    assert "symbol_name" in reason


def test_validate_entry_rejects_missing_version() -> None:
    entry = _stub_entry(version=None)
    ok, reason = _validate_entry(entry)
    assert ok is False
    assert "version" in reason


def test_validate_entry_rejects_missing_source_url() -> None:
    entry = _stub_entry(source_url=None)
    ok, reason = _validate_entry(entry)
    assert ok is False
    assert "source_url" in reason


def test_validate_entry_rejects_missing_content_type() -> None:
    entry = _stub_entry(content_type=None)
    ok, reason = _validate_entry(entry)
    assert ok is False
    assert "content_type" in reason


def test_enrich_all_enriches_known_section() -> None:
    record: dict[str, object] = {
        "filename": f"blender-{BLENDER_VERSION}-api-bpy-types.txt",
        "version": BLENDER_VERSION,
        "section_slug": "bpy-types",
        "content_type": "api_reference",
        "rule_applied": "section_slug_mapping",
        "classified_at": "2026-01-01T00:00:00Z",
    }
    entries = _enrich_all([record])
    assert len(entries) == 1
    entry = entries[0]
    assert not entry.flagged
    assert entry.symbol_name == "bpy.types"
    assert entry.source_url is not None
    assert BLENDER_VERSION in entry.source_url


def test_enrich_all_flags_unknown_section() -> None:
    record: dict[str, object] = {
        "filename": f"blender-{BLENDER_VERSION}-api-unknown-thing.txt",
        "version": BLENDER_VERSION,
        "section_slug": "unknown-thing",
        "content_type": "api_reference",
        "rule_applied": "section_slug_mapping",
        "classified_at": "2026-01-01T00:00:00Z",
    }
    entries = _enrich_all([record])
    assert len(entries) == 1
    assert entries[0].flagged
    assert entries[0].flag_reason


def test_write_json_produces_valid_json(tmp_path: Path) -> None:
    entries = [
        _stub_entry(filename=f"blender-{BLENDER_VERSION}-api-bpy-types.txt"),
        _stub_entry(
            filename=f"blender-{BLENDER_VERSION}-api-gpu.txt",
            symbol_name="gpu",
            source_url=f"https://docs.blender.org/api/{BLENDER_VERSION}/gpu.html",
            section_slug="gpu",
        ),
    ]
    out = tmp_path / "enriched.json"
    _write_json(entries, out)
    records = json.loads(out.read_text(encoding="utf-8"))
    assert isinstance(records, list)
    assert len(records) == 2
    required_keys = (
        "filename",
        "symbol_name",
        "version",
        "source_url",
        "content_type",
        "section_slug",
        "enriched_at",
    )
    for record in records:
        for key in required_keys:
            assert key in record, f"key '{key}' missing from record"


def test_write_json_omits_flagged_entries(tmp_path: Path) -> None:
    normal = _stub_entry()
    bad = _stub_entry(
        filename=f"blender-{BLENDER_VERSION}-api-unknown.txt",
        symbol_name=None,
        source_url=None,
        section_slug="unknown",
        flagged=True,
        flag_reason="missing required field: symbol_name",
    )
    out = tmp_path / "enriched.json"
    _write_json([normal, bad], out)
    records = json.loads(out.read_text(encoding="utf-8"))
    assert len(records) == 1
    assert records[0]["filename"] == f"blender-{BLENDER_VERSION}-api-bpy-types.txt"


def test_render_shows_accepted_count() -> None:
    entries = [_stub_entry()]
    report = _render(entries)
    assert "Accepted:" in report


def test_render_shows_rejected_count() -> None:
    entries = [_stub_entry()]
    report = _render(entries)
    assert "Rejected:" in report


def test_render_shows_rejection_reason() -> None:
    bad = _stub_entry(
        filename=f"blender-{BLENDER_VERSION}-api-unknown.txt",
        symbol_name=None,
        source_url=None,
        section_slug="unknown",
        flagged=True,
        flag_reason="missing required field: symbol_name",
    )
    report = _render([bad])
    assert "missing required field: symbol_name" in report
