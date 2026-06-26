import asyncio
import json
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.worker.tasks import ingest_chunks, ingest_documents


def _make_ctx(qdrant: Any, ollama: Any) -> dict[str, Any]:
    return {"qdrant": qdrant, "ollama": ollama}


def _make_ollama_mock(vector: list[float] | None = None) -> AsyncMock:
    if vector is None:
        vector = [0.1, 0.2]
    response = MagicMock()
    response.raise_for_status = MagicMock()
    response.json = MagicMock(return_value={"embeddings": [vector]})
    ollama = AsyncMock()
    ollama.post = AsyncMock(return_value=response)
    return ollama


@pytest.fixture
def qdrant_mock() -> AsyncMock:
    mock = AsyncMock()
    mock.upsert = AsyncMock()
    return mock


@patch("app.worker.tasks.get_settings")
async def test_ingest_chunks_returns_processed_count(
    mock_settings: MagicMock, qdrant_mock: AsyncMock
) -> None:
    mock_settings.return_value.embedding_model = "nomic-embed-text"
    ollama = _make_ollama_mock()
    ctx = _make_ctx(qdrant_mock, ollama)
    chunks = [
        {"id": "a", "text": "hello", "source": "test"},
        {"id": "b", "text": "world", "source": "test"},
    ]
    result = await ingest_chunks(ctx, chunks, "test-col")
    assert result == {"processed": 2, "collection": "test-col"}


@patch("app.worker.tasks.get_settings")
async def test_ingest_chunks_empty_list(
    mock_settings: MagicMock, qdrant_mock: AsyncMock
) -> None:
    mock_settings.return_value.embedding_model = "nomic-embed-text"
    ollama = _make_ollama_mock()
    ctx = _make_ctx(qdrant_mock, ollama)
    result = await ingest_chunks(ctx, [], "test-col")
    assert result == {"processed": 0, "collection": "test-col"}
    qdrant_mock.upsert.assert_called_once()


@patch("app.worker.tasks.get_settings")
async def test_upsert_called_once_with_wait_true(
    mock_settings: MagicMock, qdrant_mock: AsyncMock
) -> None:
    mock_settings.return_value.embedding_model = "nomic-embed-text"
    ollama = _make_ollama_mock()
    ctx = _make_ctx(qdrant_mock, ollama)
    chunks = [{"id": "x", "text": "foo", "meta": "bar"}]
    await ingest_chunks(ctx, chunks, "col")
    qdrant_mock.upsert.assert_called_once()
    call_kwargs = qdrant_mock.upsert.call_args
    assert call_kwargs.kwargs.get("wait") is True or (
        len(call_kwargs.args) >= 1 and call_kwargs.kwargs.get("wait") is True
    )
    # Verify wait=True was passed
    assert call_kwargs.kwargs["wait"] is True


@patch("app.worker.tasks.get_settings")
async def test_point_ids_match_chunk_ids(
    mock_settings: MagicMock, qdrant_mock: AsyncMock
) -> None:
    mock_settings.return_value.embedding_model = "nomic-embed-text"
    ollama = _make_ollama_mock()
    ctx = _make_ctx(qdrant_mock, ollama)
    chunks = [
        {"id": "id-1", "text": "alpha", "src": "a"},
        {"id": "id-2", "text": "beta", "src": "b"},
    ]
    await ingest_chunks(ctx, chunks, "col")
    points = qdrant_mock.upsert.call_args.kwargs["points"]
    assert [p.id for p in points] == ["id-1", "id-2"]


@patch("app.worker.tasks.get_settings")
async def test_text_excluded_from_payload(
    mock_settings: MagicMock, qdrant_mock: AsyncMock
) -> None:
    mock_settings.return_value.embedding_model = "nomic-embed-text"
    ollama = _make_ollama_mock()
    ctx = _make_ctx(qdrant_mock, ollama)
    chunks = [{"id": "z", "text": "some text", "symbol": "bpy.ops.mesh.add"}]
    await ingest_chunks(ctx, chunks, "col")
    points = qdrant_mock.upsert.call_args.kwargs["points"]
    assert "text" not in points[0].payload
    assert points[0].payload["symbol"] == "bpy.ops.mesh.add"


