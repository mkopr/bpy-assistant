"""Knowledge base storage — embed chunks and upsert into Qdrant.

Inputs
------
chunks.json            — required; produced by scripts/chunk.py
introspected_chunks.json — optional; produced by scripts/introspect.py

Collection design
-----------------
One collection per Blender version: "bpy-5-1" for version "5.1".
Derived via _collection_name(); overridable with --collection.

Re-index strategy
-----------------
Drop and recreate the collection from scratch on every run.  For 6000–8000
chunks this completes in seconds, guarantees no orphaned entries, and
eliminates all diff-tracking logic.

Sync clients
------------
QdrantClient (sync) and httpx.Client (sync) are used throughout.  Offline
scripts run outside the FastAPI event loop; sync avoids asyncio boilerplate.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any
from uuid import NAMESPACE_DNS, uuid5

import httpx
from qdrant_client import QdrantClient
from qdrant_client.http.models import (
    Distance,
    PayloadSchemaType,
    PointStruct,
    TextIndexParams,
    TextIndexType,
    TokenizerType,
    VectorParams,
)


def _collection_name(version: str) -> str:
    """Map a version string to a Qdrant collection name.

    "5.1" -> "bpy-5-1", "4" -> "bpy-4", "5.1.2" -> "bpy-5-1-2".
    """
    slug = version.replace(".", "-")
    return f"bpy-{slug}"


def _build_points(
    chunks: list[dict[str, Any]], vectors: list[list[float]]
) -> list[PointStruct]:
    """Zip chunks with their embedding vectors into PointStruct objects.

    Point id: uuid5(NAMESPACE_DNS, chunk_id) — deterministic across re-index runs.
    Payload: full chunk dict so retrieval is self-contained.
    """
    if len(chunks) != len(vectors):
        raise ValueError(
            f"chunks length {len(chunks)} != vectors length {len(vectors)}"
        )
    points: list[PointStruct] = []
    for chunk, vector in zip(chunks, vectors):
        point_id = str(uuid5(NAMESPACE_DNS, chunk["chunk_id"]))
        points.append(
            PointStruct(
                id=point_id,
                vector=vector,
                payload=chunk,
            )
        )
    return points


def _render_report(written: int, skipped: int, collection: str) -> str:
    """Return a plain-text summary of the indexing run."""
    lines = [
        f"Collection: {collection}",
        f"  written:  {written}",
    ]
    if skipped > 0:
        lines.append(f"  skipped:  {skipped}")
    return "\n".join(lines)


def _embed_batch(
    texts: list[str],
    model: str,
    base_url: str,
    client: httpx.Client,
) -> list[list[float]]:
    """Embed a batch of texts via the Ollama /api/embed endpoint."""
    response = client.post(
        f"{base_url}/api/embed",
        json={"model": model, "input": texts},
        timeout=120.0,
    )
    if response.status_code != 200:
        raise RuntimeError(
            f"Ollama embed returned {response.status_code}: {response.text}"
        )
    body = response.json()
    if "embeddings" not in body:
        raise RuntimeError(f"Ollama embed response missing 'embeddings' key: {body}")
    return body["embeddings"]  # type: ignore[no-any-return]


def _probe_vector_size(model: str, base_url: str, client: httpx.Client) -> int:
    """Embed a probe text and return the embedding dimension."""
    embeddings = _embed_batch(["probe"], model, base_url, client)
    return len(embeddings[0])


def _create_collection(qdrant: QdrantClient, name: str, vector_size: int) -> None:
    """Drop (if present) and recreate the named Qdrant collection."""
    qdrant.delete_collection(name)
    qdrant.create_collection(
        collection_name=name,
        vectors_config=VectorParams(size=vector_size, distance=Distance.COSINE),
    )


def _create_payload_indices(qdrant: QdrantClient, name: str) -> None:
    """Create keyword payload indices for metadata filter queries."""
    for field in ("symbol_name", "version", "content_type", "section_slug", "filename"):
        qdrant.create_payload_index(
            collection_name=name,
            field_name=field,
            field_schema=PayloadSchemaType.KEYWORD,
        )
    qdrant.create_payload_index(
        collection_name=name,
        field_name="text",
        field_schema=TextIndexParams(
            type=TextIndexType.TEXT,
            tokenizer=TokenizerType.WORD,
            min_token_len=2,
            max_token_len=40,
            lowercase=True,
        ),
    )


def main() -> None:
    default_chunks = Path(__file__).resolve().parent.parent.parent / "chunks.json"
    default_introspected = (
        Path(__file__).resolve().parent.parent.parent / "introspected_chunks.json"
    )

    parser = argparse.ArgumentParser(
        description="Embed chunks and upsert into Qdrant knowledge base."
    )
    parser.add_argument(
        "--chunks",
        type=Path,
        default=default_chunks,
        metavar="PATH",
        help="path to chunks.json (default: %(default)s)",
    )
    parser.add_argument(
        "--introspected",
        type=Path,
        default=default_introspected,
        metavar="PATH",
        help="path to introspected_chunks.json (default: %(default)s)",
    )
    parser.add_argument(
        "--qdrant-url",
        default=os.environ.get("QDRANT_URL", "http://localhost:6333"),
        metavar="URL",
        help="Qdrant base URL (default: QDRANT_URL env var or http://localhost:6333)",
    )
    parser.add_argument(
        "--ollama-url",
        default=os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434"),
        metavar="URL",
        help="Ollama base URL (default: OLLAMA_BASE_URL env var or http://localhost:11434)",
    )
    parser.add_argument(
        "--model",
        default=os.environ.get("EMBEDDING_MODEL", "nomic-embed-text"),
        metavar="NAME",
        help="embedding model (default: EMBEDDING_MODEL env or nomic-embed-text)",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=32,
        metavar="INT",
        help="embedding batch size (default: %(default)s)",
    )
    parser.add_argument(
        "--collection",
        default=None,
        metavar="NAME",
        help="override collection name (default: derived from chunk version field)",
    )
    args = parser.parse_args()

    # Load required chunks.json
    if not args.chunks.exists():
        print(f"error: chunks file not found: {args.chunks}", file=sys.stderr)
        sys.exit(1)
    all_chunks: list[dict[str, Any]] = json.loads(
        args.chunks.read_text(encoding="utf-8")
    )

    # Load optional introspected_chunks.json
    if args.introspected.exists():
        introspected: list[dict[str, Any]] = json.loads(
            args.introspected.read_text(encoding="utf-8")
        )
        all_chunks = all_chunks + introspected
    else:
        print(
            f"notice: introspected file absent, skipping: {args.introspected}",
            file=sys.stderr,
        )

    if not all_chunks:
        print("error: no chunks to index", file=sys.stderr)
        sys.exit(1)

    collection = args.collection or _collection_name(all_chunks[0]["version"])

    with httpx.Client() as http_client:
        qdrant = QdrantClient(url=args.qdrant_url)

        print(f"probing vector size for model '{args.model}' ...", file=sys.stderr)
        vector_size = _probe_vector_size(args.model, args.ollama_url, http_client)
        print(f"vector size: {vector_size}", file=sys.stderr)

        print(f"creating collection '{collection}' ...", file=sys.stderr)
        _create_collection(qdrant, collection, vector_size)
        _create_payload_indices(qdrant, collection)

        total = len(all_chunks)
        written = 0
        skipped = 0

        for batch_start in range(0, total, args.batch_size):
            batch = all_chunks[batch_start : batch_start + args.batch_size]
            texts = [c["text"] for c in batch]

            try:
                vectors = _embed_batch(texts, args.model, args.ollama_url, http_client)
            except RuntimeError as exc:
                print(
                    f"warning: embed failed for batch at {batch_start}: {exc}",
                    file=sys.stderr,
                )
                skipped += len(batch)
                print(
                    f"indexed {written + skipped}/{total} (skipped {skipped})",
                    file=sys.stderr,
                )
                continue

            points = _build_points(batch, vectors)
            qdrant.upsert(collection_name=collection, points=points)
            written += len(points)
            print(f"indexed {written + skipped}/{total} ...", file=sys.stderr)

        print(_render_report(written, skipped, collection))
        print(
            f"Collection: {collection}  points written to: {args.qdrant_url}",
            file=sys.stderr,
        )

    if skipped > 0:
        sys.exit(1)


if __name__ == "__main__":
    main()
