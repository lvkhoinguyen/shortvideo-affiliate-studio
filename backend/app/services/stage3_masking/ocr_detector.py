from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Optional

import cv2
import numpy as np

from app.core.media_export import probe_video
from app.models.masking import MaskDetectResponse, MaskRegion
from app.services.stage3_masking.box_tracker import (
    RawDetection,
    normalize_region_coords,
    stabilize_mask_regions,
)

_OCR_SINGLETON: Any = None


def _get_rapidocr() -> Any:
    global _OCR_SINGLETON
    if _OCR_SINGLETON is None:
        from rapidocr_onnxruntime import RapidOCR

        _OCR_SINGLETON = RapidOCR()
    return _OCR_SINGLETON


def sample_video_frames(
    source_mp4: Path,
    sample_fps: float = 2.0,
    max_frames: int = 45,
) -> tuple[list[tuple[float, np.ndarray]], int, int, float]:
    """Sample frames evenly across source_mp4 using OpenCV."""
    meta = probe_video(source_mp4)
    cap = cv2.VideoCapture(str(source_mp4))
    if not cap.isOpened():
        raise RuntimeError(f"Không thể mở video bằng OpenCV: {source_mp4}")

    try:
        native_fps = cap.get(cv2.CAP_PROP_FPS) or meta.fps or 25.0
        total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        duration = meta.duration or (total_frames / native_fps if total_frames > 0 else 0.0)

        step = max(1, int(round(native_fps / max(sample_fps, 0.25))))
        if total_frames > 0 and (total_frames / step) > max_frames:
            step = max(1, int(np.ceil(total_frames / max_frames)))

        frames: list[tuple[float, np.ndarray]] = []
        idx = 0
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            if idx % step == 0:
                ts = round(idx / native_fps, 3) if native_fps > 0 else 0.0
                frames.append((ts, frame))
                if len(frames) >= max_frames:
                    break
            idx += 1

        if not frames:
            cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
            ok, frame = cap.read()
            if ok:
                frames.append((0.0, frame))

        w = int(meta.width or (frames[0][1].shape[1] if frames else 0))
        h = int(meta.height or (frames[0][1].shape[0] if frames else 0))
        return frames, w, h, duration
    finally:
        cap.release()


def _parse_rapidocr_result(
    result: Any,
    timestamp: float,
    min_confidence: float,
) -> list[RawDetection]:
    detections: list[RawDetection] = []
    if not result:
        return detections
    for item in result:
        if not item or len(item) < 3:
            continue
        poly, text, score_raw = item[0], item[1], item[2]
        try:
            score = float(score_raw)
        except (TypeError, ValueError):
            score = 0.0
        if score < min_confidence:
            continue
        xs = [int(round(pt[0])) for pt in poly]
        ys = [int(round(pt[1])) for pt in poly]
        x1, y1, x2, y2 = min(xs), min(ys), max(xs), max(ys)
        w = x2 - x1
        h = y2 - y1
        if w < 12 or h < 10:
            continue
        tilt_deg = 0.0
        if len(poly) >= 2:
            try:
                dx = float(poly[1][0]) - float(poly[0][0])
                dy = float(poly[1][1]) - float(poly[0][1])
                raw_ang = abs(math.degrees(math.atan2(dy, dx)))
                tilt_deg = round(min(raw_ang, abs(180.0 - raw_ang)), 2)
            except Exception:
                tilt_deg = 0.0
        detections.append(
            RawDetection(
                timestamp=timestamp,
                x=x1,
                y=y1,
                w=w,
                h=h,
                text=str(text or "").strip(),
                score=score,
                tilt_deg=tilt_deg,
            )
        )
    return detections


