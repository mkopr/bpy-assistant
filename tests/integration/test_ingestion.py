"""Integration tests for ingestion job submission and status endpoints."""

from collections.abc import Generator
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from arq.jobs import JobResult, JobStatus
from starlette.testclient import TestClient

from app.main import app
from scripts.inventory import BLENDER_VERSION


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


def _make_job_mock(
    status_value: JobStatus, result_info_value: JobResult | None = None
) -> AsyncMock:
    job = AsyncMock()
    job.status = AsyncMock(return_value=status_value)
    job.result_info = AsyncMock(return_value=result_info_value)
    return job


def _make_job_result(*, success: bool, result: object) -> JobResult:
    now = datetime.now(tz=UTC)
    return JobResult(
        function="ingest_documents",
        args=(),
        kwargs={},
        job_try=1,
        enqueue_time=now,
        score=None,
        job_id="some-id",
        success=success,
        result=result,
        start_time=now,
        finish_time=now,
        queue_name="arq:queue",
    )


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


def test_get_job_status_not_found(client: TestClient) -> None:
    with patch("app.ingestion.router.Job") as MockJob:
        MockJob.return_value = _make_job_mock(JobStatus.not_found)
        response = client.get("/api/v1/ingestion/jobs/nonexistent-abc")
    assert response.status_code == 404
    assert "detail" in response.json()


def test_get_job_status_queued(client: TestClient) -> None:
    with patch("app.ingestion.router.Job") as MockJob:
        MockJob.return_value = _make_job_mock(JobStatus.queued)
        response = client.get("/api/v1/ingestion/jobs/some-job-id")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "queued"
    assert body["processed"] == 0
    assert body["chunks_indexed"] is None
    assert body["error"] is None


def test_get_job_status_running(client: TestClient) -> None:
    pool = MagicMock()
    pool.close = AsyncMock()
    pool.hgetall = AsyncMock(return_value={b"processed": b"7", b"total": b"20"})
    with patch("app.main.create_pool", new_callable=AsyncMock, return_value=pool):
        with TestClient(app) as c:
            with patch("app.ingestion.router.Job") as MockJob:
                MockJob.return_value = _make_job_mock(JobStatus.in_progress)
                response = c.get("/api/v1/ingestion/jobs/running-job-id")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "running"
    assert body["processed"] == 7
    assert body["total"] == 20
    assert body["chunks_indexed"] is None


def test_get_job_status_complete(client: TestClient) -> None:
    job_result = _make_job_result(
        success=True, result={"processed": 55, "collection": f"bpy-{BLENDER_VERSION}"}
    )
    with patch("app.ingestion.router.Job") as MockJob:
        MockJob.return_value = _make_job_mock(JobStatus.complete, job_result)
        response = client.get("/api/v1/ingestion/jobs/done-job-id")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "complete"
    assert body["chunks_indexed"] == 55
    assert body["error"] is None


def test_get_job_status_failed(client: TestClient) -> None:
    job_result = _make_job_result(
        success=False, result=RuntimeError("embedding returned empty vector")
    )
    with patch("app.ingestion.router.Job") as MockJob:
        MockJob.return_value = _make_job_mock(JobStatus.complete, job_result)
        response = client.get("/api/v1/ingestion/jobs/failed-job-id")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "failed"
    assert isinstance(body["error"], str)
    assert len(body["error"]) > 0
    assert body["chunks_indexed"] is None


def test_get_job_status_result_info_none_returns_404(client: TestClient) -> None:
    with patch("app.ingestion.router.Job") as MockJob:
        MockJob.return_value = _make_job_mock(
            JobStatus.complete, result_info_value=None
        )
        response = client.get("/api/v1/ingestion/jobs/expired-job-id")
    assert response.status_code == 404
    assert "detail" in response.json()


def test_get_job_status_deferred_returns_queued(client: TestClient) -> None:
    with patch("app.ingestion.router.Job") as MockJob:
        MockJob.return_value = _make_job_mock(JobStatus.deferred)
        response = client.get("/api/v1/ingestion/jobs/deferred-job-id")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "queued"
    assert body["processed"] == 0
