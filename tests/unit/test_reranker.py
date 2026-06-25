from __future__ import annotations

from app.retrieval.reranker import rerank
from app.retrieval.schemas import ChunkResult


def make_chunk(chunk_id: str, text: str, score: float = 0.016) -> ChunkResult:
    return ChunkResult(
        chunk_id=chunk_id,
        text=text,
        symbol_name="sym",
        source_url="http://x",
        content_type="api_reference",
        score=score,
        sources=["dense"],
    )


def test_rerank_returns_all_candidates() -> None:
    chunks = [
        make_chunk("a", "bpy types Object create mesh", 0.020),
        make_chunk("b", "mathutils Vector cross product", 0.018),
        make_chunk("c", "armature bones animation rigging", 0.016),
        make_chunk("d", "operator add location transform", 0.014),
        make_chunk("e", "shader node material output", 0.012),
    ]
    result = rerank("query", chunks)
    assert len(result[0]) == 5


def test_rerank_returns_latency_ms() -> None:
    chunks = [
        make_chunk("a", "some text here", 0.020),
        make_chunk("b", "other text content", 0.015),
        make_chunk("c", "more words here", 0.010),
    ]
    result = rerank("test", chunks)
    assert result[1] >= 0.0


def test_rerank_empty_returns_empty_zero_latency() -> None:
    result = rerank("test", [])
    assert result == ([], 0.0)


def test_rerank_term_rich_chunk_ranks_above_term_poor() -> None:
    chunk_a = make_chunk("a", "bpy types Object mesh create operator", score=0.010)
    chunk_b = make_chunk(
        "b", "unrelated content about something else entirely", score=0.020
    )
    # third doc ensures IDF > 0 (with only 2 docs log(1.5/1.5)=0 → BM25 zeroes out)
    chunk_c = make_chunk("c", "another neutral filler sentence here", score=0.015)
    result = rerank("bpy types Object", [chunk_a, chunk_b, chunk_c])
    assert result[0][0].chunk_id == chunk_a.chunk_id


def test_rerank_single_candidate_unchanged() -> None:
    chunk = make_chunk("solo", "bpy object data mesh", 0.016)
    result = rerank("query", [chunk])
    assert result[0][0].chunk_id == chunk.chunk_id
    assert len(result[0]) == 1


def test_rerank_does_not_mutate_input_list() -> None:
    chunks = [
        make_chunk("a", "text alpha", 0.020),
        make_chunk("b", "text beta", 0.015),
        make_chunk("c", "text gamma", 0.010),
    ]
    original_ids = [c.chunk_id for c in chunks]
    original_scores = [c.score for c in chunks]

    rerank("query", chunks)

    assert [c.chunk_id for c in chunks] == original_ids
    assert [c.score for c in chunks] == original_scores


def test_rerank_scores_differ_from_rrf_scores() -> None:
    chunks = [
        make_chunk("a", "mesh create object geometry vertices", 0.020),
        make_chunk("b", "material shader node output", 0.015),
        make_chunk("c", "armature bone weight paint", 0.010),
    ]
    result = rerank("mesh create object", chunks)
    returned = result[0]
    original_scores = {c.chunk_id: c.score for c in chunks}
    assert any(r.score != original_scores[r.chunk_id] for r in returned)


def test_rerank_order_changes_when_bm25_disagrees_with_rrf() -> None:
    chunk_top_rrf = make_chunk(
        "top_rrf", "completely unrelated documentation", score=0.030
    )
    chunk_low_rrf = make_chunk(
        "low_rrf", "armature bones animation rigging weight paint", score=0.005
    )
    # third doc ensures IDF > 0 (with only 2 docs log(1.5/1.5)=0 → BM25 zeroes out)
    chunk_filler = make_chunk("filler", "shader node material output", score=0.015)
    result = rerank(
        "armature bones animation", [chunk_top_rrf, chunk_low_rrf, chunk_filler]
    )
    assert result[0][0].chunk_id == chunk_low_rrf.chunk_id