def _region_overlaps_existing(
    cand: tuple[int, int, int, int],
    existing: list[MaskRegion],
) -> bool:
    cx, cy, cw, ch = cand
    cx2, cy2 = cx + cw, cy + ch
    mid_x = cx + cw / 2.0
    mid_y = cy + ch / 2.0
    cand_area = max(1.0, float(cw * ch))
    for reg in existing:
        rx, ry, rw, rh = reg.x, reg.y, reg.w, reg.h
        rx2, ry2 = rx + rw, ry + rh
        if rx <= mid_x <= rx2 and ry <= mid_y <= ry2:
            return True
        ix1, iy1 = max(cx, rx), max(cy, ry)
        ix2, iy2 = min(cx2, rx2), min(cy2, ry2)
        if ix2 > ix1 and iy2 > iy1:
            inter = float((ix2 - ix1) * (iy2 - iy1))
            union = cand_area + float(rw * rh) - inter
            if union > 0 and (inter / union) > 0.20:
                return True
    return False


def detect_static_graphic_logos(
    frames: list[tuple[float, np.ndarray]],
    width: int,
    height: int,
    duration: float,
    existing_regions: list[MaskRegion],
    *,
    padding_px: int = 8,
) -> list[MaskRegion]:
    """
    Detect persistent graphic logos / icons without readable text using multi-frame Sobel edge
    persistence over a moving background (outer watermark bands & corners only).
    """
    if len(frames) < 6 or width <= 16 or height <= 16:
        return []

    target_w = min(360, width)
    scale_back = width / float(target_w)
    target_h = max(16, int(round(height / scale_back)))

    grays: list[np.ndarray] = []
    edges_list: list[np.ndarray] = []
    for _ts, frame in frames:
        small = cv2.resize(frame, (target_w, target_h), interpolation=cv2.INTER_AREA)
        gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY).astype(np.float32)
        grays.append(gray)
        gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
        gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
        edges_list.append(cv2.magnitude(gx, gy))

    gray_stack = np.stack(grays, axis=0)
    # Guard against static still-image clips: require real motion between consecutive sampled frames
    mean_frame_diff = float(np.mean(np.abs(np.diff(gray_stack, axis=0))))
    if mean_frame_diff < 4.0:
        return []

    edge_stack = np.stack(edges_list, axis=0)
    persistent_edge = np.percentile(edge_stack, 25, axis=0)
    temporal_std = np.std(gray_stack, axis=0)

    # Outer watermark zones: top 14%, bottom 12%, and 4 corners (18% W x 18% H)
    zone_mask = np.zeros((target_h, target_w), dtype=np.uint8)
    top_h = int(round(target_h * 0.14))
    bot_y = int(round(target_h * 0.88))
    corn_w = int(round(target_w * 0.18))
    corn_h = int(round(target_h * 0.18))
    zone_mask[:top_h, :] = 1
    zone_mask[bot_y:, :] = 1
    zone_mask[:corn_h, :corn_w] = 1
    zone_mask[:corn_h, target_w - corn_w :] = 1
    zone_mask[target_h - corn_h :, :corn_w] = 1
    zone_mask[target_h - corn_h :, target_w - corn_w :] = 1

    binary = ((persistent_edge > 34.0) & (zone_mask > 0)).astype(np.uint8) * 255
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (5, 5))
    closed = cv2.morphologyEx(binary, cv2.MORPH_CLOSE, kernel)

    num_labels, _labels, stats, _centroids = cv2.connectedComponentsWithStats(closed, connectivity=8)
    found: list[MaskRegion] = []
    combined_existing = list(existing_regions)

    for lbl in range(1, num_labels):
        sx = int(stats[lbl, cv2.CC_STAT_LEFT])
        sy = int(stats[lbl, cv2.CC_STAT_TOP])
        sw = int(stats[lbl, cv2.CC_STAT_WIDTH])
        sh = int(stats[lbl, cv2.CC_STAT_HEIGHT])
        area = int(stats[lbl, cv2.CC_STAT_AREA])
        if area < 18:
            continue

        ox = int(round(sx * scale_back))
        oy = int(round(sy * scale_back))
        ow = int(round(sw * scale_back))
        oh = int(round(sh * scale_back))

        if ow < 24 or oh < 18:
            continue
        if ow > int(round(width * 0.34)) or oh > int(round(height * 0.13)):
            continue

        # Verify the surrounding ring has genuine background motion (rules out static letterbox/borders)
        ring_pad = 6
        rx0 = max(0, sx - ring_pad)
        ry0 = max(0, sy - ring_pad)
        rx1 = min(target_w, sx + sw + ring_pad)
        ry1 = min(target_h, sy + sh + ring_pad)
        ring_mask = np.ones((ry1 - ry0, rx1 - rx0), dtype=bool)
        ring_mask[(sy - ry0) : (sy - ry0 + sh), (sx - rx0) : (sx - rx0 + sw)] = False
        if not np.any(ring_mask):
            continue
        ring_patch_std = temporal_std[ry0:ry1, rx0:rx1][ring_mask]
        if float(np.mean(ring_patch_std)) < 9.0:
            continue

        x1 = max(2, ox - padding_px)
        y1 = max(2, oy - padding_px)
        x2 = min(width - 2, ox + ow + padding_px)
        y2 = min(height - 2, oy + oh + padding_px)
        w = max(8, x2 - x1)
        h = max(8, y2 - y1)

        if _region_overlaps_existing((x1, y1, w, h), combined_existing):
            continue

        idx = len(found) + 1
        reg = normalize_region_coords(
            MaskRegion(
                id=f"logo_{idx}",
                kind="watermark",
                label=f"Logo hình ảnh #{idx}",
                x=x1,
                y=y1,
                w=w,
                h=h,
                always_on=True,
                start_time=0.0,
                end_time=round(max(duration, 0.0), 3),
                active_intervals=[],
                method="inpaint",
                blur_strength=22,
                enabled=True,
                sample_texts=["[Logo/Icon tĩnh]"],
                hit_count=len(frames),
                confidence=0.8,
            ),
            width,
            height,
        )
        found.append(reg)
        combined_existing.append(reg)
        if len(found) >= 4:
            break

    found.sort(key=lambda r: float(r.confidence or 0.0), reverse=True)
    return found[:2]


