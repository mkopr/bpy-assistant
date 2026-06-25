from pydantic import BaseModel


class SearchRequest(BaseModel):
    query: str
    version: str
    limit: int = 10


class ChunkResult(BaseModel):
    chunk_id: str
    text: str
    symbol_name: str
    source_url: str
    content_type: str
    score: float
    sources: list[str]


class SearchResponse(BaseModel):
    query: str
    results: list[ChunkResult]
