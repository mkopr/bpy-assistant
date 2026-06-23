#!/usr/bin/env bash
set -euo pipefail

# Snapshot caller-supplied values before sourcing .env so they take precedence.
_caller_ollama_url="${OLLAMA_BASE_URL:-}"
_caller_embed="${EMBEDDING_MODEL:-}"
_caller_gen="${GENERATION_MODEL:-}"

if [[ -f .env ]]; then
  # shellcheck source=/dev/null
  source .env
fi

OLLAMA_BASE_URL="${_caller_ollama_url:-${OLLAMA_BASE_URL:-http://localhost:11434}}"
EMBEDDING_MODEL="${_caller_embed:-${EMBEDDING_MODEL:-nomic-embed-text}}"
GENERATION_MODEL="${_caller_gen:-${GENERATION_MODEL:-qwen2.5-coder:7b}}"

pull_model() {
  local model="$1"
  printf "Pulling %s ... " "$model"

  local response
  if ! response=$(curl --fail --silent --show-error \
      -X POST "${OLLAMA_BASE_URL}/api/pull" \
      -H "Content-Type: application/json" \
      -d "{\"name\": \"${model}\"}" 2>&1); then
    echo "ERROR: curl failed (is Ollama running at ${OLLAMA_BASE_URL}?)" >&2
    echo "$response" >&2
    exit 1
  fi

  if echo "$response" | grep -q '"error"'; then
    echo "ERROR:" >&2
    echo "$response" | grep '"error"' >&2
    exit 1
  fi

  if ! echo "$response" | tail -1 | grep -q '"status":"success"'; then
    echo "ERROR: unexpected final status:" >&2
    echo "$response" | tail -1 >&2
    exit 1
  fi

  echo "ready"
}

pull_model "$EMBEDDING_MODEL"
pull_model "$GENERATION_MODEL"

echo ""
echo "Models registered in Ollama:"
curl --fail --silent --show-error "${OLLAMA_BASE_URL}/api/tags" \
  | grep -o '"name":"[^"]*"' \
  | sed 's/"name":"//;s/"//'