@patch("app.worker.tasks.get_settings")
async def test_ingest_documents_filters_by_filename(
    mock_settings: MagicMock, qdrant_mock: AsyncMock, tmp_path: Path
) -> None:
    chunks_file = tmp_path / "chunks.json"
    chunks_file.write_text(
        json.dumps(
            [
                {"id": "a", "text": "hello", "filename": "doc-a.txt"},
                {"id": "b", "text": "world", "filename": "doc-b.txt"},
            ]
        )
    )
    mock_settings.return_value.embedding_model = "nomic-embed-text"
    mock_settings.return_value.chunks_path = str(chunks_file)
    ollama = _make_ollama_mock()
    ctx = _make_ctx(qdrant_mock, ollama)
    result = await ingest_documents(ctx, ["/some/path/doc-a.txt"], "test-col")
    assert result == {"processed": 1, "collection": "test-col"}
    points = qdrant_mock.upsert.call_args.kwargs["points"]
    assert len(points) == 1
    assert points[0].id == "a"


@patch("app.worker.tasks.get_settings")
async def test_ingest_documents_no_match_returns_zero(
    mock_settings: MagicMock, qdrant_mock: AsyncMock, tmp_path: Path
) -> None:
    chunks_file = tmp_path / "chunks.json"
    chunks_file.write_text(
        json.dumps([{"id": "a", "text": "hello", "filename": "doc-a.txt"}])
    )
    mock_settings.return_value.embedding_model = "nomic-embed-text"
    mock_settings.return_value.chunks_path = str(chunks_file)
    ollama = _make_ollama_mock()
    ctx = _make_ctx(qdrant_mock, ollama)
    result = await ingest_documents(ctx, ["/some/path/missing.txt"], "test-col")
    assert result == {"processed": 0, "collection": "test-col"}


@patch("app.worker.tasks.get_settings")
async def test_ingest_chunks_updates_processed_counter_in_redis(
    mock_settings: MagicMock, qdrant_mock: AsyncMock
) -> None:
    mock_settings.return_value.embedding_model = "nomic-embed-text"
    ollama = _make_ollama_mock()
    redis_mock = AsyncMock()
    redis_mock.hset = AsyncMock()
    ctx = _make_ctx(qdrant_mock, ollama)
    ctx["redis"] = redis_mock
    ctx["job_id"] = "test-job-123"
    chunks = [
        {"id": "a", "text": "hello", "source": "test"},
        {"id": "b", "text": "world", "source": "test"},
    ]
    result = await ingest_chunks(ctx, chunks, "col")
    assert redis_mock.hset.call_count >= 2
    last_call_args = redis_mock.hset.call_args_list[-1]
    assert last_call_args.args[1] == "processed"
    assert last_call_args.args[2] == "2"
    assert result["processed"] == 2


@patch("app.worker.tasks.get_settings")
async def test_ingest_chunks_skips_redis_update_when_no_redis_in_ctx(
    mock_settings: MagicMock, qdrant_mock: AsyncMock
) -> None:
    mock_settings.return_value.embedding_model = "nomic-embed-text"
    ollama = _make_ollama_mock()
    ctx = _make_ctx(qdrant_mock, ollama)
    chunks = [{"id": "x", "text": "only", "source": "test"}]
    result = await ingest_chunks(ctx, chunks, "col")
    assert result == {"processed": 1, "collection": "col"}


