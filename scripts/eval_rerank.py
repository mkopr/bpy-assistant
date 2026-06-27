from __future__ import annotations

import argparse
import sys

import httpx

from scripts.inventory import BLENDER_VERSION

QUERIES = [
    "bpy.types.Object",
    "how to create a mesh in blender",
    "bpy.ops.object.add location",
    "mathutils.Vector cross product",
    "armature bones animation",
]


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Compare pre- and post-rerank top-5 results for fixed queries."
    )
    parser.add_argument("--base-url", default="http://localhost:8000")
    parser.add_argument("--version", default=BLENDER_VERSION)
    args = parser.parse_args()

    base_url: str = args.base_url
    version: str = args.version
    limit = 10
    any_reordering = False

    with httpx.Client(base_url=base_url, timeout=30.0) as client:
        for query in QUERIES:
            print(f"\n{'=' * 60}")
            print(f"Query: {query}")
            print("=" * 60)

            pre_resp = client.post(
                "/api/v1/search",
                json={
                    "query": query,
                    "version": version,
                    "limit": limit,
                    "rerank": False,
                },
            )
            pre_resp.raise_for_status()
            pre_data = pre_resp.json()

            post_resp = client.post(
                "/api/v1/search",
                json={
                    "query": query,
                    "version": version,
                    "limit": limit,
                    "rerank": True,
                },
            )
            post_resp.raise_for_status()
            post_data = post_resp.json()

            pre_results = pre_data["results"][:5]
            post_results = post_data["results"][:5]
            rerank_latency_ms = post_data.get("rerank_latency_ms")

            print("\nPre-rank top-5:")
            for i, r in enumerate(pre_results):
                print(
                    f"  {i + 1}. [{r['chunk_id']}] {r['symbol_name']}"
                    f"  score={r['score']:.4f}  sources={r['sources']}"
                )

            print("\nPost-rank top-5:")
            for i, r in enumerate(post_results):
                print(
                    f"  {i + 1}. [{r['chunk_id']}] {r['symbol_name']}"
                    f"  score={r['score']:.4f}  sources={r['sources']}"
                )
            if rerank_latency_ms is not None:
                print(f"\nrerank_latency_ms: {rerank_latency_ms:.3f}")
            else:
                print("\nrerank_latency_ms: N/A")

            pre_ids = [r["chunk_id"] for r in pre_results]
            post_ids = [r["chunk_id"] for r in post_results]

            for pre_pos, chunk_id in enumerate(pre_ids):
                if chunk_id in post_ids:
                    post_pos = post_ids.index(chunk_id)
                    delta = abs(pre_pos - post_pos)
                    if delta >= 1:
                        any_reordering = True
                    if delta >= 2:
                        print(
                            f"  >> {chunk_id} moved from pre-rank #{pre_pos + 1}"
                            f" to post-rank #{post_pos + 1} (delta={delta})"
                        )

    print("\n" + "=" * 60)
    if not any_reordering:
        print(
            "ERROR: no reordering detected across any query — re-ranking may be broken."
        )
        sys.exit(1)
    print("OK: at least one query showed position change >= 1 after re-ranking.")


if __name__ == "__main__":
    main()
