"""Run ragas retrieval and generation quality metrics over the golden task set.

Requires Qdrant and Ollama running and the Qdrant index built (make index).
Writes eval/results/ragas_<timestamp>/ with per-task JSON and summary.json.

Run via: uv run python scripts/eval_ragas.py
Make target: make eval-ragas
"""

from __future__ import annotations

import argparse
import asyncio
import dataclasses
import datetime
import json
import os
import statistics
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import httpx
import yaml
from qdrant_client import AsyncQdrantClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.retrieval.service import hybrid_search  # noqa: E402
from scripts.validate_golden import collect_task_files  # noqa: E402

GOLDEN_DIR = Path("eval/golden")
RESULTS_DIR = Path("eval/results")
RETRIEVAL_LIMIT = 5
DIAGNOSTIC_THRESHOLD = 0.5


@dataclass
class RagasTaskResult:
    task_id: str
    title: str
    difficulty: str
    query: str
    context_recall: float
    faithfulness: float
    response_relevancy: float
    diagnostic: Literal["pass", "retrieval_gap", "generation_error", "both_gaps"]
    retrieved_chunk_count: int


def format_steps_as_query(steps: list[str]) -> str:
    return " ".join(steps)


def classify_diagnostic(
    context_recall: float,
    faithfulness: float,
    response_relevancy: float,
    threshold: float = DIAGNOSTIC_THRESHOLD,
) -> Literal["pass", "retrieval_gap", "generation_error", "both_gaps"]:
    retrieval_gap = context_recall < threshold
    generation_error = faithfulness < threshold or response_relevancy < threshold
    if retrieval_gap and generation_error:
        return "both_gaps"
    if retrieval_gap:
        return "retrieval_gap"
    if generation_error:
        return "generation_error"
    return "pass"


def ragas_task_result_to_dict(result: RagasTaskResult) -> dict[str, Any]:
    return dataclasses.asdict(result)


def build_ragas_summary(
    results: list[RagasTaskResult],
    run_timestamp: str,
) -> dict[str, Any]:
    total = len(results)
    if total == 0:
        mean_cr = 0.0
        mean_f = 0.0
        mean_rr = 0.0
    else:
        mean_cr = round(statistics.mean(r.context_recall for r in results), 4)
        mean_f = round(statistics.mean(r.faithfulness for r in results), 4)
        mean_rr = round(statistics.mean(r.response_relevancy for r in results), 4)

    diagnostic_split: dict[str, int] = {
        "pass": 0,
        "retrieval_gap": 0,
        "generation_error": 0,
        "both_gaps": 0,
    }
    for r in results:
        diagnostic_split[r.diagnostic] += 1

    tasks = [
        {
            "task_id": r.task_id,
            "title": r.title,
            "difficulty": r.difficulty,
            "diagnostic": r.diagnostic,
            "context_recall": r.context_recall,
            "faithfulness": r.faithfulness,
            "response_relevancy": r.response_relevancy,
            "retrieved_chunk_count": r.retrieved_chunk_count,
        }
        for r in results
    ]

    return {
        "run_timestamp": run_timestamp,
        "total": total,
        "mean_context_recall": mean_cr,
        "mean_faithfulness": mean_f,
        "mean_response_relevancy": mean_rr,
        "diagnostic_split": diagnostic_split,
        "tasks": tasks,
    }


def write_ragas_run(
    results: list[RagasTaskResult],
    run_dir: Path,
    run_timestamp: str,
) -> None:
    for result in results:
        path = run_dir / f"{result.task_id}.json"
        path.write_text(
            json.dumps(ragas_task_result_to_dict(result), indent=2), encoding="utf-8"
        )
    summary_path = run_dir / "summary.json"
    summary_path.write_text(
        json.dumps(build_ragas_summary(results, run_timestamp), indent=2),
        encoding="utf-8",
    )


async def retrieve_contexts(
    query: str,
    version: str,
    qdrant: AsyncQdrantClient,
    ollama: httpx.AsyncClient,
    embedding_model: str,
    limit: int,
) -> list[str]:
    from fastapi import HTTPException

    try:
        response = await hybrid_search(
            query=query,
            version=version,
            limit=limit,
            qdrant=qdrant,
            ollama=ollama,
            embedding_model=embedding_model,
        )
        return [chunk.text for chunk in response.results]
    except HTTPException as exc:
        print(
            f"WARNING: retrieval failed (HTTP {exc.status_code}): {exc.detail}",
            file=sys.stderr,
        )
        return []


