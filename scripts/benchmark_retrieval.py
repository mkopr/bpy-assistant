from __future__ import annotations

import asyncio
import os
import statistics
import time

import httpx
from qdrant_client import AsyncQdrantClient

from app.retrieval.service import (
    _dense_search,
    _embed_query,
    _keyword_search,
    _rrf_merge,
)
from scripts.inventory import BLENDER_VERSION

QUERIES: list[tuple[str, str]] = [
    ("bpy.ops.mesh.primitive_cube_add", BLENDER_VERSION),
    ("how to get selected objects", BLENDER_VERSION),
    ("bpy.data.objects material slots", BLENDER_VERSION),
    ("depsgraph evaluated object", BLENDER_VERSION),
    ("vertex group weight painting", BLENDER_VERSION),
]
LIMIT = 10
OVER_FETCH = LIMIT * 3


async def _search_sequential(
    query: str,
    version: str,
    qdrant: AsyncQdrantClient,
    ollama: httpx.AsyncClient,
    model: str,
) -> list[str]:
    collection = "bpy-" + version.replace(".", "-")
    vector = await _embed_query(query, ollama, model)
    dense = await _dense_search(vector, collection, qdrant, OVER_FETCH)
    keyword = await _keyword_search(query, collection, qdrant, OVER_FETCH)
    return [r.chunk_id for r in _rrf_merge(dense, keyword, LIMIT)]


async def _search_concurrent(
    query: str,
    version: str,
    qdrant: AsyncQdrantClient,
    ollama: httpx.AsyncClient,
    model: str,
) -> list[str]:
    collection = "bpy-" + version.replace(".", "-")
    keyword_task = asyncio.create_task(
        _keyword_search(query, collection, qdrant, OVER_FETCH)
    )
    vector = await _embed_query(query, ollama, model)
    dense, keyword = await asyncio.gather(
        _dense_search(vector, collection, qdrant, OVER_FETCH),
        keyword_task,
    )
    return [r.chunk_id for r in _rrf_merge(dense, keyword, LIMIT)]


async def main() -> None:
    qdrant_url = os.getenv("QDRANT_URL", "http://localhost:6333")
    ollama_url = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
    model = os.getenv("EMBEDDING_MODEL", "nomic-embed-text")

    qdrant = AsyncQdrantClient(url=qdrant_url)
    ollama = httpx.AsyncClient(base_url=ollama_url, timeout=httpx.Timeout(60.0))

    seq_times: list[float] = []
    con_times: list[float] = []

    print(f"\n{'query':<42} {'seq_ms':>8} {'con_ms':>8} {'match':>7}")
    print("-" * 70)

    for query, version in QUERIES:
        t0 = time.perf_counter()
        seq_ids = await _search_sequential(query, version, qdrant, ollama, model)
        seq_ms = (time.perf_counter() - t0) * 1000
        seq_times.append(seq_ms)

        t0 = time.perf_counter()
        con_ids = await _search_concurrent(query, version, qdrant, ollama, model)
        con_ms = (time.perf_counter() - t0) * 1000
        con_times.append(con_ms)

        match = "OK" if seq_ids == con_ids else "MISMATCH"
        print(f"{query[:42]:<42} {seq_ms:>8.0f} {con_ms:>8.0f} {match:>7}")

    avg_seq = statistics.mean(seq_times)
    avg_con = statistics.mean(con_times)
    improvement = (avg_seq - avg_con) / avg_seq * 100
    print("-" * 70)
    print(f"{'average':<42} {avg_seq:>8.0f} {avg_con:>8.0f}   {improvement:+.1f}%")

    await qdrant.close()
    await ollama.aclose()


if __name__ == "__main__":
    asyncio.run(main())
