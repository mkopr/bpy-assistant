from __future__ import annotations

from pathlib import Path

TRADEOFFS_DOC = (
    Path(__file__).parent.parent.parent / "docs" / "ai" / "PHASE4_TRADEOFFS_.md"
)


def test_tradeoffs_document_exists() -> None:
    assert TRADEOFFS_DOC.exists(), f"Missing: {TRADEOFFS_DOC}"


def test_tradeoffs_document_not_empty() -> None:
    content = TRADEOFFS_DOC.read_text(encoding="utf-8")
    assert len(content.strip()) > 500


def test_tradeoffs_covers_lines_of_code() -> None:
    content = TRADEOFFS_DOC.read_text(encoding="utf-8")
    markers = ("135 lines", "181 lines", "run_agent_loop", "build_write_run_fix_graph")
    assert any(s in content for s in markers)


def test_tradeoffs_covers_graph_state() -> None:
    content = TRADEOFFS_DOC.read_text(encoding="utf-8")
    assert "GraphState" in content
    assert "add_messages" in content


def test_tradeoffs_covers_harder_to_debug() -> None:
    content = TRADEOFFS_DOC.read_text(encoding="utf-8")
    assert "content_fallback" in content or "HTTPException" in content


def test_tradeoffs_covers_recommendation() -> None:
    content = TRADEOFFS_DOC.read_text(encoding="utf-8")
    assert "hand-rolled" in content
    assert "recommend" in content.lower() or "when to use" in content.lower()


def test_tradeoffs_references_parity_test() -> None:
    content = TRADEOFFS_DOC.read_text(encoding="utf-8")
    assert "make parity-test" in content or "make tradeoffs" in content
