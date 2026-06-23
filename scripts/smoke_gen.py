"""Smoke-test the Ollama generation endpoint and print the response."""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request

PROMPT = "Write a one-line bpy snippet to add a UV sphere to the scene."


def _read_env() -> tuple[str, str]:
    base_url = os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434").rstrip("/")
    model = os.environ.get("GENERATION_MODEL", "qwen2.5-coder:7b")
    return base_url, model


def _post_generate(base_url: str, model: str) -> tuple[str, str]:
    payload = json.dumps(
        {
            "model": model,
            "prompt": PROMPT,
            "stream": False,
            "options": {"num_ctx": 8192},
        }
    ).encode()
    req = urllib.request.Request(
        f"{base_url}/api/generate",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            body: dict[str, object] = json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            msg = json.loads(raw).get("error", raw.decode(errors="replace"))
        except Exception:
            msg = raw.decode(errors="replace")
        print(f"Ollama error for model '{model}': {msg}", file=sys.stderr)
        sys.exit(1)
    except urllib.error.URLError as exc:
        print(f"cannot reach Ollama at {base_url}: {exc.reason}", file=sys.stderr)
        sys.exit(1)

    if "error" in body:
        print(f"Ollama error for model '{model}': {body['error']}", file=sys.stderr)
        sys.exit(1)

    return str(body["model"]), str(body["response"])


def main() -> None:
    base_url, model = _read_env()
    returned_model, response = _post_generate(base_url, model)

    if not response:
        print(f"empty response from model '{model}'", file=sys.stderr)
        sys.exit(1)

    print(f"model    : {returned_model}")
    print(f"response : {response[:200]}")


if __name__ == "__main__":
    main()
