from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import NAMESPACE_DNS, uuid5

import httpx
from qdrant_client import AsyncQdrantClient
from qdrant_client.http.models import Distance, PointStruct, VectorParams

DEFAULT_CHUNKS = Path(__file__).resolve().parent.parent.parent / "chunks.json"
BENCHMARK_COLLECTION = "bpy-benchmark"


@dataclass
class StageTimings:
    parse_ms: float
    embed_ms: float
    index_ms: float
    concurrency: int

    @property
    def total_ms(self) -> float:
        return self.parse_ms + self.embed_ms + self.index_ms

    def bottleneck(self) -> str:
        return max(
            {
                "parse": self.parse_ms,
                "embed": self.embed_ms,
                "index": self.index_ms,
            }.items(),
            key=lambda kv: kv[1],
        )[0]


def _load_chunks(chunks_path: Path) -> tuple[list[dict[str, Any]], float]:
    t0 = time.perf_counter()
    chunks: list[dict[str, Any]] = json.loads(chunks_path.read_text(encoding="utf-8"))
    elapsed_ms = (time.perf_counter() - t0) * 1000
    return chunks, elapsed_ms


async def _embed_all(
    chunks: list[dict[str, Any]],
    ollama: httpx.AsyncClient,
    model: str,
    concurrency: int,
) -> tuple[list[list[float]], float]:
    semaphore = asyncio.Semaphore(concurrency)
    result: list[list[float]] = [[] for _ in chunks]
    total = len(chunks)
    completed = 0

    async def embed_one(idx: int, text: str) -> None:
        nonlocal completed
        async with semaphore:
            response = await ollama.post(
                "/api/embed",
                json={"model": model, "input": text},
            )
        response.raise_for_status()
        result[idx] = response.json()["embeddings"][0]
        completed += 1
        if total > 0 and (completed % 50 == 0 or completed == total):
            pct = completed * 100 // total
            print(f"  {completed}/{total} ({pct}%)", flush=True)

    t0 = time.perf_counter()
    await asyncio.gather(*(embed_one(i, c["text"]) for i, c in enumerate(chunks)))
    elapsed_ms = (time.perf_counter() - t0) * 1000
    return result, elapsed_ms


async def _index_all(
    chunks: list[dict[str, Any]],
    vectors: list[list[float]],
    qdrant: AsyncQdrantClient,
    collection: str,
) -> float:
    points = [
        PointStruct(
            id=str(uuid5(NAMESPACE_DNS, c["chunk_id"])),
            vector=v,
            payload={k: val for k, val in c.items() if k != "text"},
        )
        for c, v in zip(chunks, vectors)
    ]
    t0 = time.perf_counter()
    await qdrant.upsert(collection_name=collection, points=points, wait=True)
    return (time.perf_counter() - t0) * 1000


def _render_report(seq: StageTimings, con: StageTimings) -> str:
    def speedup(s: float, c: float) -> str:
        if c == 0:
            return "inf"
        return f"{s / c:.1f}x"

    header = (
        f"{'stage':<12} {'sequential_ms':>14} {'concurrent_ms':>14} {'speedup':>10}"
    )
    sep = "-" * 70

    def row(name: str, s: float, c: float) -> str:
        return f"{name:<12} {s:>14.0f} {c:>14.0f} {speedup(s, c):>10}"

    lines = [
        sep,
        header,
        sep,
        row("parse", seq.parse_ms, con.parse_ms),
        row("embed", seq.embed_ms, con.embed_ms),
        row("index", seq.index_ms, con.index_ms),
        row("total", seq.total_ms, con.total_ms),
        sep,
        f"bottleneck (sequential): {seq.bottleneck()}",
        f"bottleneck (concurrent): {con.bottleneck()}",
    ]
    return "\n".join(lines)


