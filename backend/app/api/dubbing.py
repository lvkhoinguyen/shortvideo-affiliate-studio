from __future__ import annotations

import asyncio
import json
from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import Response

from app.core.job_store import JobStore
from app.core.media_export import export_standard_mp4, probe_video
from app.models.dubbing import (
    AnalyzeRequest,
    AsrResult,
    CacheReport,
    ClaimValidateRequest,
    ClaimValidateResponse,
    ClaimViolationModel,
    DubRenderRequest,
    DubRenderResponse,
    Gender,
    SeparateAudioRequest,
    SeparateAudioResponse,
    SpeakerProfile,
    Stage2StateResponse,
    TranscriptSegment,
    TranslateRequest,
    TranslateResponse,
    VoiceOption,
    VoiceSampleRequest,
)
from app.services.claim_validator import clean_segment_texts, validate_segment_texts
from app.services.stage2_dubbing.asr_diarizer import analyze_job_asr_and_speakers
from app.services.stage2_dubbing.language_resolver import (
    get_all_voices,
    get_languages_catalog,
    normalize_lang_code,
    pick_default_voice,
)
from app.services.stage2_dubbing.translator import translate_segments_cached
from app.services.stage2_dubbing.tts_sync import build_synced_dub_audio, synthesize_voice_sample
from app.services.stage2_dubbing.vieneu_tts import (
    delete_custom_cloned_voice,
    save_custom_cloned_voice,
)
from app.services.stage2_dubbing.vocal_separator import separate_vocals_and_bgm

router = APIRouter(prefix="/api/dubbing", tags=["dubbing"])


def _dub_config_matches_asr(cfg: dict, asr: AsrResult | None) -> bool:
    if not cfg:
        return False
    if asr is None:
        return True
    saved_hash = str(cfg.get("asr_hash") or "").strip()
    if saved_hash:
        return saved_hash == asr.asr_hash
    prev_segs = cfg.get("segments") or []
    if len(prev_segs) != len(asr.segments):
        return False
    prev_speakers = cfg.get("speakers") or []
    if prev_speakers:
        total_spk_segs = sum(int(s.get("segment_count") or 0) for s in prev_speakers if isinstance(s, dict))
        if total_spk_segs != len(asr.segments):
            return False
    return True


@router.get("/languages")
async def get_languages_and_voices() -> dict[str, object]:
    voices = await get_all_voices()
    languages = await get_languages_catalog()
    return {"languages": languages, "voices": voices}


@router.post("/voice-sample")
async def post_voice_sample(req: VoiceSampleRequest) -> Response:
    if not req.voice_id.strip():
        raise HTTPException(status_code=400, detail="Thiếu voice_id.")
    try:
        mp3_bytes = await synthesize_voice_sample(
            voice_id=req.voice_id,
            text=req.text.strip() or "Xin chào, đây là giọng đọc thử nghiệm.",
            rate=req.rate,
            pitch=req.pitch,
        )
        return Response(content=mp3_bytes, media_type="audio/mpeg")
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Không thể tạo giọng đọc thử: {exc}") from exc