async def generate_response(
    query: str,
    contexts: list[str],
    ollama: httpx.AsyncClient,
    model: str,
    context_window: int,
) -> str:
    max_context_chars = (context_window - 1024) * 4
    context_block = "\n\n".join(contexts)[:max_context_chars]
    prompt = (
        "You are a Blender Python expert. Using only the documentation below, "
        "write a complete Python bpy script for the following task. "
        "Import bpy and sys. Print GOLDEN_OK at the end. "
        f"Documentation:\n{context_block}"
    )
    payload = {
        "model": model,
        "prompt": f"{prompt}\n\nTask: {query}",
        "stream": False,
        "options": {"num_ctx": context_window},
    }
    try:
        response = await ollama.post("/api/generate", json=payload)
        response.raise_for_status()
        return str(response.json()["response"])
    except httpx.HTTPStatusError as exc:
        print(
            f"WARNING: generation failed (HTTP {exc.response.status_code})",
            file=sys.stderr,
        )
        return ""
    except httpx.TimeoutException:
        print("WARNING: generation timed out", file=sys.stderr)
        return ""


def run_ragas_evaluation(
    samples_data: list[dict[str, Any]],
    generation_model: str,
    embedding_model: str,
    ollama_base_url: str,
) -> list[dict[str, float]]:
    import types

    # ragas imports ChatVertexAI from langchain_community.chat_models.vertexai at module
    # load time. That path was removed in langchain-community 0.3+. Inject a lightweight
    # stub so ragas can be imported without Google Cloud dependencies.
    if "langchain_community.chat_models.vertexai" not in sys.modules:
        _stub = types.ModuleType("langchain_community.chat_models.vertexai")

        class _ChatVertexAI:
            pass

        _stub.ChatVertexAI = _ChatVertexAI  # type: ignore[attr-defined]
        sys.modules["langchain_community.chat_models.vertexai"] = _stub

    from langchain_ollama import ChatOllama, OllamaEmbeddings
    from ragas import EvaluationDataset, SingleTurnSample, evaluate
    from ragas.embeddings import LangchainEmbeddingsWrapper
    from ragas.llms import LangchainLLMWrapper
    from ragas.metrics import Faithfulness, LLMContextRecall, ResponseRelevancy

    llm = LangchainLLMWrapper(
        ChatOllama(model=generation_model, base_url=ollama_base_url)
    )
    embs = LangchainEmbeddingsWrapper(
        OllamaEmbeddings(model=embedding_model, base_url=ollama_base_url)
    )

    context_recall_metric = LLMContextRecall(llm=llm)
    faithfulness_metric = Faithfulness(llm=llm)
    response_relevancy_metric = ResponseRelevancy(llm=llm, embeddings=embs)

    samples = [
        SingleTurnSample(
            user_input=d["query"],
            retrieved_contexts=d["contexts"],
            response=d["response"],
            reference=d["reference"],
        )
        for d in samples_data
    ]

    result = evaluate(
        dataset=EvaluationDataset(samples=samples),
        metrics=[context_recall_metric, faithfulness_metric, response_relevancy_metric],
    )

    if isinstance(result.scores, list):
        per_sample_rows = result.scores
    else:
        per_sample_rows = result.to_pandas().to_dict(orient="records")

    import math

    def _safe(val: object) -> float:
        f = float(val or 0.0)
        return 0.0 if math.isnan(f) else f

    return [
        {
            "context_recall": _safe(row.get("context_recall")),
            "faithfulness": _safe(row.get("faithfulness")),
            "response_relevancy": _safe(row.get("response_relevancy")),
        }
        for row in per_sample_rows
    ]


async def _collect_samples(
    task_files: list[Path],
    qdrant: AsyncQdrantClient,
    ollama: httpx.AsyncClient,
    embedding_model: str,
    generation_model: str,
    context_window: int,
    version_override: str | None,
    retrieval_limit: int,
) -> tuple[list[dict[str, Any]], list[tuple[str, str, str, int]]]:
    samples_data: list[dict[str, Any]] = []
    task_meta: list[tuple[str, str, str, int]] = []
    n = len(task_files)
    for i, path in enumerate(task_files, 1):
        task_data: dict[str, Any] = yaml.safe_load(path.read_text(encoding="utf-8"))
        task_id: str = task_data.get("id", path.stem)
        title: str = task_data.get("title", "")
        difficulty: str = task_data.get("difficulty", "")
        steps: list[str] = task_data.get("steps", [])
        reference_script: str = task_data.get("reference_script", "")
        version = version_override or str(task_data.get("blender_version", "4.2"))

        query = format_steps_as_query(steps)
        print(f"  [{i}/{n}] {task_id} ...")

        contexts = await retrieve_contexts(
            query=query,
            version=version,
            qdrant=qdrant,
            ollama=ollama,
            embedding_model=embedding_model,
            limit=retrieval_limit,
        )
        response = await generate_response(
            query=query,
            contexts=contexts,
            ollama=ollama,
            model=generation_model,
            context_window=context_window,
        )

        samples_data.append(
            {
                "query": query,
                "contexts": contexts,
                "response": response,
                "reference": reference_script,
            }
        )
        task_meta.append((task_id, title, difficulty, len(contexts)))

    return samples_data, task_meta


