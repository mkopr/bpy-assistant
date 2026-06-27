from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")

    qdrant_url: str
    ollama_base_url: str
    embedding_model: str = "nomic-embed-text"
    generation_model: str = "qwen2.5-coder:7b"
    ollama_max_loaded_models: int = 2
    ollama_context_window: int = 8192
    redis_url: str = "redis://localhost:6379"
    worker_concurrency: int = 1
    embed_concurrency: int = 4
    chunks_path: str = "chunks.json"
    mcp_host: str = "0.0.0.0"
    mcp_port: int = 3000
    blender_bin: str = ""
    mcp_output_limit: int = 2000
    max_agent_iterations: int = 10
    mcp_server_url: str = "http://localhost:3000/sse"


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
