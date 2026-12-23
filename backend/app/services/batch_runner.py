from __future__ import annotations

import asyncio
import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

from app.core.job_store import JobRecord, JobStore
from app.core.media_export import export_standard_mp4, probe_video
from app.core.search_store import SearchCollectionStore
from app.models.batch import BatchItemProgress, BatchRunRecord, BatchStartRequest
from app.models.dubbing import SpeakerProfile
from app.models.masking import MarketingOverlayConfig, MaskRegion, SubtitleBurnConfig
from app.models.search import UnifiedVideoItem
from app.services.stage1_search.aggregator import download_and_prepare_job
from app.services.stage2_dubbing.affiliate_scripter import build_affiliate_sales_script
from app.services.stage2_dubbing.asr_diarizer import analyze_job_asr_and_speakers
from app.services.stage2_dubbing.language_resolver import (
    get_all_voices,
    normalize_lang_code,
    pick_default_voice,
)
from app.services.stage2_dubbing.translator import translate_segments_cached
from app.services.stage2_dubbing.tts_sync import build_synced_dub_audio
from app.services.stage2_dubbing.vocal_separator import separate_vocals_and_bgm
from app.services.stage3_masking.ocr_detector import detect_mask_regions
from app.services.stage3_masking.video_masker import render_masked_master, save_regions_manifest
from app.services.stage5_variants.scene_detector import detect_video_scenes, resolve_stage5_input
from app.services.stage5_variants.storyboard_planner import plan_logical_variants
from app.services.stage5_variants.variant_builder import _resolve_default_voice, build_variant_videos

_BATCH_RUNS: dict[str, BatchRunRecord] = {}
_BATCH_TASKS: dict[str, asyncio.Task[None]] = {}

STAGE1_TIMEOUT_S = 300.0
STAGE2_TIMEOUT_S = 600.0
STAGE3_TIMEOUT_S = 600.0
STAGE5_TIMEOUT_S = 1200.0


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def get_batch_run(batch_id: str) -> Optional[BatchRunRecord]:
    return _BATCH_RUNS.get(batch_id)


def list_batch_runs(limit: int = 20) -> list[BatchRunRecord]:
    runs = sorted(_BATCH_RUNS.values(), key=lambda r: r.updated_at, reverse=True)
    return runs[:limit]


def cancel_batch_run(batch_id: str) -> Optional[BatchRunRecord]:
    run = _BATCH_RUNS.get(batch_id)
    if not run:
        return None
    run.cancel_requested = True
    run.updated_at = _utc_now_iso()
    task = _BATCH_TASKS.get(batch_id)
    if task and not task.done():
        task.cancel()
    return run


def _find_existing_job_id(
    collection_id: Optional[str],
    item: UnifiedVideoItem,
    job_store: JobStore,
) -> Optional[str]:
    if collection_id:
        col = SearchCollectionStore().get_collection(collection_id)
        if col:
            for entry in col.items:
                if entry.item.platform == item.platform and entry.item.id == item.id and entry.job_id:
                    existing = job_store.get_job(entry.job_id)
                    if existing and (job_store.get_job_dir(entry.job_id) / "source.mp4").exists():
                        return entry.job_id
    return None


