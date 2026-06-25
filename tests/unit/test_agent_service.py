"""Unit tests for app/agent/service.py — pure functions only, no services."""

from app.agent.service import DECLINE, build_context_block, build_prompt
from app.retrieval.schemas import ChunkResult


def _chunk(
    chunk_id: str,
    text: str,
    symbol_name: str = "sym",
    source_url: str = "https://docs.blender.org/api/5.1/bpy.types.html",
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