async def _run_collection_pipeline(
    task_files: list[Path],
    qdrant: AsyncQdrantClient,
    ollama: httpx.AsyncClient,
    embedding_model: str,
    generation_model: str,
    context_window: int,
    version_override: str | None,
    retrieval_limit: int,
) -> tuple[list[dict[str, Any]], list[tuple[str, str, str, int]]]:
    try:
        return await _collect_samples(
            task_files=task_files,
            qdrant=qdrant,
            ollama=ollama,
            embedding_model=embedding_model,
            generation_model=generation_model,
            context_window=context_window,
            version_override=version_override,
            retrieval_limit=retrieval_limit,
        )
    finally:
        await qdrant.close()
        await ollama.aclose()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run ragas quality metrics over the golden task set.",
    )
    parser.add_argument(
        "--golden-dir",
        type=str,
        default="eval/golden",
        help="Path to golden task directory",
    )
    parser.add_argument(
        "--results-dir",
        type=str,
        default="eval/results",
        help="Path to results output directory",
    )
    parser.add_argument(
        "--version",
        type=str,
        default=None,
        help="Override Blender version; uses per-task blender_version if unset",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=RETRIEVAL_LIMIT,
        help="Number of chunks to retrieve per task",
    )
    parser.add_argument(
        "--threshold",
        type=float,
        default=DIAGNOSTIC_THRESHOLD,
        help="Score threshold below which a metric is considered failing",
    )
    args = parser.parse_args()

    qdrant_url = os.getenv("QDRANT_URL", "http://localhost:6333")
    ollama_url = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")

    from app.core.config import get_settings

    settings = get_settings()
    embedding_model = settings.embedding_model
    generation_model = settings.generation_model
    context_window = settings.ollama_context_window

    golden_dir = Path(args.golden_dir)
    results_base = Path(args.results_dir)

    if not golden_dir.exists():
        print(f"ERROR: {golden_dir} does not exist", file=sys.stderr)
        sys.exit(1)

    task_files = collect_task_files(golden_dir)
    if not task_files:
        print(f"ERROR: no .yaml files found in {golden_dir}", file=sys.stderr)
        sys.exit(1)

    n = len(task_files)
    print(
        f"Running eval-ragas: {n} golden tasks "
        f"(LLM judge: {generation_model}, may take several minutes)"
    )

    qdrant = AsyncQdrantClient(url=qdrant_url)
    ollama = httpx.AsyncClient(base_url=ollama_url, timeout=httpx.Timeout(120.0))

    samples_data, task_meta = asyncio.run(
        _run_collection_pipeline(
            task_files=task_files,
            qdrant=qdrant,
            ollama=ollama,
            embedding_model=embedding_model,
            generation_model=generation_model,
            context_window=context_window,
            version_override=args.version,
            retrieval_limit=args.limit,
        )
    )

    print("Running ragas evaluation (LLM judge calls in progress) ...")
    scores = run_ragas_evaluation(
        samples_data=samples_data,
        generation_model=generation_model,
        embedding_model=embedding_model,
        ollama_base_url=ollama_url,
    )

    run_timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    run_dir = results_base / f"ragas_{run_timestamp}"
    run_dir.mkdir(parents=True, exist_ok=True)

    gitignore = results_base / ".gitignore"
    if not gitignore.exists():
        gitignore.write_text("*\n!.gitignore\n", encoding="utf-8")

    results: list[RagasTaskResult] = []
    for score, (task_id, title, difficulty, chunk_count), sd in zip(
        scores, task_meta, samples_data
    ):
        cr = score["context_recall"]
        f = score["faithfulness"]
        rr = score["response_relevancy"]
        diagnostic = classify_diagnostic(cr, f, rr, args.threshold)
        results.append(
            RagasTaskResult(
                task_id=task_id,
                title=title,
                difficulty=difficulty,
                query=sd["query"],
                context_recall=cr,
                faithfulness=f,
                response_relevancy=rr,
                diagnostic=diagnostic,
                retrieved_chunk_count=chunk_count,
            )
        )

    write_ragas_run(results, run_dir, run_timestamp)

    summary = build_ragas_summary(results, run_timestamp)
    print()
    print(
        f"Summary: mean_context_recall={summary['mean_context_recall']:.4f}  "
        f"mean_faithfulness={summary['mean_faithfulness']:.4f}  "
        f"mean_response_relevancy={summary['mean_response_relevancy']:.4f}"
    )
    print("\nDiagnostic split:")
    for r in results:
        print(f"  {r.task_id}: {r.diagnostic}")
    print(f"\nResults written to {run_dir}")

    if all(r.diagnostic == "pass" for r in results):
        sys.exit(0)
    else:
        sys.exit(1)


if __name__ == "__main__":
    main()
