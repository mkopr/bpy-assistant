from __future__ import annotations

import httpx
from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from qdrant_client import AsyncQdrantClient

from app.agent.graph import run_graph_loop
from app.agent.loop import run_agent_loop, run_generate_loop
from app.agent.schemas import (
    AgentGenerateRequest,
    AgentGenerateResponse,
    AgentRunRequest,
    AgentRunResponse,
    AskRequest,
)
from app.agent.service import generate_stream, prepare_generation
from app.core.config import Settings, get_settings
from app.core.dependencies import get_ollama, get_qdrant

router = APIRouter()


@router.post("/ask")
async def ask(
    body: AskRequest,
    qdrant: AsyncQdrantClient = Depends(get_qdrant),
    ollama: httpx.AsyncClient = Depends(get_ollama),
    settings: Settings = Depends(get_settings),
) -> StreamingResponse:
    found, prompt, citations = await prepare_generation(
        query=body.query,
        version=body.version,
        limit=body.limit,
        rerank=body.rerank,
        qdrant=qdrant,
        ollama=ollama,
        settings=settings,
    )
    return StreamingResponse(
        generate_stream(found, prompt, citations, ollama, settings),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/agent/run")
async def agent_run(
    body: AgentRunRequest,
    ollama: httpx.AsyncClient = Depends(get_ollama),
    settings: Settings = Depends(get_settings),
) -> AgentRunResponse:
    return await run_agent_loop(request=body, ollama=ollama, settings=settings)


@router.post("/agent/generate")
async def agent_generate(
    body: AgentGenerateRequest,
    qdrant: AsyncQdrantClient = Depends(get_qdrant),
    ollama: httpx.AsyncClient = Depends(get_ollama),
    settings: Settings = Depends(get_settings),
) -> AgentGenerateResponse:
    return await run_generate_loop(
        request=body, qdrant=qdrant, ollama=ollama, settings=settings
    )


@router.post("/agent/graph-run")
async def agent_graph_run(
    body: AgentRunRequest,
    settings: Settings = Depends(get_settings),
) -> AgentRunResponse:
    return await run_graph_loop(request=body, settings=settings)
