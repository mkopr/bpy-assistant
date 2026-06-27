from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class Citation(BaseModel):
    chunk_id: str
    symbol_name: str
    source_url: str


class AskRequest(BaseModel):
    query: str
    version: str
    limit: int = 5
    rerank: bool = True


class AskResponse(BaseModel):
    query: str
    answer: str
    citations: list[Citation]
    found: bool


class TokenEvent(BaseModel):
    event: Literal["token"] = "token"
    text: str


class DoneEvent(BaseModel):
    event: Literal["done"] = "done"
    citations: list[Citation]


class NotFoundEvent(BaseModel):
    event: Literal["not_found"] = "not_found"


class AgentRunRequest(BaseModel):
    steps: list[str] = Field(min_length=1)
    max_iterations: int | None = None


class IterationLog(BaseModel):
    iteration: int
    tool: str
    arguments: dict[str, Any]
    status: str


class AgentRunResponse(BaseModel):
    answer: str | None
    iterations: list[IterationLog]
    iteration_limit_reached: bool
    total_iterations: int
