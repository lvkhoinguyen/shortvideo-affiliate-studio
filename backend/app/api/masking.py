from __future__ import annotations

import asyncio
import json
from pathlib import Path

import cv2
from fastapi import APIRouter, HTTPException

from app.core.job_store import JobStore
from app.core.media_export import probe_video
from app.models.masking import (
    MaskDetectRequest,
    MaskDetectResponse,
    MaskRegion,
    MaskRegionsUpdateRequest,
    MaskRenderRequest,
    MaskRenderResponse,
    Stage3StateResponse,
)
from app.services.stage3_masking.ocr_detector import detect_mask_regions, sample_video_frames
from app.services.stage3_masking.subtitle_burner import list_available_subtitle_languages
from app.services.stage3_masking.video_masker import render_masked_master_ex, save_regions_manifest

router = APIRouter(prefix="/api/masking", tags=["masking"])


@router.get("/{job_id}/state", response_model=Stage3StateResponse)
async def get_stage3_state(job_id: str) -> Stage3StateResponse:
    store = JobStore()
    job = store.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"Không tìm thấy job {job_id}.")
    job_dir = store.get_job_dir(job_id)
    source_mp4 = job_dir / "source.mp4"
    if not source_mp4.exists():
        raise HTTPException(status_code=404, detail="Không tìm thấy source.mp4.")

    meta = job.probe_meta or await asyncio.to_thread(probe_video, source_mp4)
    regions_path = job_dir / "mask_regions.json"
    preview_path = job_dir / "mask_preview_frame.jpg"

    # Ensure a preview frame exists even before OCR scan so user can draw manual boxes immediately
    if not preview_path.exists():
        try:
            frames, _, _, _ = await asyncio.to_thread(sample_video_frames, source_mp4, 0.5, 5)
            if frames:
                cv2.imwrite(str(preview_path), frames[len(frames) // 2][1], [int(cv2.IMWRITE_JPEG_QUALITY), 88])
        except Exception:
            pass

    regions: list[MaskRegion] = []
    if regions_path.exists():
        try:
            data = json.loads(regions_path.read_text(encoding="utf-8"))
            regions = [MaskRegion.model_validate(r) for r in data.get("regions", [])]
        except Exception:
            regions = []

    master_path = job_dir / "master.mp4"
    has_master = master_path.exists()
    master_meta = None
    if has_master:
        try:
            master_meta = await asyncio.to_thread(probe_video, master_path)
        except Exception:
            master_meta = None

    sub_langs = list_available_subtitle_languages(job_dir)
    return Stage3StateResponse(
        job_id=job_id,
        video_width=meta.width,
        video_height=meta.height,
        duration=meta.duration,
        has_mask_regions=regions_path.exists(),
        preview_frame_url=f"/api/jobs/{job_id}/media/mask_preview_frame.jpg" if preview_path.exists() else None,
        regions=regions,
        has_stage2_audio=(job_dir / "audio_final.wav").exists(),
        has_master=has_master,
        master_video_url=f"/api/jobs/{job_id}/media/master.mp4" if has_master else None,
        master_meta=master_meta,
        available_subtitle_languages=sub_langs,
        has_subtitles=len(sub_langs) > 0,
    )


@router.post("/{job_id}/detect", response_model=MaskDetectResponse)
async def post_detect_masks(job_id: str, req: MaskDetectRequest) -> MaskDetectResponse:
    store = JobStore()
    job = store.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"Không tìm thấy job {job_id}.")
    job_dir = store.get_job_dir(job_id)

    try:
        res = await asyncio.to_thread(
            detect_mask_regions,
            job_id,
            job_dir,
            force_redetect=req.force_redetect,
            sample_fps=req.sample_fps,
            padding_px=req.padding_px,
            min_confidence=req.min_confidence,
        )
        job.artifacts["mask_regions"] = "mask_regions.json"
        job.artifacts["mask_preview"] = "mask_preview_frame.jpg"
        store.save_job(job)
        return res
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Quét OCR tìm chữ/logo thất bại: {exc}") from exc


@router.put("/{job_id}/regions", response_model=list[MaskRegion])
async def put_mask_regions(job_id: str, req: MaskRegionsUpdateRequest) -> list[MaskRegion]:
    store = JobStore()
    job = store.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"Không tìm thấy job {job_id}.")
    job_dir = store.get_job_dir(job_id)
    source_mp4 = job_dir / "source.mp4"
    meta = job.probe_meta or await asyncio.to_thread(probe_video, source_mp4)
    normalized = save_regions_manifest(
        job_dir / "mask_regions.json",
        job_id,
        meta.width,
        meta.height,
        meta.duration,
        req.regions,
    )
    job.artifacts["mask_regions"] = "mask_regions.json"
    store.save_job(job)
    return normalized


@router.post("/{job_id}/render", response_model=MaskRenderResponse)
async def post_render_master(job_id: str, req: MaskRenderRequest) -> MaskRenderResponse:
    store = JobStore()
    job = store.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"Không tìm thấy job {job_id}.")
    job_dir = store.get_job_dir(job_id)
    source_mp4 = job_dir / "source.mp4"
    if not source_mp4.exists():
        raise HTTPException(status_code=404, detail="Không tìm thấy source.mp4.")

    meta = job.probe_meta or await asyncio.to_thread(probe_video, source_mp4)
    regions = req.regions
    if req.default_method is not None:
        regions = [r.model_copy(update={"method": req.default_method}) for r in regions]

    normalized = save_regions_manifest(
        job_dir / "mask_regions.json",
        job_id,
        meta.width,
        meta.height,
        meta.duration,
        regions,
    )

    try:
        _, master_meta, applied, audio_source, subtitle_burned, overlays_applied = await asyncio.to_thread(
            render_masked_master_ex,
            job_dir,
            normalized,
            use_stage2_audio=req.use_stage2_audio,
            subtitle=req.subtitle,
            overlay=req.overlay,
            smart_crop_edge_watermarks=req.smart_crop_edge_watermarks,
        )
        job.status = "master_ready"
        job.current_stage = "stage3_done"
        job.artifacts["mask_regions"] = "mask_regions.json"
        job.artifacts["master"] = "master.mp4"
        if subtitle_burned:
            job.artifacts["master_subtitles"] = "master_subtitles.ass"
        store.save_job(job)

        return MaskRenderResponse(
            job_id=job_id,
            job=job,
            master_video_url=f"/api/jobs/{job_id}/media/master.mp4",
            probe_meta=master_meta,
            regions_applied=applied,
            audio_source=audio_source,
            subtitle_burned=subtitle_burned,
            overlays_applied=overlays_applied,
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Xuất bản Master thất bại: {exc}") from exc
