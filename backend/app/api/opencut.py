from __future__ import annotations

import asyncio
from pathlib import Path

from fastapi import APIRouter, File, HTTPException, UploadFile

from app.core.job_store import JobStore
from app.core.media_export import probe_video
from app.models.opencut import (
    OpenCutHealthResponse,
    OpenCutLaunchRequest,
    OpenCutLaunchResponse,
    Stage4FinalizeRequest,
    Stage4FinalizeResponse,
    Stage4ImportPathRequest,
    Stage4StateResponse,
)
from app.services.stage4_opencut.opencut_bridge import (
    check_opencut_health,
    import_opencut_export,
    launch_in_opencut,
)

router = APIRouter(prefix="/api/opencut", tags=["opencut"])


@router.get("/health", response_model=OpenCutHealthResponse)
async def get_opencut_health() -> OpenCutHealthResponse:
    return await check_opencut_health()


@router.get("/{job_id}/state", response_model=Stage4StateResponse)
async def get_stage4_state(job_id: str) -> Stage4StateResponse:
    store = JobStore()
    job = store.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"Không tìm thấy job {job_id}.")
    job_dir = store.get_job_dir(job_id)

    master_path = job_dir / "master.mp4"
    has_master = master_path.exists()
    master_meta = None
    if has_master:
        try:
            master_meta = await asyncio.to_thread(probe_video, master_path)
        except Exception:
            master_meta = None

    export_path = job_dir / "opencut_export.mp4"
    has_export = export_path.exists()
    export_meta = None
    if has_export:
        try:
            export_meta = await asyncio.to_thread(probe_video, export_path)
        except Exception:
            export_meta = None

    active_input = job.artifacts.get("stage5_input")
    if not active_input:
        if has_export:
            active_input = "opencut_export.mp4"
        elif has_master:
            active_input = "master.mp4"

    health = await check_opencut_health()
    return Stage4StateResponse(
        job_id=job_id,
        has_master=has_master,
        master_video_url=f"/api/jobs/{job_id}/media/master.mp4" if has_master else None,
        master_meta=master_meta,
        has_opencut_export=has_export,
        opencut_export_url=f"/api/jobs/{job_id}/media/opencut_export.mp4" if has_export else None,
        opencut_export_meta=export_meta,
        active_stage5_input=active_input,
        active_stage5_url=f"/api/jobs/{job_id}/media/{active_input}" if active_input else None,
        opencut_health=health,
    )


@router.post("/{job_id}/launch", response_model=OpenCutLaunchResponse)
async def post_launch_opencut(job_id: str, req: OpenCutLaunchRequest) -> OpenCutLaunchResponse:
    store = JobStore()
    job = store.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"Không tìm thấy job {job_id}.")
    job_dir = store.get_job_dir(job_id)

    try:
        res = await launch_in_opencut(
            job_dir,
            auto_start=req.auto_start,
            source_artifact=req.source_artifact,
        )
        if res.sidecar_created:
            job.artifacts["opencut_sidecar"] = "opencut_sidecar.mp4"
            store.save_job(job)
        return res
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Lỗi kết nối OpenCut: {exc}") from exc


@router.post("/{job_id}/finalize", response_model=Stage4FinalizeResponse)
async def post_finalize_stage4(job_id: str, req: Stage4FinalizeRequest) -> Stage4FinalizeResponse:
    store = JobStore()
    job = store.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"Không tìm thấy job {job_id}.")
    job_dir = store.get_job_dir(job_id)

    chosen = "opencut_export.mp4" if req.source == "opencut_export" else "master.mp4"
    target = job_dir / chosen
    if not target.exists():
        # Graceful fallback if user skipped Stage 3 and wants to proceed with dubbed/source
        for fallback in ("master.mp4", "dubbed.mp4", "source.mp4"):
            cand = job_dir / fallback
            if cand.exists():
                chosen = fallback
                target = cand
                break
        else:
            raise HTTPException(status_code=404, detail=f"Không tìm thấy {chosen} trong job.")

    meta = await asyncio.to_thread(probe_video, target)
    job.artifacts["stage5_input"] = chosen
    job.current_stage = "stage4_done"
    job.status = "ready_for_stage5"
    store.save_job(job)

    return Stage4FinalizeResponse(
        job_id=job_id,
        job=job,
        stage5_input=chosen,
        stage5_video_url=f"/api/jobs/{job_id}/media/{chosen}",
        probe_meta=meta,
    )


@router.post("/{job_id}/import-upload", response_model=Stage4FinalizeResponse)
async def post_import_opencut_upload(job_id: str, file: UploadFile = File(...)) -> Stage4FinalizeResponse:
    store = JobStore()
    job = store.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"Không tìm thấy job {job_id}.")
    job_dir = store.get_job_dir(job_id)

    suffix = Path(file.filename or "export.mp4").suffix or ".mp4"
    tmp_raw = job_dir / f"_opencut_upload_raw{suffix}"
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="File tải lên trống.")
    tmp_raw.write_bytes(content)

    try:
        _, meta = await asyncio.to_thread(import_opencut_export, job_dir, tmp_raw)
        job.artifacts["opencut_export"] = "opencut_export.mp4"
        job.artifacts["stage5_input"] = "opencut_export.mp4"
        job.current_stage = "stage4_done"
        job.status = "ready_for_stage5"
        store.save_job(job)
        return Stage4FinalizeResponse(
            job_id=job_id,
            job=job,
            stage5_input="opencut_export.mp4",
            stage5_video_url=f"/api/jobs/{job_id}/media/opencut_export.mp4",
            probe_meta=meta,
        )
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"File export không hợp lệ: {exc}") from exc
    finally:
        tmp_raw.unlink(missing_ok=True)


@router.post("/{job_id}/import-path", response_model=Stage4FinalizeResponse)
async def post_import_opencut_path(job_id: str, req: Stage4ImportPathRequest) -> Stage4FinalizeResponse:
    store = JobStore()
    job = store.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"Không tìm thấy job {job_id}.")
    job_dir = store.get_job_dir(job_id)

    raw_path = Path(req.file_path.strip().strip('"'))
    try:
        _, meta = await asyncio.to_thread(import_opencut_export, job_dir, raw_path)
        job.artifacts["opencut_export"] = "opencut_export.mp4"
        job.artifacts["stage5_input"] = "opencut_export.mp4"
        job.current_stage = "stage4_done"
        job.status = "ready_for_stage5"
        store.save_job(job)
        return Stage4FinalizeResponse(
            job_id=job_id,
            job=job,
            stage5_input="opencut_export.mp4",
            stage5_video_url=f"/api/jobs/{job_id}/media/opencut_export.mp4",
            probe_meta=meta,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"Không thể nạp file export từ đường dẫn: {exc}") from exc