async def _run_stage2_for_job(
    job: JobRecord,
    job_dir: Path,
    job_store: JobStore,
    req: BatchStartRequest,
    *,
    set_detail: Optional[Callable[[str], None]] = None,
    is_cancelled: Optional[Callable[[], bool]] = None,
) -> JobRecord:
    source_mp4 = job_dir / "source.mp4"
    if not source_mp4.exists():
        raise FileNotFoundError("Không tìm thấy source.mp4.")

    source_meta = job.probe_meta or await asyncio.to_thread(probe_video, source_mp4)
    bgm_path: Optional[Path] = None
    if req.audio_mode == "keep_bgm":
        bgm_candidate = job_dir / "bgm.wav"
        vocals_candidate = job_dir / "vocals.wav"
        if bgm_candidate.exists() and vocals_candidate.exists():
            bgm_path = bgm_candidate
        else:
            if set_detail:
                set_detail("Tách nhạc nền (BGM) & giọng gốc sạch trước khi phân tích...")
            bgm_path, _, _, _ = await asyncio.to_thread(
                separate_vocals_and_bgm,
                source_mp4,
                job_dir,
                force=False,
                engine="auto",
            )
            job.artifacts["bgm"] = "bgm.wav"
            job.artifacts["vocals"] = "vocals.wav"

    if is_cancelled and is_cancelled():
        raise asyncio.CancelledError()

    if set_detail:
        set_detail("Phân tích lời thoại (ASR) & người nói (Nam/Nữ)...")
    asr = await asyncio.to_thread(analyze_job_asr_and_speakers, job, job_dir)
    job.artifacts["asr"] = "asr.json"
    job.stage_hashes["asr"] = asr.asr_hash

    if is_cancelled and is_cancelled():
        raise asyncio.CancelledError()

    target_code = normalize_lang_code(req.target_language)
    if set_detail:
        set_detail(f"Dịch lời thoại sang '{target_code}'...")
    translated_segs, _, _ = await asyncio.to_thread(
        translate_segments_cached,
        job_dir,
        asr.asr_hash,
        asr.segments,
        asr.source_language,
        target_code,
    )

    if is_cancelled and is_cancelled():
        raise asyncio.CancelledError()

    voices = await get_all_voices()
    updated_speakers: list[SpeakerProfile] = [
        spk.model_copy(update={"voice_id": pick_default_voice(target_code, spk.gender, voices)})
        for spk in asr.speakers
    ]

    if req.affiliate_mode:
        if set_detail:
            set_detail("Viết kịch bản Affiliate chốt đơn (Hook → USP → CTA)...")
        translated_segs, aff_engine = await asyncio.to_thread(
            build_affiliate_sales_script,
            job_dir,
            translated_segs,
            duration=float(source_meta.duration),
            target_language=target_code,
            product_name=req.product_name,
            product_usp=req.product_usp,
            product_price=req.product_price,
            product_cta_hint=req.product_cta_hint,
            source_title=str((job.source_item or {}).get("title") or ""),
        )
        # Ensure Stage 3 subtitle burner picks up the exact Affiliate sales script
        tr_dir = job_dir / "translations"
        tr_dir.mkdir(parents=True, exist_ok=True)
        (tr_dir / f"{target_code}.json").write_text(
            json.dumps(
                {
                    "asr_hash": asr.asr_hash,
                    "source_language": asr.source_language,
                    "target_language": target_code,
                    "engine": aff_engine,
                    "segments": [s.model_dump() for s in translated_segs],
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        if not updated_speakers:
            updated_speakers = [
                SpeakerProfile(
                    speaker_id="SPEAKER_00",
                    label="Người nói 1 (Nữ)",
                    gender="female",
                    median_f0_hz=None,
                    gender_confidence=1.0,
                    voice_id=pick_default_voice(target_code, "female", voices),
                    segment_count=len(translated_segs),
                )
            ]

    cfg_payload = {
        "asr_hash": asr.asr_hash,
        "target_language": target_code,
        "audio_mode": req.audio_mode,
        "bgm_volume": req.bgm_volume,
        "bgm_ducking": req.bgm_ducking,
        "speakers": [s.model_dump() for s in updated_speakers],
        "segments": [s.model_dump() for s in translated_segs],
    }
    (job_dir / "dub_config.json").write_text(
        json.dumps(cfg_payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    if is_cancelled and is_cancelled():
        raise asyncio.CancelledError()

    if set_detail:
        set_detail(f"Tạo giọng đọc TTS ({len(translated_segs)} câu) & ghép âm thanh...")
    _, audio_final_path, _, _ = await build_synced_dub_audio(
        job_dir=job_dir,
        source_duration=float(source_meta.duration),
        target_language=target_code,
        segments=translated_segs,
        speakers=updated_speakers,
        audio_mode=req.audio_mode,
        bgm_volume=req.bgm_volume,
        bgm_ducking=req.bgm_ducking,
        bgm_path=bgm_path,
    )

    if set_detail:
        set_detail("Xuất video lồng tiếng (dubbed.mp4)...")
    dubbed_mp4 = job_dir / "dubbed.mp4"
    await asyncio.to_thread(
        export_standard_mp4,
        source_mp4,
        dubbed_mp4,
        input_audio=audio_final_path,
        copy_video_if_compatible=True,
    )
    job.status = "dubbed_ready"
    job.current_stage = "stage2_done"
    job.artifacts["dub_voice"] = "dub_voice.wav"
    job.artifacts["audio_final"] = "audio_final.wav"
    job.artifacts["dubbed"] = "dubbed.mp4"
    return job_store.save_job(job)


async def _run_stage3_for_job(
    job: JobRecord,
    job_dir: Path,
    job_store: JobStore,
    req: BatchStartRequest,
    *,
    set_detail: Optional[Callable[[str], None]] = None,
    is_cancelled: Optional[Callable[[], bool]] = None,
) -> JobRecord:
    source_mp4 = job_dir / "source.mp4"
    meta = job.probe_meta or await asyncio.to_thread(probe_video, source_mp4)

    regions: list[MaskRegion] = []
    if req.auto_detect_masks:
        if set_detail:
            set_detail("Quét OCR nhận diện chữ/logo trên khung hình...")
        detect_res = await asyncio.to_thread(
            detect_mask_regions,
            job.job_id,
            job_dir,
        )
        regions = [r.model_copy(update={"method": req.mask_method}) for r in detect_res.regions]
        job.artifacts["mask_preview"] = "mask_preview_frame.jpg"

    if is_cancelled and is_cancelled():
        raise asyncio.CancelledError()

    normalized = save_regions_manifest(
        job_dir / "mask_regions.json",
        job.job_id,
        meta.width,
        meta.height,
        meta.duration,
        regions,
    )
    subtitle_cfg: Optional[SubtitleBurnConfig] = None
    if req.burn_subtitles or req.affiliate_mode:
        subtitle_cfg = SubtitleBurnConfig(
            enabled=True,
            style=req.subtitle_style,
            position="bottom",
            target_language=normalize_lang_code(req.target_language),
            font_scale=1.0,
        )
    overlay_cfg: Optional[MarketingOverlayConfig] = None
    if req.enable_affiliate_overlay or req.affiliate_mode:
        overlay_cfg = MarketingOverlayConfig(
            price_badge_text=(req.product_price.strip() or "Deal hời giỏ hàng"),
            price_badge_position="top_left",
            social_proof_text=(req.product_cta_hint.strip() or "Bấm giỏ hàng góc trái ngay"),
            social_proof_position="top_center",
        )

    if set_detail:
        set_detail(f"Xuất master.mp4 ({len(normalized)} vùng che)...")
    await asyncio.to_thread(
        render_masked_master,
        job_dir,
        normalized,
        use_stage2_audio=(req.max_stage >= 2),
        subtitle=subtitle_cfg,
        overlay=overlay_cfg,
        smart_crop_edge_watermarks=req.smart_crop_edge_watermarks,
    )
    job.status = "master_ready"
    job.current_stage = "stage3_done"
    job.artifacts["mask_regions"] = "mask_regions.json"
    job.artifacts["master"] = "master.mp4"
    return job_store.save_job(job)


def _run_stage4_finalize(job: JobRecord, job_dir: Path, job_store: JobStore) -> JobRecord:
    chosen = "source.mp4"
    for candidate in ("opencut_export.mp4", "master.mp4", "dubbed.mp4", "source.mp4"):
        if (job_dir / candidate).exists():
            chosen = candidate
            break
    job.artifacts["stage5_input"] = chosen
    job.current_stage = "stage4_done"
    job.status = "ready_for_stage5"
    return job_store.save_job(job)


async def _run_stage5_for_job(
    job: JobRecord,
    job_dir: Path,
    job_store: JobStore,
    req: BatchStartRequest,
    *,
    set_detail: Optional[Callable[[str], None]] = None,
    is_cancelled: Optional[Callable[[], bool]] = None,
) -> tuple[JobRecord, int]:
    source_video = resolve_stage5_input(job, job_dir)
    if set_detail:
        set_detail("Tách cảnh video (PySceneDetect)...")
    scene_res = await asyncio.to_thread(detect_video_scenes, job, job_dir)

    if is_cancelled and is_cancelled():
        raise asyncio.CancelledError()

    target_code = normalize_lang_code(req.target_language)
    original_title = str((job.source_item or {}).get("title") or "")
    source_dur = float(
        scene_res.duration
        or (job.probe_meta.duration if job.probe_meta else 0.0)
        or 0.0
    )
    effective_count = 1 if source_dur <= 65.0 else req.variant_count
    if set_detail:
        if effective_count == 1:
            set_detail("Chuẩn bị 1 video hoàn chỉnh (giữ trọn thời lượng short)...")
        else:
            set_detail(f"Lập kịch bản cho {effective_count} biến thể...")
    plans, _ = await asyncio.to_thread(
        plan_logical_variants,
        scene_res.scenes,
        effective_count,
        target_code,
        original_title,
    )

    if is_cancelled and is_cancelled():
        raise asyncio.CancelledError()

    if set_detail:
        set_detail(f"Dựng {len(plans)} video đầu ra...")
    new_variants = await build_variant_videos(
        job=job,
        job_dir=job_dir,
        source_video=source_video,
        scenes=scene_res.scenes,
        plans=plans,
        target_language=target_code,
        voice_id="",
        rate="+0%",
        keep_bgm=(req.audio_mode == "keep_bgm"),
        bgm_volume=req.bgm_volume,
        enable_visual_variations=req.enable_visual_variations,
        tiktok_goal=("affiliate_review" if req.affiliate_mode else "growth_follow"),
        product_cta_hint=(req.product_cta_hint or req.product_price),
        append=False,
    )
    job.artifacts["scenes"] = "scenes.json"
    job.artifacts["variants_manifest"] = "variants/manifest.json"
    job.current_stage = "stage5_done"
    job.status = "variants_ready"
    job_store.save_job(job)
    return job, len(new_variants)


async def _run_with_stage_timeout(coro: object, timeout_s: float, stage_name: str):
    try:
        return await asyncio.wait_for(coro, timeout=timeout_s)  # type: ignore[arg-type]
    except asyncio.TimeoutError as exc:
        raise TimeoutError(f"{stage_name} quá thời gian chờ ({int(timeout_s)}s).") from exc


async def _execute_batch(run: BatchRunRecord, req: BatchStartRequest) -> None:
    job_store = JobStore()
    col_store = SearchCollectionStore()

    if req.collection_id and req.approve_in_collection:
        keys = {(it.platform, it.id) for it in req.items}
        col_store.bulk_update_review(req.collection_id, "approved", keys=keys)

    try:
        for idx, item in enumerate(req.items):
            progress = run.items[idx]
            run.current_index = idx
            if run.cancel_requested:
                progress.status = "cancelled"
                progress.current_stage = "cancelled"
                progress.detail = None
                run.updated_at = _utc_now_iso()
                continue

            def _set_detail(msg: str, p: BatchItemProgress = progress) -> None:
                p.detail = msg
                run.updated_at = _utc_now_iso()

            progress.status = "running"
            progress.current_stage = "stage1_download"
            progress.detail = "Đang tải video & chuẩn hóa 9:16..."
            run.updated_at = _utc_now_iso()

            try:
                existing_job_id = _find_existing_job_id(req.collection_id, item, job_store)
                if existing_job_id:
                    job = job_store.get_job(existing_job_id)
                    assert job is not None
                else:
                    sel = await _run_with_stage_timeout(
                        download_and_prepare_job(
                            item,
                            job_store=job_store,
                            auto_crop_to_9_16=bool(item.will_auto_crop_9_16),
                        ),
                        STAGE1_TIMEOUT_S,
                        "Stage 1 (tải & chuẩn hóa)",
                    )
                    job = sel.job

                progress.job_id = job.job_id
                if req.collection_id:
                    col_store.update_item(
                        req.collection_id,
                        item.platform,
                        item.id,
                        review_status="approved",
                        job_id=job.job_id,
                    )

                job_dir = job_store.get_job_dir(job.job_id)

                if req.max_stage >= 2 and not run.cancel_requested:
                    progress.current_stage = "stage2_dubbing"
                    progress.detail = "Khởi chạy Stage 2..."
                    run.updated_at = _utc_now_iso()
                    job = await _run_with_stage_timeout(
                        _run_stage2_for_job(
                            job,
                            job_dir,
                            job_store,
                            req,
                            set_detail=_set_detail,
                            is_cancelled=lambda: run.cancel_requested,
                        ),
                        STAGE2_TIMEOUT_S,
                        "Stage 2 (dịch & lồng tiếng)",
                    )

                if req.max_stage >= 3 and not run.cancel_requested:
                    progress.current_stage = "stage3_masking"
                    progress.detail = "Khởi chạy Stage 3..."
                    run.updated_at = _utc_now_iso()
                    job = await _run_with_stage_timeout(
                        _run_stage3_for_job(
                            job,
                            job_dir,
                            job_store,
                            req,
                            set_detail=_set_detail,
                            is_cancelled=lambda: run.cancel_requested,
                        ),
                        STAGE3_TIMEOUT_S,
                        "Stage 3 (OCR & che chữ/logo)",
                    )

                if req.max_stage >= 4 and not run.cancel_requested:
                    progress.current_stage = "stage4_finalize"
                    progress.detail = "Chốt nguồn cho Stage 5..."
                    run.updated_at = _utc_now_iso()
                    job = _run_stage4_finalize(job, job_dir, job_store)

                if req.max_stage >= 5 and not run.cancel_requested:
                    progress.current_stage = "stage5_variants"
                    progress.detail = "Khởi chạy Stage 5..."
                    run.updated_at = _utc_now_iso()
                    job, v_count = await _run_with_stage_timeout(
                        _run_stage5_for_job(
                            job,
                            job_dir,
                            job_store,
                            req,
                            set_detail=_set_detail,
                            is_cancelled=lambda: run.cancel_requested,
                        ),
                        STAGE5_TIMEOUT_S,
                        "Stage 5 (nhân bản biến thể)",
                    )
                    progress.variants_count = v_count

                if run.cancel_requested:
                    progress.status = "cancelled"
                    progress.current_stage = "cancelled"
                    progress.detail = None
                else:
                    progress.status = "completed"
                    progress.current_stage = f"stage{req.max_stage}_done"
                    progress.detail = None
                    run.completed_count += 1
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                progress.status = "failed"
                progress.detail = None
                progress.error = str(exc)
                run.failed_count += 1
            finally:
                run.updated_at = _utc_now_iso()

        if run.cancel_requested:
            run.status = "cancelled"
        elif run.failed_count > 0:
            run.status = "completed_with_errors"
        else:
            run.status = "completed"
    except asyncio.CancelledError:
        run.cancel_requested = True
        run.status = "cancelled"
        for p in run.items:
            if p.status in ("running", "queued"):
                p.status = "cancelled"
                p.current_stage = "cancelled"
                p.detail = None
    finally:
        run.updated_at = _utc_now_iso()
        _BATCH_TASKS.pop(run.batch_id, None)


def start_batch_run(req: BatchStartRequest) -> BatchRunRecord:
    batch_id = f"batch_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
    now = _utc_now_iso()
    progress_items = [
        BatchItemProgress(
            key=f"{it.platform}:{it.id}",
            platform=it.platform,
            item_id=it.id,
            title=it.title,
        )
        for it in req.items
    ]
    run = BatchRunRecord(
        batch_id=batch_id,
        collection_id=req.collection_id,
        created_at=now,
        updated_at=now,
        status="running",
        max_stage=req.max_stage,
        total_count=len(progress_items),
        items=progress_items,
    )
    _BATCH_RUNS[batch_id] = run
    task = asyncio.create_task(_execute_batch(run, req))
    _BATCH_TASKS[batch_id] = task
    return run
