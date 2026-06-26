from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Any, cast

import httpx
from qdrant_client import AsyncQdrantClient
from qdrant_client.models import PointStruct

from app.core.config import get_settings

logger = logging.getLogger(__name__)


async def ingest_chunks(
    ctx: dict[str, Any],
    chunks: list[dict[str, Any]],
    collection: str,
) -> dict[str, Any]:
    settings = get_settings()
    qdrant: AsyncQdrantClient = ctx["qdrant"]
    ollama: httpx.AsyncClient = ctx["ollama"]
    _cfg_limit: int = int(settings.embed_concurrency)
    semaphore: asyncio.Semaphore = ctx.get(
        "embed_semaphore", asyncio.Semaphore(_cfg_limit)
    )
    embed_limit: int = ctx.get("embed_limit", _cfg_limit)

    job_id: str = ctx.get("job_id", "")
    redis: Any = ctx.get("redis")
    progress_key = f"arq:job_progress:{job_id}" if job_id else ""

    logger.info(
        "ingesting %d chunks into %r (embed_concurrency=%d)",
        len(chunks),
        collection,
        embed_limit,
    )

    active_count = 0
    completed = 0

    async def embed_one(chunk: dict[str, Any]) -> PointStruct:
        nonlocal active_count, completed
        if active_count >= embed_limit:
            logger.info(
                "embed semaphore at capacity (%d/%d), chunk %r queued",
                active_count,
                embed_limit,
                chunk["id"],
            )
        async with semaphore:
            active_count += 1
            try:
                response = await ollama.post(
                    "/api/embed",
                    json={"model": settings.embedding_model, "input": chunk["text"]},
                )
            finally:
                active_count -= 1
        response.raise_for_status()
        vector: list[float] = response.json()["embeddings"][0]
        payload = {k: v for k, v in chunk.items() if k != "text"}
        completed += 1
        if redis is not None and progress_key:
            await redis.hset(progress_key, "processed", str(completed))
        return PointStruct(id=chunk["id"], vector=vector, payload=payload)

    points = cast(
        list[PointStruct],
        list(await asyncio.gather(*(embed_one(c) for c in chunks))),
    )

    await qdrant.upsert(collection_name=collection, points=points, wait=True)
    logger.info(
        "completed ingestion: %d points upserted to %r", len(points), collection
    )
    return {"processed": len(points), "collection": collection}


async def ingest_documents(
    ctx: dict[str, Any],
    paths: list[str],
    collection: str,
) -> dict[str, Any]:
    settings = get_settings()
    chunks_path = Path(settings.chunks_path)
    with chunks_path.open() as f:
        all_chunks: list[dict[str, Any]] = json.load(f)
    name_set = {Path(p).name for p in paths}
    chunks = [c for c in all_chunks if c.get("filename") in name_set]
    logger.info(
        "selected %d chunks for %d paths from %r",
        len(chunks),
        len(paths),
        settings.chunks_path,
    )

    job_id: str = ctx.get("job_id", "")
    redis: Any = ctx.get("redis")
    if job_id and redis is not None:
        progress_key = f"arq:job_progress:{job_id}"
        await redis.hset(
            progress_key, mapping={"total": str(len(chunks)), "processed": "0"}
        )
        await redis.expire(progress_key, 7200)

    return await ingest_chunks(ctx, chunks, collection)
