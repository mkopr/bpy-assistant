import logging
from typing import Any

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

    logger.info("ingesting %d chunks into collection %r", len(chunks), collection)

    points: list[PointStruct] = []
    for chunk in chunks:
        response = await ollama.post(
            "/api/embed",
            json={"model": settings.embedding_model, "input": chunk["text"]},
        )
        response.raise_for_status()
        vector: list[float] = response.json()["embeddings"][0]
        payload = {k: v for k, v in chunk.items() if k != "text"}
        points.append(PointStruct(id=chunk["id"], vector=vector, payload=payload))

    await qdrant.upsert(collection_name=collection, points=points, wait=True)
    logger.info(
        "completed ingestion: %d points upserted to %r", len(points), collection
    )
    return {"processed": len(points), "collection": collection}
