from __future__ import annotations

import hashlib
import json
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import numpy as np
import soundfile as sf

from app.config import resolve_ffmpeg_path
from app.core.job_store import JobRecord
from app.core.media_export import export_standard_mp4, probe_video
from app.models.masking import MarketingOverlayConfig, SubtitleBurnConfig
from app.models.variants import SceneShot, TikTokGoal, VariantItem, VariantPlan
from app.services.stage2_dubbing import tts_sync
from app.services.stage2_dubbing.language_resolver import pick_default_voice
from app.services.stage3_masking.overlay_builder import build_marketing_overlay_filters
from app.services.stage3_masking.subtitle_burner import (
    build_ass_filter_expr,
    generate_ass_subtitles,
)
from app.services.stage5_variants.storyboard_planner import _clean_topic
from app.services.stage5_variants.tiktok_kit import (
    build_variant_tiktok_caption,
    evaluate_originality_score,
)

TARGET_SR = 44100
MAX_VARIANT_TOTAL_SEC = 58.0
MAX_TTS_SPEED = 1.85
MAX_SHOT_STRETCH = 1.45
MAX_SHOT_FREEZE_SEC = 0.5

VISUAL_PRESETS: list[tuple[str, str]] = [
    ("zoom_warm", "scale=trunc(iw*1.04/2)*2:trunc(ih*1.04/2)*2,crop={w}:{h},eq=contrast=1.04:saturation=1.08:brightness=0.01"),
    ("zoom_crisp", "scale=trunc(iw*1.05/2)*2:trunc(ih*1.05/2)*2,crop={w}:{h},eq=contrast=1.06:saturation=1.03,noise=alls=3:allf=t+u"),
    ("vivid_pop", "scale=trunc(iw*1.03/2)*2:trunc(ih*1.03/2)*2,crop={w}:{h},eq=contrast=1.05:saturation=1.12,unsharp=3:3:0.4"),
    ("cinema_soft", "scale=trunc(iw*1.06/2)*2:trunc(ih*1.06/2)*2,crop={w}:{h},eq=contrast=1.03:saturation=0.96:gamma=1.03,noise=alls=4:allf=t+u"),
]


def _resolve_default_voice(job_dir: Path, target_language: str, explicit_voice: str) -> str:
    if explicit_voice.strip():
        return explicit_voice.strip()
    cfg_path = job_dir / "dub_config.json"
    if cfg_path.exists():
        try:
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            spks = cfg.get("speakers") or []
            if spks and spks[0].get("voice_id"):
                return str(spks[0]["voice_id"])
        except Exception:
            pass
    return pick_default_voice(target_language, "female")


def _load_dub_speaker_timeline(
    job_dir: Path,
) -> tuple[dict[str, str], list[tuple[float, float, str]]]:
    """Load (speaker_id -> voice_id, [(start, end, speaker_id), ...]) from dub_config.json."""
    cfg_path = job_dir / "dub_config.json"
    if not cfg_path.exists():
        return {}, []
    try:
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    except Exception:
        return {}, []

    speaker_voice_map: dict[str, str] = {}
    for spk in cfg.get("speakers") or []:
        if not isinstance(spk, dict):
            continue
        sid = str(spk.get("speaker_id") or "").strip()
        vid = str(spk.get("voice_id") or "").strip()
        if sid and vid:
            speaker_voice_map[sid] = vid

    seg_timeline: list[tuple[float, float, str]] = []
    for seg in cfg.get("segments") or []:
        if not isinstance(seg, dict):
            continue
        sid = str(seg.get("speaker_id") or "").strip()
        if not sid:
            continue
        try:
            st = float(seg.get("start") or 0.0)
            en = float(seg.get("end") or st)
        except (TypeError, ValueError):
            continue
        if en > st:
            seg_timeline.append((st, en, sid))

    return speaker_voice_map, seg_timeline


