import importlib.metadata
from importlib.metadata import PackageNotFoundError

from fastapi import APIRouter
from pydantic import BaseModel

router = APIRouter()


class HealthResponse(BaseModel):
    status: str
    version: str


@router.get("/health", response_model=HealthResponse)
async def health_check() -> HealthResponse:
    try:
        v = importlib.metadata.version("bpy-assistant")
    except PackageNotFoundError:
        v = "unknown"
    return HealthResponse(status="ok", version=v)
