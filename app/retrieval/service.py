from __future__ import annotations

import asyncio

import httpx
from fastapi import HTTPException
from qdrant_client import AsyncQdrantClient
from qdrant_client.models import Record, ScoredPoint

from app.retrieval.reranker import rerank as rerank_candidates
from app.retrieval.schemas import ChunkResult, SearchResponse


def _collection_name(version: str) -> str:
    return "bpy-" + version.replace(".", "-")


async def _embed_query(
    query: str,
    ollama: httpx.AsyncClient,
    model: str,
) -> list[float]:
    response = await ollama.post(
        "/api/embed",
        json={"model": model, "input": [query]},
    )
    response.raise_for_status()
    return response.json()["embeddings"][0]  # type: ignore[no-any-return]


async def _dense_search(
    query_vector: list[float],
    collection: str,
    qdrant: AsyncQdrantClient,
    limit: int,
) -> list[ScoredPoint]:
    response = await qdrant.query_points(
        collection_name=collection,
        query=query_vector,
        limit=limit,
        with_payload=True,
    )
    return response.points


async def _keyword_search(
    query: str,
    collection: str,
    qdrant: AsyncQdrantClient,
    limit: int,
) -> list[Record]:
    from qdrant_client.models import FieldCondition, Filter, MatchText, MatchValue

    scroll_filter = Filter(
        should=[
            FieldCondition(key="symbol_name", match=MatchValue(value=query)),
            FieldCondition(key="text", match=MatchText(text=query)),
        ]
    )
    records, _ = await qdrant.scroll(
        collection_name=collection,
        scroll_filter=scroll_filter,
        limit=limit,
        with_payload=True,
    )
    return records


def _rrf_merge(
    dense_hits: list[ScoredPoint],
    keyword_hits: list[Record],
    limit: int,
    k: int = 60,
) -> list[ChunkResult]:
    dense_ranks: dict[str, int] = {}
    dense_payloads: dict[str, dict[str, object]] = {}
    for rank, hit in enumerate(dense_hits, start=1):
        assert hit.payload is not None
        cid = str(hit.payload["chunk_id"])
        dense_ranks[cid] = rank
        dense_payloads[cid] = dict(hit.payload)

    keyword_ranks: dict[str, int] = {}
    keyword_payloads: dict[str, dict[str, object]] = {}
    for rank, rec in enumerate(keyword_hits, start=1):
        assert rec.payload is not None
        cid = str(rec.payload["chunk_id"])
        keyword_ranks[cid] = rank
        keyword_payloads[cid] = dict(rec.payload)

    all_ids = set(dense_ranks) | set(keyword_ranks)
    all_payloads: dict[str, dict[str, object]] = {
        **keyword_payloads,
        **dense_payloads,
    }

    rrf_scores: dict[str, float] = {}
    for cid in all_ids:
        score = 0.0
        if cid in dense_ranks:
            score += 1.0 / (k + dense_ranks[cid])
        if cid in keyword_ranks:
            score += 1.0 / (k + keyword_ranks[cid])
        rrf_scores[cid] = score

    sorted_ids = sorted(all_ids, key=lambda c: rrf_scores[c], reverse=True)[:limit]

    results: list[ChunkResult] = []
    for cid in sorted_ids:
        sources: list[str] = []
        if cid in dense_ranks:
            sources.append("dense")
        if cid in keyword_ranks:
            sources.append("keyword")
        p = all_payloads[cid]
        results.append(
            ChunkResult(
                chunk_id=cid,
                text=str(p["text"]),
                symbol_name=str(p.get("symbol_name", "")),
                source_url=str(p.get("source_url", "")),
                content_type=str(p.get("content_type", "")),
                score=rrf_scores[cid],
                sources=sources,
            )
        )
    return results


async def hybrid_search(
    query: str,
    version: str,
    limit: int,
    qdrant: AsyncQdrantClient,
    ollama: httpx.AsyncClient,
    embedding_model: str,
    rerank: bool = True,
) -> SearchResponse:
    collection = _collection_name(version)

    if not await qdrant.collection_exists(collection):
        raise HTTPException(
            status_code=404,
            detail=(
                f"Collection for version '{version}' not found. Run make index first."
            ),
        )

    over_fetch = limit * 3

    keyword_task = asyncio.create_task(
        _keyword_search(query, collection, qdrant, over_fetch)
    )
    try:
        query_vector = await _embed_query(query, ollama, embedding_model)
        dense_hits, keyword_hits = await asyncio.gather(
            _dense_search(query_vector, collection, qdrant, over_fetch),
            keyword_task,
        )
    except httpx.HTTPStatusError as exc:
        keyword_task.cancel()
        raise HTTPException(status_code=502, detail=f"Embedding error: {exc}") from exc
    except Exception as exc:
        keyword_task.cancel()
        if "not found" in str(exc).lower() or "doesn't exist" in str(exc).lower():
            raise HTTPException(
                status_code=404,
                detail=(
                    f"Collection for version '{version}' not found."
                    " Run make index first."
                ),
            ) from exc
        raise

    merged = _rrf_merge(dense_hits, keyword_hits, limit)
    pre_rank_ids: list[str] = [r.chunk_id for r in merged]

    if rerank:
        reranked, latency_ms = rerank_candidates(query, merged)
        return SearchResponse(
            query=query,
            results=reranked,
            rerank_latency_ms=latency_ms,
            pre_rank_ids=pre_rank_ids,
        )
    return SearchResponse(query=query, results=merged)
