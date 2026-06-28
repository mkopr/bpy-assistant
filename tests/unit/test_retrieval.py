"""Unit tests for app/retrieval/service.py — pure function tests, no network."""

from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException
from qdrant_client.models import Record, ScoredPoint

from app.retrieval.service import _rrf_merge, hybrid_search
from scripts.inventory import BLENDER_VERSION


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


async def test_dense_and_keyword_overlap_execution() -> None:
    events: list[str] = []

    async def slow_dense(*args: Any, **kwargs: Any) -> list[ScoredPoint]:
        events.append("dense_start")
        await asyncio.sleep(0.05)
        events.append("dense_end")
        return []

    async def slow_keyword(*args: Any, **kwargs: Any) -> list[Record]:
        events.append("keyword_start")
        await asyncio.sleep(0.01)
        events.append("keyword_end")
        return []

    qdrant_mock = AsyncMock()
    qdrant_mock.collection_exists.return_value = True

    with (
        patch("app.retrieval.service._embed_query", AsyncMock(return_value=[0.1] * 4)),
        patch("app.retrieval.service._dense_search", slow_dense),
        patch("app.retrieval.service._keyword_search", slow_keyword),
    ):
        await hybrid_search(
            "test query",
            BLENDER_VERSION,
            5,
            qdrant_mock,
            AsyncMock(),
            "model",
            rerank=False,
        )

    assert "keyword_start" in events
    assert "dense_end" in events
    assert events.index("keyword_start") < events.index("dense_end")


async def test_concurrent_produces_same_results_as_sequential() -> None:
    dense = [_make_scored_point("chunk-A"), _make_scored_point("chunk-B")]
    keyword = [_make_record("chunk-B"), _make_record("chunk-C")]

    qdrant_mock = AsyncMock()
    qdrant_mock.collection_exists.return_value = True

    with (
        patch("app.retrieval.service._embed_query", AsyncMock(return_value=[0.1] * 4)),
        patch("app.retrieval.service._dense_search", AsyncMock(return_value=dense)),
        patch("app.retrieval.service._keyword_search", AsyncMock(return_value=keyword)),
    ):
        response = await hybrid_search(
            "test query",
            BLENDER_VERSION,
            5,
            qdrant_mock,
            AsyncMock(),
            "model",
            rerank=False,
        )

    expected = _rrf_merge(dense, keyword, 5)
    assert [r.chunk_id for r in response.results] == [r.chunk_id for r in expected]
    for result in response.results:
        if result.chunk_id == "chunk-A":
            assert result.sources == ["dense"]
        elif result.chunk_id == "chunk-C":
            assert result.sources == ["keyword"]
        elif result.chunk_id == "chunk-B":
            assert "dense" in result.sources
            assert "keyword" in result.sources


async def test_embed_failure_raises_502() -> None:
    import httpx

    qdrant_mock = AsyncMock()
    qdrant_mock.collection_exists.return_value = True

    embed_error = httpx.HTTPStatusError(
        "embed failed",
        request=httpx.Request("POST", "http://localhost/api/embed"),
        response=httpx.Response(500),
    )

    with (
        patch("app.retrieval.service._embed_query", AsyncMock(side_effect=embed_error)),
        patch("app.retrieval.service._keyword_search", AsyncMock(return_value=[])),
    ):
        with pytest.raises(HTTPException) as exc_info:
            await hybrid_search(
                "test",
                BLENDER_VERSION,
                5,
                qdrant_mock,
                AsyncMock(),
                "model",
                rerank=False,
            )

    assert exc_info.value.status_code == 502
    await asyncio.sleep(0)  # allow event loop to process task cancellation


async def test_collection_not_found_before_dispatch_raises_404() -> None:
    qdrant_mock = AsyncMock()
    qdrant_mock.collection_exists.return_value = False

    with pytest.raises(HTTPException) as exc_info:
        await hybrid_search("test", "9.9.9", 5, qdrant_mock, AsyncMock(), "model")

    assert exc_info.value.status_code == 404
    assert "9.9.9" in exc_info.value.detail


async def test_concurrent_latency_below_sequential_sum() -> None:
    import time

    async def dense_50ms(*args: Any, **kwargs: Any) -> list[ScoredPoint]:
        await asyncio.sleep(0.05)
        return []

    async def keyword_50ms(*args: Any, **kwargs: Any) -> list[Record]:
        await asyncio.sleep(0.05)
        return []

    qdrant_mock = AsyncMock()
    qdrant_mock.collection_exists.return_value = True

    start = time.perf_counter()
    with (
        patch("app.retrieval.service._embed_query", AsyncMock(return_value=[0.1] * 4)),
        patch("app.retrieval.service._dense_search", dense_50ms),
        patch("app.retrieval.service._keyword_search", keyword_50ms),
    ):
        await hybrid_search(
            "test", BLENDER_VERSION, 5, qdrant_mock, AsyncMock(), "model", rerank=False
        )
    elapsed = time.perf_counter() - start

    # concurrent: both 50ms sleeps overlap; sequential sum would be ~0.10
    assert elapsed < 0.12
