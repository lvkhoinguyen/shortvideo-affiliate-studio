from __future__ import annotations

from difflib import SequenceMatcher
import re
from dataclasses import dataclass

from app.models.masking import MaskRegion, RegionKind

_WATERMARK_RE = re.compile(
    r"(@(?=[a-zA-Z0-9_.]*[a-zA-Z])[a-zA-Z0-9_.]{3,}|#ad\b|sponsored|paid\s+partnership|tiktok|douyin|抖音|bilibili|b站|哔哩哔哩|bv[0-9a-z]{6,}|id\s*:|youtube|shorts|reels|facebook|fb\.|www\.|\.com|\.vn)",
    re.IGNORECASE,
)


@dataclass
class RawDetection:
    timestamp: float
    x: int
    y: int
    w: int
    h: int
    text: str
    score: float
    tilt_deg: float = 0.0


def _classify_detection(det: RawDetection, width: int, height: int) -> RegionKind:
    text = (det.text or "").strip()
    if _WATERMARK_RE.search(text):
        return "watermark"
    # Upper zone or small corner logo/channel tag
    if det.y < 0.22 * height:
        return "watermark"
    is_corner_x = det.x < 0.25 * width or (det.x + det.w) > 0.75 * width
    if is_corner_x and det.h < 0.08 * height and det.w < 0.45 * width:
        return "watermark"
    return "hardsub"


def _boxes_overlap_or_close(
    a: tuple[int, int, int, int],
    b: tuple[int, int, int, int],
    margin_x: int,
    margin_y: int,
) -> bool:
    ax1, ay1, aw, ah = a
    bx1, by1, bw, bh = b
    ax2, ay2 = ax1 + aw, ay1 + ah
    bx2, by2 = bx1 + bw, by1 + bh
    return not (
        ax2 + margin_x < bx1
        or bx2 + margin_x < ax1
        or ay2 + margin_y < by1
        or by2 + margin_y < ay1
    )


def _cluster_detections(
    dets: list[RawDetection],
    kind: RegionKind,
    width: int,
    height: int,
) -> list[list[RawDetection]]:
    if not dets:
        return []

    clusters: list[list[RawDetection]] = []
    cluster_boxes: list[tuple[int, int, int, int]] = []

    for det in dets:
        box = (det.x, det.y, det.w, det.h)
        matched_idx: int | None = None

        for idx, cbox in enumerate(cluster_boxes):
            cx1, cy1, cw, ch = cbox
            if kind == "hardsub":
                # Hardsubs in the same vertical subtitle band merge only when horizontally compatible
                # (prevents far-left/far-right scene labels at the same Y from expanding centered subs).
                det_cy = det.y + det.h / 2.0
                c_cy = cy1 + ch / 2.0
                det_cx = det.x + det.w / 2.0
                c_cx = cx1 + cw / 2.0
                vert_ok = abs(det_cy - c_cy) <= 0.08 * height or _boxes_overlap_or_close(
                    box, cbox, margin_x=int(0.16 * width), margin_y=int(0.05 * height)
                )
                horiz_gap = max(0, max(det.x - (cx1 + cw), cx1 - (det.x + det.w)))
                horiz_ok = horiz_gap <= int(0.16 * width) or abs(det_cx - c_cx) <= 0.16 * width
                if vert_ok and horiz_ok:
                    ny1 = min(cy1, det.y)
                    ny2 = max(cy1 + ch, det.y + det.h)
                    if (ny2 - ny1) > 0.17 * height:
                        continue
                    matched_idx = idx
                    break
            else:
                # Watermarks stay distinct per corner/region unless genuinely overlapping or adjacent
                if _boxes_overlap_or_close(
                    box, cbox, margin_x=int(0.05 * width), margin_y=int(0.02 * height)
                ):
                    ny1 = min(cy1, det.y)
                    ny2 = max(cy1 + ch, det.y + det.h)
                    nx1 = min(cx1, det.x)
                    nx2 = max(cx1 + cw, det.x + det.w)
                    if (ny2 - ny1) > 0.13 * height or (nx2 - nx1) > 0.55 * width:
                        continue
                    matched_idx = idx
                    break

        if matched_idx is None:
            clusters.append([det])
            cluster_boxes.append(box)
        else:
            clusters[matched_idx].append(det)
            ox1, oy1, ow, oh = cluster_boxes[matched_idx]
            nx1 = min(ox1, det.x)
            ny1 = min(oy1, det.y)
            nx2 = max(ox1 + ow, det.x + det.w)
            ny2 = max(oy1 + oh, det.y + det.h)
            cluster_boxes[matched_idx] = (nx1, ny1, nx2 - nx1, ny2 - ny1)

    return clusters


