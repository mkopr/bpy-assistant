from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

import httpx
from arq import create_pool
from arq.connections import RedisSettings
from fastapi import FastAPI
from qdrant_client import AsyncQdrantClient

from app.agent.router import router as agent_router
from app.core.config import get_settings
from app.health.router import router as health_router
from app.ingestion.router import router as ingestion_router
from app.retrieval.router import router as retrieval_router


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
    settings = get_settings()
    app.state.qdrant = AsyncQdrantClient(url=settings.qdrant_url)
    app.state.ollama = httpx.AsyncClient(
        base_url=settings.ollama_base_url,
        timeout=httpx.Timeout(120.0),
    )
    app.state.arq = await create_pool(RedisSettings.from_dsn(settings.redis_url))
    try:
        yield
    finally:
        await app.state.arq.close()
        await app.state.ollama.aclose()
        await app.state.qdrant.close()


app = FastAPI(title="bpy-assistant", lifespan=lifespan)

app.include_router(health_router)
PREFIX = "/api/v1"
app.include_router(ingestion_router, prefix=PREFIX)
app.include_router(retrieval_router, prefix=PREFIX)
app.include_router(agent_router, prefix=PREFIX)
