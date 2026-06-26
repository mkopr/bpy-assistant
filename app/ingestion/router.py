from __future__ import annotations

from collections.abc import Awaitable
from pathlib import Path
from typing import Any, cast

from arq.connections import ArqRedis
from arq.jobs import Job, JobStatus
from fastapi import APIRouter, Depends, HTTPException

from app.core.dependencies import get_arq
from app.ingestion.schemas import (
    IngestionJobRequest,
    IngestionJobResponse,
    JobStatusResponse,
)

router = APIRouter()


@router.post("/ingestion/jobs", status_code=202, response_model=IngestionJobResponse)
async def submit_ingestion_job(
    body: IngestionJobRequest,
    arq: ArqRedis = Depends(get_arq),
) -> IngestionJobResponse:
    for path in body.paths:
        if not Path(path).exists():
            raise HTTPException(status_code=400, detail=f"Path not found: {path}")
    job = await arq.enqueue_job("ingest_documents", body.paths, body.collection)
    if job is None:
        raise HTTPException(status_code=500, detail="Failed to enqueue job")
    return IngestionJobResponse(job_id=job.job_id, enqueued=len(body.paths))


@router.get("/ingestion/jobs/{job_id}", response_model=JobStatusResponse)
async def get_job_status(
    job_id: str,
    arq: ArqRedis = Depends(get_arq),
) -> JobStatusResponse:
    """Return the current lifecycle state of an ingestion job.

    Reads live arq Redis state and the per-job progress hash for running jobs.
    """
    job = Job(job_id, arq)
    status = await job.status()

    if status is JobStatus.not_found:
        raise HTTPException(status_code=404, detail=f"Job not found: {job_id}")

    if status in (JobStatus.queued, JobStatus.deferred):
        return JobStatusResponse(job_id=job_id, status="queued", processed=0)

    if status is JobStatus.in_progress:
        raw: dict[bytes, bytes] = await cast(
            Awaitable[dict[bytes, bytes]],
            arq.hgetall(f"arq:job_progress:{job_id}"),
        )
        processed = int(raw.get(b"processed", b"0").decode())
        total = int(raw.get(b"total", b"0").decode())
        return JobStatusResponse(
            job_id=job_id, status="running", processed=processed, total=total
        )

    # JobStatus.complete covers both success and failure at the arq level
    result_info = await job.result_info()
    if result_info is None:
        raise HTTPException(status_code=404, detail=f"Job result not found: {job_id}")

    if result_info.success:
        result_dict: dict[str, Any] = (
            result_info.result if isinstance(result_info.result, dict) else {}
        )
        chunks_indexed = int(result_dict.get("processed", 0))
        return JobStatusResponse(
            job_id=job_id, status="complete", chunks_indexed=chunks_indexed
        )

    error = (
        str(result_info.result) if result_info.result is not None else "Unknown error"
    )
    return JobStatusResponse(job_id=job_id, status="failed", error=error)
