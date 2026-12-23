from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

from app.models.masking import (
    CenterPosition,
    CornerPosition,
    MarketingOverlayConfig,
    SubtitleBurnConfig,
)
from app.services.stage3_masking.subtitle_burner import (
    escape_ffmpeg_filter_path,
    estimate_subtitle_vertical_band,
    resolve_font_file,
)


_UNSUPPORTED_GLYPH_MAP = str.maketrans({
    "★": "*",
    "☆": "*",
    "⭐": "*",
    "•": "-",
    "●": "-",
})


def _sanitize_overlay_text(text: str) -> str:
    cleaned = (text or "").translate(_UNSUPPORTED_GLYPH_MAP)
    return " ".join(cleaned.replace("\r", " ").replace("\n", " ").split()).strip()


def _escape_drawtext_inline(text: str) -> str:
    """Fallback escaper for drawtext inline text when no textfile is used."""
    return (
        _sanitize_overlay_text(text)
        .replace("\\", "\\\\")
        .replace(":", "\\:")
        .replace("'", "\\'")
        .replace("%", "\\%")
        .replace(",", "\\,")
    )


def _corner_xy(position: CornerPosition, pad_x: int, pad_y: int) -> tuple[str, str]:
    if position == "top_left":
        return f"{pad_x}", f"{pad_y}"
    if position == "bottom_left":
        return f"{pad_x}", f"h-th-{pad_y}"
    if position == "bottom_right":
        return f"w-tw-{pad_x}", f"h-th-{pad_y}"
    # top_right default
    return f"w-tw-{pad_x}", f"{pad_y}"


def _center_xy(position: CenterPosition, pad: int) -> tuple[str, str]:
    if position == "bottom_center":
        return "(w-tw)/2", f"h-th-{pad}"
    # top_center default
    return "(w-tw)/2", f"{pad}"


def _write_textfile(work_dir: Optional[Path], name: str, text: str) -> Optional[Path]:
    if work_dir is None:
        return None
    work_dir.mkdir(parents=True, exist_ok=True)
    path = work_dir / f"_overlay_{name}.txt"
    # Strip newlines and replace unsupported symbols so NotoSans-Bold renders cleanly without tofu boxes
    cleaned = _sanitize_overlay_text(text)
    path.write_text(cleaned, encoding="utf-8")
    return path


def _make_drawtext_filter(
    *,
    text: str,
    text_name: str,
    work_dir: Optional[Path],
    font_file: Optional[Path],
    fontsize: int,
    fontcolor: str,
    boxcolor: str,
    boxborderw: int,
    x: str,
    y: str,
) -> str:
    parts: list[str] = []
    if font_file is not None and font_file.is_file():
        parts.append(f"fontfile='{escape_ffmpeg_filter_path(font_file)}'")

    textfile = _write_textfile(work_dir, text_name, text)
    if textfile is not None:
        # expansion=none prevents drawtext from treating '%' (e.g. '50% OFF') as a strftime/expression token
        parts.append(f"textfile='{escape_ffmpeg_filter_path(textfile)}'")
        parts.append("expansion=none")
    else:
        parts.append(f"text='{_escape_drawtext_inline(text)}'")
        parts.append("expansion=none")

    parts.extend(
        [
            f"fontsize={fontsize}",
            f"fontcolor={fontcolor}",
            "box=1",
            f"boxcolor={boxcolor}",
            f"boxborderw={boxborderw}",
            f"x={x}",
            f"y={y}",
        ]
    )
    return "drawtext=" + ":".join(parts)


