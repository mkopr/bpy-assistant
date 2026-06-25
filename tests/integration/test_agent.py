"""Integration tests for POST /api/v1/ask — error paths only, no indexed data."""

from starlette.testclient import TestClient


def test_ask_missing_collection_returns_404(client: TestClient) -> None:
    response = client.post(
        "/api/v1/ask",
        json={"query": "bpy.types.Object", "version": "0.0.0", "limit": 5},
    )
    assert response.status_code == 404


def test_ask_request_schema_rejects_missing_version(client: TestClient) -> None:
    response = client.post("/api/v1/ask", json={"query": "test"})
    assert response.status_code == 422
