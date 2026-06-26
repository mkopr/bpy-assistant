import httpx
from arq.connections import ArqRedis
from fastapi import Request
from qdrant_client import AsyncQdrantClient


def get_qdrant(request: Request) -> AsyncQdrantClient:
    return request.app.state.qdrant  # type: ignore[no-any-return]


def get_ollama(request: Request) -> httpx.AsyncClient:
    return request.app.state.ollama  # type: ignore[no-any-return]


def get_arq(request: Request) -> ArqRedis:
    return request.app.state.arq  # type: ignore[no-any-return]
