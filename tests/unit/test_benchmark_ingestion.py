from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from scripts.benchmark_ingestion import (
    StageTimings,
    _embed_all,
    _index_all,
    _load_chunks,
    _render_report,
    _write_findings,
)
from scripts.inventory import BLENDER_VERSION


def _make_chunk(chunk_id: str = "bpy-types-0000") -> dict[str, Any]:
    return {
        "chunk_id": chunk_id,
        "text": f"text for {chunk_id}",
        "filename": f"blender-{BLENDER_VERSION}-api-bpy-types.txt",
        "symbol_name": "bpy.types",
        "version": BLENDER_VERSION,
        "source_url": f"https://docs.blender.org/api/{BLENDER_VERSION}/bpy.types.html",
        "content_type": "api_reference",
        "section_slug": "bpy-types",
        "chunked_at": "2026-01-01T00:00:00Z",
    }


def _make_ollama_mock(vector: list[float] | None = None) -> AsyncMock:
    if vector is None:
        vector = [0.1, 0.2]
    response = MagicMock()
    response.raise_for_status = MagicMock()
    response.json = MagicMock(return_value={"embeddings": [vector]})
    ollama = AsyncMock()
    ollama.post = AsyncMock(return_value=response)
    return ollama


def _make_timings(
    parse_ms: float = 10.0,
    embed_ms: float = 200.0,
    index_ms: float = 50.0,
    concurrency: int = 4,
) -> StageTimings:
    return StageTimings(
        parse_ms=parse_ms, embed_ms=embed_ms, index_ms=index_ms, concurrency=concurrency
    )


# ---------------------------------------------------------------------------
# _load_chunks
# ---------------------------------------------------------------------------


def test_load_chunks_returns_correct_count(tmp_path: Path) -> None:
    chunks = [_make_chunk(f"chunk-{i}") for i in range(3)]
    (tmp_path / "chunks.json").write_text(json.dumps(chunks))
    result, elapsed_ms = _load_chunks(tmp_path / "chunks.json")
    assert len(result) == 3
    assert elapsed_ms > 0


def test_load_chunks_preserves_chunk_fields(tmp_path: Path) -> None:
    chunk = _make_chunk("bpy-types-0001")
    (tmp_path / "chunks.json").write_text(json.dumps([chunk]))
    result, _ = _load_chunks(tmp_path / "chunks.json")
    assert result[0]["chunk_id"] == "bpy-types-0001"
    assert result[0]["text"] == chunk["text"]


