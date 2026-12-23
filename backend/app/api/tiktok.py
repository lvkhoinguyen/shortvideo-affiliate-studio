from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException, Query

from app.core.job_store import JobStore
from app.models.tiktok import (
    TikTokAccountStatusResponse,
    TikTokOpenStudioRequest,
    TikTokOpenStudioResponse,
    TikTokPublishRequest,
    TikTokPublishTaskRecord,
    TikTokVideoPreflight,
)
from app.services.tiktok_publisher import (
    get_publish_task,
    get_tiktok_status,
    logout_tiktok,
    open_tiktok_studio_with_file,
    start_tiktok_login,
    start_tiktok_publish,
    validate_video_for_tiktok,
)

router = APIRouter(prefix="/api/tiktok", tags=["tiktok"])


@router.get("/status", response_model=TikTokAccountStatusResponse)
async def tiktok_status() -> TikTokAccountStatusResponse:
    return await asyncio.to_thread(get_tiktok_status)


@router.post("/login", response_model=TikTokAccountStatusResponse)
async def tiktok_login() -> TikTokAccountStatusResponse:
    return await asyncio.to_thread(start_tiktok_login)


@router.post("/logout", response_model=TikTokAccountStatusResponse)
async def tiktok_logout() -> TikTokAccountStatusResponse:
    return await asyncio.to_thread(logout_tiktok)


@router.get("/preflight", response_model=TikTokVideoPreflight)
async def tiktok_preflight(
    job_id: str = Query(..., min_length=1),
    relative_path: str = Query(..., min_length=1),
) -> TikTokVideoPreflight:
    store = JobStore()
    try:
        file_path = store.get_artifact_path(job_id, relative_path)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not file_path.exists() or not file_path.is_file():
        raise HTTPException(status_code=404, detail=f"Không tìm thấy file video: {relative_path}")
    return await asyncio.to_thread(validate_video_for_tiktok, file_path)


@router.post("/publish", response_model=TikTokPublishTaskRecord)
async def tiktok_publish(req: TikTokPublishRequest) -> TikTokPublishTaskRecord:
    try:
        return await asyncio.to_thread(start_tiktok_publish, req)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Không thể khởi chạy đăng TikTok: {exc}") from exc


@router.get("/publish/{publish_id}", response_model=TikTokPublishTaskRecord)
async def tiktok_publish_detail(publish_id: str) -> TikTokPublishTaskRecord:
    task = await asyncio.to_thread(get_publish_task, publish_id)
    if not task:
        raise HTTPException(status_code=404, detail=f"Không tìm thấy tác vụ đăng TikTok: {publish_id}")
    return task


@router.post("/open-studio", response_model=TikTokOpenStudioResponse)
async def tiktok_open_studio(req: TikTokOpenStudioRequest) -> TikTokOpenStudioResponse:
    try:
        return await asyncio.to_thread(open_tiktok_studio_with_file, req.job_id, req.relative_path)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Không thể mở TikTok Studio: {exc}") from exc
