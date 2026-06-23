"""Integration tests for the health-check endpoint. Tests added in US-05."""

from starlette.testclient import TestClient


def test_health_returns_200_with_status_and_version(client: TestClient) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert "version" in body
    assert body["version"] != "unknown"
    assert isinstance(body["version"], str)
