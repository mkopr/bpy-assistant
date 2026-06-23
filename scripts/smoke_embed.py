"""Smoke-test the Ollama embedding endpoint.

Sends a fixed bpy probe string and prints the model name, dimensions, and sample values.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request

PROBE = "bpy.ops.mesh.primitive_cube_add(size=2)"


def _read_env() -> tuple[str, str]:
    base_url = os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434").rstrip("/")
    model = os.environ.get("EMBEDDING_MODEL", "nomic-embed-text")
    return base_url, model


def _post_embed(base_url: str, model: str) -> list[list[float]]:
    payload = json.dumps({"model": model, "input": PROBE}).encode()
    req = urllib.request.Request(
        f"{base_url}/api/embed",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            body: dict[str, object] = json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            msg = json.loads(raw).get("error", raw.decode(errors="replace"))
        except Exception:
            msg = raw.decode(errors="replace")
        print(f"HTTP error for model '{model}': {msg}", file=sys.stderr)
        sys.exit(1)
    except urllib.error.URLError as exc:
        print(f"cannot reach Ollama at {base_url}: {exc.reason}", file=sys.stderr)
        sys.exit(1)

    if "error" in body:
        print(f"Ollama error for model '{model}': {body['error']}", file=sys.stderr)
        sys.exit(1)

    return body.get("embeddings", [])  # type: ignore[return-value]


def main() -> None:
    base_url, model = _read_env()
    embeddings = _post_embed(base_url, model)

    if not embeddings or not embeddings[0]:
        print(f"empty vector returned for model '{model}'", file=sys.stderr)
        sys.exit(1)

    vec = embeddings[0]
    sample = ", ".join(f"{v:.4f}" for v in vec[:5])
    print(f"model      : {model}")
    print(f"dimensions : {len(vec)}")
    print(f"values[0:5]: [{sample}]")


if __name__ == "__main__":
    main()