@patch("app.worker.tasks.get_settings")
async def test_ingest_documents_sets_total_in_redis(
    mock_settings: MagicMock, qdrant_mock: AsyncMock, tmp_path: Path
) -> None:
    chunks_file = tmp_path / "chunks.json"
    chunks_file.write_text(
        json.dumps(
            [
                {"id": "a", "text": "hello", "filename": "doc-a.txt"},
                {"id": "b", "text": "world", "filename": "doc-a.txt"},
            ]
        )
    )
    mock_settings.return_value.embedding_model = "nomic-embed-text"
    mock_settings.return_value.chunks_path = str(chunks_file)
    ollama = _make_ollama_mock()
    redis_mock = AsyncMock()
    redis_mock.hset = AsyncMock()
    redis_mock.expire = AsyncMock()
    ctx = _make_ctx(qdrant_mock, ollama)
    ctx["redis"] = redis_mock
    ctx["job_id"] = "job-abc"
    await ingest_documents(ctx, ["/some/path/doc-a.txt"], "test-col")
    mapping_calls = [
        call for call in redis_mock.hset.call_args_list if call.kwargs.get("mapping")
    ]
    assert len(mapping_calls) >= 1
    mapping = mapping_calls[0].kwargs["mapping"]
    assert mapping["total"] == "2"
    redis_mock.expire.assert_called_once()
    assert redis_mock.expire.call_args.args[1] == 7200


@patch("app.worker.tasks.get_settings")
async def test_ingest_documents_skips_redis_when_no_job_id(
    mock_settings: MagicMock, qdrant_mock: AsyncMock, tmp_path: Path
) -> None:
    chunks_file = tmp_path / "chunks.json"
    chunks_file.write_text(
        json.dumps([{"id": "a", "text": "hello", "filename": "doc-a.txt"}])
    )
    mock_settings.return_value.embedding_model = "nomic-embed-text"
    mock_settings.return_value.chunks_path = str(chunks_file)
    ollama = _make_ollama_mock()
    redis_mock = AsyncMock()
    redis_mock.hset = AsyncMock()
    ctx = _make_ctx(qdrant_mock, ollama)
    ctx["redis"] = redis_mock
    # no "job_id" key in ctx
    result = await ingest_documents(ctx, ["/some/path/doc-a.txt"], "test-col")
    assert result == {"processed": 1, "collection": "test-col"}
    mapping_calls = [
        call for call in redis_mock.hset.call_args_list if call.kwargs.get("mapping")
    ]
    assert len(mapping_calls) == 0


@patch("app.worker.tasks.get_settings")
async def test_ingest_chunks_uses_semaphore_from_ctx(
    mock_settings: MagicMock, qdrant_mock: AsyncMock
) -> None:
    mock_settings.return_value.embedding_model = "nomic-embed-text"
    mock_settings.return_value.embed_concurrency = 1
    ollama = _make_ollama_mock()
    semaphore = asyncio.Semaphore(1)
    ctx = _make_ctx(qdrant_mock, ollama)
    ctx["embed_semaphore"] = semaphore
    ctx["embed_limit"] = 1
    chunks = [{"id": "a", "text": "hello", "source": "test"}]
    result = await ingest_chunks(ctx, chunks, "col")
    assert result["processed"] == 1
    # Semaphore is now free again (value back to 1 after release)
    assert semaphore._value == 1  # noqa: SLF001


@patch("app.worker.tasks.get_settings")
async def test_ingest_chunks_limit_one_produces_correct_index(
    mock_settings: MagicMock, qdrant_mock: AsyncMock
) -> None:
    mock_settings.return_value.embedding_model = "nomic-embed-text"
    mock_settings.return_value.embed_concurrency = 1
    ollama = _make_ollama_mock(vector=[0.1, 0.2])
    ctx = _make_ctx(qdrant_mock, ollama)
    ctx["embed_semaphore"] = asyncio.Semaphore(1)
    ctx["embed_limit"] = 1
    chunks = [
        {"id": "x", "text": "alpha", "src": "a"},
        {"id": "y", "text": "beta", "src": "b"},
    ]
    result = await ingest_chunks(ctx, chunks, "col")
    assert result == {"processed": 2, "collection": "col"}
    points = qdrant_mock.upsert.call_args.kwargs["points"]
    assert [p.id for p in points] == ["x", "y"]


