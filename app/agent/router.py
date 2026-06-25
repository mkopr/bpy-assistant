import httpx
from fastapi import APIRouter, Depends
from qdrant_client import AsyncQdrantClient

from app.agent.schemas import AskRequest, AskResponse
from app.agent.service import generate_grounded
from app.core.config import Settings, get_settings
from app.core.dependencies import get_ollama, get_qdrant

router = APIRouter()


@router.post("/ask", response_model=AskResponse)
async def ask(
    body: AskRequest,
    qdrant: AsyncQdrantClient = Depends(get_qdrant),
    ollama: httpx.AsyncClient = Depends(get_ollama),
    settings: Settings = Depends(get_settings),
) -> AskResponse:
    return await generate_grounded(
        query=body.query,
        version=body.version,
        limit=body.limit,
        rerank=body.rerank,
        qdrant=qdrant,
        ollama=ollama,
        settings=settings,
    )
