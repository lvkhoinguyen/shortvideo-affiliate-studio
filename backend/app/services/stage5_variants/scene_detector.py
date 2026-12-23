from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Optional

import cv2

from app.core.job_store import JobRecord
from app.core.media_export import probe_video
from app.models.variants import SceneDetectionResponse, SceneShot


def resolve_stage5_input(job: JobRecord, job_dir: Path) -> Path:
    """Resolve input video for Stage 5 in priority order."""
    preferred = job.artifacts.get("stage5_input")
    candidates: list[str] = []
    if preferred:
        candidates.append(preferred)
    candidates.extend(["opencut_export.mp4", "master.mp4", "dubbed.mp4", "source.mp4"])

    for name in candidates:
        p = job_dir / name
        if p.exists() and p.is_file():
            return p
    raise FileNotFoundError("Không tìm thấy video đầu vào cho Stage 5 trong job.")


def _load_transcript_lines(job_dir: Path) -> list[tuple[float, float, str]]:
    """Load available transcript/translated lines to annotate detected scenes."""
    for fname in ("dub_config.json", "asr.json"):
        p = job_dir / fname
        if p.exists():
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                segs = data.get("segments") or []
                lines: list[tuple[float, float, str]] = []
                for s in segs:
                    txt = str(s.get("translated_text") or s.get("text") or "").strip()
                    if txt:
                        lines.append((float(s.get("start", 0.0)), float(s.get("end", 0.0)), txt))
                if lines:
                    return lines
            except Exception:
                continue
    return []


def _merge_short_scenes(
    bounds: list[tuple[float, float]],
    duration: float,
    max_scenes: int = 8,
) -> list[tuple[float, float]]:
    """Merge micro-cuts into coherent shots while preserving at least 3 shots when possible."""
    merged = list(bounds)
    min_dur = 1.8 if duration >= 8.0 else 1.2
    while len(merged) > 3:
        durations = [e - s for s, e in merged]
        if min(durations) >= min_dur and len(merged) <= max_scenes:
            break
        idx = min(range(len(merged)), key=lambda i: durations[i])
        if idx == 0:
            left_idx, right_idx = 0, 1
        elif idx == len(merged) - 1:
            left_idx, right_idx = idx - 1, idx
        elif durations[idx - 1] <= durations[idx + 1]:
            left_idx, right_idx = idx - 1, idx
        else:
            left_idx, right_idx = idx, idx + 1
        merged[left_idx] = (merged[left_idx][0], merged[right_idx][1])
        merged.pop(right_idx)
    return merged


def _assign_transcript_snippets(
    lines: list[tuple[float, float, str]],
    bounds: list[tuple[float, float]],
) -> list[str]:
    """Assign each transcript line only to the single scene with maximum time overlap."""
    buckets: list[list[str]] = [[] for _ in bounds]
    for ls, le, raw_txt in lines:
        clean_txt = re.sub(r"#\S+", "", raw_txt)
        clean_txt = re.sub(r"\s+", " ", clean_txt).strip()
        if not clean_txt:
            continue
        best_idx = -1
        best_overlap = 0.0
        for idx, (bs, be) in enumerate(bounds):
            overlap = min(be, le) - max(bs, ls)
            if overlap > best_overlap:
                best_overlap = overlap
                best_idx = idx
        if best_idx >= 0:
            buckets[best_idx].append(clean_txt)
    return [" ".join(parts)[:200].strip() for parts in buckets]


def _extract_scene_thumbnail(video_path: Path, timestamp: float, out_jpg: Path) -> bool:
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        return False
    try:
        cap.set(cv2.CAP_PROP_POS_MSEC, max(0.0, timestamp * 1000.0))
        ok, frame = cap.read()
        if not ok or frame is None:
            cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
            ok, frame = cap.read()
        if ok and frame is not None:
            out_jpg.parent.mkdir(parents=True, exist_ok=True)
            cv2.imwrite(str(out_jpg), frame, [int(cv2.IMWRITE_JPEG_QUALITY), 82])
            return True
        return False
    finally:
        cap.release()


def _role_for_index(idx: int, total: int) -> str:
    if idx == 0:
        return "hook"
    if total >= 2 and idx == total - 1:
        return "cta"
    return "body"