@router.post("/voices/clone", response_model=VoiceOption)
async def post_clone_voice(
    name: str = Form(...),
    gender: Gender = Form("female"),
    ref_text: str = Form(""),
    file: UploadFile = File(...),
) -> VoiceOption:
    content = await file.read()
    try:
        return await asyncio.to_thread(
            save_custom_cloned_voice,
            name=name,
            gender=gender,
            audio_bytes=content,
            filename=file.filename or "sample.wav",
            ref_text=ref_text,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Lưu giọng clone thất bại: {exc}") from exc


@router.delete("/voices/clone/{voice_id:path}")
async def delete_clone_voice(voice_id: str) -> dict[str, bool]:
    if not delete_custom_cloned_voice(voice_id):
        raise HTTPException(status_code=404, detail=f"Không tìm thấy giọng clone {voice_id}.")
    return {"deleted": True}


@router.get("/{job_id}/state", response_model=Stage2StateResponse)
async def get_stage2_state(job_id: str) -> Stage2StateResponse:
    store = JobStore()
    job = store.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"Không tìm thấy job {job_id}.")
    job_dir = store.get_job_dir(job_id)

    asr: AsrResult | None = None
    asr_path = job_dir / "asr.json"
    if asr_path.exists():
        asr = AsrResult.model_validate_json(asr_path.read_text(encoding="utf-8"))

    target_language = "vi"
    audio_mode = "keep_bgm"
    bgm_volume = 0.30
    bgm_ducking = True
    speakers: list[SpeakerProfile] = asr.speakers if asr else []
    segments: list[TranscriptSegment] = asr.segments if asr else []

    cfg_path = job_dir / "dub_config.json"
    if cfg_path.exists():
        try:
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            target_language = cfg.get("target_language", target_language)
            audio_mode = cfg.get("audio_mode", audio_mode)
            bgm_volume = float(cfg.get("bgm_volume", bgm_volume))
            bgm_ducking = bool(cfg.get("bgm_ducking", bgm_ducking))
            if _dub_config_matches_asr(cfg, asr):
                if cfg.get("speakers"):
                    speakers = [SpeakerProfile.model_validate(s) for s in cfg["speakers"]]
                if cfg.get("segments"):
                    segments = [TranscriptSegment.model_validate(s) for s in cfg["segments"]]
        except Exception:
            pass

    has_bgm = (job_dir / "bgm.wav").exists()
    dubbed_path = job_dir / "dubbed.mp4"
    has_dubbed = dubbed_path.exists()
    dubbed_meta = None
    if has_dubbed:
        try:
            dubbed_meta = await asyncio.to_thread(probe_video, dubbed_path)
        except Exception:
            dubbed_meta = None

    return Stage2StateResponse(
        job_id=job_id,
        asr=asr,
        target_language=target_language,
        audio_mode=audio_mode,  # type: ignore[arg-type]
        bgm_volume=bgm_volume,
        bgm_ducking=bgm_ducking,
        speakers=speakers,
        segments=segments,
        has_bgm=has_bgm,
        bgm_url=f"/api/jobs/{job_id}/media/bgm.wav" if has_bgm else None,
        has_dubbed=has_dubbed,
        dubbed_video_url=f"/api/jobs/{job_id}/media/dubbed.mp4" if has_dubbed else None,
        dubbed_meta=dubbed_meta,
    )


@router.post("/{job_id}/analyze", response_model=AsrResult)
async def post_analyze_audio(job_id: str, req: AnalyzeRequest) -> AsrResult:
    store = JobStore()
    job = store.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"Không tìm thấy job {job_id}.")
    job_dir = store.get_job_dir(job_id)

    try:
        res = await asyncio.to_thread(
            analyze_job_asr_and_speakers,
            job,
            job_dir,
            force_reanalyze=req.force_reanalyze,
            max_speakers=req.max_speakers,
            prefer_youtube_transcript=req.prefer_youtube_transcript,
        )
        job.artifacts["asr"] = "asr.json"
        job.stage_hashes["asr"] = res.asr_hash
        if req.force_reanalyze:
            cfg_path = job_dir / "dub_config.json"
            if cfg_path.exists():
                try:
                    prev_cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
                    prev_cfg.pop("speakers", None)
                    prev_cfg.pop("segments", None)
                    prev_cfg["asr_hash"] = res.asr_hash
                    cfg_path.write_text(json.dumps(prev_cfg, ensure_ascii=False, indent=2), encoding="utf-8")
                except Exception:
                    pass
        if job.current_stage == "stage1_done":
            job.current_stage = "stage2_analyzed"
        store.save_job(job)
        return res
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Phân tích ASR & người nói thất bại: {exc}") from exc