def _resolve_voice_for_scene(
    scene: SceneShot,
    default_voice: str,
    explicit_voice: str,
    speaker_voice_map: dict[str, str],
    seg_timeline: list[tuple[float, float, str]],
) -> str:
    """Match a Stage 5 scene to the dominant speaker's voice unless user explicitly overrode voice_id."""
    if explicit_voice.strip():
        return explicit_voice.strip()
    if not speaker_voice_map or not seg_timeline:
        return default_voice

    overlap_by_spk: dict[str, float] = {}
    for st, en, sid in seg_timeline:
        ov = max(0.0, min(scene.end, en) - max(scene.start, st))
        if ov > 0.0:
            overlap_by_spk[sid] = overlap_by_spk.get(sid, 0.0) + ov

    if not overlap_by_spk:
        return default_voice

    dominant_spk = max(overlap_by_spk, key=lambda k: overlap_by_spk[k])
    return speaker_voice_map.get(dominant_spk) or default_voice


async def _synth_cached_clip(
    cache_dir: Path,
    text: str,
    voice_id: str,
    rate: str,
) -> Path:
    cache_dir.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha256(f"{voice_id}|{rate}|{text}".encode("utf-8")).hexdigest()[:16]
    mp3_path = cache_dir / f"vseg_{key}.mp3"
    if not (mp3_path.exists() and mp3_path.stat().st_size > 128):
        audio_bytes = await tts_sync.synthesize_voice_sample(
            voice_id=voice_id,
            text=text,
            rate=rate,
            pitch="+0Hz",
        )
        mp3_path.write_bytes(audio_bytes)
    return mp3_path


