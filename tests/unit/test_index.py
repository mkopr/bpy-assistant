"""Unit tests for scripts/index.py.

Pure functions only — no network calls, no Qdrant, no Ollama.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from scripts.index import (
    _build_points,
    _collection_name,
    _render_report,
)
from scripts.inventory import BLENDER_VERSION


def _make_chunk(chunk_id: str, **overrides: str) -> dict[str, object]:
    base: dict[str, object] = {
        "chunk_id": chunk_id,
        "filename": f"blender-{BLENDER_VERSION}-api-bpy-types.txt",
        "chunk_index": 0,
        "text": "some text content",
        "token_estimate": 4,
        "symbol_name": "bpy.types",
        "version": BLENDER_VERSION,
        "source_url": f"https://docs.blender.org/api/{BLENDER_VERSION}/bpy.types.html",
        "content_type": "api_reference",
        "section_slug": "bpy-types",
        "chunked_at": "2026-01-01T00:00:00Z",
    }
    base.update(overrides)
    return base


# ---------------------------------------------------------------------------
# _collection_name
# ---------------------------------------------------------------------------


def test_collection_name_replaces_dots() -> None:
    assert (
        _collection_name(BLENDER_VERSION) == f"bpy-{BLENDER_VERSION.replace('.', '-')}"
    )


def test_collection_name_major_only() -> None:
    assert _collection_name("4") == "bpy-4"


def test_collection_name_multi_component() -> None:
    assert _collection_name("5.1.2") == "bpy-5-1-2"


# ---------------------------------------------------------------------------
# _build_points
# ---------------------------------------------------------------------------


def _three_chunks() -> list[dict[str, object]]:
    return [
        _make_chunk("bpy-types-0000"),
        _make_chunk("bpy-types-0001"),
        _make_chunk("bpy-types-0002"),
    ]


def _three_vectors() -> list[list[float]]:
    return [[0.1, 0.2, 0.3], [0.4, 0.5, 0.6], [0.7, 0.8, 0.9]]


def test_build_points_length() -> None:
    chunks = _three_chunks()
    vectors = _three_vectors()
    points = _build_points(chunks, vectors)
    assert len(points) == len(chunks)


def test_build_points_payload_includes_text() -> None:
    points = _build_points(_three_chunks(), _three_vectors())
    for point in points:
        assert "text" in point.payload
        assert point.payload["text"]


def test_build_points_payload_includes_required_metadata() -> None:
    points = _build_points(_three_chunks(), _three_vectors())
    for point in points:
        assert "symbol_name" in point.payload
        assert "version" in point.payload
        assert "content_type" in point.payload
        assert "section_slug" in point.payload


def test_build_points_vector_stored() -> None:
    chunks = _three_chunks()
    vectors = _three_vectors()
    points = _build_points(chunks, vectors)
    for point, vec in zip(points, vectors):
        assert point.vector == vec


def test_build_points_chunk_ids_unique() -> None:
    chunks = _three_chunks()
    vectors = _three_vectors()
    points = _build_points(chunks, vectors)
    ids = [point.id for point in points]
    assert len(ids) == len(set(ids))


def test_build_points_length_mismatch_raises() -> None:
    import pytest

    chunks = _three_chunks()
    vectors = [[0.1, 0.2]]
    with pytest.raises(ValueError):
        _build_points(chunks, vectors)


# ---------------------------------------------------------------------------
# _render_report
# ---------------------------------------------------------------------------


def test_render_report_shows_written() -> None:
    report = _render_report(
        written=42, skipped=0, collection=f"bpy-{BLENDER_VERSION.replace('.', '-')}"
    )
    assert "written" in report
    assert "42" in report


def test_render_report_shows_collection() -> None:
    report = _render_report(
        written=10, skipped=0, collection=f"bpy-{BLENDER_VERSION.replace('.', '-')}"
    )
    assert "bpy-5-1" in report


def test_render_report_zero_skips_omits_skipped_line() -> None:
    report = _render_report(
        written=10, skipped=0, collection=f"bpy-{BLENDER_VERSION.replace('.', '-')}"
    )
    assert "skipped" not in report


def test_render_report_nonzero_skips_shows_skipped() -> None:
    report = _render_report(
        written=10, skipped=2, collection=f"bpy-{BLENDER_VERSION.replace('.', '-')}"
    )
    assert "skipped" in report
    assert "2" in report