def detect_video_scenes(
    job: JobRecord,
    job_dir: Path,
    *,
    force_redetect: bool = False,
    threshold: float = 27.0,
) -> SceneDetectionResponse:
    """Detect independent video shots with PySceneDetect ContentDetector and cache scenes.json."""
    source_video = resolve_stage5_input(job, job_dir)
    # Prefer clean masked master_nosub.mp4 for scene analysis & thumbnails so flashing Stage 3
    # karaoke subtitles never trigger false scene cuts or pollute scene thumbnails.
    nosub_candidate = job_dir / "master_nosub.mp4"
    analysis_video = (
        nosub_candidate
        if source_video.name == "master.mp4" and nosub_candidate.is_file()
        else source_video
    )
    analysis_mtime = round(analysis_video.stat().st_mtime, 3)
    scenes_path = job_dir / "scenes.json"

    if not force_redetect and scenes_path.exists():
        try:
            saved = json.loads(scenes_path.read_text(encoding="utf-8"))
            saved_mtime = saved.get("source_mtime")
            if saved.get("source_video") == source_video.name and (
                saved_mtime is None or abs(float(saved_mtime) - analysis_mtime) < 0.05
            ):
                return SceneDetectionResponse(
                    job_id=job.job_id,
                    source_video=source_video.name,
                    duration=float(saved["duration"]),
                    detection_method=str(saved.get("detection_method", "pyscenedetect")),
                    scenes=[SceneShot.model_validate(s) for s in saved.get("scenes", [])],
                    cached=True,
                )
        except Exception:
            pass

    meta = probe_video(analysis_video)
    duration = float(meta.duration or 0.0)

    from scenedetect import ContentDetector, SceneManager, open_video

    video = open_video(str(analysis_video))
    scene_manager = SceneManager()
    scene_manager.add_detector(ContentDetector(threshold=threshold, min_scene_len=12))
    scene_manager.detect_scenes(video, show_progress=False)
    raw_scenes = scene_manager.get_scene_list()

    bounds: list[tuple[float, float]] = []
    for start_tc, end_tc in raw_scenes:
        s = round(float(start_tc.seconds), 3)
        e = round(float(end_tc.seconds), 3)
        if e - s >= 0.35:
            bounds.append((s, e))

    method = "pyscenedetect"
    if not bounds:
        bounds = [(0.0, round(max(duration, 1.0), 3))]
    elif len(bounds) > 3:
        pre_count = len(bounds)
        bounds = _merge_short_scenes(bounds, duration)
        if len(bounds) != pre_count:
            method = "pyscenedetect_merged"

    # Safeguard for single-shot or 2-shot clips so scene reordering always has >=3 shots
    if len(bounds) < 3 and duration >= 3.0:
        n_parts = 4 if duration >= 10.0 else 3
        step = duration / n_parts
        bounds = [
            (round(i * step, 3), round(duration if i == n_parts - 1 else (i + 1) * step, 3))
            for i in range(n_parts)
        ]
        method = "pyscenedetect_subdivided"

    transcript_lines = _load_transcript_lines(job_dir)
    snippets = _assign_transcript_snippets(transcript_lines, bounds)
    thumbs_dir = job_dir / "variants" / "scene_thumbs"
    thumbs_dir.mkdir(parents=True, exist_ok=True)

    shots: list[SceneShot] = []
    total = len(bounds)
    for idx, (s, e) in enumerate(bounds):
        dur = round(max(0.2, e - s), 3)
        thumb_name = f"scene_{idx:02d}.jpg"
        thumb_path = thumbs_dir / thumb_name
        has_thumb = _extract_scene_thumbnail(analysis_video, s + dur * 0.4, thumb_path)
        shots.append(
            SceneShot(
                scene_id=idx,
                start=s,
                end=e,
                duration=dur,
                role_hint=_role_for_index(idx, total),  # type: ignore[arg-type]
                transcript_snippet=snippets[idx],
                thumbnail_url=f"/api/jobs/{job.job_id}/media/variants/scene_thumbs/{thumb_name}"
                if has_thumb
                else None,
            )
        )

    payload = {
        "job_id": job.job_id,
        "source_video": source_video.name,
        "source_mtime": analysis_mtime,
        "duration": duration,
        "detection_method": method,
        "scenes": [s.model_dump() for s in shots],
    }
    scenes_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    return SceneDetectionResponse(
        job_id=job.job_id,
        source_video=source_video.name,
        duration=duration,
        detection_method=method,
        scenes=shots,
        cached=False,
    )