def build_marketing_overlay_filters(
    overlay: Optional[MarketingOverlayConfig],
    video_width: int,
    video_height: int,
    *,
    language: str = "vi",
    work_dir: Optional[Path] = None,
    subtitle: Optional[SubtitleBurnConfig] = None,
    subtitle_segments: Optional[list[dict[str, Any]]] = None,
) -> list[str]:
    """
    Build FFmpeg drawtext filter expressions for marketing polish overlays
    (brand watermark, promo/price badge, social proof badge) adapted from
    neivnek/marketing core/overlay_renderer.py & core/social_proof_overlay.py.
    Automatically avoids colliding with active burned subtitle bands when subtitle config is provided.
    """
    if overlay is None or video_width <= 32 or video_height <= 32:
        return []

    scale = min(video_width / 1080.0, video_height / 1920.0)
    # 9:16 safe-zone margins (>= 4.5% X, >= 5.5% Y) so badges stay inside TikTok/Shorts UI safe area
    # AND survive Stage 5 visual zoom/crop presets (up to 1.06x = 3% edge crop) without clipping.
    safe_x = max(14, int(round(video_width * 0.045)))
    safe_y = max(24, int(round(video_height * 0.055)))
    font_file = resolve_font_file(language)
    filters: list[str] = []
    corner_y_offset: dict[CornerPosition, int] = {}
    badge_gap = max(8, int(round(14 * scale)))
    max_top_badge_bottom = safe_y
    max_bottom_badge_top = safe_y

    sub_band = estimate_subtitle_vertical_band(
        subtitle,
        video_width,
        video_height,
        segments=subtitle_segments,
    )
    sub_pos = subtitle.position if (subtitle is not None and subtitle.enabled and sub_band is not None) else None

    def _est_box_h(fontsize: int, boxborderw: int) -> int:
        # Account for Vietnamese uppercase diacritics + descenders in FreeType drawtext (th > fontsize)
        return int(round(fontsize * 1.18)) + 2 * boxborderw

    def _place_corner_badge(position: CornerPosition, fontsize: int, boxborderw: int) -> tuple[str, str]:
        nonlocal max_top_badge_bottom, max_bottom_badge_top
        box_h = _est_box_h(fontsize, boxborderw)
        y_off = corner_y_offset.get(position, 0)
        if position in ("top_left", "top_right"):
            if sub_band is not None:
                sub_top, sub_bottom = sub_band
                badge_top = safe_y + y_off
                badge_bottom = badge_top + box_h
                if badge_bottom > sub_top - badge_gap and badge_top < sub_bottom + badge_gap:
                    y_off = max(y_off, (sub_bottom + badge_gap) - safe_y)
            y_off = min(y_off, max(0, video_height - safe_y - box_h - safe_y))
            pad_y_eff = safe_y + boxborderw + y_off
            corner_y_offset[position] = y_off + box_h + badge_gap
            max_top_badge_bottom = max(max_top_badge_bottom, safe_y + y_off + box_h)
        else:
            if sub_band is not None:
                sub_top, sub_bottom = sub_band
                sub_dist_bottom = video_height - sub_bottom
                sub_dist_top = video_height - sub_top
                dist_bottom = safe_y + y_off
                dist_top = dist_bottom + box_h
                if dist_top > sub_dist_bottom - badge_gap and dist_bottom < sub_dist_top + badge_gap:
                    y_off = max(y_off, (sub_dist_top + badge_gap) - safe_y)
            y_off = min(y_off, max(0, video_height - safe_y - box_h - safe_y))
            pad_y_eff = safe_y + boxborderw + y_off
            corner_y_offset[position] = y_off + box_h + badge_gap
            max_bottom_badge_top = max(max_bottom_badge_top, safe_y + y_off + box_h)
        return _corner_xy(position, safe_x + boxborderw, pad_y_eff)

    watermark_text = (overlay.watermark_text or "").strip()
    if watermark_text:
        fontsize = max(12, int(round(28 * scale)))
        boxborderw = max(5, int(round(11 * scale)))
        x, y = _place_corner_badge(overlay.watermark_position, fontsize, boxborderw)
        filters.append(
            _make_drawtext_filter(
                text=watermark_text,
                text_name="watermark",
                work_dir=work_dir,
                font_file=font_file,
                fontsize=fontsize,
                fontcolor="white@0.92",
                boxcolor="black@0.42",
                boxborderw=boxborderw,
                x=x,
                y=y,
            )
        )

    price_text = (overlay.price_badge_text or "").strip()
    if price_text:
        fontsize = max(14, int(round(36 * scale)))
        boxborderw = max(6, int(round(14 * scale)))
        x, y = _place_corner_badge(overlay.price_badge_position, fontsize, boxborderw)
        filters.append(
            _make_drawtext_filter(
                text=price_text,
                text_name="price_badge",
                work_dir=work_dir,
                font_file=font_file,
                fontsize=fontsize,
                fontcolor="white",
                boxcolor="0xFF5A36@0.92",
                boxborderw=boxborderw,
                x=x,
                y=y,
            )
        )

    social_text = (overlay.social_proof_text or "").strip()
    if social_text:
        fontsize = max(13, int(round(32 * scale)))
        boxborderw = max(6, int(round(12 * scale)))
        social_box_h = _est_box_h(fontsize, boxborderw)
        base_pad_y = max(48, int(round(video_height * 0.115)))
        if overlay.social_proof_position == "top_center":
            base_pad_y = max(base_pad_y, max_top_badge_bottom + badge_gap)
            if sub_band is not None:
                sub_top, sub_bottom = sub_band
                if sub_pos == "top" or (
                    base_pad_y + social_box_h > sub_top - badge_gap and base_pad_y < sub_bottom + badge_gap
                ):
                    base_pad_y = max(base_pad_y, sub_bottom + badge_gap)
        else:
            base_pad_y = max(base_pad_y, max_bottom_badge_top + badge_gap)
            if sub_band is not None:
                sub_top, sub_bottom = sub_band
                sub_dist_bottom = video_height - sub_bottom
                sub_dist_top = video_height - sub_top
                if sub_pos == "bottom" or (
                    base_pad_y + social_box_h > sub_dist_bottom - badge_gap
                    and base_pad_y < sub_dist_top + badge_gap
                ):
                    base_pad_y = max(base_pad_y, sub_dist_top + badge_gap)
        base_pad_y = min(base_pad_y, max(safe_y, video_height - safe_y - social_box_h))
        pad_y = base_pad_y + boxborderw
        x, y = _center_xy(overlay.social_proof_position, pad_y)
        filters.append(
            _make_drawtext_filter(
                text=social_text,
                text_name="social_proof",
                work_dir=work_dir,
                font_file=font_file,
                fontsize=fontsize,
                fontcolor="0xFFD54F",
                boxcolor="0x111827@0.78",
                boxborderw=boxborderw,
                x=x,
                y=y,
            )
        )

    return filters
