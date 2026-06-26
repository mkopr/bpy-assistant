from __future__ import annotations

from typing import Literal

from pydantic import BaseModel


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
