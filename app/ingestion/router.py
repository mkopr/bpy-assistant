from pathlib import Path

from arq.connections import ArqRedis
from fastapi import APIRouter, Depends, HTTPException

from app.core.dependencies import get_arq
from app.ingestion.schemas import IngestionJobRequest, IngestionJobResponse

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
