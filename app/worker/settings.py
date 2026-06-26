from __future__ import annotations

import asyncio
import logging
from typing import Any

import httpx
from arq.connections import RedisSettings
from qdrant_client import AsyncQdrantClient

from app.core.config import get_settings
from app.worker.tasks import ingest_chunks, ingest_documents

logger = logging.getLogger(__name__)


async def startup(ctx: dict[str, Any]) -> None:
    settings = get_settings()
    ctx["qdrant"] = AsyncQdrantClient(url=settings.qdrant_url)
    ctx["ollama"] = httpx.AsyncClient(
        base_url=settings.ollama_base_url,
        timeout=httpx.Timeout(120.0),
    )
    ctx["embed_semaphore"] = asyncio.Semaphore(settings.embed_concurrency)
    ctx["embed_limit"] = settings.embed_concurrency
    logger.info("worker ready: embed_concurrency=%d", settings.embed_concurrency)


async def shutdown(ctx: dict[str, Any]) -> None:
    await ctx["ollama"].aclose()
    await ctx["qdrant"].close()


class WorkerSettings:
    functions = [ingest_chunks, ingest_documents]
    on_startup = startup
    on_shutdown = shutdown
    redis_settings = RedisSettings.from_dsn(get_settings().redis_url)
    max_jobs = get_settings().worker_concurrency
    job_timeout = 3600
    keep_result = 3600