def normalize_region_coords(region: MaskRegion, width: int, height: int) -> MaskRegion:
    x = max(0, min(int(region.x), max(0, width - 8)))
    y = max(0, min(int(region.y), max(0, height - 8)))
    w = max(8, min(int(region.w), max(8, width - x)))
    h = max(8, min(int(region.h), max(8, height - y)))
    return region.model_copy(
        update={
            "x": x,
            "y": y,
            "w": w,
            "h": h,
            "norm_x": round(x / width, 4) if width > 0 else 0.0,
            "norm_y": round(y / height, 4) if height > 0 else 0.0,
            "norm_w": round(w / width, 4) if width > 0 else 0.0,
            "norm_h": round(h / height, 4) if height > 0 else 0.0,
        }
    )


def _distinct_fuzzy_texts(cluster: list[RawDetection]) -> list[str]:
    """Group OCR readings with fuzzy similarity so OCR typos on the same physical label count as 1 text."""
    representatives: list[str] = []
    for d in cluster:
        norm = re.sub(r"\W+", "", (d.text or "").lower())
        if not norm:
            continue
        if any(SequenceMatcher(None, norm, rep).ratio() >= 0.65 for rep in representatives):
            continue
        representatives.append(norm)
    return representatives


def _is_transient_scene_text(
    cluster: list[RawDetection],
    kind: RegionKind,
    width: int,
    height: int,
    frames_scanned: int,
) -> bool:
    """
    Filter out transient physical-scene text (product bottle labels, book covers, wall signs, shirt logos)
    across both hardsub and watermark candidates so OCR masking does not falsely blur clean footage.
    """
    if frames_scanned < 6 or not cluster:
        return False
    # Explicit platform watermarks / ad disclosures (#ad, @channel, TikTok, Douyin, etc.) are always kept
    if any(_WATERMARK_RE.search((d.text or "").strip()) for d in cluster):
        return False

    distinct_texts = _distinct_fuzzy_texts(cluster)
    hit_ratio = len(cluster) / float(frames_scanned)

    max_w = max(d.w for d in cluster)
    cxs = [d.x + d.w / 2.0 for d in cluster]
    cys = [d.y + d.h / 2.0 for d in cluster]
    mean_cx = sum(cxs) / len(cxs)
    mean_cy = sum(cys) / len(cys)
    off_center = abs(mean_cx - width / 2.0) > 0.07 * width
    drift_x = max(cxs) - min(cxs)
    drift_y = max(cys) - min(cys)
    avg_tilt = sum(abs(float(d.tilt_deg)) for d in cluster) / len(cluster)

    # Strongly tilted text comes from physical objects (bottles, shirts, angled signs), not digital overlays
    if avg_tilt > 8.5:
        return True

    # Isolated 1-2 digit numbers / single-letter OCR noise (e.g., infographic/quiz labels '1', '5', '8', '10')
    if (
        max_w < 0.16 * width
        and len(distinct_texts) >= 1
        and all(re.fullmatch(r"\d{1,2}|[a-z]", tok) for tok in distinct_texts)
    ):
        return True

    # Moving physical product label even if held on-screen for many frames
    if (
        len(distinct_texts) <= 2
        and max_w < 0.42 * width
        and (drift_x >= 10.0 or drift_y >= 10.0)
    ):
        return True

    if kind == "watermark":
        # Non-regex top/corner detections must persist and stay stationary to be a real channel watermark
        if len(cluster) == 1 and frames_scanned >= 6:
            return True
        if hit_ratio < 0.16 and len(distinct_texts) <= 2:
            return True
        if (drift_x >= 10.0 or drift_y >= 10.0) and hit_ratio < 0.35 and len(distinct_texts) <= 2:
            return True
        return False

    # Narrow static single-brand text sitting in the middle body zone (typically product packaging held to camera)
    if (
        0.22 * height <= mean_cy <= 0.65 * height
        and max_w < 0.28 * width
        and len(distinct_texts) <= 1
        and hit_ratio < 0.45
    ):
        return True

    # Persistent overlays or genuinely changing multi-word captions are real hardsubs
    if hit_ratio >= 0.22 or len(distinct_texts) >= 3:
        return False

    narrow = max_w < 0.30 * width

    # Single-frame narrow blip in a long scan -> noise / passing object
    if len(cluster) == 1 and frames_scanned >= 8 and max_w < 0.35 * width:
        return True

    # Moving physical object: same static text drifting spatially across frames (even near center)
    if narrow and len(distinct_texts) <= 2 and (drift_x >= 8.0 or drift_y >= 8.0):
        return True

    # Brief narrow off-center static label (e.g., product held up briefly)
    if hit_ratio <= 0.12 and narrow and off_center and len(distinct_texts) <= 2:
        return True

    # Brief narrow single-text static label even near center (e.g., product brand held to camera)
    if hit_ratio <= 0.12 and max_w < 0.26 * width and len(distinct_texts) <= 1:
        return True

    return False