def detect_mask_regions(
    job_id: str,
    job_dir: Path,
    *,
    force_redetect: bool = False,
    sample_fps: float = 2.0,
    padding_px: int = 10,
    min_confidence: float = 0.45,
) -> MaskDetectResponse:
    """Scan frames of source.mp4 with RapidOCR, stabilize boxes, and save mask_regions.json."""
    regions_path = job_dir / "mask_regions.json"
    preview_path = job_dir / "mask_preview_frame.jpg"

    if not force_redetect and regions_path.exists() and preview_path.exists():
        try:
            saved = json.loads(regions_path.read_text(encoding="utf-8"))
            return MaskDetectResponse(
                job_id=job_id,
                video_width=int(saved["video_width"]),
                video_height=int(saved["video_height"]),
                duration=float(saved["duration"]),
                frames_scanned=int(saved.get("frames_scanned", 0)),
                ocr_engine=str(saved.get("ocr_engine", "rapidocr_onnxruntime")),
                preview_frame_url=f"/api/jobs/{job_id}/media/mask_preview_frame.jpg",
                regions=[MaskRegion.model_validate(r) for r in saved.get("regions", [])],
                cached=True,
            )
        except Exception:
            pass

    source_mp4 = job_dir / "source.mp4"
    if not source_mp4.exists():
        raise FileNotFoundError(f"source.mp4 không tồn tại trong job {job_id}.")

    frames, width, height, duration = sample_video_frames(source_mp4, sample_fps=sample_fps)
    ocr = _get_rapidocr()

    all_detections: list[RawDetection] = []
    best_frame: Optional[np.ndarray] = frames[len(frames) // 2][1] if frames else None
    best_hits = -1

    for ts, frame in frames:
        ocr_input = frame
        scale_back = 1.0
        fh, fw = frame.shape[:2]
        if fw > 720:
            scale_back = fw / 720.0
            new_h = max(2, int(round(fh / scale_back)))
            ocr_input = cv2.resize(frame, (720, new_h), interpolation=cv2.INTER_AREA)

        res, _ = ocr(ocr_input)
        dets = _parse_rapidocr_result(res, ts, min_confidence=min_confidence)
        if scale_back != 1.0:
            dets = [
                RawDetection(
                    timestamp=d.timestamp,
                    x=int(round(d.x * scale_back)),
                    y=int(round(d.y * scale_back)),
                    w=int(round(d.w * scale_back)),
                    h=int(round(d.h * scale_back)),
                    text=d.text,
                    score=d.score,
                    tilt_deg=d.tilt_deg,
                )
                for d in dets
            ]
        all_detections.extend(dets)
        if len(dets) > best_hits:
            best_hits = len(dets)
            best_frame = frame

    if best_frame is not None:
        cv2.imwrite(str(preview_path), best_frame, [int(cv2.IMWRITE_JPEG_QUALITY), 88])

    regions = stabilize_mask_regions(
        all_detections,
        width=width,
        height=height,
        duration=duration,
        padding_px=padding_px,
        frames_scanned=len(frames),
        sample_fps=sample_fps,
    )
    graphic_logos = detect_static_graphic_logos(
        frames,
        width=width,
        height=height,
        duration=duration,
        existing_regions=regions,
        padding_px=max(6, min(padding_px, 12)),
    )

    source_language = ""
    target_language = "vi"
    asr_path = job_dir / "asr.json"
    if asr_path.exists():
        try:
            asr_data = json.loads(asr_path.read_text(encoding="utf-8"))
            source_language = str(asr_data.get("source_language") or "").strip().lower()
        except Exception:
            source_language = ""
    dub_cfg_path = job_dir / "dub_config.json"
    if dub_cfg_path.exists():
        try:
            dub_data = json.loads(dub_cfg_path.read_text(encoding="utf-8"))
            target_language = str(dub_data.get("target_language") or "vi").strip().lower()
        except Exception:
            target_language = "vi"

    from app.services.stage3_masking.llm_mask_filter import (
        filter_mask_regions_with_llm,
        is_obvious_ui_or_product_region,
    )
    from app.services.stage3_masking.vision_mask_verifier import verify_mask_regions_with_vision

    all_candidates = list(regions) + list(graphic_logos)
    pre_filtered = [
        r for r in all_candidates if r.id.startswith("logo_") or not is_obvious_ui_or_product_region(r)
    ]

    engine_parts = ["rapidocr_onnxruntime"]
    vision_audit: list[dict[str, Any]] = []
    if pre_filtered:
        verified_regions, vision_used, vision_audit = verify_mask_regions_with_vision(
            pre_filtered,
            frames,
            width,
            height,
            source_language=source_language,
            target_language=target_language,
        )
        if vision_used:
            regions = verified_regions
            engine_parts.append("ollama_vision")
        else:
            llm_kept, llm_filtered = filter_mask_regions_with_llm(pre_filtered, width, height)
            if llm_filtered:
                engine_parts.append("ollama_filter")
            src_norm = source_language[:2]
            tgt_norm = target_language[:2]
            same_lang = bool(src_norm and tgt_norm and src_norm == tgt_norm)
            if same_lang:
                regions = [
                    r
                    for r in llm_kept
                    if not (
                        r.kind == "hardsub"
                        and 0.20 <= ((r.y + r.h / 2.0) / float(max(1, height))) <= 0.65
                    )
                ]
            else:
                regions = llm_kept
    else:
        regions = []

    if any(r.id.startswith("logo_") for r in regions):
        engine_parts.append("static_logo")
    ocr_engine = "+".join(engine_parts)

    payload: dict[str, Any] = {
        "job_id": job_id,
        "video_width": width,
        "video_height": height,
        "duration": duration,
        "frames_scanned": len(frames),
        "ocr_engine": ocr_engine,
        "regions": [r.model_dump() for r in regions],
    }
    if vision_audit:
        payload["vision_audit"] = vision_audit
    regions_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    return MaskDetectResponse(
        job_id=job_id,
        video_width=width,
        video_height=height,
        duration=duration,
        frames_scanned=len(frames),
        ocr_engine=ocr_engine,
        preview_frame_url=f"/api/jobs/{job_id}/media/mask_preview_frame.jpg",
        regions=regions,
        cached=False,
    )
