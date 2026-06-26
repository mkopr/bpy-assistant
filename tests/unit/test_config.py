import pytest
from pydantic import ValidationError

from app.core.config import Settings


def test_missing_required_field_raises_validation_error():
    with pytest.raises(ValidationError):
        Settings(_env_file=None, ollama_base_url="http://localhost:11434")


def test_all_fields_from_env_produce_valid_settings():
    settings = Settings(
        _env_file=None,
        qdrant_url="http://localhost:6333",
        ollama_base_url="http://localhost:11434",
    )
    assert settings.qdrant_url == "http://localhost:6333"
    assert settings.ollama_base_url == "http://localhost:11434"
    assert settings.embedding_model == "nomic-embed-text"
    assert settings.generation_model == "qwen2.5-coder:7b"
    assert settings.ollama_max_loaded_models == 2
    assert settings.ollama_context_window == 8192


def test_embed_concurrency_default_is_four() -> None:
    settings = Settings(
        _env_file=None,
        qdrant_url="http://localhost:6333",
        ollama_base_url="http://localhost:11434",
    )
    assert settings.embed_concurrency == 4


def test_embed_concurrency_reads_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EMBED_CONCURRENCY", "2")
    settings = Settings(
        _env_file=None,
        qdrant_url="http://localhost:6333",
        ollama_base_url="http://localhost:11434",
    )
    assert settings.embed_concurrency == 2
