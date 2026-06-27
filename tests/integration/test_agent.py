"""Integration tests for POST /api/v1/ask — error paths and SSE path."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

from starlette.testclient import TestClient

from scripts.inventory import BLENDER_VERSION


def test_ask_missing_collection_returns_404(client: TestClient) -> None:
    response = client.post(
        "/api/v1/ask",
        json={"query": "bpy.types.Object", "version": "0.0.0", "limit": 5},
    )
    assert response.status_code == 404


def test_ask_request_schema_rejects_missing_version(client: TestClient) -> None:
    response = client.post("/api/v1/ask", json={"query": "test"})
    assert response.status_code == 422


def test_ask_streams_correct_content_type_header(client: TestClient) -> None:
    with patch(
        "app.agent.router.prepare_generation",
        new_callable=AsyncMock,
        return_value=(False, "", []),
    ):
        response = client.post(
            "/api/v1/ask",
            json={"query": "test", "version": BLENDER_VERSION, "limit": 5},
        )
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")


def test_ask_not_found_path_emits_not_found_event(client: TestClient) -> None:
    with patch(
        "app.agent.router.prepare_generation",
        new_callable=AsyncMock,
        return_value=(False, "", []),
    ):
        response = client.post(
            "/api/v1/ask",
            json={"query": "test", "version": BLENDER_VERSION, "limit": 5},
        )
    assert "not_found" in response.text
    assert "event: not_found" in response.text


def test_ask_streams_no_cache_control_header(client: TestClient) -> None:
    with patch(
        "app.agent.router.prepare_generation",
        new_callable=AsyncMock,
        return_value=(False, "", []),
    ):
        response = client.post(
            "/api/v1/ask",
            json={"query": "test", "version": BLENDER_VERSION, "limit": 5},
        )
    assert "cache-control" in response.headers
    assert response.headers["cache-control"] == "no-cache"
