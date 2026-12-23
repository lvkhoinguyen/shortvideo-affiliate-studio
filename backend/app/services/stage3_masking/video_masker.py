from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Optional

from app.core.media_export import export_standard_mp4, probe_video
from app.models.masking import MarketingOverlayConfig, MaskRegion, SubtitleBurnConfig
from app.models.media import VideoMeta
from app.services.stage3_masking.box_tracker import normalize_region_coords
from app.services.stage3_masking.overlay_builder import build_marketing_overlay_filters
from app.services.stage3_masking.subtitle_burner import (
    build_ass_filter_expr,
    generate_ass_subtitles,
    load_job_subtitle_segments,
    resolve_hardsub_aligned_margin_v,
)
from app.services.stage3_masking.video_inpaint import inpaint_video_regions

_COLOR_SAFE_RE = re.compile(r"^[a-zA-Z0-9_@#.\-]+$")


def _safe_color(color: str) -> str:
    c = (color or "black@0.85").strip()
    return c if _COLOR_SAFE_RE.match(c) else "black@0.85"


def build_mask_filter_complex(
    regions: list[MaskRegion],
    video_width: int,
    video_height: int,
) -> tuple[Optional[str], Optional[str]]:
    """
    Build an FFmpeg -filter_complex chain applying boxblur, delogo, or drawbox
    for all enabled MaskRegions, guarding edge & minimum-size constraints.
    """
    active: list[MaskRegion] = []
    for r in regions:
        if not r.enabled or r.w < 4 or r.h < 4 or r.method == "inpaint":
            continue
        if not r.always_on:
            has_intervals = any(float(e) > float(s) for s, e in (r.active_intervals or []))
            if not has_intervals and not (r.end_time > r.start_time):
                continue
        active.append(r)
    if not active or video_width <= 8 or video_height <= 8:
        return None, None

    steps: list[str] = []
    cur_label = "0:v"

    for idx, reg in enumerate(active):
        x = max(0, min(int(reg.x), video_width - 4))
        y = max(0, min(int(reg.y), video_height - 4))
        w = max(4, min(int(reg.w), video_width - x))
        h = max(4, min(int(reg.h), video_height - y))

        next_label = "vout" if idx == len(active) - 1 else f"vmask{idx}"
        enable_opt = ""
        if not reg.always_on:
            intervals = [
                (max(0.0, float(s)), float(e))
                for s, e in (reg.active_intervals or [])
                if float(e) > float(s)
            ]
            if intervals:
                expr = "+".join(f"between(t,{s:.3f},{e:.3f})" for s, e in intervals)
                enable_opt = f":enable='{expr}'"
            elif reg.end_time > reg.start_time:
                enable_opt = f":enable='between(t,{reg.start_time:.3f},{reg.end_time:.3f})'"

        if reg.method == "delogo":
            # delogo strictly requires >=1px border inside frame
            dx = max(1, min(x, video_width - 6))
            dy = max(1, min(y, video_height - 6))
            dw = max(4, min(w, video_width - dx - 1))
            dh = max(4, min(h, video_height - dy - 1))
            steps.append(f"[{cur_label}]delogo=x={dx}:y={dy}:w={dw}:h={dh}{enable_opt}[{next_label}]")
        elif reg.method == "drawbox":
            color = _safe_color(reg.fill_color)
            steps.append(
                f"[{cur_label}]drawbox=x={x}:y={y}:w={w}:h={h}:color={color}:t=fill{enable_opt}[{next_label}]"
            )
        else:
            # boxblur: clamp luma_radius and chroma_radius safely for thin boxes & yuv420p (cr=0 for 4..7px)
            lr = min(int(reg.blur_strength), max(1, min(w, h) // 2 - 1))
            cr = min(lr, max(0, min(w, h) // 4 - 1))
            steps.append(
                f"[{cur_label}]split[base{idx}][tmp{idx}];"
                f"[tmp{idx}]crop={w}:{h}:{x}:{y},boxblur={lr}:2:{cr}:2[blur{idx}];"
                f"[base{idx}][blur{idx}]overlay={x}:{y}{enable_opt}[{next_label}]"
            )

        cur_label = next_label

    return ";".join(steps), cur_label


def compute_smart_edge_crop(
    regions: list[MaskRegion],
    width: int,
    height: int,
    *,
    max_crop_ratio: float = 0.095,
) -> tuple[Optional[tuple[int, int, int, int]], list[MaskRegion], int]:
    """
    Remove outer-edge watermark regions cleanly via an aspect-ratio-preserving crop + scale
    (up to max_crop_ratio per edge) instead of leaving visible blur/inpaint marks.
    Only considers enabled watermark regions whose method is 'inpaint'.
    """
    if not regions or width <= 16 or height <= 16:
        return None, regions, 0

    margin_x = width * max_crop_ratio
    margin_y = height * max_crop_ratio

    crop_top = 0.0
    crop_bot = float(height)
    crop_left = 0.0
    crop_right = float(width)
    cropped_ids: set[str] = set()

    for reg in regions:
        if not reg.enabled or reg.kind != "watermark" or reg.method != "inpaint":
            continue
        if reg.w < 4 or reg.h < 4:
            continue
        rx1, ry1 = float(reg.x), float(reg.y)
        rx2, ry2 = rx1 + float(reg.w), ry1 + float(reg.h)

        # Pick the shallowest edge cut that completely clears this watermark
        edge_opts: list[tuple[float, str, float]] = []
        if ry2 <= margin_y:
            edge_opts.append((ry2 / float(height), "top", min(margin_y, ry2 + 4.0)))
        if ry1 >= height - margin_y:
            edge_opts.append(((height - ry1) / float(height), "bottom", max(height - margin_y, ry1 - 4.0)))
        if rx2 <= margin_x:
            edge_opts.append((rx2 / float(width), "left", min(margin_x, rx2 + 4.0)))
        if rx1 >= width - margin_x:
            edge_opts.append(((width - rx1) / float(width), "right", max(width - margin_x, rx1 - 4.0)))

        if not edge_opts:
            continue
        _ratio, side, bound = min(edge_opts, key=lambda item: item[0])
        if side == "top":
            crop_top = max(crop_top, bound)
        elif side == "bottom":
            crop_bot = min(crop_bot, bound)
        elif side == "left":
            crop_left = max(crop_left, bound)
        else:
            crop_right = min(crop_right, bound)
        cropped_ids.add(reg.id)

    if not cropped_ids:
        return None, regions, 0

    req_w = crop_right - crop_left
    req_h = crop_bot - crop_top
    if req_w <= width * 0.78 or req_h <= height * 0.78:
        return None, regions, 0

    # Enforce original aspect ratio by tightening around the kept safe box
    scale = min(req_w / float(width), req_h / float(height))
    scale = max(0.88, min(1.0, scale))
    cw = max(16, int(round(width * scale)) // 2 * 2)
    ch = max(16, int(round(height * scale)) // 2 * 2)

    cx_center = (crop_left + crop_right) / 2.0
    cy_center = (crop_top + crop_bot) / 2.0
    cx = int(round(cx_center - cw / 2.0))
    cy = int(round(cy_center - ch / 2.0))
    cx = max(0, min(cx, width - cw))
    cy = max(0, min(cy, height - ch))

    # Re-verify every candidate watermark actually lies outside the final crop rectangle
    actually_cropped: set[str] = set()
    for reg in regions:
        if reg.id not in cropped_ids:
            continue
        rx1, ry1 = float(reg.x), float(reg.y)
        rx2, ry2 = rx1 + float(reg.w), ry1 + float(reg.h)
        outside = ry2 <= cy + 2 or ry1 >= cy + ch - 2 or rx2 <= cx + 2 or rx1 >= cx + cw - 2
        if outside:
            actually_cropped.add(reg.id)

    if not actually_cropped:
        return None, regions, 0

    # Remap remaining regions into the cropped+scaled (width x height) space
    sx = float(width) / float(cw)
    sy = float(height) / float(ch)
    remapped: list[MaskRegion] = []
    for reg in regions:
        if reg.id in actually_cropped:
            continue
        nx1 = (reg.x - cx) * sx
        ny1 = (reg.y - cy) * sy
        nx2 = (reg.x + reg.w - cx) * sx
        ny2 = (reg.y + reg.h - cy) * sy
        if nx2 <= 2 or ny2 <= 2 or nx1 >= width - 2 or ny1 >= height - 2:
            continue
        rx = max(0, int(round(nx1)))
        ry = max(0, int(round(ny1)))
        rw = max(4, min(width - rx, int(round(nx2 - rx))))
        rh = max(4, min(height - ry, int(round(ny2 - ry))))
        remapped.append(normalize_region_coords(reg.model_copy(update={"x": rx, "y": ry, "w": rw, "h": rh}), width, height))

    return (cx, cy, cw, ch), remapped, len(actually_cropped)


def render_masked_master_ex(
    job_dir: Path,
    regions: list[MaskRegion],
    *,
    use_stage2_audio: bool = True,
    subtitle: Optional[SubtitleBurnConfig] = None,
    overlay: Optional[MarketingOverlayConfig] = None,
    smart_crop_edge_watermarks: bool = True,
) -> tuple[Path, VideoMeta, int, str, bool, int]:
    """Render master.mp4 with smart edge crop, subtitle/watermark masks, marketing overlays, styled hardsubs, and Stage 2 audio."""
    source_mp4 = job_dir / "source.mp4"
    if not source_mp4.exists():
        raise FileNotFoundError("Không tìm thấy source.mp4.")

    meta = probe_video(source_mp4)
    audio_final = job_dir / "audio_final.wav"
    if use_stage2_audio and audio_final.exists():
        input_audio: Optional[Path] = audio_final
        audio_source = "stage2_audio_final"
    else:
        input_audio = None
        audio_source = "original_source"

    crop_rect: Optional[tuple[int, int, int, int]] = None
    cropped_count = 0
    effective_regions = list(regions)
    if smart_crop_edge_watermarks:
        crop_rect, effective_regions, cropped_count = compute_smart_edge_crop(
            effective_regions,
            meta.width,
            meta.height,
        )

    inpaint_regions = [
        r for r in effective_regions if r.enabled and r.method == "inpaint" and r.w >= 4 and r.h >= 4
    ]
    use_python_crop = crop_rect is not None and len(inpaint_regions) > 0

    mask_fc, mask_label = build_mask_filter_complex(effective_regions, meta.width, meta.height)
    enabled_count = sum(1 for r in effective_regions if r.enabled and r.w >= 4 and r.h >= 4) + cropped_count

    fc_parts: list[str] = []
    cur_label = "0:v"
    if crop_rect is not None and not use_python_crop:
        cx, cy, cw, ch = crop_rect
        fc_parts.append(
            f"[{cur_label}]crop={cw}:{ch}:{cx}:{cy},scale={meta.width}:{meta.height}:flags=lanczos[vcrop]"
        )
        cur_label = "vcrop"

    if mask_fc and mask_label:
        adjusted_mask_fc = mask_fc if cur_label == "0:v" else mask_fc.replace("[0:v]", f"[{cur_label}]", 1)
        fc_parts.append(adjusted_mask_fc)
        cur_label = mask_label

    subtitle_segs: list[dict] = []
    resolved_lang = (subtitle.target_language if subtitle else "") or ""
    if subtitle is not None and subtitle.enabled:
        subtitle_segs, resolved_lang = load_job_subtitle_segments(job_dir, subtitle.target_language)
    active_subtitle = subtitle if (subtitle is not None and subtitle.enabled and subtitle_segs) else None

    overlay_filters = build_marketing_overlay_filters(
        overlay,
        meta.width,
        meta.height,
        language=resolved_lang or "vi",
        work_dir=job_dir,
        subtitle=active_subtitle,
        subtitle_segments=subtitle_segs if active_subtitle is not None else None,
    )
    overlays_applied = len(overlay_filters)
    if overlay_filters:
        next_label = "vovl"
        fc_parts.append(f"[{cur_label}]{','.join(overlay_filters)}[{next_label}]")
        cur_label = next_label

    subtitle_burned = False
    aligned_margin_v: Optional[int] = None
    if active_subtitle is not None:
        aligned_margin_v = resolve_hardsub_aligned_margin_v(effective_regions, meta.height, active_subtitle.position)
        ass_path = job_dir / "master_subtitles.ass"
        generate_ass_subtitles(
            subtitle_segs,
            ass_path,
            meta.width,
            meta.height,
            style=active_subtitle.style,
            position=active_subtitle.position,
            language=resolved_lang,
            font_scale=active_subtitle.font_scale,
            margin_v_override=aligned_margin_v,
        )
        ass_expr = build_ass_filter_expr(ass_path)
        fc_parts.append(f"[{cur_label}]{ass_expr}[vsub]")
        cur_label = "vsub"
        subtitle_burned = True

    if fc_parts:
        filter_complex: Optional[str] = ";".join(fc_parts)
        out_label: Optional[str] = cur_label
    else:
        filter_complex = None
        out_label = None

    tmp_inpaint_mp4: Optional[Path] = None
    video_source_mp4 = source_mp4
    if inpaint_regions:
        tmp_inpaint_mp4 = job_dir / "_tmp_inpaint.mp4"
        inpaint_video_regions(
            source_mp4,
            tmp_inpaint_mp4,
            inpaint_regions,
            keep_source_audio=(input_audio is None),
            crop_rect=(crop_rect if use_python_crop else None),
        )
        video_source_mp4 = tmp_inpaint_mp4

    nosub_fc_parts: list[str] = []
    nosub_cur = "0:v"
    if crop_rect is not None and not use_python_crop:
        cx, cy, cw, ch = crop_rect
        nosub_fc_parts.append(
            f"[{nosub_cur}]crop={cw}:{ch}:{cx}:{cy},scale={meta.width}:{meta.height}:flags=lanczos[vcrop_ns]"
        )
        nosub_cur = "vcrop_ns"
    if mask_fc and mask_label:
        nosub_fc_parts.append(mask_fc if nosub_cur == "0:v" else mask_fc.replace("[0:v]", f"[{nosub_cur}]", 1))
        nosub_cur = mask_label
    nosub_fc: Optional[str] = ";".join(nosub_fc_parts) if nosub_fc_parts else None
    nosub_label: Optional[str] = nosub_cur if nosub_fc else None

    try:
        master_mp4 = job_dir / "master.mp4"
        master_meta = export_standard_mp4(
            video_source_mp4,
            master_mp4,
            input_audio=input_audio,
            filter_complex=filter_complex,
            video_map_label=out_label,
            copy_video_if_compatible=(filter_complex is None and tmp_inpaint_mp4 is None),
            normalize_loudness=True,
            strip_metadata=True,
            verify=True,
        )
        # Clean temporary drawtext UTF-8 helper files
        for tmp_txt in job_dir.glob("_overlay_*.txt"):
            try:
                tmp_txt.unlink(missing_ok=True)
            except OSError:
                pass

        # Persist clean masked-only base video & render config when Stage 3 burned subtitles/overlays,
        # so Stage 5 can cut clean shots without stale Stage 2 subtitles or zoom-cropped overlays.
        master_nosub_mp4 = job_dir / "master_nosub.mp4"
        stage3_cfg_path = job_dir / "stage3_render_config.json"
        if subtitle_burned or overlays_applied > 0:
            export_standard_mp4(
                video_source_mp4,
                master_nosub_mp4,
                filter_complex=nosub_fc,
                video_map_label=nosub_label,
                mute_original_audio=True,
                copy_video_if_compatible=(nosub_fc is None and tmp_inpaint_mp4 is None),
                preset="veryfast",
                crf=18,
                strip_metadata=True,
                verify=False,
            )
            stage3_cfg_path.write_text(
                json.dumps(
                    {
                        "subtitle_burned": subtitle_burned,
                        "subtitle_margin_v": aligned_margin_v,
                        "overlays_applied": overlays_applied,
                        "subtitle": subtitle.model_dump() if subtitle is not None else None,
                        "overlay": overlay.model_dump() if overlay is not None else None,
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
        else:
            master_nosub_mp4.unlink(missing_ok=True)
            stage3_cfg_path.unlink(missing_ok=True)
    finally:
        if tmp_inpaint_mp4 is not None:
            tmp_inpaint_mp4.unlink(missing_ok=True)

    return master_mp4, master_meta, enabled_count, audio_source, subtitle_burned, overlays_applied


def render_masked_master(
    job_dir: Path,
    regions: list[MaskRegion],
    *,
    use_stage2_audio: bool = True,
    subtitle: Optional[SubtitleBurnConfig] = None,
    overlay: Optional[MarketingOverlayConfig] = None,
    smart_crop_edge_watermarks: bool = True,
) -> tuple[Path, VideoMeta, int, str]:
    """Backwards-compatible 4-tuple wrapper around render_masked_master_ex."""
    master_mp4, master_meta, enabled_count, audio_source, _sub, _ovl = render_masked_master_ex(
        job_dir,
        regions,
        use_stage2_audio=use_stage2_audio,
        subtitle=subtitle,
        overlay=overlay,
        smart_crop_edge_watermarks=smart_crop_edge_watermarks,
    )
    return master_mp4, master_meta, enabled_count, audio_source


def save_regions_manifest(
    regions_path: Path,
    job_id: str,
    width: int,
    height: int,
    duration: float,
    regions: list[MaskRegion],
) -> list[MaskRegion]:
    """Normalize and persist mask_regions.json for a job."""
    normalized = [normalize_region_coords(r, width, height) for r in regions]
    existing: dict = {}
    if regions_path.exists():
        try:
            existing = json.loads(regions_path.read_text(encoding="utf-8"))
        except Exception:
            existing = {}
    existing.update(
        {
            "job_id": job_id,
            "video_width": width,
            "video_height": height,
            "duration": duration,
            "regions": [r.model_dump() for r in normalized],
        }
    )
    regions_path.write_text(json.dumps(existing, ensure_ascii=False, indent=2), encoding="utf-8")
    return normalized
