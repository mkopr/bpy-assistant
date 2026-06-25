"""Unit tests for app/retrieval/service.py — pure function tests, no network."""

from __future__ import annotations

import pytest
from qdrant_client.models import Record, ScoredPoint

from app.retrieval.service import _rrf_merge


def _make_scored_point(chunk_id: str, score: float = 1.0) -> ScoredPoint:
    return ScoredPoint(
        id=0,
        version=0,
        score=score,
        payload={
            "chunk_id": chunk_id,
            "text": "text",
            "symbol_name": chunk_id,
            "source_url": "http://x",
            "content_type": "api_reference",
        },
        vector=None,
    )


def _make_record(chunk_id: str) -> Record:
    return Record(
        id=0,
        payload={
            "chunk_id": chunk_id,
            "text": "text",
            "symbol_name": chunk_id,
            "source_url": "http://x",
            "content_type": "api_reference",
        },
    )


def test_dense_only_result_gets_dense_source() -> None:
    dense = [_make_scored_point("chunk-A")]
    keyword: list[Record] = []
    results = _rrf_merge(dense, keyword, limit=10)
    assert len(results) == 1
    assert results[0].sources == ["dense"]


def test_keyword_only_result_gets_keyword_source() -> None:
    dense: list[ScoredPoint] = []
    keyword = [_make_record("chunk-B")]
    results = _rrf_merge(dense, keyword, limit=10)
    assert len(results) == 1
    assert results[0].sources == ["keyword"]


def test_both_legs_result_gets_both_sources() -> None:
    dense = [_make_scored_point("chunk-C")]
    keyword = [_make_record("chunk-C")]
    results = _rrf_merge(dense, keyword, limit=10)
    assert len(results) == 1
    assert "dense" in results[0].sources
    assert "keyword" in results[0].sources


def test_keyword_boosted_chunk_ranks_above_dense_only() -> None:
    # chunk-X: rank 1 keyword, rank 20 dense  → RRF = 1/61 + 1/80 = ~0.02887
    # chunk-Y: rank 5 dense only              → RRF = 1/65 = ~0.01538
    dense = [_make_scored_point(f"chunk-D{i}") for i in range(20)]
    # override chunk-X to be at rank 20 in dense (index 19)
    dense[19] = _make_scored_point("chunk-X")
    keyword = [_make_record("chunk-X")]
    # chunk-Y is only in dense at rank 5 (index 4)
    dense[4] = _make_scored_point("chunk-Y")

    results = _rrf_merge(dense, keyword, limit=25)
    ids = [r.chunk_id for r in results]
    assert ids.index("chunk-X") < ids.index("chunk-Y")


def test_exact_symbol_query_top_ranked() -> None:
    # chunk-SYM matches keyword rank 1; should appear near top after merge
    dense = [_make_scored_point(f"chunk-{i}") for i in range(10)]
    keyword = [_make_record("chunk-SYM")]
    results = _rrf_merge(dense, keyword, limit=12)
    ids = [r.chunk_id for r in results]
    assert ids.index("chunk-SYM") <= 1


def test_conceptual_query_no_keyword_hits() -> None:
    dense = [_make_scored_point(f"chunk-{i}") for i in range(5)]
    keyword: list[Record] = []
    results = _rrf_merge(dense, keyword, limit=5)
    assert len(results) == 5
    for r in results:
        assert r.sources == ["dense"]


def test_rrf_score_decreases_with_rank() -> None:
    dense = [_make_scored_point(f"chunk-{i}") for i in range(10)]
    keyword: list[Record] = []
    results = _rrf_merge(dense, keyword, limit=10)
    scores = [r.score for r in results]
    assert scores[0] > scores[1] > scores[4]


def test_limit_respected() -> None:
    dense = [_make_scored_point(f"d-{i}") for i in range(20)]
    keyword = [_make_record(f"k-{i}") for i in range(20)]
    results = _rrf_merge(dense, keyword, limit=5)
    assert len(results) == 5


def test_obscure_identifier_missing_from_dense_surfaced_by_keyword() -> None:
    dense = [_make_scored_point(f"common-{i}") for i in range(5)]
    keyword = [_make_record("obscure-sym")]
    results = _rrf_merge(dense, keyword, limit=10)
    ids = [r.chunk_id for r in results]
    assert "obscure-sym" in ids


def test_mixed_query_dense_and_keyword_interleaved() -> None:
    dense_only = [_make_scored_point(f"dense-{i}") for i in range(5)]
    keyword_only = [_make_record(f"kw-{i}") for i in range(5)]
    shared = [_make_scored_point("shared-0"), _make_scored_point("shared-1")]
    shared_kw = [_make_record("shared-0"), _make_record("shared-1")]

    all_dense = dense_only + shared
    all_kw = keyword_only + shared_kw

    results = _rrf_merge(all_dense, all_kw, limit=12)
    ids = {r.chunk_id for r in results}

    for i in range(5):
        assert f"dense-{i}" in ids
        assert f"kw-{i}" in ids
    assert "shared-0" in ids
    assert "shared-1" in ids


def test_empty_both_legs_returns_empty() -> None:
    results = _rrf_merge([], [], limit=10)
    assert results == []


def test_rrf_k60_formula_numerically_correct() -> None:
    dense = [_make_scored_point("chunk-Z")]
    keyword: list[Record] = []
    results = _rrf_merge(dense, keyword, limit=1)
    assert len(results) == 1
    assert results[0].score == pytest.approx(1.0 / (60 + 1))