@patch("app.worker.tasks.get_settings")
async def test_ingest_chunks_concurrent_preserves_order(
    mock_settings: MagicMock, qdrant_mock: AsyncMock
) -> None:
    mock_settings.return_value.embedding_model = "nomic-embed-text"
    mock_settings.return_value.embed_concurrency = 4
    ollama = _make_ollama_mock(vector=[0.5, 0.6])
    ctx = _make_ctx(qdrant_mock, ollama)
    ctx["embed_semaphore"] = asyncio.Semaphore(4)
    ctx["embed_limit"] = 4
    chunks = [{"id": f"c{i}", "text": f"t{i}", "src": "x"} for i in range(8)]
    result = await ingest_chunks(ctx, chunks, "col")
    assert result["processed"] == 8
    points = qdrant_mock.upsert.call_args.kwargs["points"]
    assert [p.id for p in points] == [f"c{i}" for i in range(8)]


@patch("app.worker.tasks.get_settings")
async def test_ingest_chunks_semaphore_caps_concurrency(
    mock_settings: MagicMock, qdrant_mock: AsyncMock
) -> None:
    mock_settings.return_value.embedding_model = "nomic-embed-text"
    mock_settings.return_value.embed_concurrency = 2

    peak: list[int] = [0]
    current: list[int] = [0]

    async def slow_embed(*args: Any, **kwargs: Any) -> MagicMock:
        current[0] += 1
        peak[0] = max(peak[0], current[0])
        await asyncio.sleep(0.01)
        current[0] -= 1
        resp = MagicMock()
        resp.raise_for_status = MagicMock()
        resp.json = MagicMock(return_value={"embeddings": [[0.1, 0.2]]})
        return resp

    ollama = AsyncMock()
    ollama.post = slow_embed
    ctx = _make_ctx(qdrant_mock, ollama)
    ctx["embed_semaphore"] = asyncio.Semaphore(2)
    ctx["embed_limit"] = 2
    chunks = [{"id": f"c{i}", "text": f"t{i}", "src": "x"} for i in range(6)]
    await ingest_chunks(ctx, chunks, "col")
    assert peak[0] <= 2
    assert peak[0] > 0


@patch("app.worker.tasks.get_settings")
async def test_ingest_chunks_progress_reaches_total_concurrently(
    mock_settings: MagicMock, qdrant_mock: AsyncMock
) -> None:
    mock_settings.return_value.embedding_model = "nomic-embed-text"
    mock_settings.return_value.embed_concurrency = 4
    ollama = _make_ollama_mock()
    redis_mock = AsyncMock()
    redis_mock.hset = AsyncMock()
    ctx = _make_ctx(qdrant_mock, ollama)
    ctx["embed_semaphore"] = asyncio.Semaphore(4)
    ctx["embed_limit"] = 4
    ctx["redis"] = redis_mock
    ctx["job_id"] = "job-concurrent"
    chunks = [{"id": f"c{i}", "text": f"t{i}", "src": "x"} for i in range(5)]
    result = await ingest_chunks(ctx, chunks, "col")
    assert result["processed"] == 5
    last_call = redis_mock.hset.call_args_list[-1]
    assert last_call.args[2] == "5"


@patch("app.worker.tasks.get_settings")
async def test_ingest_chunks_creates_fallback_semaphore_when_not_in_ctx(
    mock_settings: MagicMock, qdrant_mock: AsyncMock
) -> None:
    mock_settings.return_value.embedding_model = "nomic-embed-text"
    mock_settings.return_value.embed_concurrency = 4
    ollama = _make_ollama_mock()
    ctx = _make_ctx(qdrant_mock, ollama)
    # Intentionally no "embed_semaphore" in ctx
    chunks = [{"id": "a", "text": "hi", "src": "x"}]
    result = await ingest_chunks(ctx, chunks, "col")
    assert result["processed"] == 1
