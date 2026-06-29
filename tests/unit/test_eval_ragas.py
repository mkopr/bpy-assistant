"""Unit tests for scripts/eval_ragas.py — no services, no Ollama, no ragas required."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from scripts.eval_ragas import (
    RagasTaskResult,
    build_ragas_summary,
    classify_diagnostic,
    format_steps_as_query,
    ragas_task_result_to_dict,
    write_ragas_run,
)


def _make_result(diagnostic: str = "pass") -> RagasTaskResult:
    scores: dict[str, tuple[float, float, float]] = {
        "pass": (1.0, 1.0, 1.0),
        "retrieval_gap": (0.3, 1.0, 1.0),
        "generation_error": (1.0, 0.2, 1.0),
        "both_gaps": (0.1, 0.1, 1.0),
    }
    cr, f, rr = scores.get(diagnostic, (1.0, 1.0, 1.0))
    return RagasTaskResult(
        task_id="task_001",
        title="Add cube",
        difficulty="simple",
        query="1. Add a cube",
        context_recall=cr,
        faithfulness=f,
        response_relevancy=rr,
        diagnostic=diagnostic,  # type: ignore[arg-type]
        retrieved_chunk_count=3,
    )


def _make_results(diagnostics: list[str]) -> list[RagasTaskResult]:
    return [_make_result(d) for d in diagnostics]


# ---------------------------------------------------------------------------
# format_steps_as_query
# ---------------------------------------------------------------------------


def test_format_steps_as_query_single() -> None:
    assert format_steps_as_query(["1. Add a cube"]) == "1. Add a cube"


def test_format_steps_as_query_multiple() -> None:
    assert format_steps_as_query(["1. Step A", "2. Step B"]) == "1. Step A 2. Step B"


def test_format_steps_as_query_empty() -> None:
    assert format_steps_as_query([]) == ""


# ---------------------------------------------------------------------------
# classify_diagnostic
# ---------------------------------------------------------------------------


def test_classify_diagnostic_all_high_is_pass() -> None:
    assert classify_diagnostic(1.0, 1.0, 1.0) == "pass"


def test_classify_diagnostic_context_recall_low_is_retrieval_gap() -> None:
    assert classify_diagnostic(0.3, 1.0, 1.0) == "retrieval_gap"


def test_classify_diagnostic_faithfulness_low_is_generation_error() -> None:
    assert classify_diagnostic(1.0, 0.2, 1.0) == "generation_error"


def test_classify_diagnostic_response_relevancy_low_is_generation_error() -> None:
    assert classify_diagnostic(1.0, 1.0, 0.1) == "generation_error"


def test_classify_diagnostic_both_low_is_both_gaps() -> None:
    assert classify_diagnostic(0.1, 0.1, 1.0) == "both_gaps"


def test_classify_diagnostic_at_threshold_is_pass() -> None:
    assert classify_diagnostic(0.5, 0.5, 0.5) == "pass"


def test_classify_diagnostic_custom_threshold() -> None:
    assert classify_diagnostic(0.7, 1.0, 1.0, threshold=0.8) == "retrieval_gap"


# ---------------------------------------------------------------------------
# build_ragas_summary
# ---------------------------------------------------------------------------


def test_build_ragas_summary_mean_scores() -> None:
    results = [
        RagasTaskResult("t1", "A", "simple", "q", 0.8, 0.6, 0.7, "pass", 3),
        RagasTaskResult("t2", "B", "medium", "q", 0.4, 0.9, 0.8, "retrieval_gap", 2),
        RagasTaskResult("t3", "C", "complex", "q", 1.0, 0.5, 0.9, "pass", 5),
    ]
    summary = build_ragas_summary(results, "20260101_120000")
    assert summary["mean_context_recall"] == pytest.approx(
        round((0.8 + 0.4 + 1.0) / 3, 4)
    )
    assert summary["mean_faithfulness"] == pytest.approx(
        round((0.6 + 0.9 + 0.5) / 3, 4)
    )
    assert summary["mean_response_relevancy"] == pytest.approx(
        round((0.7 + 0.8 + 0.9) / 3, 4)
    )


def test_build_ragas_summary_diagnostic_counts() -> None:
    results = _make_results(
        ["pass", "retrieval_gap", "retrieval_gap", "generation_error"]
    )
    summary = build_ragas_summary(results, "20260101_120000")
    ds = summary["diagnostic_split"]
    assert ds["pass"] == 1
    assert ds["retrieval_gap"] == 2
    assert ds["generation_error"] == 1
    assert ds["both_gaps"] == 0


def test_build_ragas_summary_timestamp_present() -> None:
    summary = build_ragas_summary(_make_results(["pass"]), "20260628_153045")
    assert summary["run_timestamp"] == "20260628_153045"


def test_build_ragas_summary_total() -> None:
    results = _make_results(["pass"] * 7)
    summary = build_ragas_summary(results, "ts")
    assert summary["total"] == 7


def test_build_ragas_summary_tasks_list_length() -> None:
    results = _make_results(["pass"] * 4 + ["retrieval_gap"] * 2)
    summary = build_ragas_summary(results, "ts")
    assert len(summary["tasks"]) == 6


def test_build_ragas_summary_tasks_have_required_keys() -> None:
    results = _make_results(["pass", "generation_error"])
    summary = build_ragas_summary(results, "ts")
    required = {
        "task_id",
        "title",
        "difficulty",
        "diagnostic",
        "context_recall",
        "faithfulness",
        "response_relevancy",
        "retrieved_chunk_count",
    }
    for task in summary["tasks"]:
        for key in required:
            assert key in task, f"Missing key '{key}' in task summary"


# ---------------------------------------------------------------------------
# ragas_task_result_to_dict
# ---------------------------------------------------------------------------


def test_ragas_task_result_to_dict_has_required_keys() -> None:
    result = _make_result()
    d = ragas_task_result_to_dict(result)
    for key in (
        "task_id",
        "context_recall",
        "faithfulness",
        "response_relevancy",
        "diagnostic",
        "retrieved_chunk_count",
    ):
        assert key in d, f"Missing key: {key}"


# ---------------------------------------------------------------------------
# write_ragas_run
# ---------------------------------------------------------------------------


def test_write_ragas_run_creates_per_task_json(tmp_path: Path) -> None:
    results = [
        RagasTaskResult("task_001", "A", "simple", "q", 1.0, 1.0, 1.0, "pass", 3),
        RagasTaskResult(
            "task_002", "B", "medium", "q", 0.3, 1.0, 1.0, "retrieval_gap", 2
        ),
    ]
    write_ragas_run(results, tmp_path, "20260101_120000")
    for task_id in ("task_001", "task_002"):
        p = tmp_path / f"{task_id}.json"
        assert p.exists()
        json.loads(p.read_text())


def test_write_ragas_run_creates_summary_json(tmp_path: Path) -> None:
    write_ragas_run(_make_results(["pass"]), tmp_path, "ts")
    assert (tmp_path / "summary.json").exists()


def test_write_ragas_run_per_task_content_matches(tmp_path: Path) -> None:
    result = RagasTaskResult("task_007", "X", "complex", "q", 0.9, 0.8, 0.7, "pass", 4)
    write_ragas_run([result], tmp_path, "ts")
    data = json.loads((tmp_path / "task_007.json").read_text())
    assert data["task_id"] == "task_007"


# ---------------------------------------------------------------------------
# retrieve_contexts (async)
# ---------------------------------------------------------------------------


@patch("scripts.eval_ragas.hybrid_search", new_callable=AsyncMock)
async def test_retrieve_contexts_returns_text_list(mock_hs: AsyncMock) -> None:
    from app.retrieval.schemas import ChunkResult, SearchResponse
    from scripts.eval_ragas import retrieve_contexts

    chunks = [
        ChunkResult(
            chunk_id=f"c{i}",
            text=f"text_{i}",
            symbol_name="bpy.ops.mesh.primitive_cube_add",
            source_url="url",
            content_type="function",
            score=0.9,
            sources=[],
        )
        for i in range(3)
    ]
    mock_hs.return_value = SearchResponse(query="q", results=chunks)

    qdrant_mock = MagicMock()
    ollama_mock = MagicMock()
    result = await retrieve_contexts(
        "q", "4.2", qdrant_mock, ollama_mock, "nomic-embed-text", 5
    )
    assert result == [c.text for c in chunks]


@patch("scripts.eval_ragas.hybrid_search", new_callable=AsyncMock)
async def test_retrieve_contexts_on_http_exception_returns_empty(
    mock_hs: AsyncMock,
) -> None:
    from fastapi import HTTPException

    from scripts.eval_ragas import retrieve_contexts

    mock_hs.side_effect = HTTPException(status_code=404, detail="not found")
    qdrant_mock = MagicMock()
    ollama_mock = MagicMock()
    result = await retrieve_contexts(
        "q", "4.2", qdrant_mock, ollama_mock, "nomic-embed-text", 5
    )
    assert result == []


# ---------------------------------------------------------------------------
# generate_response (async)
# ---------------------------------------------------------------------------


async def test_generate_response_returns_model_output() -> None:
    import httpx

    from scripts.eval_ragas import generate_response

    mock_response = MagicMock()
    mock_response.raise_for_status = MagicMock()
    mock_response.json = MagicMock(return_value={"response": "import bpy"})

    mock_client = MagicMock(spec=httpx.AsyncClient)
    mock_client.post = AsyncMock(return_value=mock_response)

    result = await generate_response(
        "task q", ["ctx"], mock_client, "qwen2.5-coder:7b", 8192
    )
    assert result == "import bpy"


async def test_generate_response_on_timeout_returns_empty_string() -> None:
    import httpx

    from scripts.eval_ragas import generate_response

    mock_client = MagicMock(spec=httpx.AsyncClient)
    mock_client.post = AsyncMock(side_effect=httpx.TimeoutException("timeout"))

    result = await generate_response(
        "task q", ["ctx"], mock_client, "qwen2.5-coder:7b", 8192
    )
    assert result == ""


# ---------------------------------------------------------------------------
# run_ragas_evaluation mock boundary
# ---------------------------------------------------------------------------


def test_run_ragas_evaluation_is_callable() -> None:
    from scripts.eval_ragas import run_ragas_evaluation

    assert callable(run_ragas_evaluation)


@patch(
    "scripts.eval_ragas.run_ragas_evaluation",
    return_value=[
        {"context_recall": 0.8, "faithfulness": 0.9, "response_relevancy": 0.7}
    ],
)
def test_run_ragas_evaluation_mock_boundary(mock_eval: MagicMock) -> None:
    from scripts.eval_ragas import run_ragas_evaluation

    samples: list[dict[str, Any]] = [
        {"query": "q", "contexts": ["c"], "response": "r", "reference": "ref"}
    ]
    result = run_ragas_evaluation(
        samples, "qwen2.5-coder:7b", "nomic-embed-text", "http://localhost:11434"
    )
    mock_eval.assert_called_once()
    assert result[0]["context_recall"] == 0.8
    assert result[0]["faithfulness"] == 0.9
    assert result[0]["response_relevancy"] == 0.7