@router.post("/{job_id}/translate", response_model=TranslateResponse)
async def post_translate(job_id: str, req: TranslateRequest) -> TranslateResponse:
    store = JobStore()
    job = store.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"Không tìm thấy job {job_id}.")
    job_dir = store.get_job_dir(job_id)

    asr_path = job_dir / "asr.json"
    if not asr_path.exists():
        asr = await asyncio.to_thread(analyze_job_asr_and_speakers, job, job_dir)
    else:
        asr = AsrResult.model_validate_json(asr_path.read_text(encoding="utf-8"))

    target_code = normalize_lang_code(req.target_language)
    try:
        translated_segs, engine, cached = await asyncio.to_thread(
            translate_segments_cached,
            job_dir,
            asr.asr_hash,
            asr.segments,
            asr.source_language,
            target_code,
            force_retranslate=req.force_retranslate,
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Dịch kịch bản thất bại: {exc}") from exc

    voices = await get_all_voices()

    # Load previous dub_config to preserve manual speaker/segment overrides across language changes
    cfg_path = job_dir / "dub_config.json"
    prev_cfg: dict = {}
    if cfg_path.exists():
        try:
            prev_cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        except Exception:
            prev_cfg = {}

    prev_matches_asr = _dub_config_matches_asr(prev_cfg, asr)
    base_speakers = asr.speakers
    if prev_matches_asr and prev_cfg.get("speakers"):
        try:
            base_speakers = [SpeakerProfile.model_validate(s) for s in prev_cfg["speakers"]]
        except Exception:
            base_speakers = asr.speakers

    updated_speakers = [
        spk.model_copy(update={"voice_id": pick_default_voice(target_code, spk.gender, voices)})
        for spk in base_speakers
    ]

    prev_segs = prev_cfg.get("segments") or []
    if prev_matches_asr and len(prev_segs) == len(translated_segs):
        translated_segs = [
            seg.model_copy(update={"speaker_id": str(prev_segs[i].get("speaker_id") or seg.speaker_id)})
            for i, seg in enumerate(translated_segs)
        ]

    prev_cfg.update({
        "asr_hash": asr.asr_hash,
        "target_language": target_code,
        "speakers": [s.model_dump() for s in updated_speakers],
        "segments": [s.model_dump() for s in translated_segs],
    })
    cfg_path.write_text(json.dumps(prev_cfg, ensure_ascii=False, indent=2), encoding="utf-8")

    return TranslateResponse(
        job_id=job_id,
        source_language=asr.source_language,
        target_language=target_code,
        translator_engine=engine,
        speakers=updated_speakers,
        segments=translated_segs,
        cached=cached,
    )


@router.post("/{job_id}/separate-audio", response_model=SeparateAudioResponse)
async def post_separate_audio(job_id: str, req: SeparateAudioRequest) -> SeparateAudioResponse:
    store = JobStore()
    job = store.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"Không tìm thấy job {job_id}.")
    job_dir = store.get_job_dir(job_id)
    source_mp4 = job_dir / "source.mp4"
    if not source_mp4.exists():
        raise HTTPException(status_code=404, detail="Không tìm thấy source.mp4.")

    try:
        _, _, engine_used, cached = await asyncio.to_thread(
            separate_vocals_and_bgm,
            source_mp4,
            job_dir,
            force=req.force_reseparate,
            engine=req.engine,
        )
        job.artifacts["bgm"] = "bgm.wav"
        job.artifacts["vocals"] = "vocals.wav"
        store.save_job(job)
        return SeparateAudioResponse(
            job_id=job_id,
            engine_used=engine_used,
            bgm_url=f"/api/jobs/{job_id}/media/bgm.wav",
            vocals_url=f"/api/jobs/{job_id}/media/vocals.wav",
            cached=cached,
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Tách nhạc nền thất bại: {exc}") from exc


@router.post("/{job_id}/validate-claims", response_model=ClaimValidateResponse)
async def post_validate_claims(job_id: str, req: ClaimValidateRequest) -> ClaimValidateResponse:
    store = JobStore()
    job = store.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"Không tìm thấy job {job_id}.")

    if req.auto_clean:
        cleaned, violations, engine = await asyncio.to_thread(
            clean_segment_texts,
            req.segments,
            use_llm=req.use_llm,
        )
        is_clean_after, _ = validate_segment_texts(cleaned)
        return ClaimValidateResponse(
            is_clean=is_clean_after,
            violations=[ClaimViolationModel(**v.__dict__) for v in violations],
            cleaned_segments=cleaned,
            rewrite_engine=engine,
        )

    is_clean, violations = validate_segment_texts(req.segments)
    return ClaimValidateResponse(
        is_clean=is_clean,
        violations=[ClaimViolationModel(**v.__dict__) for v in violations],
        cleaned_segments=[s.model_copy() for s in req.segments],
        rewrite_engine="none",
    )


