from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, Field


class IngestionJobRequest(BaseModel):
    paths: Annotated[list[str], Field(min_length=1)]
    collection: str


class IngestionJobResponse(BaseModel):
    job_id: str
    enqueued: int


class JobStatusResponse(BaseModel):
    job_id: str
    status: Literal["queued", "running", "complete", "failed"]
    processed: int | None = None
    total: int | None = None
    error: str | None = None
    chunks_indexed: int | None = None
