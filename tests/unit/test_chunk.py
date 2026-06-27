"""Unit tests for scripts/chunk.py.

Pure functions only — no filesystem I/O, no real files read.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from scripts.chunk import (
    Chunk,
    _chunk_file,
    _estimate_tokens,
    _merge_thin,
    _render_report,
    _split_on_separator,
    _split_thick,
)
from scripts.inventory import BLENDER_VERSION

_SEP = "=" * 80


def _make_doc(*sections: tuple[str, str]) -> str:
    """Build a cleaned-doc string with (title, content) section pairs."""
    parts = []
    for title, content in sections:
        parts.append(f"{_SEP}\n{title}\n{_SEP}\n\n# {title}\n\n{content}")
    return "\n".join(parts)


def _stub_meta(**overrides: str) -> dict[str, str]:
    base: dict[str, str] = {
        "filename": f"blender-{BLENDER_VERSION}-api-bpy-types.txt",
        "symbol_name": "bpy.types",
        "version": BLENDER_VERSION,
        "source_url": f"https://docs.blender.org/api/{BLENDER_VERSION}/bpy.types.html",
        "content_type": "api_reference",
        "section_slug": "bpy-types",
    }
    base.update(overrides)
    return base


# ---------------------------------------------------------------------------
# _estimate_tokens
# ---------------------------------------------------------------------------


def test_estimate_tokens_returns_len_div_4() -> None:
    text = "A" * 200
    assert _estimate_tokens(text) == 50


def test_estimate_tokens_empty_string() -> None:
    assert _estimate_tokens("") == 0


# ---------------------------------------------------------------------------
# _split_on_separator
# ---------------------------------------------------------------------------


def test_split_on_separator_returns_three_content_segments() -> None:
    doc = _make_doc(
        ("Alpha", "content of alpha"),
        ("Beta", "content of beta"),
        ("Gamma", "content of gamma"),
    )
    segments = _split_on_separator(doc)
    assert len(segments) == 3


def test_split_on_separator_discards_title_only_segments() -> None:
    doc = _make_doc(("MyClass", "description of MyClass"))
    segments = _split_on_separator(doc)
    for seg in segments:
        assert "# " in seg


def test_split_on_separator_discards_empty_segments() -> None:
    doc = _make_doc(("Alpha", "content"))
    segments = _split_on_separator(doc)
    for seg in segments:
        assert seg.strip() != ""


def test_split_on_separator_content_includes_heading() -> None:
    doc = _make_doc(("MyClass", "some property description"))
    segments = _split_on_separator(doc)
    assert len(segments) == 1
    assert "# MyClass" in segments[0]


# ---------------------------------------------------------------------------
# _merge_thin
# ---------------------------------------------------------------------------


def test_merge_thin_merges_two_consecutive_thin_segments() -> None:
    thin1 = "A" * 100  # 25 tokens < 50
    thin2 = "B" * 100  # 25 tokens < 50
    result = _merge_thin([thin1, thin2], min_tokens=50)
    assert len(result) == 1


def test_merge_thin_emits_thick_segment_unchanged() -> None:
    thick = "X" * 400  # 100 tokens >= 50
    result = _merge_thin([thick], min_tokens=50)
    assert len(result) == 1
    assert result[0] == thick


def test_merge_thin_preserves_all_text() -> None:
    thin1 = "A" * 100
    thin2 = "B" * 100
    result = _merge_thin([thin1, thin2], min_tokens=50)
    combined = result[0]
    assert thin1 in combined
    assert thin2 in combined


def test_merge_thin_trailing_thin_merged_into_previous() -> None:
    thick = "X" * 400  # 100 tokens
    thin = "A" * 100  # 25 tokens
    result = _merge_thin([thick, thin], min_tokens=50)
    assert len(result) == 1
    assert thin in result[0]


def test_merge_thin_empty_list() -> None:
    assert _merge_thin([], min_tokens=50) == []


# ---------------------------------------------------------------------------
# _split_thick
# ---------------------------------------------------------------------------


def test_split_thick_splits_at_paragraph_boundary() -> None:
    para1 = "A" * 200  # 50 tokens each
    para2 = "B" * 200
    para3 = "C" * 200
    segment = f"{para1}\n\n{para2}\n\n{para3}"  # 150+ tokens total
    result = _split_thick(segment, max_tokens=60)
    assert len(result) > 1
    # Each part should correspond to a paragraph boundary split
    for part in result:
        assert part.strip()


def test_split_thick_splits_at_line_boundary_when_no_paragraphs() -> None:
    lines = ["line" + str(i) + (" " * 50) for i in range(20)]
    segment = "\n".join(lines)  # no \n\n
    result = _split_thick(segment, max_tokens=20)
    assert len(result) > 1
    for part in result:
        assert part.strip()


def test_split_thick_does_not_split_at_max_tokens() -> None:
    text = "A" * 400  # exactly 100 tokens
    result = _split_thick(text, max_tokens=100)
    assert len(result) == 1
    assert result[0] == text


def test_split_thick_no_empty_elements() -> None:
    para1 = "A" * 300
    para2 = "B" * 300
    segment = f"{para1}\n\n{para2}"
    result = _split_thick(segment, max_tokens=50)
    for part in result:
        assert part.strip() != ""


def test_split_thick_segment_within_limit_returned_unchanged() -> None:
    text = "short text"
    result = _split_thick(text, max_tokens=100)
    assert result == [text]


# ---------------------------------------------------------------------------
# _chunk_file
# ---------------------------------------------------------------------------


def _make_medium_content(n: int = 5) -> str:
    """Return content with n lines totalling ~100+ tokens per section."""
    lines = [f"property_{i}: some description of property {i}" for i in range(n)]
    return "\n".join(lines * 4)


def test_chunk_file_all_chunks_have_positive_token_estimate() -> None:
    doc = _make_doc(
        ("ClassA", _make_medium_content()),
        ("ClassB", _make_medium_content()),
    )
    chunks = _chunk_file(doc, _stub_meta(), min_tokens=10, max_tokens=800)
    assert chunks
    for chunk in chunks:
        assert chunk.token_estimate > 0


def test_chunk_file_inherits_metadata_fields() -> None:
    doc = _make_doc(("ClassA", _make_medium_content()))
    meta = _stub_meta()
    chunks = _chunk_file(doc, meta, min_tokens=10, max_tokens=800)
    assert chunks
    for chunk in chunks:
        assert chunk.symbol_name == meta["symbol_name"]
        assert chunk.version == meta["version"]
        assert chunk.source_url == meta["source_url"]
        assert chunk.content_type == meta["content_type"]
        assert chunk.section_slug == meta["section_slug"]


def test_chunk_file_chunk_ids_follow_pattern() -> None:
    doc = _make_doc(
        ("ClassA", _make_medium_content()),
        ("ClassB", _make_medium_content()),
    )
    meta = _stub_meta(section_slug="bpy-types")
    chunks = _chunk_file(doc, meta, min_tokens=10, max_tokens=800)
    id_pattern = re.compile(r"^bpy-types-\d{4}$")
    for chunk in chunks:
        assert id_pattern.match(chunk.chunk_id), (
            f"chunk_id '{chunk.chunk_id}' does not match pattern"
        )


def test_chunk_file_chunk_ids_are_unique() -> None:
    doc = _make_doc(
        ("ClassA", _make_medium_content()),
        ("ClassB", _make_medium_content()),
        ("ClassC", _make_medium_content()),
    )
    chunks = _chunk_file(doc, _stub_meta(), min_tokens=10, max_tokens=800)
    ids = [c.chunk_id for c in chunks]
    assert len(ids) == len(set(ids))


def test_chunk_file_chunk_index_zero_based_and_contiguous() -> None:
    doc = _make_doc(
        ("ClassA", _make_medium_content()),
        ("ClassB", _make_medium_content()),
    )
    chunks = _chunk_file(doc, _stub_meta(), min_tokens=10, max_tokens=800)
    indices = [c.chunk_index for c in chunks]
    assert indices == list(range(len(chunks)))


# ---------------------------------------------------------------------------
# _render_report
# ---------------------------------------------------------------------------


def test_render_report_shows_total_count() -> None:
    chunks = [
        Chunk(
            chunk_id="bpy-types-0000",
            filename="f.txt",
            chunk_index=0,
            text="A" * 200,
            token_estimate=50,
            symbol_name="bpy.types",
            version=BLENDER_VERSION,
            source_url=f"https://docs.blender.org/api/{BLENDER_VERSION}/bpy.types.html",
            content_type="api_reference",
            section_slug="bpy-types",
            chunked_at="2026-01-01T00:00:00Z",
        )
    ]
    report = _render_report(chunks, skipped=0)
    assert "Total chunks:" in report
    assert "1" in report


def test_render_report_shows_min_median_max() -> None:
    chunks = [
        Chunk(
            chunk_id=f"bpy-types-{i:04d}",
            filename="f.txt",
            chunk_index=i,
            text="A" * (200 + i * 40),
            token_estimate=50 + i * 10,
            symbol_name="bpy.types",
            version=BLENDER_VERSION,
            source_url=f"https://docs.blender.org/api/{BLENDER_VERSION}/bpy.types.html",
            content_type="api_reference",
            section_slug="bpy-types",
            chunked_at="2026-01-01T00:00:00Z",
        )
        for i in range(5)
    ]
    report = _render_report(chunks, skipped=0)
    assert "Min:" in report
    assert "Median:" in report
    assert "Max:" in report


def test_render_report_shows_skipped_count() -> None:
    chunks = [
        Chunk(
            chunk_id="bpy-types-0000",
            filename="f.txt",
            chunk_index=0,
            text="A" * 200,
            token_estimate=50,
            symbol_name="bpy.types",
            version=BLENDER_VERSION,
            source_url=f"https://docs.blender.org/api/{BLENDER_VERSION}/bpy.types.html",
            content_type="api_reference",
            section_slug="bpy-types",
            chunked_at="2026-01-01T00:00:00Z",
        )
    ]
    report = _render_report(chunks, skipped=2)
    assert "Files skipped:" in report
    assert "2" in report
