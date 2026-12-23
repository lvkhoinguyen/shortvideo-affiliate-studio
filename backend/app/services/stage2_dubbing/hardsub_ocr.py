from __future__ import annotations

import re
from difflib import SequenceMatcher
from pathlib import Path
from typing import Optional

import cv2

from app.models.dubbing import TranscriptSegment
from app.services.stage3_masking.box_tracker import _WATERMARK_RE
from app.services.stage3_masking.ocr_detector import (
    _get_rapidocr,
    _parse_rapidocr_result,
    sample_video_frames,
)

_JP_KANA_RE = re.compile(r"[\u3040-\u30ff]")
_KO_HANGUL_RE = re.compile(r"[\uac00-\ud7af]")
_CJK_HAN_RE = re.compile(r"[\u3400-\u9fff]")
_VI_DIACRITIC_RE = re.compile(
    r"[ăâđêôơưĂÂĐÊÔƠƯàáảãạằắẳẵặầấẩẫậèéẻẽẹềếểễệìíỉĩịòóỏõọồốổỗộờớởỡợùúủũụừứửữựỳýỷỹỵ]"
)
_NOISE_ONLY_RE = re.compile(r"^[\W\d_a-zA-Z]{1,2}$")


def detect_caption_language(texts: list[str]) -> str:
    """Detect primary language code from extracted subtitle caption texts."""
    joined = " ".join(t for t in texts if t).strip()
    if not joined:
        return "en"
    if _JP_KANA_RE.search(joined):
        return "ja"
    if _KO_HANGUL_RE.search(joined):
        return "ko"
    cjk_count = len(_CJK_HAN_RE.findall(joined))
    if cjk_count >= 2:
        return "zh"
    if _VI_DIACRITIC_RE.search(joined):
        return "vi"
    return "en"


def _norm_caption(text: str) -> str:
    return re.sub(r"[\s\W_]+", "", (text or "").lower())


def _captions_similar(a: str, b: str) -> bool:
    na = _norm_caption(a)
    nb = _norm_caption(b)
    if not na or not nb:
        return False
    if na == nb:
        return True
    return SequenceMatcher(None, na, nb).ratio() >= 0.72


def merge_ocr_caption_timeline(
    frame_captions: list[tuple[float, str, float]],
    duration: float,
    step_sec: float = 0.5,
) -> list[TranscriptSegment]:
    """
    Merge consecutive frame-level OCR caption detections into clean, monotonic,
    non-overlapping TranscriptSegments, tolerating minor 1-character OCR typos.
    """
    if not frame_captions:
        return []

    sorted_caps = sorted(
        [(float(ts), (txt or "").strip(), float(conf)) for ts, txt, conf in frame_captions if (txt or "").strip()],
        key=lambda x: x[0],
    )
    if not sorted_caps:
        return []

    max_gap = max(1.2, step_sec * 2.2)
    groups: list[list[tuple[float, str, float]]] = [[sorted_caps[0]]]

    for ts, txt, conf in sorted_caps[1:]:
        cur_group = groups[-1]
        prev_ts, prev_txt, _prev_conf = cur_group[-1]
        if (ts - prev_ts) <= max_gap and _captions_similar(prev_txt, txt):
            cur_group.append((ts, txt, conf))
        else:
            groups.append([(ts, txt, conf)])

    raw_segs: list[TranscriptSegment] = []
    for idx, grp in enumerate(groups):
        # Pick highest-confidence (tie-break: longest) reading to suppress 1-char OCR typos
        best_txt = max(grp, key=lambda x: (round(x[2], 3), len(x[1])))[1]
        start = max(0.0, grp[0][0] - step_sec * 0.35)
        end = grp[-1][0] + step_sec * 0.55
        if duration > 0:
            end = min(duration, end)
        if end <= start + 0.15:
            end = start + 0.4
            if duration > 0:
                end = min(duration, max(start + 0.2, end))
        raw_segs.append(
            TranscriptSegment(
                id=idx,
                start=round(start, 3),
                end=round(end, 3),
                speaker_id="SPEAKER_00",
                text=best_txt,
            )
        )

    # Guarantee strictly monotonic non-overlapping timestamps
    resolved: list[TranscriptSegment] = []
    for seg in raw_segs:
        st = seg.start
        en = seg.end
        if resolved:
            prev = resolved[-1]
            if prev.end > st:
                mid = round((prev.end + st) / 2.0, 3)
                if mid > prev.start + 0.15 and en > mid + 0.15:
                    resolved[-1] = prev.model_copy(update={"end": mid})
                    st = mid
                else:
                    st = prev.end
            if en <= st + 0.15:
                en = round(st + 0.25, 3)
        resolved.append(seg.model_copy(update={"id": len(resolved), "start": round(st, 3), "end": round(en, 3)}))
    return resolved


