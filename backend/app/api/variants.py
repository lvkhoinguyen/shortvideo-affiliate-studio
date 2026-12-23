from __future__ import annotations

import asyncio
import io
import json
import zipfile
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, StreamingResponse

from app.core.job_store import JobStore
from app.core.media_export import probe_video
from app.models.variants import (
    BatchDownloadRequest,
    SceneDetectionResponse,
    SceneDetectRequest,
    Stage5StateResponse,
    TikTokGoal,
    TikTokPublishKitResponse,
    VariantGenerateRequest,
    VariantGenerateResponse,
)
from app.services.stage5_variants.scene_detector import detect_video_scenes, resolve_stage5_input
from app.services.stage5_variants.storyboard_planner import plan_logical_variants
from app.services.stage5_variants.tiktok_kit import build_tiktok_publish_kit
from app.services.stage5_variants.variant_builder import (
    _resolve_default_voice,
    build_variant_videos,
    load_variants_manifest,
    save_variants_manifest,
)

router = APIRouter(prefix="/api/variants", tags=["variants"])


@router.get("/{job_id}/state", response_model=Stage5StateResponse)
async def get_stage5_state(job_id: str) -> Stage5StateResponse:
    store = JobStore()
    job = store.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"Không tìm thấy job {job_id}.")
    job_dir = store.get_job_dir(job_id)

    master_name: str | None = None
    master_meta = None
    try:
        master_path = resolve_stage5_input(job, job_dir)
        master_name = master_path.name
        master_meta = await asyncio.to_thread(probe_video, master_path)
    except FileNotFoundError:
        pass

    default_lang = "vi"
    cfg_path = job_dir / "dub_config.json"
    if cfg_path.exists():
        try:
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            default_lang = str(cfg.get("target_language") or "vi")
        except Exception:
            pass
    default_voice = _resolve_default_voice(job_dir, default_lang, "")

    scenes = []
    scenes_path = job_dir / "scenes.json"
    if scenes_path.exists():
        try:
            saved = json.loads(scenes_path.read_text(encoding="utf-8"))
            from app.models.variants import SceneShot

            scenes = [SceneShot.model_validate(s) for s in saved.get("scenes", [])]
        except Exception:
            scenes = []

    variants = load_variants_manifest(job_dir)
    # Keep only variants whose files still exist
    variants = [v for v in variants if (job_dir / "variants" / v.filename).exists()]

    return Stage5StateResponse(
        job_id=job_id,
        master_input_name=master_name,
        master_video_url=f"/api/jobs/{job_id}/media/{master_name}" if master_name else None,
        master_meta=master_meta,
        has_bgm=(job_dir / "bgm.wav").exists(),
        default_target_language=default_lang,
        default_voice_id=default_voice,
        scenes=scenes,
        variants=variants,
    )


@router.post("/{job_id}/detect-scenes", response_model=SceneDetectionResponse)
async def post_detect_scenes(job_id: str, req: SceneDetectRequest) -> SceneDetectionResponse:
    store = JobStore()
    job = store.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"Không tìm thấy job {job_id}.")
    job_dir = store.get_job_dir(job_id)

    try:
        res = await asyncio.to_thread(
            detect_video_scenes,
            job,
            job_dir,
            force_redetect=req.force_redetect,
            threshold=req.threshold,
        )
        job.artifacts["scenes"] = "scenes.json"
        store.save_job(job)
        return res
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Tách cảnh PySceneDetect thất bại: {exc}") from exc