def _compute_active_intervals(
    cluster: list[RawDetection],
    duration: float,
    frames_scanned: int,
    sample_fps: float,
) -> list[tuple[float, float]]:
    """Compute merged, edge-padded active time windows so masks turn off during clean text-free shots."""
    if not cluster or duration <= 2.0 or frames_scanned < 6:
        return []

    step = max(duration / float(frames_scanned), 1.0 / max(sample_fps, 0.25))
    edge_pad = step * 0.65
    merge_gap = max(0.85, step * 1.8)

    raw_spans = sorted(
        (max(0.0, d.timestamp - edge_pad), min(duration, d.timestamp + edge_pad))
        for d in cluster
    )
    merged: list[tuple[float, float]] = [raw_spans[0]]
    for st, en in raw_spans[1:]:
        prev_st, prev_en = merged[-1]
        if st <= prev_en + merge_gap:
            merged[-1] = (prev_st, max(prev_en, en))
        else:
            merged.append((st, en))

    covered = sum(en - st for st, en in merged)
    if covered >= duration * 0.90:
        return []
    return [(round(st, 3), round(en, 3)) for st, en in merged if en > st + 0.05]


def stabilize_mask_regions(
    detections: list[RawDetection],
    width: int,
    height: int,
    duration: float,
    *,
    padding_px: int = 10,
    frames_scanned: int = 0,
    sample_fps: float = 1.0,
) -> list[MaskRegion]:
    """Group frame-by-frame OCR detections into stable non-flickering MaskRegions."""
    if not detections or width <= 0 or height <= 0:
        return []

    hardsubs: list[RawDetection] = []
    watermarks: list[RawDetection] = []
    for det in detections:
        if _classify_detection(det, width, height) == "watermark":
            watermarks.append(det)
        else:
            hardsubs.append(det)

    regions: list[MaskRegion] = []
    for kind, group in (("hardsub", hardsubs), ("watermark", watermarks)):
        clusters = _cluster_detections(group, kind, width, height)
        kept_idx = 0
        for cluster in clusters:
            if _is_transient_scene_text(cluster, kind, width, height, frames_scanned):
                continue

            max_det_h = max(d.h for d in cluster)
            max_det_w = max(d.w for d in cluster)
            distinct_texts = _distinct_fuzzy_texts(cluster)

            if kind == "hardsub":
                # Account for bold text outlines/drop shadows without over-bloating into clean face/background
                pad_x = max(padding_px, int(round(max_det_h * 0.28)), int(round(width * 0.03)))
                pad_y = max(padding_px, int(round(max_det_h * 0.15)))
            else:
                pad_x = max(padding_px, int(round(max_det_h * 0.16)))
                pad_y = max(padding_px, int(round(max_det_h * 0.16)))

            x1 = min(d.x for d in cluster) - pad_x
            y1 = min(d.y for d in cluster) - pad_y
            x2 = max(d.x + d.w for d in cluster) + pad_x
            y2 = max(d.y + d.h for d in cluster) + pad_y

            if kind == "hardsub":
                mean_cx = sum(d.x + d.w / 2.0 for d in cluster) / len(cluster)
                if abs(mean_cx - width / 2.0) <= 0.10 * width:
                    # Symmetrize centered subtitle bands tightly so wide words are covered without excess blur
                    half_w = max(width / 2.0 - x1, x2 - width / 2.0)
                    if len(distinct_texts) >= 3 and len(cluster) >= 3:
                        min_dynamic_half = min(
                            int(round(width * 0.315)),
                            int(round(max_det_w * 0.54)) + pad_x,
                        )
                        half_w = max(half_w, float(min_dynamic_half))
                    x1 = int(round(width / 2.0 - half_w))
                    x2 = int(round(width / 2.0 + half_w))

            x1 = max(2, min(x1, max(2, width - 10)))
            y1 = max(2, min(y1, max(2, height - 10)))
            x2 = max(x1 + 8, min(x2, width - 2))
            y2 = max(y1 + 8, min(y2, height - 2))
            w = x2 - x1
            h = y2 - y1

            texts: list[str] = []
            seen_txt: set[str] = set()
            for d in cluster:
                t = (d.text or "").strip()
                if t and t not in seen_txt:
                    seen_txt.add(t)
                    texts.append(t)
                if len(texts) >= 5:
                    break

            # Hard geometric anti-overmasking guards so software UI / stacked scene text never blurs half the frame
            has_explicit_wm = any(_WATERMARK_RE.search(t) for t in texts)
            frame_area = float(width * height)
            if kind == "hardsub":
                if h > 0.18 * height or (w * h) > 0.22 * frame_area:
                    continue
            else:
                if not has_explicit_wm:
                    if h > 0.14 * height or (w * h) > 0.12 * frame_area:
                        continue
                    cy = y1 + h / 2.0
                    if 0.18 * height < cy < 0.80 * height:
                        is_compact_edge = (
                            (x1 < 0.10 * width or x2 > 0.90 * width)
                            and w < 0.26 * width
                            and h < 0.07 * height
                        )
                        if not is_compact_edge:
                            continue

            kept_idx += 1

            active_intervals = _compute_active_intervals(cluster, duration, frames_scanned, sample_fps)
            if active_intervals:
                always_on = False
                start_time = active_intervals[0][0]
                end_time = active_intervals[-1][1]
            else:
                always_on = True
                start_time = 0.0
                end_time = round(max(duration, 0.0), 3)

            avg_conf = round(sum(d.score for d in cluster) / len(cluster), 3)
            label = f"Phụ đề gốc #{kept_idx}" if kind == "hardsub" else f"Watermark / Tên kênh #{kept_idx}"
            reg = MaskRegion(
                id=f"{kind}_{kept_idx}",
                kind=kind,
                label=label,
                x=x1,
                y=y1,
                w=w,
                h=h,
                always_on=always_on,
                start_time=start_time,
                end_time=end_time,
                active_intervals=active_intervals,
                method="inpaint",
                blur_strength=22,
                enabled=True,
                sample_texts=texts,
                hit_count=len(cluster),
                confidence=avg_conf,
            )
            regions.append(normalize_region_coords(reg, width, height))

    return regions
