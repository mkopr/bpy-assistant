from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncGenerator

import httpx
from qdrant_client import AsyncQdrantClient

from app.agent.schemas import Citation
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


def _sse_event(event: str, data: dict[str, object]) -> str:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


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


async def prepare_generation(
    query: str,
    version: str,
    limit: int,
    rerank: bool,
    qdrant: AsyncQdrantClient,
    ollama: httpx.AsyncClient,
    settings: Settings,
) -> tuple[bool, str, list[Citation]]:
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
        return False, "", []
    token_budget = settings.ollama_context_window - 1024
    context_block = build_context_block(search_result.results, token_budget)
    prompt = build_prompt(query, context_block)
    used_chunks = _included_chunks(search_result.results, token_budget)
    citations = [
        Citation(
            chunk_id=c.chunk_id,
            symbol_name=c.symbol_name,
            source_url=c.source_url,
        )
        for c in used_chunks
    ]
    return True, prompt, citations


async def generate_stream(
    found: bool,
    prompt: str,
    citations: list[Citation],
    ollama: httpx.AsyncClient,
    settings: Settings,
) -> AsyncGenerator[str]:
    if not found:
        yield _sse_event("not_found", {})
        return
    try:
        async with ollama.stream(
            "POST",
            "/api/generate",
            json={
                "model": settings.generation_model,
                "prompt": prompt,
                "stream": True,
                "options": {"num_ctx": settings.ollama_context_window},
            },
        ) as response:
            async for line in response.aiter_lines():
                if not line:
                    continue
                data = json.loads(line)
                token = data.get("response", "")
                if token:
                    yield _sse_event("token", {"text": token})
                if data.get("done"):
                    break
    except asyncio.CancelledError:
        return
    yield _sse_event(
        "done",
        {"citations": [c.model_dump() for c in citations]},
    )
