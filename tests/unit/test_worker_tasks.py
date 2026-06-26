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
