from typing import Annotated

from pydantic import BaseModel, Field


class IngestionJobRequest(BaseModel):
    paths: Annotated[list[str], Field(min_length=1)]
    collection: str


class IngestionJobResponse(BaseModel):
    job_id: str
    enqueued: int