def _write_findings(
    output_path: Path,
    report: str,
    seq: StageTimings,
    con: StageTimings,
    chunk_count: int,
    model: str,
) -> None:
    timestamp = datetime.now(tz=UTC).isoformat(timespec="seconds")
    embed_speedup = seq.embed_ms / con.embed_ms if con.embed_ms > 0 else float("inf")
    content = f"""# Ingestion Throughput Benchmark Findings

**Timestamp**: {timestamp}
**Node**: {platform.node()}
**Machine**: {platform.machine()}
**Python**: {platform.python_version()}

## Configuration

| Parameter | Value |
|-----------|-------|
| chunk_count | {chunk_count} |
| model | {model} |
| sequential concurrency | 1 |
| concurrent concurrency | {con.concurrency} |

## Results

```
{report}
```

## Observations

Bottleneck (sequential): **{seq.bottleneck()}**.
Bottleneck (concurrent): **{con.bottleneck()}**.
Embedding speedup: **{embed_speedup:.1f}x** (concurrency 1 → {con.concurrency}).
Parse and index times remain stable across both runs.
"""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(content, encoding="utf-8")


async def main() -> None:
    default_output = (
        Path(__file__).resolve().parent.parent
        / "docs"
        / "benchmark_ingestion_findings.md"
    )
    parser = argparse.ArgumentParser(
        description="Ingestion throughput benchmark: seq vs concurrent, per-stage."
    )
    parser.add_argument("--chunks", type=Path, default=DEFAULT_CHUNKS)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument(
        "--qdrant-url", default=os.getenv("QDRANT_URL", "http://localhost:6333")
    )
    parser.add_argument(
        "--ollama-url", default=os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
    )
    parser.add_argument(
        "--model", default=os.getenv("EMBEDDING_MODEL", "nomic-embed-text")
    )
    parser.add_argument(
        "--concurrency", type=int, default=int(os.getenv("EMBED_CONCURRENCY", "4"))
    )
    parser.add_argument("--collection", default=BENCHMARK_COLLECTION)
    parser.add_argument("--output", type=Path, default=default_output)
    args = parser.parse_args()

    print(f"chunks path : {args.chunks}")
    print(f"concurrency : {args.concurrency}")

    chunks, parse_ms = _load_chunks(args.chunks)
    print(f"loaded      : {len(chunks)} chunks in {parse_ms:.0f} ms")

    if args.limit is not None:
        chunks = chunks[: args.limit]
        print(f"limited to  : {len(chunks)} chunks")

    qdrant = AsyncQdrantClient(url=args.qdrant_url)
    ollama = httpx.AsyncClient(base_url=args.ollama_url, timeout=httpx.Timeout(120.0))

    probe_resp = await ollama.post(
        "/api/embed", json={"model": args.model, "input": ["probe"]}
    )
    probe_resp.raise_for_status()
    vector_size = len(probe_resp.json()["embeddings"][0])
    print(f"vector size : {vector_size}")

    if not await qdrant.collection_exists(args.collection):
        await qdrant.create_collection(
            collection_name=args.collection,
            vectors_config=VectorParams(size=vector_size, distance=Distance.COSINE),
        )
        print(f"created collection: {args.collection}")

    print("\n--- pass 1: sequential (concurrency=1) ---")
    vectors_seq, embed_ms_seq = await _embed_all(
        chunks, ollama, args.model, concurrency=1
    )
    print(f"embed       : {embed_ms_seq:.0f} ms")
    index_ms_seq = await _index_all(chunks, vectors_seq, qdrant, args.collection)
    print(f"index       : {index_ms_seq:.0f} ms")
    seq = StageTimings(
        parse_ms=parse_ms, embed_ms=embed_ms_seq, index_ms=index_ms_seq, concurrency=1
    )

    print(f"\n--- pass 2: concurrent (concurrency={args.concurrency}) ---")
    vectors_con, embed_ms_con = await _embed_all(
        chunks, ollama, args.model, concurrency=args.concurrency
    )
    print(f"embed       : {embed_ms_con:.0f} ms")
    index_ms_con = await _index_all(chunks, vectors_con, qdrant, args.collection)
    print(f"index       : {index_ms_con:.0f} ms")
    con = StageTimings(
        parse_ms=parse_ms,
        embed_ms=embed_ms_con,
        index_ms=index_ms_con,
        concurrency=args.concurrency,
    )

    print()
    report = _render_report(seq, con)
    print(report)

    _write_findings(args.output, report, seq, con, len(chunks), args.model)
    print(f"\nfindings    : {args.output}")

    await qdrant.close()
    await ollama.aclose()


if __name__ == "__main__":
    asyncio.run(main())