def test_load_chunks_missing_file_raises_file_not_found(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        _load_chunks(tmp_path / "nonexistent.json")


# ---------------------------------------------------------------------------
# _embed_all
# ---------------------------------------------------------------------------


async def test_embed_all_returns_one_vector_per_chunk() -> None:
    chunks = [_make_chunk(f"c{i}") for i in range(3)]
    ollama = _make_ollama_mock([0.1, 0.2, 0.3])
    vectors, elapsed_ms = await _embed_all(
        chunks, ollama, "nomic-embed-text", concurrency=4
    )
    assert len(vectors) == 3
    assert elapsed_ms > 0


async def test_embed_all_empty_chunks_returns_empty_list() -> None:
    ollama = _make_ollama_mock()
    vectors, elapsed_ms = await _embed_all(
        [], ollama, "nomic-embed-text", concurrency=4
    )
    assert vectors == []
    assert elapsed_ms >= 0


async def test_embed_all_vector_values_match_mock_response() -> None:
    chunks = [_make_chunk("c0")]
    ollama = _make_ollama_mock([0.5, 0.6])
    vectors, _ = await _embed_all(chunks, ollama, "nomic-embed-text", concurrency=4)
    assert vectors[0] == [0.5, 0.6]


async def test_embed_all_concurrency_one_caps_peak_at_one() -> None:
    current = [0]
    peak = [0]

    async def slow_embed(*args: Any, **kwargs: Any) -> MagicMock:
        current[0] += 1
        peak[0] = max(peak[0], current[0])
        await asyncio.sleep(0.01)
        current[0] -= 1
        resp = MagicMock()
        resp.raise_for_status = MagicMock()
        resp.json = MagicMock(return_value={"embeddings": [[0.1, 0.2]]})
        return resp

    ollama = AsyncMock()
    ollama.post = slow_embed
    chunks = [_make_chunk(f"c{i}") for i in range(4)]
    await _embed_all(chunks, ollama, "nomic-embed-text", concurrency=1)
    assert peak[0] == 1


async def test_embed_all_concurrency_four_allows_multiple_parallel() -> None:
    current = [0]
    peak = [0]

    async def slow_embed(*args: Any, **kwargs: Any) -> MagicMock:
        current[0] += 1
        peak[0] = max(peak[0], current[0])
        await asyncio.sleep(0.01)
        current[0] -= 1
        resp = MagicMock()
        resp.raise_for_status = MagicMock()
        resp.json = MagicMock(return_value={"embeddings": [[0.1, 0.2]]})
        return resp

    ollama = AsyncMock()
    ollama.post = slow_embed
    chunks = [_make_chunk(f"c{i}") for i in range(8)]
    await _embed_all(chunks, ollama, "nomic-embed-text", concurrency=4)
    assert peak[0] > 1
    assert peak[0] <= 4


async def test_embed_all_order_preserved() -> None:
    chunks = [_make_chunk(f"c{i}") for i in range(3)]

    def _make_resp(v: list[float]) -> MagicMock:
        resp = MagicMock()
        resp.raise_for_status = MagicMock()
        resp.json = MagicMock(return_value={"embeddings": [v]})
        return resp

    ollama = AsyncMock()
    ollama.post = AsyncMock(
        side_effect=[_make_resp([1.0]), _make_resp([2.0]), _make_resp([3.0])]
    )
    vectors, _ = await _embed_all(chunks, ollama, "nomic-embed-text", concurrency=1)
    assert vectors[0][0] == 1.0
    assert vectors[1][0] == 2.0
    assert vectors[2][0] == 3.0


# ---------------------------------------------------------------------------
# _index_all
# ---------------------------------------------------------------------------


async def test_index_all_calls_upsert_once() -> None:
    chunks = [_make_chunk(f"c{i}") for i in range(2)]
    vectors = [[0.1, 0.2]] * 2
    qdrant = AsyncMock()
    qdrant.upsert = AsyncMock()
    elapsed_ms = await _index_all(chunks, vectors, qdrant, "test-col")
    qdrant.upsert.assert_called_once()
    assert elapsed_ms > 0


async def test_index_all_upsert_uses_wait_true() -> None:
    chunks = [_make_chunk("c0")]
    vectors = [[0.1, 0.2]]
    qdrant = AsyncMock()
    qdrant.upsert = AsyncMock()
    await _index_all(chunks, vectors, qdrant, "test-col")
    assert qdrant.upsert.call_args.kwargs["wait"] is True


async def test_index_all_point_count_matches_chunk_count() -> None:
    chunks = [_make_chunk(f"c{i}") for i in range(5)]
    vectors = [[0.1, 0.2]] * 5
    qdrant = AsyncMock()
    qdrant.upsert = AsyncMock()
    await _index_all(chunks, vectors, qdrant, "test-col")
    points = qdrant.upsert.call_args.kwargs["points"]
    assert len(points) == 5


async def test_index_all_text_excluded_from_payload() -> None:
    chunks = [_make_chunk("c0")]
    vectors = [[0.1, 0.2]]
    qdrant = AsyncMock()
    qdrant.upsert = AsyncMock()
    await _index_all(chunks, vectors, qdrant, "test-col")
    points = qdrant.upsert.call_args.kwargs["points"]
    assert "text" not in points[0].payload


async def test_index_all_metadata_present_in_payload() -> None:
    chunks = [_make_chunk("c0")]
    vectors = [[0.1, 0.2]]
    qdrant = AsyncMock()
    qdrant.upsert = AsyncMock()
    await _index_all(chunks, vectors, qdrant, "test-col")
    payload = qdrant.upsert.call_args.kwargs["points"][0].payload
    assert "symbol_name" in payload
    assert "version" in payload


# ---------------------------------------------------------------------------
# StageTimings
# ---------------------------------------------------------------------------


def test_stage_timings_total_ms_sums_all_stages() -> None:
    t = StageTimings(parse_ms=10.0, embed_ms=200.0, index_ms=40.0, concurrency=4)
    assert t.total_ms == pytest.approx(250.0)


def test_stage_timings_bottleneck_returns_embed_when_dominant() -> None:
    t = StageTimings(parse_ms=5.0, embed_ms=300.0, index_ms=50.0, concurrency=4)
    assert t.bottleneck() == "embed"


def test_stage_timings_bottleneck_returns_parse_when_dominant() -> None:
    t = StageTimings(parse_ms=500.0, embed_ms=50.0, index_ms=20.0, concurrency=4)
    assert t.bottleneck() == "parse"


# ---------------------------------------------------------------------------
# _render_report
# ---------------------------------------------------------------------------


def test_render_report_contains_all_stage_labels() -> None:
    seq = _make_timings(concurrency=1)
    con = _make_timings()
    report = _render_report(seq, con)
    assert "parse" in report
    assert "embed" in report
    assert "index" in report


def test_render_report_contains_sequential_and_concurrent_labels() -> None:
    seq = _make_timings(concurrency=1)
    con = _make_timings()
    report = _render_report(seq, con)
    assert "sequential" in report.lower()
    assert "concurrent" in report.lower()


def test_render_report_identifies_embed_bottleneck() -> None:
    seq = _make_timings(embed_ms=500.0, concurrency=1)
    con = _make_timings(embed_ms=100.0, concurrency=4)
    report = _render_report(seq, con)
    assert "embed" in report


def test_render_report_speedup_appears_in_output() -> None:
    seq = _make_timings(embed_ms=400.0, concurrency=1)
    con = _make_timings(embed_ms=100.0, concurrency=4)
    report = _render_report(seq, con)
    assert "4.0" in report


# ---------------------------------------------------------------------------
# _write_findings
# ---------------------------------------------------------------------------


def test_write_findings_creates_output_file(tmp_path: Path) -> None:
    output_path = tmp_path / "findings.md"
    seq = _make_timings(concurrency=1)
    con = _make_timings()
    report = _render_report(seq, con)
    _write_findings(output_path, report, seq, con, 42, "nomic-embed-text")
    assert output_path.exists()


def test_write_findings_file_contains_chunk_count(tmp_path: Path) -> None:
    output_path = tmp_path / "findings.md"
    seq = _make_timings(concurrency=1)
    con = _make_timings()
    report = _render_report(seq, con)
    _write_findings(output_path, report, seq, con, 42, "nomic-embed-text")
    content = output_path.read_text()
    assert "42" in content


def test_write_findings_file_contains_model_name(tmp_path: Path) -> None:
    output_path = tmp_path / "findings.md"
    seq = _make_timings(concurrency=1)
    con = _make_timings()
    report = _render_report(seq, con)
    _write_findings(output_path, report, seq, con, 10, "nomic-embed-text")
    content = output_path.read_text()
    assert "nomic-embed-text" in content


def test_write_findings_file_contains_concurrency_settings(tmp_path: Path) -> None:
    output_path = tmp_path / "findings.md"
    seq = _make_timings(concurrency=1)
    con = _make_timings(concurrency=4)
    report = _render_report(seq, con)
    _write_findings(output_path, report, seq, con, 10, "nomic-embed-text")
    content = output_path.read_text()
    assert "4" in content


def test_write_findings_creates_parent_dirs_if_missing(tmp_path: Path) -> None:
    output_path = tmp_path / "nested" / "dir" / "findings.md"
    seq = _make_timings(concurrency=1)
    con = _make_timings()
    report = _render_report(seq, con)
    _write_findings(output_path, report, seq, con, 5, "nomic-embed-text")
    assert output_path.exists()
