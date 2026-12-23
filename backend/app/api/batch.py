from __future__ import annotations

from fastapi import APIRouter, HTTPException

from app.models.batch import BatchRunRecord, BatchStartRequest
from app.services.batch_runner import (
    cancel_batch_run,
    get_batch_run,
    list_batch_runs,
    start_batch_run,
)

router = APIRouter(prefix="/api/batch", tags=["batch"])


@router.post("/start", response_model=BatchRunRecord)
async def post_start_batch(req: BatchStartRequest) -> BatchRunRecord:
    return start_batch_run(req)


@router.get("", response_model=list[BatchRunRecord])
async def get_batches() -> list[BatchRunRecord]:
    return list_batch_runs()


@router.get("/{batch_id}", response_model=BatchRunRecord)
async def get_batch_status(batch_id: str) -> BatchRunRecord:
    run = get_batch_run(batch_id)
    if not run:
        raise HTTPException(status_code=404, detail=f"Không tìm thấy batch {batch_id}.")
    return run


@router.post("/{batch_id}/cancel", response_model=BatchRunRecord)
async def post_cancel_batch(batch_id: str) -> BatchRunRecord:
    run = cancel_batch_run(batch_id)
    if not run:
        raise HTTPException(status_code=404, detail=f"Không tìm thấy batch {batch_id}.")
    return run
