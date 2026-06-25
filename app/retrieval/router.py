from fastapi import APIRouter, Depends
from httpx import AsyncClient
from qdrant_client import AsyncQdrantClient

from app.core.config import Settings, get_settings
from app.core.dependencies import get_ollama, get_qdrant
from app.retrieval.schemas import SearchRequest, SearchResponse
from app.retrieval.service import hybrid_search

router = APIRouter()


@router.post("/search", response_model=SearchResponse)
async def search(
    body: SearchRequest,
    qdrant: AsyncQdrantClient = Depends(get_qdrant),
    ollama: AsyncClient = Depends(get_ollama),
    settings: Settings = Depends(get_settings),
) -> SearchResponse:
    return await hybrid_search(
        query=body.query,
        version=body.version,
        limit=body.limit,
        qdrant=qdrant,
        ollama=ollama,
        embedding_model=settings.embedding_model,
        rerank=body.rerank,
    )
