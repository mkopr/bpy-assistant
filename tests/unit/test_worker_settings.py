import asyncio
from typing import Any
from unittest.mock import MagicMock, patch

from app.worker.settings import WorkerSettings
from app.worker.tasks import ingest_chunks, ingest_documents


def test_functions_contains_ingest_chunks() -> None:
    assert ingest_chunks in WorkerSettings.functions  # type: ignore[operator]


def test_functions_contains_ingest_documents() -> None:
    assert ingest_documents in WorkerSettings.functions  # type: ignore[operator]


def test_job_timeout_is_positive() -> None:
    assert WorkerSettings.job_timeout >= 60


def test_max_jobs_is_at_least_one() -> None:
    assert WorkerSettings.max_jobs >= 1


def test_keep_result_is_positive() -> None:
    assert WorkerSettings.keep_result >= 60


@patch("app.worker.settings.get_settings")
async def test_startup_creates_embed_semaphore_in_ctx(
    mock_settings: MagicMock,
) -> None:

    from app.worker.settings import startup

    mock_settings.return_value.qdrant_url = "http://localhost:6333"
    mock_settings.return_value.ollama_base_url = "http://localhost:11434"
    mock_settings.return_value.embed_concurrency = 3
    ctx: dict[str, Any] = {}
    await startup(ctx)
    assert "embed_semaphore" in ctx
    assert isinstance(ctx["embed_semaphore"], asyncio.Semaphore)
    await ctx["ollama"].aclose()
    await ctx["qdrant"].close()


@patch("app.worker.settings.get_settings")
async def test_startup_embed_limit_matches_config(
    mock_settings: MagicMock,
) -> None:
    from app.worker.settings import startup

    mock_settings.return_value.qdrant_url = "http://localhost:6333"
    mock_settings.return_value.ollama_base_url = "http://localhost:11434"
    mock_settings.return_value.embed_concurrency = 7
    ctx: dict[str, Any] = {}
    await startup(ctx)
    assert ctx["embed_limit"] == 7
    await ctx["ollama"].aclose()
    await ctx["qdrant"].close()