def _decode_tts_wav(
    mp3_path: Path,
    out_wav: Path,
    max_slot_sec: Optional[float] = None,
    hard_max_sec: Optional[float] = None,
) -> tuple[np.ndarray, float]:
    ffmpeg = resolve_ffmpeg_path()
    if not ffmpeg:
        raise RuntimeError("ffmpeg executable not found.")

    raw_wav = out_wav.with_name(out_wav.stem + "_raw.wav")
    p1 = subprocess.run(
        [
            ffmpeg,
            "-y",
            "-i",
            str(mp3_path),
            "-ac",
            "2",
            "-ar",
            str(TARGET_SR),
            "-c:a",
            "pcm_f32le",
            str(raw_wav),
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    if p1.returncode != 0 or not raw_wav.exists():
        raise RuntimeError(f"Decode variant TTS failed: {p1.stderr[-300:]}")

    data, _ = sf.read(str(raw_wav), dtype="float32")
    if data.ndim == 1:
        data = np.stack([data, data], axis=1)
    dur = len(data) / float(TARGET_SR)

    # Speed up if TTS exceeds max_slot_sec
    if max_slot_sec and dur > max_slot_sec:
        speed = min(dur / max_slot_sec, MAX_TTS_SPEED)
        chain = tts_sync._build_atempo_chain(speed)
        p2 = subprocess.run(
            [
                ffmpeg,
                "-y",
                "-i",
                str(raw_wav),
                "-af",
                chain,
                "-ac",
                "2",
                "-ar",
                str(TARGET_SR),
                "-c:a",
                "pcm_f32le",
                str(out_wav),
            ],
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
        if p2.returncode == 0 and out_wav.exists():
            data, _ = sf.read(str(out_wav), dtype="float32")
            if data.ndim == 1:
                data = np.stack([data, data], axis=1)
            dur = len(data) / float(TARGET_SR)

    hard_cap = hard_max_sec if hard_max_sec is not None else (max_slot_sec * 1.15 if max_slot_sec else None)
    if hard_cap and hard_cap > 0.25 and dur > hard_cap:
        max_samples = max(1, int(hard_cap * TARGET_SR))
        data = data[:max_samples].copy()
        fade_len = min(int(0.04 * TARGET_SR), len(data))
        if fade_len > 1:
            fade = np.linspace(1.0, 0.0, fade_len, dtype=np.float32)[:, None]
            data[-fade_len:] *= fade
        dur = len(data) / float(TARGET_SR)

    raw_wav.unlink(missing_ok=True)
    out_wav.unlink(missing_ok=True)
    return data.astype(np.float32), dur


def _extract_shot_fitted_to_duration(
    source_video: Path,
    scene: SceneShot,
    target_dur: float,
    out_mp4: Path,
) -> None:
    """Cut a single scene shot from source_video and fit its duration cleanly to target_dur."""
    ffmpeg = resolve_ffmpeg_path()
    if not ffmpeg:
        raise RuntimeError("ffmpeg executable not found.")

    shot_dur = max(0.3, scene.duration)
    target_dur = max(0.4, target_dur)

    vf_parts: list[str] = []
    if target_dur > shot_dur * 1.02:
        stretch = min(target_dur / shot_dur, MAX_SHOT_STRETCH)
        vf_parts.append(f"setpts={stretch:.4f}*PTS")
        stretched_dur = shot_dur * stretch
        if target_dur > stretched_dur + 0.03:
            pad_sec = min(target_dur - stretched_dur, MAX_SHOT_FREEZE_SEC)
            vf_parts.append(f"tpad=stop_mode=clone:stop_duration={pad_sec:.3f}")
    vf_parts.append("scale=trunc(iw/2)*2:trunc(ih/2)*2")
    vf_str = ",".join(vf_parts)

    cmd = [
        ffmpeg,
        "-y",
        "-ss",
        f"{scene.start:.3f}",
        "-t",
        f"{shot_dur:.3f}",
        "-i",
        str(source_video),
        "-an",
        "-vf",
        vf_str,
        "-t",
        f"{target_dur:.3f}",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "18",
        "-pix_fmt",
        "yuv420p",
        str(out_mp4),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=120)
    if proc.returncode != 0 or not out_mp4.exists():
        raise RuntimeError(f"Cut scene shot failed: {proc.stderr[-400:]}")


def _concat_shot_clips(shot_files: list[Path], out_mp4: Path) -> None:
    ffmpeg = resolve_ffmpeg_path()
    if not ffmpeg:
        raise RuntimeError("ffmpeg executable not found.")

    list_file = out_mp4.with_suffix(".txt")
    lines = [f"file '{p.resolve().as_posix()}'" for p in shot_files]
    list_file.write_text("\n".join(lines), encoding="utf-8")

    proc = subprocess.run(
        [
            ffmpeg,
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(list_file),
            "-c",
            "copy",
            str(out_mp4),
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    list_file.unlink(missing_ok=True)
    if proc.returncode != 0 or not out_mp4.exists():
        raise RuntimeError(f"Concat shot clips failed: {proc.stderr[-400:]}")


def _split_variant_caption_chunks(text: str, start: float, end: float, max_chars: int = 56) -> list[dict[str, object]]:
    """Split a multi-sentence variant shot narration into crisp, short timed subtitle cues (<=2 lines)."""
    clean = " ".join((text or "").split()).strip()
    total_dur = max(0.25, end - start)
    if not clean:
        return []
    if len(clean) <= max_chars:
        return [{"start": round(start, 3), "end": round(end, 3), "text": clean}]

    raw_parts = [p.strip() for p in re.split(r"(?<=[.!?])\s+", clean) if p.strip()]
    chunks: list[str] = []
    for part in raw_parts:
        if len(part) <= max_chars:
            chunks.append(part)
            continue
        clauses = [c.strip() for c in re.split(r"(?<=[,;:])\s+", part) if c.strip()]
        buf = ""
        for cl in clauses:
            cand = f"{buf} {cl}".strip() if buf else cl
            if buf and len(cand) > max_chars:
                chunks.append(buf)
                buf = cl
            else:
                buf = cand
        if buf:
            chunks.append(buf)

    if len(chunks) <= 1:
        return [{"start": round(start, 3), "end": round(end, 3), "text": clean}]

    weights = [max(1, len(c)) for c in chunks]
    total_w = float(sum(weights))
    cursor = start
    out: list[dict[str, object]] = []
    for idx, (c, w) in enumerate(zip(chunks, weights)):
        dur = total_dur * (w / total_w)
        cue_end = end if idx == len(chunks) - 1 else min(end, cursor + max(0.2, dur))
        out.append({"start": round(cursor, 3), "end": round(max(cursor + 0.15, cue_end), 3), "text": c})
        cursor = cue_end
    return out


def load_variants_manifest(job_dir: Path) -> list[VariantItem]:
    manifest_path = job_dir / "variants" / "manifest.json"
    if not manifest_path.exists():
        return []
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        return [VariantItem.model_validate(v) for v in data.get("variants", [])]
    except Exception:
        return []


def save_variants_manifest(job_dir: Path, variants: list[VariantItem]) -> None:
    vdir = job_dir / "variants"
    vdir.mkdir(parents=True, exist_ok=True)
    manifest_path = vdir / "manifest.json"
    manifest_path.write_text(
        json.dumps({"variants": [v.model_dump() for v in variants]}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


async def build_variant_videos(
    job: JobRecord,
    job_dir: Path,
    source_video: Path,
    scenes: list[SceneShot],
    plans: list[VariantPlan],
    *,
    target_language: str,
    voice_id: str,
    rate: str = "+0%",
    keep_bgm: bool = True,
    bgm_volume: float = 0.25,
    enable_visual_variations: bool = True,
    enable_anti_fingerprint: bool = True,
    tiktok_goal: TikTokGoal = "growth_follow",
    product_cta_hint: str = "",
    append: bool = False,
) -> list[VariantItem]:
    """Synthesize rewritten scripts, fit reordered scenes to TTS duration, mix BGM, and export standard MP4 variants."""
    variants_dir = job_dir / "variants"
    variants_dir.mkdir(parents=True, exist_ok=True)
    tts_cache_dir = variants_dir / "_tts_cache"
    tmp_dir = variants_dir / "_tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)

    existing = load_variants_manifest(job_dir) if append else []
    locked_files: set[str] = set()
    if not append:
        for old_mp4 in variants_dir.glob("variant_*.mp4"):
            try:
                old_mp4.unlink(missing_ok=True)
            except OSError:
                locked_files.add(old_mp4.name)

    source_meta = probe_video(source_video)
    # Match _extract_shot_fitted_to_duration's even-dimension scaling so crop never exceeds concat_mp4 dims
    src_w = max(2, int(source_meta.width) - (int(source_meta.width) % 2))
    src_h = max(2, int(source_meta.height) - (int(source_meta.height) % 2))
    source_dur = float(source_meta.duration or 15.0)
    max_total_dur = min(MAX_VARIANT_TOTAL_SEC, max(source_dur * 1.35, source_dur + 4.0))

    # If Stage 3 burned subtitles/overlays into master.mp4, cut shots from master_nosub.mp4
    # so variants never inherit stale Stage 2 subtitles or zoom-cropped overlays; re-apply
    # crisp overlays & fresh variant-synchronized subtitles after visual presets.
    cut_source_video = source_video
    stage3_sub_cfg: Optional[SubtitleBurnConfig] = None
    stage3_sub_margin_v: Optional[int] = None
    stage3_overlay_cfg: Optional[MarketingOverlayConfig] = None
    nosub_candidate = job_dir / "master_nosub.mp4"
    s3_cfg_path = job_dir / "stage3_render_config.json"
    if source_video.name == "master.mp4" and nosub_candidate.is_file() and s3_cfg_path.is_file():
        try:
            s3_cfg = json.loads(s3_cfg_path.read_text(encoding="utf-8"))
            if s3_cfg.get("subtitle_burned") and s3_cfg.get("subtitle"):
                stage3_sub_cfg = SubtitleBurnConfig.model_validate(s3_cfg["subtitle"])
                raw_mv = s3_cfg.get("subtitle_margin_v")
                if raw_mv is not None:
                    stage3_sub_margin_v = int(raw_mv)
            if s3_cfg.get("overlays_applied") and s3_cfg.get("overlay"):
                stage3_overlay_cfg = MarketingOverlayConfig.model_validate(s3_cfg["overlay"])
            cut_source_video = nosub_candidate
        except Exception:
            cut_source_video = source_video
            stage3_sub_cfg = None
            stage3_sub_margin_v = None
            stage3_overlay_cfg = None

    max_existing_num = 0
    for item in existing:
        m = re.search(r"(\d+)$", item.variant_id)
        if m:
            max_existing_num = max(max_existing_num, int(m.group(1)))
    start_num = max(len(existing), max_existing_num) + 1
    chosen_voice = _resolve_default_voice(job_dir, target_language, voice_id)
    speaker_voice_map, seg_timeline = _load_dub_speaker_timeline(job_dir)
    scene_map = {s.scene_id: s for s in scenes}
    bgm_path = job_dir / "bgm.wav"
    has_bgm = keep_bgm and bgm_path.exists()

    created_items: list[VariantItem] = []

    # Short-video single-output mode: keep full unchopped duration, full Stage 2 dubbed audio
    # (including multi-speaker Male/Female turns), and crisp post-zoom overlays/subtitles.
    has_audio_final = (job_dir / "audio_final.wav").exists()
    can_short_single = (
        len(plans) == 1
        and not append
        and source_dur <= 65.0
        and (
            stage3_overlay_cfg is None
            or (not voice_id.strip() and has_audio_final and cut_source_video.name == "master_nosub.mp4")
        )
    )
    if can_short_single:
        plan = plans[0]
        var_num = start_num
        while f"variant_{var_num:02d}.mp4" in locked_files:
            var_num += 1
        var_id = f"variant_{var_num:02d}"
        filename = f"{var_id}.mp4"
        out_mp4 = variants_dir / filename

        if enable_visual_variations:
            preset_name, preset_tpl = VISUAL_PRESETS[0]
            preset_vf = preset_tpl.format(w=src_w, h=src_h)
        else:
            preset_name, preset_vf = "none", None

        use_reapply_overlays = (
            (stage3_overlay_cfg is not None or stage3_sub_cfg is not None)
            and cut_source_video.name == "master_nosub.mp4"
            and has_audio_final
        )
        if use_reapply_overlays:
            vf_parts_short: list[str] = []
            if preset_vf:
                vf_parts_short.append(preset_vf)
            if stage3_overlay_cfg is not None:
                vf_parts_short.extend(
                    build_marketing_overlay_filters(
                        stage3_overlay_cfg,
                        src_w,
                        src_h,
                        language=target_language,
                        work_dir=tmp_dir,
                        subtitle=stage3_sub_cfg if (stage3_sub_cfg is not None and stage3_sub_cfg.enabled) else None,
                    )
                )
            master_ass_path = job_dir / "master_subtitles.ass"
            if stage3_sub_cfg is not None and stage3_sub_cfg.enabled and master_ass_path.is_file():
                vf_parts_short.append(build_ass_filter_expr(master_ass_path))
            combined_short_vf = ",".join(vf_parts_short) if vf_parts_short else None
            meta = export_standard_mp4(
                cut_source_video,
                out_mp4,
                input_audio=job_dir / "audio_final.wav",
                video_filter=combined_short_vf,
                strip_metadata=True,
                normalize_loudness=enable_anti_fingerprint,
                verify=True,
            )
            for tmp_txt in tmp_dir.glob("_overlay_*.txt"):
                tmp_txt.unlink(missing_ok=True)
        else:
            meta = export_standard_mp4(
                source_video,
                out_mp4,
                video_filter=preset_vf,
                strip_metadata=True,
                normalize_loudness=enable_anti_fingerprint,
                verify=True,
            )
        full_scene_order = [s.scene_id for s in scenes] or plan.scene_order
        variant_obj = VariantItem(
            variant_id=var_id,
            filename=filename,
            video_url=f"/api/jobs/{job.job_id}/media/variants/{filename}",
            strategy="Bản đầy đủ (Short ≤ 65s)",
            title=str((job.source_item or {}).get("title") or plan.title),
            scene_order=full_scene_order,
            script_segments=plan.script_segments,
            visual_preset=preset_name,
            planner_engine=plan.planner_engine,
            probe_meta=meta,
            created_at=datetime.now(timezone.utc).isoformat(),
        )
        topic = _clean_topic(str((job.source_item or {}).get("title") or job.job_id), True)
        orig_score, _ = evaluate_originality_score(
            job,
            job_dir,
            variant_obj,
            has_loudnorm=enable_anti_fingerprint,
            metadata_stripped=True,
            has_anti_fingerprint=enable_anti_fingerprint,
        )
        v_cap, v_tags = build_variant_tiktok_caption(
            topic,
            variant_obj,
            tiktok_goal,
            product_cta_hint=product_cta_hint,
        )
        variant_obj = variant_obj.model_copy(
            update={
                "originality_score": orig_score,
                "tiktok_caption": v_cap,
                "tiktok_hashtags": v_tags,
            }
        )
        created_items.append(variant_obj)
        for left in tmp_dir.glob("*"):
            left.unlink(missing_ok=True)
        try:
            tmp_dir.rmdir()
        except OSError:
            pass
        save_variants_manifest(job_dir, created_items)
        return created_items

    next_num = start_num
    for idx, plan in enumerate(plans):
        while f"variant_{next_num:02d}.mp4" in locked_files:
            next_num += 1
        var_num = next_num
        next_num += 1
        var_id = f"variant_{var_num:02d}"
        filename = f"{var_id}.mp4"
        out_mp4 = variants_dir / filename

        shot_files: list[Path] = []
        audio_chunks: list[np.ndarray] = []
        variant_sub_segments: list[dict[str, object]] = []

        ordered_scenes = [scene_map.get(seg.scene_id) or scenes[0] for seg in plan.script_segments]
        total_scene_dur = max(0.5, sum(max(0.3, sc.duration) for sc in ordered_scenes))
        accumulated_dur = 0.0

        for seg_idx, seg in enumerate(plan.script_segments):
            scene = scene_map.get(seg.scene_id) or scenes[0]
            rem_count = len(plan.script_segments) - seg_idx
            remaining_budget = max(0.45, max_total_dur - accumulated_dur - 0.35 * (rem_count - 1))
            shot_cap = max(
                0.6,
                min(
                    max(0.3, scene.duration) * MAX_SHOT_STRETCH + MAX_SHOT_FREEZE_SEC,
                    (max(0.3, scene.duration) / total_scene_dur) * max_total_dur,
                ),
            )
            slot_budget = max(0.45, min(shot_cap, remaining_budget))
            tts_budget = max(0.35, slot_budget - 0.08)

            scene_voice = _resolve_voice_for_scene(
                scene,
                chosen_voice,
                voice_id,
                speaker_voice_map,
                seg_timeline,
            )
            mp3_path = await _synth_cached_clip(tts_cache_dir, seg.text, scene_voice, rate)
            wav_arr, tts_actual_dur = _decode_tts_wav(
                mp3_path,
                tmp_dir / f"{var_id}_seg{seg_idx}.wav",
                max_slot_sec=tts_budget,
                hard_max_sec=tts_budget,
            )

            # Small 80ms breathing pause between shots
            pad_samples = int(0.08 * TARGET_SR)
            padded_audio = np.vstack([wav_arr, np.zeros((pad_samples, 2), dtype=np.float32)])
            seg_start = accumulated_dur
            seg_target_dur = len(padded_audio) / float(TARGET_SR)
            accumulated_dur += seg_target_dur
            variant_sub_segments.extend(
                _split_variant_caption_chunks(
                    seg.text,
                    seg_start,
                    seg_start + max(0.2, seg_target_dur - 0.01),
                )
            )

            shot_mp4 = tmp_dir / f"{var_id}_shot{seg_idx}.mp4"
            _extract_shot_fitted_to_duration(cut_source_video, scene, seg_target_dur, shot_mp4)
            shot_files.append(shot_mp4)
            audio_chunks.append(padded_audio)

        concat_mp4 = tmp_dir / f"{var_id}_concat.mp4"
        _concat_shot_clips(shot_files, concat_mp4)

        voice_track = np.vstack(audio_chunks) if audio_chunks else np.zeros((TARGET_SR, 2), dtype=np.float32)
        total_samples = len(voice_track)

        if has_bgm:
            bgm_arr = tts_sync._load_bgm_stereo_44k(bgm_path, total_samples, loop_if_shorter=True)
            mixed = voice_track + bgm_arr * (bgm_volume * 0.65)
        else:
            mixed = voice_track

        mixed = np.tanh(mixed * 0.95) / np.tanh(0.95)
        mixed = np.clip(mixed, -0.98, 0.98).astype(np.float32)

        final_wav = tmp_dir / f"{var_id}_audio.wav"
        sf.write(str(final_wav), mixed, TARGET_SR)

        if enable_visual_variations:
            preset_name, preset_tpl = VISUAL_PRESETS[(var_num - 1) % len(VISUAL_PRESETS)]
            preset_vf = preset_tpl.format(w=src_w, h=src_h)
        else:
            preset_name, preset_vf = "none", None

        vf_parts: list[str] = []
        if preset_vf:
            vf_parts.append(preset_vf)

        active_subtitle = (
            stage3_sub_cfg
            if (stage3_sub_cfg is not None and stage3_sub_cfg.enabled and variant_sub_segments)
            else None
        )

        if stage3_overlay_cfg is not None:
            ovl_filters = build_marketing_overlay_filters(
                stage3_overlay_cfg,
                src_w,
                src_h,
                language=target_language,
                work_dir=tmp_dir,
                subtitle=active_subtitle,
                subtitle_segments=variant_sub_segments if active_subtitle is not None else None,
            )
            vf_parts.extend(ovl_filters)

        var_ass_path: Optional[Path] = None
        if active_subtitle is not None:
            var_ass_path = tmp_dir / f"{var_id}_sub.ass"
            generate_ass_subtitles(
                variant_sub_segments,
                var_ass_path,
                src_w,
                src_h,
                style=active_subtitle.style,
                position=active_subtitle.position,
                language=target_language,
                font_scale=active_subtitle.font_scale,
                margin_v_override=stage3_sub_margin_v,
            )
            vf_parts.append(build_ass_filter_expr(var_ass_path))

        combined_vf = ",".join(vf_parts) if vf_parts else None

        meta = export_standard_mp4(
            concat_mp4,
            out_mp4,
            input_audio=final_wav,
            video_filter=combined_vf,
            strip_metadata=True,
            normalize_loudness=enable_anti_fingerprint,
            verify=True,
        )

        # Clean up temporary files for this variant
        cleanup_paths = shot_files + [concat_mp4, final_wav]
        if var_ass_path is not None:
            cleanup_paths.append(var_ass_path)
        for f in cleanup_paths:
            f.unlink(missing_ok=True)
        for tmp_txt in tmp_dir.glob("_overlay_*.txt"):
            tmp_txt.unlink(missing_ok=True)

        variant_obj = VariantItem(
            variant_id=var_id,
            filename=filename,
            video_url=f"/api/jobs/{job.job_id}/media/variants/{filename}",
            strategy=plan.strategy,
            title=plan.title,
            scene_order=plan.scene_order,
            script_segments=plan.script_segments,
            visual_preset=preset_name,
            planner_engine=plan.planner_engine,
            probe_meta=meta,
            created_at=datetime.now(timezone.utc).isoformat(),
        )
        topic = _clean_topic(str((job.source_item or {}).get("title") or job.job_id), True)
        orig_score, _ = evaluate_originality_score(
            job,
            job_dir,
            variant_obj,
            has_loudnorm=enable_anti_fingerprint,
            metadata_stripped=True,
            has_anti_fingerprint=enable_anti_fingerprint,
        )
        v_cap, v_tags = build_variant_tiktok_caption(
            topic,
            variant_obj,
            tiktok_goal,
            product_cta_hint=product_cta_hint,
        )
        variant_obj = variant_obj.model_copy(
            update={
                "originality_score": orig_score,
                "tiktok_caption": v_cap,
                "tiktok_hashtags": v_tags,
            }
        )
        created_items.append(variant_obj)

    for left in tmp_dir.glob("*"):
        left.unlink(missing_ok=True)
    try:
        tmp_dir.rmdir()
    except OSError:
        pass

    all_variants = existing + created_items
    save_variants_manifest(job_dir, all_variants)
    return created_items
