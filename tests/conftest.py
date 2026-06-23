"""Shared pytest fixtures for unit and integration test layers. Added in US-10."""

import pytest

from app.core.config import Settings


@pytest.fixture
def settings() -> Settings:
    return Settings(  # type: ignore[call-arg]
        _env_file=None,
        qdrant_url="http://localhost:6333",
        ollama_base_url="http://localhost:11434",
    )