def extract_hardsub_ocr_transcript(
    source_mp4: Path,
    duration: float,
    *,
    sample_fps: float = 2.0,
    min_distinct_lines: int = 4,
) -> Optional[tuple[str, list[TranscriptSegment]]]:
    """
    Extract speech transcript directly from burned-in horizontal subtitles (hardsubs)
    using RapidOCR ONNX on CPU. Greatly improves accuracy for Chinese/CJK short videos
    with BGM where small Whisper models mishear homophones.
    """
    if not source_mp4.exists():
        return None

    dur_val = max(float(duration or 0.0), 1.0)
    max_frames = min(120, max(20, int(dur_val * sample_fps) + 4))
    frames, width, height, probed_dur = sample_video_frames(
        source_mp4,
        sample_fps=sample_fps,
        max_frames=max_frames,
    )
    eff_dur = float(duration or probed_dur or 0.0)
    if not frames or width <= 16 or height <= 16:
        return None

    ocr = _get_rapidocr()
    raw_by_frame: list[tuple[float, list[tuple[int, int, int, int, str, float]]]] = []

    for ts, frame in frames:
        ocr_input = frame
        scale_back = 1.0
        fh, fw = frame.shape[:2]
        if fw > 720:
            scale_back = fw / 720.0
            new_h = max(2, int(round(fh / scale_back)))
            ocr_input = cv2.resize(frame, (720, new_h), interpolation=cv2.INTER_AREA)

        res, _ = ocr(ocr_input)
        dets = _parse_rapidocr_result(res, ts, min_confidence=0.55)
        kept: list[tuple[int, int, int, int, str, float]] = []
        for d in dets:
            if abs(float(d.tilt_deg)) > 8.0:
                continue
            txt = (d.text or "").strip()
            if not txt or _WATERMARK_RE.search(txt) or _NOISE_ONLY_RE.fullmatch(txt):
                continue
            ox = int(round(d.x * scale_back))
            oy = int(round(d.y * scale_back))
            ow = int(round(d.w * scale_back))
            oh = int(round(d.h * scale_back))
            # Hardsubs live in the lower half / mid-lower band of vertical videos
            if oy < int(round(height * 0.48)):
                continue
            kept.append((ox, oy, ow, oh, txt, float(d.score)))
        if kept:
            raw_by_frame.append((ts, kept))

    if not raw_by_frame:
        return None

    # Find dominant centered horizontal subtitle Y-band (5% height bins)
    bin_size = max(16.0, height * 0.05)
    bin_counts: dict[int, int] = {}
    for _ts, dets in raw_by_frame:
        for ox, oy, ow, oh, _txt, _score in dets:
            cx = ox + ow / 2.0
            if abs(cx - width / 2.0) > 0.25 * width:
                continue
            cy = oy + oh / 2.0
            b = int(cy // bin_size)
            bin_counts[b] = bin_counts.get(b, 0) + 1

    if not bin_counts:
        return None

    best_bin = max(bin_counts, key=lambda b: bin_counts[b])
    band_center_y = (best_bin + 0.5) * bin_size
    band_tol = height * 0.10

    frame_captions: list[tuple[float, str, float]] = []
    for ts, dets in raw_by_frame:
        band_dets = [
            d
            for d in dets
            if abs((d[1] + d[3] / 2.0) - band_center_y) <= band_tol
            and abs((d[0] + d[2] / 2.0) - width / 2.0) <= 0.30 * width
        ]
        if not band_dets:
            continue
        # Sort top-to-bottom, left-to-right for reading order
        band_dets.sort(key=lambda d: (round(d[1] / max(12.0, d[3] * 0.6)), d[0]))
        join_sep = "" if detect_caption_language([d[4] for d in band_dets]) in ("zh", "ja") else " "
        joined_text = join_sep.join(d[4] for d in band_dets).strip()
        avg_conf = sum(d[5] for d in band_dets) / len(band_dets)
        if joined_text:
            frame_captions.append((ts, joined_text, avg_conf))

    if not frame_captions:
        return None

    step_sec = (eff_dur / max(1, len(frames))) if eff_dur > 0 else (1.0 / max(sample_fps, 0.25))
    segments = merge_ocr_caption_timeline(frame_captions, eff_dur, step_sec=max(0.25, step_sec))

    required_lines = 3 if eff_dur < 15.0 else min_distinct_lines
    covered = sum(max(0.0, s.end - s.start) for s in segments)
    distinct_norms = {_norm_caption(s.text) for s in segments if _norm_caption(s.text)}

    if (
        len(segments) < required_lines
        or len(distinct_norms) < 3
        or covered < max(2.0, eff_dur * 0.22)
    ):
        return None

    lang = detect_caption_language([s.text for s in segments])
    return lang, segments
