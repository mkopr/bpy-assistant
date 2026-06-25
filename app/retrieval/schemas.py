from pydantic import BaseModel


class SearchRequest(BaseModel):
    query: str
    version: str
    limit: int = 10
    rerank: bool = True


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
    rerank_latency_ms: float | None = None
    pre_rank_ids: list[str] | None = None
