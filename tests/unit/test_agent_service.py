"""Unit tests for app/agent/service.py — pure functions only, no services."""

from __future__ import annotations

from collections.abc import AsyncIterator
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException

from app.agent.schemas import Citation
from app.agent.service import (
    DECLINE,
    _sse_event,
    build_context_block,
    build_prompt,
    generate_stream,
    prepare_generation,
)
from app.core.config import Settings
from app.retrieval.schemas import ChunkResult, SearchResponse
from scripts.inventory import BLENDER_VERSION


def _chunk(
    chunk_id: str,
    text: str,
    symbol_name: str = "sym",
    source_url: str = f"https://docs.blender.org/api/{BLENDER_VERSION}/bpy.types.html",
) -> ChunkResult:
    return ChunkResult(
        chunk_id=chunk_id,
        text=text,
        symbol_name=symbol_name,
        source_url=source_url,
        content_type="class",
        score=1.0,
        sources=["dense"],
    )


async def _ndjson_lines(lines: list[str]) -> AsyncIterator[str]:
    for line in lines:
        yield line


def _make_ollama_stream_mock(lines: list[str]) -> MagicMock:
    mock_response = MagicMock()
    mock_response.aiter_lines = lambda: _ndjson_lines(lines)
    mock_cm = MagicMock()
    mock_cm.__aenter__ = AsyncMock(return_value=mock_response)
    mock_cm.__aexit__ = AsyncMock(return_value=None)
    mock_ollama = MagicMock()
    mock_ollama.stream = MagicMock(return_value=mock_cm)
    return mock_ollama


def _make_settings() -> Settings:
    return Settings(
        _env_file=None,
        qdrant_url="http://localhost:6333",
        ollama_base_url="http://localhost:11434",
    )


# ── existing tests (unchanged) ──────────────────────────────────────────────


def test_build_context_block_contains_chunk_ids() -> None:
    chunks = [_chunk("abc-001", "text one"), _chunk("abc-002", "text two")]
    block = build_context_block(chunks)
    assert "abc-001" in block
    assert "abc-002" in block


def test_build_context_block_respects_token_budget() -> None:
    big_text = "x" * 400  # ~105 tokens per formatted block
    chunks = [_chunk(f"chunk-{i:03d}", big_text) for i in range(5)]
    block = build_context_block(chunks, token_budget=150)
    assert "chunk-000" in block
    assert "chunk-004" not in block


def test_build_context_block_empty_returns_empty_string() -> None:
    assert build_context_block([]) == ""


def test_build_prompt_no_background_knowledge() -> None:
    prompt = build_prompt("what is X?", "context here")
    assert DECLINE in prompt
    assert "knowledge outside these chunks" in prompt


def test_build_prompt_contains_query() -> None:
    query = "what does bpy.types.Object.location do?"
    prompt = build_prompt(query, "some context")
    assert query in prompt


# ── new tests ───────────────────────────────────────────────────────────────


def test_sse_event_format() -> None:
    result = _sse_event("token", {"text": "hi"})
    assert result == 'event: token\ndata: {"text": "hi"}\n\n'


@pytest.mark.asyncio
async def test_prepare_generation_returns_false_when_no_results() -> None:
    empty_response = SearchResponse(query="q", results=[])
    with patch(
        "app.agent.service.hybrid_search",
        new_callable=AsyncMock,
        return_value=empty_response,
    ):
        found, prompt, citations = await prepare_generation(
            query="q",
            version=BLENDER_VERSION,
            limit=5,
            rerank=True,
            qdrant=MagicMock(),
            ollama=MagicMock(),
            settings=_make_settings(),
        )
    assert found is False
    assert prompt == ""
    assert citations == []


