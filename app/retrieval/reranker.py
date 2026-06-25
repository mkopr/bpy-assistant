from __future__ import annotations

import re
import time

from rank_bm25 import BM25Okapi

from app.retrieval.schemas import ChunkResult


def _tokenize(text: str) -> list[str]:
    return re.findall(r"\w+", text.lower())


def rerank(
    query: str, candidates: list[ChunkResult]
) -> tuple[list[ChunkResult], float]:
    if not candidates:
        return ([], 0.0)

    start = time.monotonic()

    corpus: list[list[str]] = [_tokenize(c.text) for c in candidates]
    bm25 = BM25Okapi(corpus)
    bm25_scores_list: list[float] = list(
        float(s) for s in bm25.get_scores(_tokenize(query))
    )

    bm25_max = max(bm25_scores_list) if max(bm25_scores_list) > 0 else 1.0
    bm25_norm: list[float] = [s / bm25_max for s in bm25_scores_list]

    rrf_scores: list[float] = [c.score for c in candidates]
    rrf_max = max(rrf_scores) if max(rrf_scores) > 0 else 1.0
    rrf_norm: list[float] = [s / rrf_max for s in rrf_scores]

    final_scores: list[float] = [
        0.4 * rrf_norm[i] + 0.6 * bm25_norm[i] for i in range(len(candidates))
    ]

    reranked: list[ChunkResult] = [
        c.model_copy(update={"score": final_scores[i]})
        for i, c in enumerate(candidates)
    ]
    reranked.sort(key=lambda c: c.score, reverse=True)

    latency_ms: float = (time.monotonic() - start) * 1000
    return (reranked, latency_ms)
