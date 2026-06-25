from __future__ import annotations

import httpx
from fastapi import HTTPException
from qdrant_client import AsyncQdrantClient

from app.agent.schemas import AskResponse, Citation
from app.core.config import Settings
from app.retrieval.schemas import ChunkResult
from app.retrieval.service import hybrid_search

_SYSTEM_PROMPT = (
    "You are a Blender bpy documentation assistant.\n"
    "Answer strictly from the documentation chunks provided below.\n"
    "Do NOT use any knowledge outside these chunks.\n"
    "If the answer cannot be found in the chunks, respond with exactly:\n"
    '"I cannot find information about this in the indexed documentation."\n'
    "After each factual claim cite the source chunk in square brackets,"
    " e.g. [section-0042]."
)

DECLINE = "I cannot find information about this in the indexed documentation."


def _included_chunks(chunks: list[ChunkResult], token_budget: int) -> list[ChunkResult]:
    result: list[ChunkResult] = []
    used = 0
    for chunk in chunks:
        block = f"[{chunk.chunk_id}]  ({chunk.symbol_name})\n---\n{chunk.text}"
        tokens = len(block) // 4
        if used + tokens > token_budget:
            break
        result.append(chunk)
        used += tokens
    return result


def build_context_block(chunks: list[ChunkResult], token_budget: int = 7168) -> str:
    included = _included_chunks(chunks, token_budget)
    if not included:
        return ""
    parts = [f"[{c.chunk_id}]  ({c.symbol_name})\n---\n{c.text}" for c in included]
    return "\n\n".join(parts)


def build_prompt(query: str, context_block: str) -> str:
    return f"{_SYSTEM_PROMPT}\n\n{context_block}\n\nQuestion: {query}"


async def generate_grounded(
    query: str,
    version: str,
    limit: int,
    rerank: bool,
    qdrant: AsyncQdrantClient,
    ollama: httpx.AsyncClient,
    settings: Settings,
) -> AskResponse:
    search_result = await hybrid_search(
        query=query,
        version=version,
        limit=limit,
        qdrant=qdrant,
        ollama=ollama,
        embedding_model=settings.embedding_model,
        rerank=rerank,
    )

    if not search_result.results:
        return AskResponse(
            query=query,
            answer=DECLINE,
            citations=[],
            found=False,
        )

    token_budget = settings.ollama_context_window - 1024
    context_block = build_context_block(search_result.results, token_budget)
    prompt = build_prompt(query, context_block)

    try:
        response = await ollama.post(
            "/api/generate",
            json={
                "model": settings.generation_model,
                "prompt": prompt,
                "stream": False,
                "options": {"num_ctx": settings.ollama_context_window},
            },
        )
        response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        raise HTTPException(status_code=502, detail=f"Ollama error: {exc}") from exc

    answer: str = response.json()["response"]

    used_chunks = _included_chunks(search_result.results, token_budget)
    citations = [
        Citation(
            chunk_id=c.chunk_id,
            symbol_name=c.symbol_name,
            source_url=c.source_url,
        )
        for c in used_chunks
    ]

    return AskResponse(
        query=query,
        answer=answer,
        citations=citations,
        found=True,
    )