@pytest.mark.asyncio
async def test_prepare_generation_returns_citations_for_results() -> None:
    chunk = _chunk("chunk-001", "Add a cube with bpy.ops.mesh.primitive_cube_add()")
    search_response = SearchResponse(query="q", results=[chunk])
    with patch(
        "app.agent.service.hybrid_search",
        new_callable=AsyncMock,
        return_value=search_response,
    ):
        found, prompt, citations = await prepare_generation(
            query="how to add a cube",
            version=BLENDER_VERSION,
            limit=5,
            rerank=True,
            qdrant=MagicMock(),
            ollama=MagicMock(),
            settings=_make_settings(),
        )
    assert found is True
    assert "Add a cube" in prompt
    assert len(citations) == 1
    assert citations[0].chunk_id == "chunk-001"


@pytest.mark.asyncio
async def test_prepare_generation_propagates_http_exception() -> None:
    with patch(
        "app.agent.service.hybrid_search",
        new_callable=AsyncMock,
        side_effect=HTTPException(status_code=404, detail="not found"),
    ):
        with pytest.raises(HTTPException) as exc_info:
            await prepare_generation(
                query="q",
                version="0.0.0",
                limit=5,
                rerank=True,
                qdrant=MagicMock(),
                ollama=MagicMock(),
                settings=_make_settings(),
            )
    assert exc_info.value.status_code == 404


@pytest.mark.asyncio
async def test_generate_stream_not_found_yields_not_found_event() -> None:
    events: list[str] = []
    async for chunk in generate_stream(
        found=False,
        prompt="",
        citations=[],
        ollama=MagicMock(),
        settings=_make_settings(),
    ):
        events.append(chunk)
    assert len(events) == 1
    assert "not_found" in events[0]
    assert events[0].startswith("event: not_found\n")


@pytest.mark.asyncio
async def test_generate_stream_happy_path_yields_tokens_then_done() -> None:
    lines = [
        '{"response": "Hello", "done": false}',
        '{"response": " world", "done": false}',
        '{"response": "", "done": true}',
    ]
    mock_ollama = _make_ollama_stream_mock(lines)
    citation = Citation(
        chunk_id="chunk-001",
        symbol_name="bpy.ops.mesh",
        source_url="https://docs.blender.org",
    )
    events: list[str] = []
    async for chunk in generate_stream(
        found=True,
        prompt="test prompt",
        citations=[citation],
        ollama=mock_ollama,
        settings=_make_settings(),
    ):
        events.append(chunk)

    assert len(events) == 3
    assert events[0].startswith("event: token\n")
    assert events[1].startswith("event: token\n")
    assert events[2].startswith("event: done\n")
    assert "Hello" in events[0]
    assert " world" in events[1]
    assert "chunk-001" in events[2]


@pytest.mark.asyncio
async def test_generate_stream_skips_empty_response_field() -> None:
    lines = [
        '{"response": "A", "done": false}',
        '{"response": "", "done": false}',
        '{"response": "B", "done": true}',
    ]
    mock_ollama = _make_ollama_stream_mock(lines)
    events: list[str] = []
    async for chunk in generate_stream(
        found=True,
        prompt="test prompt",
        citations=[],
        ollama=mock_ollama,
        settings=_make_settings(),
    ):
        events.append(chunk)

    token_events = [e for e in events if e.startswith("event: token\n")]
    assert len(token_events) == 2


@pytest.mark.asyncio
async def test_generate_stream_cancelled_error_exits_cleanly() -> None:
    lines = [
        '{"response": "Hello", "done": false}',
        '{"response": " world", "done": false}',
        '{"response": "", "done": true}',
    ]
    mock_ollama = _make_ollama_stream_mock(lines)
    gen = generate_stream(
        found=True,
        prompt="test prompt",
        citations=[],
        ollama=mock_ollama,
        settings=_make_settings(),
    )
    items: list[str] = []
    try:
        async for chunk in gen:
            items.append(chunk)
            await gen.aclose()
            break
    except StopAsyncIteration:
        pass

    done_events = [e for e in items if e.startswith("event: done\n")]
    assert len(done_events) == 0
