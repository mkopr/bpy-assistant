"""Integration tests for POST /api/v1/ingestion/jobs."""

from collections.abc import Generator
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from starlette.testclient import TestClient

from app.main import app


@pytest.fixture
def client_with_arq() -> Generator[tuple[TestClient, MagicMock]]:
    pool = MagicMock()
    pool.close = AsyncMock()
    job_mock = MagicMock()
    job_mock.job_id = "test-job-id-abc123"
    pool.enqueue_job = AsyncMock(return_value=job_mock)
    with patch("app.main.create_pool", new_callable=AsyncMock, return_value=pool):
        with TestClient(app) as c:
            yield c, pool


def test_submit_job_happy_path(
    client_with_arq: tuple[TestClient, MagicMock], tmp_path: Path
) -> None:
    client, pool = client_with_arq
    doc = tmp_path / "doc.txt"
    doc.write_text("content")
    response = client.post(
        "/api/v1/ingestion/jobs",
        json={"paths": [str(doc)], "collection": "test-col"},
    )
    assert response.status_code == 202
    data = response.json()
    assert isinstance(data["job_id"], str)
    assert data["enqueued"] == 1
    pool.enqueue_job.assert_called_once()


def test_submit_job_empty_list_returns_422(client: TestClient) -> None:
    response = client.post(
        "/api/v1/ingestion/jobs",
        json={"paths": [], "collection": "test-col"},
    )
    assert response.status_code == 422
    assert "detail" in response.json()


def test_submit_job_nonexistent_path_returns_400(client: TestClient) -> None:
    response = client.post(
        "/api/v1/ingestion/jobs",
        json={"paths": ["/nonexistent/file.txt"], "collection": "test-col"},
    )
    assert response.status_code == 400
    assert "detail" in response.json()
