"""Integration tests for POST /api/v1/search — error paths only, no indexed data."""

from starlette.testclient import TestClient


def test_search_missing_collection_returns_404(client: TestClient) -> None:
    response = client.post(
        "/api/v1/search",
        json={"query": "bpy.types.Object", "version": "9.9.9-nonexistent", "limit": 5},
    )
    assert response.status_code == 404


def test_search_request_schema_validation(client: TestClient) -> None:
    response = client.post("/api/v1/search", json={})
    assert response.status_code == 422