@router.post("/{job_id}/generate", response_model=VariantGenerateResponse)
async def post_generate_variants(job_id: str, req: VariantGenerateRequest) -> VariantGenerateResponse:
    store = JobStore()
    job = store.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"Không tìm thấy job {job_id}.")
    job_dir = store.get_job_dir(job_id)

    try:
        source_video = resolve_stage5_input(job, job_dir)
        scene_res = await asyncio.to_thread(
            detect_video_scenes,
            job,
            job_dir,
            force_redetect=req.force_redetect_scenes,
        )
        original_title = str((job.source_item or {}).get("title") or "")
        plans, planner_engine = await asyncio.to_thread(
            plan_logical_variants,
            scene_res.scenes,
            req.count,
            req.target_language,
            original_title,
            tiktok_goal=req.tiktok_goal,
            product_cta_hint=req.product_cta_hint,
        )
        new_variants = await build_variant_videos(
            job=job,
            job_dir=job_dir,
            source_video=source_video,
            scenes=scene_res.scenes,
            plans=plans,
            target_language=req.target_language,
            voice_id=req.voice_id,
            rate=req.rate,
            keep_bgm=req.keep_bgm,
            bgm_volume=req.bgm_volume,
            enable_visual_variations=req.enable_visual_variations,
            enable_anti_fingerprint=req.enable_anti_fingerprint,
            tiktok_goal=req.tiktok_goal,
            product_cta_hint=req.product_cta_hint,
            append=req.append,
        )

        job.artifacts["scenes"] = "scenes.json"
        job.artifacts["variants_manifest"] = "variants/manifest.json"
        job.current_stage = "stage5_done"
        job.status = "variants_ready"
        store.save_job(job)

        all_variants = load_variants_manifest(job_dir)
        return VariantGenerateResponse(
            job_id=job_id,
            scenes_cached=scene_res.cached,
            planner_engine=planner_engine,
            generated_count=len(new_variants),
            variants=all_variants,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Nhân bản biến thể thất bại: {exc}") from exc


@router.get("/{job_id}/tiktok-kit", response_model=TikTokPublishKitResponse)
async def get_tiktok_publish_kit(
    job_id: str,
    goal: TikTokGoal = "growth_follow",
    product_cta_hint: str = "",
) -> TikTokPublishKitResponse:
    store = JobStore()
    job = store.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"Không tìm thấy job {job_id}.")
    job_dir = store.get_job_dir(job_id)
    variants = [v for v in load_variants_manifest(job_dir) if (job_dir / "variants" / v.filename).exists()]
    return build_tiktok_publish_kit(
        job,
        job_dir,
        variants,
        tiktok_goal=goal,
        product_cta_hint=product_cta_hint,
    )


@router.post("/{job_id}/download-batch")
async def post_download_batch(job_id: str, req: BatchDownloadRequest):
    store = JobStore()
    job = store.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"Không tìm thấy job {job_id}.")
    if not req.variant_ids:
        raise HTTPException(status_code=400, detail="Vui lòng chọn ít nhất 1 biến thể để tải.")

    job_dir = store.get_job_dir(job_id)
    variants = load_variants_manifest(job_dir)
    by_id = {v.variant_id: v for v in variants}

    selected = []
    for vid in req.variant_ids:
        item = by_id.get(vid)
        if not item:
            raise HTTPException(status_code=404, detail=f"Không tìm thấy biến thể {vid}.")
        file_path = job_dir / "variants" / item.filename
        if not file_path.exists():
            raise HTTPException(status_code=404, detail=f"Thiếu file {item.filename}.")
        selected.append((item, file_path))

    if len(selected) == 1 and not req.as_zip:
        item, file_path = selected[0]
        return FileResponse(
            path=str(file_path),
            media_type="video/mp4",
            filename=f"{job_id}_{item.filename}",
        )

    buf = io.BytesIO()
    summary_rows = []
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for item, file_path in selected:
            zf.write(file_path, arcname=f"{job_id}_{item.filename}")
            summary_rows.append(
                {
                    "variant_id": item.variant_id,
                    "filename": f"{job_id}_{item.filename}",
                    "strategy": item.strategy,
                    "title": item.title,
                    "scene_order": item.scene_order,
                    "script_segments": [s.model_dump() for s in item.script_segments],
                }
            )
        zf.writestr(
            "scripts_summary.json",
            json.dumps(summary_rows, ensure_ascii=False, indent=2),
        )
        kit = build_tiktok_publish_kit(job, job_dir, [item for item, _ in selected])
        zf.writestr(
            "tiktok_publish_kit.json",
            kit.model_dump_json(indent=2),
        )
        caption_lines = [
            f"=== TIKTOK PUBLISH KIT · {kit.topic} ===",
            f"Originality Score: {kit.originality_score}/100 ({kit.originality_level})",
            "",
            "--- CAPTION CHÍNH ---",
            kit.caption,
            "",
            "--- BÌNH LUẬN GHIM ---",
            kit.pinned_comment,
            "",
            "--- CAPTION TỪNG BIẾN THỂ ---",
        ]
        for vid_k, v_cap in kit.variant_captions.items():
            caption_lines.extend([f"\n[{vid_k}]", v_cap])
        zf.writestr("tiktok_captions.txt", "\n".join(caption_lines).strip() + "\n")
    buf.seek(0)

    return StreamingResponse(
        buf,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{job_id}_variants.zip"'},
    )


@router.delete("/{job_id}/{variant_id}")
async def delete_variant(job_id: str, variant_id: str) -> dict[str, bool]:
    store = JobStore()
    job = store.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"Không tìm thấy job {job_id}.")
    job_dir = store.get_job_dir(job_id)
    variants = load_variants_manifest(job_dir)
    remaining = []
    removed = False
    for v in variants:
        if v.variant_id == variant_id:
            (job_dir / "variants" / v.filename).unlink(missing_ok=True)
            removed = True
        else:
            remaining.append(v)
    if not removed:
        raise HTTPException(status_code=404, detail=f"Không tìm thấy biến thể {variant_id}.")
    save_variants_manifest(job_dir, remaining)
    return {"deleted": True}