@router.post("/{job_id}/render", response_model=DubRenderResponse)
async def post_render_dub(job_id: str, req: DubRenderRequest) -> DubRenderResponse:
    store = JobStore()
    job = store.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"Không tìm thấy job {job_id}.")
    job_dir = store.get_job_dir(job_id)
    source_mp4 = job_dir / "source.mp4"
    if not source_mp4.exists():
        raise HTTPException(status_code=404, detail="Không tìm thấy source.mp4.")

    source_meta = job.probe_meta or await asyncio.to_thread(probe_video, source_mp4)
    asr_cached = (job_dir / "asr.json").exists()

    # Persist user overrides & config (preserve asr_hash so stale configs invalidate after re-analyze)
    cfg_path = job_dir / "dub_config.json"
    cfg_payload = req.model_dump()
    asr_hash = str(job.stage_hashes.get("asr") or "").strip()
    if not asr_hash and (job_dir / "asr.json").exists():
        try:
            asr_hash = str(json.loads((job_dir / "asr.json").read_text(encoding="utf-8")).get("asr_hash") or "")
        except Exception:
            asr_hash = ""
    if asr_hash:
        cfg_payload["asr_hash"] = asr_hash
    cfg_path.write_text(json.dumps(cfg_payload, ensure_ascii=False, indent=2), encoding="utf-8")

    bgm_path: Path | None = None
    bgm_cached = False
    if req.audio_mode == "keep_bgm":
        bgm_candidate = job_dir / "bgm.wav"
        if bgm_candidate.exists():
            bgm_path = bgm_candidate
            bgm_cached = True
        else:
            bgm_path, _, _, bgm_cached = await asyncio.to_thread(
                separate_vocals_and_bgm,
                source_mp4,
                job_dir,
                force=False,
                engine="auto",
            )
            job.artifacts["bgm"] = "bgm.wav"
            job.artifacts["vocals"] = "vocals.wav"

    try:
        _, audio_final_path, reused_cnt, generated_cnt = await build_synced_dub_audio(
            job_dir=job_dir,
            source_duration=float(source_meta.duration),
            target_language=req.target_language,
            segments=req.segments,
            speakers=req.speakers,
            audio_mode=req.audio_mode,
            bgm_volume=req.bgm_volume,
            bgm_ducking=req.bgm_ducking,
            bgm_path=bgm_path,
        )

        dubbed_mp4 = job_dir / "dubbed.mp4"
        dubbed_meta = await asyncio.to_thread(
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
        store.save_job(job)

        return DubRenderResponse(
            job_id=job_id,
            job=job,
            dubbed_video_url=f"/api/jobs/{job_id}/media/dubbed.mp4",
            audio_final_url=f"/api/jobs/{job_id}/media/audio_final.wav",
            bgm_url=f"/api/jobs/{job_id}/media/bgm.wav" if bgm_path else None,
            probe_meta=dubbed_meta,
            cache_report=CacheReport(
                asr_cached=asr_cached,
                bgm_cached=bgm_cached,
                tts_segments_reused=reused_cnt,
                tts_segments_generated=generated_cnt,
            ),
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Lỗi render lồng tiếng: {exc}") from exc
