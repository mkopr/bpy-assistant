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
