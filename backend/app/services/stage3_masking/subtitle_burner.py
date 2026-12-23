from __future__ import annotations

import json
import math
import re
import textwrap
from pathlib import Path
from typing import Any, Optional

from app.config import WORKSPACE_ROOT
from app.models.masking import SubtitleBurnConfig, SubtitlePosition, SubtitleStyle
from app.services.stage2_dubbing.language_resolver import normalize_lang_code

# Adapted from neivnek/marketing core/subtitle_gen.py (ASS AABBGGRR color order)
CAPTION_PRESETS: dict[str, dict[str, Any]] = {
    "classic_box": {
        "border_style": 3,
        "back_color": "&H99000000",
        "primary_color": "&H00FFFFFF",
        "secondary_color": "&H000000FF",
        "outline_color": "&H99000000",
        "bold": 1,
        "base_font_size": 52,
        "outline": 6.0,
        "shadow": 0.0,
    },
    "outline_bold": {
        "border_style": 1,
        "back_color": "&H80000000",
        "primary_color": "&H00FFFFFF",
        "secondary_color": "&H000000FF",
        "outline_color": "&H00000000",
        "bold": 1,
        "base_font_size": 54,
        "outline": 4.2,
        "shadow": 1.5,
    },
    "karaoke_highlight": {
        "border_style": 1,
        "back_color": "&H80000000",
        "primary_color": "&H0000D7FF",  # Highlighted/filled word color (gold yellow)
        "secondary_color": "&H00FFFFFF",  # Unspoken word color (white)
        "outline_color": "&H00000000",
        "bold": 1,
        "base_font_size": 54,
        "outline": 3.5,
        "shadow": 1.5,
    },
    "tiktok_pop": {
        "border_style": 1,
        "back_color": "&H80000000",
        "primary_color": "&H0000E5FF",  # High-contrast TikTok yellow highlight
        "secondary_color": "&H00FFFFFF",
        "outline_color": "&H00000000",
        "bold": 1,
        "base_font_size": 58,
        "outline": 5.0,
        "shadow": 2.0,
    },
    "minimal_clean": {
        "border_style": 1,
        "back_color": "&H80000000",
        "primary_color": "&H00FFFFFF",
        "secondary_color": "&H000000FF",
        "outline_color": "&H00000000",
        "bold": 0,
        "base_font_size": 44,
        "outline": 1.8,
        "shadow": 1.8,
    },
    "science_yellow": {
        "border_style": 3,
        "back_color": "&H0000D7FF",
        "primary_color": "&H00000000",
        "secondary_color": "&H00000000",
        "outline_color": "&H0000D7FF",
        "bold": 1,
        "base_font_size": 48,
        "outline": 8.0,
        "shadow": 0.0,
    },
}

_ASS_HEADER_TEMPLATE = """\
[Script Info]
ScriptType: v4.00+
PlayResX: {res_x}
PlayResY: {res_y}
ScaledBorderAndShadow: yes
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,{font_name},{font_size},{primary_color},{secondary_color},{outline_color},{back_color},{bold},0,0,0,100,100,0,0,{border_style},{outline:.1f},{shadow:.1f},{alignment},{margin_lr},{margin_lr},{margin_v},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


def resolve_fonts_dir() -> Path:
    """Locate bundled Noto fonts directory inside backend/assets/fonts."""
    candidates = [
        WORKSPACE_ROOT / "backend" / "assets" / "fonts",
        Path(__file__).resolve().parents[3] / "assets" / "fonts",
    ]
    for path in candidates:
        if path.is_dir():
            return path
    return candidates[0]


def resolve_font_family(language: str) -> str:
    """Pick a bundled font family that supports the requested script."""
    lang = normalize_lang_code(language or "vi")
    if lang == "km":
        return "Noto Sans Khmer"
    return "Noto Sans"


def resolve_font_file(language: str) -> Optional[Path]:
    """Return the exact bundled .ttf file path for FFmpeg drawtext."""
    fonts_dir = resolve_fonts_dir()
    lang = normalize_lang_code(language or "vi")
    filename = "NotoSansKhmer-Bold.ttf" if lang == "km" else "NotoSans-Bold.ttf"
    candidate = fonts_dir / filename
    if candidate.is_file():
        return candidate
    fallback = fonts_dir / "NotoSans-Bold.ttf"
    return fallback if fallback.is_file() else None


def escape_ffmpeg_filter_path(path: Path) -> str:
    """Escape a Windows or POSIX file path for FFmpeg filter options like subtitles='/fontsdir='/fontfile='."""
    raw = str(path.resolve()).replace("\\", "/")
    raw = raw.replace(":", "\\:")
    raw = raw.replace("'", "\\'")
    raw = raw.replace(",", "\\,")
    raw = raw.replace("[", "\\[")
    raw = raw.replace("]", "\\]")
    return raw


def _format_ass_time(seconds: float) -> str:
    val = max(0.0, float(seconds))
    total_cs = int(round(val * 100))
    cs = total_cs % 100
    total_s = total_cs // 100
    s = total_s % 60
    total_m = total_s // 60
    m = total_m % 60
    h = total_m // 60
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _escape_ass_text(text: str) -> str:
    cleaned = (text or "").replace("\r\n", " ").replace("\n", " ").replace("\r", " ")
    cleaned = " ".join(cleaned.split()).strip()
    cleaned = cleaned.replace("\\", "＼").replace("{", "(").replace("}", ")")
    return cleaned


def _split_cjk_or_nospace_chunks(text: str, chunk_size: int = 2) -> list[str]:
    """Split no-space scripts (CJK/Thai/Khmer) into compact rhythmic chunks for wrapping & karaoke."""
    chunks: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        end = min(n, i + chunk_size)
        # Keep trailing punctuation attached to the current chunk
        while end < n and text[end] in ".,;:!?。！？，；：、）】》\"'":
            end += 1
        chunks.append(text[i:end])
        i = end
    return chunks


def _wrap_ass_lines(text: str, max_chars: int = 28) -> str:
    if not text:
        return text
    if " " not in text:
        # No-space scripts (CJK/Khmer/Thai) have wider glyphs than Latin
        eff_max = max(10, int(round(max_chars * 0.6)))
        if len(text) <= eff_max:
            return text
        lines = [text[i : i + eff_max] for i in range(0, len(text), eff_max)]
        return r"\N".join(lines)

    if len(text) <= max_chars:
        return text
    lines = textwrap.wrap(text, width=max_chars, break_long_words=False, break_on_hyphens=False)
    if len(lines) > 3:
        # Widen slightly to prefer <=3 balanced lines instead of silently dropping trailing text
        wider = textwrap.wrap(
            text,
            width=max(max_chars + 6, int(round(max_chars * 1.25))),
            break_long_words=False,
            break_on_hyphens=False,
        )
        if wider:
            lines = wider
    if not lines:
        return text
    return r"\N".join(lines)


def _format_karaoke_text(text: str, duration_sec: float, max_chars: int = 28) -> str:
    if not text:
        return text
    has_spaces = " " in text
    if has_spaces:
        tokens = text.split()
        sep = " "
        eff_max = max_chars
    else:
        tokens = _split_cjk_or_nospace_chunks(text, chunk_size=2)
        sep = ""
        eff_max = max(10, int(round(max_chars * 0.6)))

    if not tokens:
        return text

    total_cs = max(len(tokens), int(round(max(0.2, duration_sec) * 100)))
    # Distribute centiseconds proportionally by character length so pacing feels natural
    weights = [max(1, len(w)) for w in tokens]
    weight_sum = float(sum(weights))
    allocs = [max(1, int(round(total_cs * w / weight_sum))) for w in weights]
    drift = total_cs - sum(allocs)
    allocs[-1] = max(1, allocs[-1] + drift)

    lines: list[str] = []
    cur_line: list[str] = []
    cur_len = 0
    for word, cs in zip(tokens, allocs):
        token = f"{{\\kf{cs}}}{word}"
        add_len = len(word) + (1 if (cur_line and has_spaces) else 0)
        if cur_line and cur_len + add_len > eff_max:
            lines.append(sep.join(cur_line))
            cur_line = [token]
            cur_len = len(word)
        else:
            cur_line.append(token)
            cur_len += add_len
    if cur_line:
        lines.append(sep.join(cur_line))
    return r"\N".join(lines)


def list_available_subtitle_languages(job_dir: Path) -> list[str]:
    """Return available subtitle language codes from translations/ and asr.json."""
    langs: list[str] = []
    trans_dir = job_dir / "translations"
    if trans_dir.is_dir():
        files = sorted(trans_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
        for path in files:
            code = normalize_lang_code(path.stem)
            if code and code not in langs:
                langs.append(code)

    asr_path = job_dir / "asr.json"
    if asr_path.is_file():
        try:
            data = json.loads(asr_path.read_text(encoding="utf-8"))
            src = normalize_lang_code(str(data.get("source_language") or "orig"))
            if src and src not in langs:
                langs.append(src)
        except Exception:
            if "orig" not in langs:
                langs.append("orig")
    return langs


def sanitize_subtitle_timeline(
    segments: list[dict[str, Any]],
    *,
    min_dur: float = 0.15,
) -> list[dict[str, Any]]:
    """
    Sort subtitle segments chronologically and eliminate ALL overlapping timestamps
    so libass never stacks two dialogue blocks simultaneously on screen.
    """
    cleaned: list[dict[str, Any]] = []
    for item in segments:
        if not isinstance(item, dict):
            continue
        raw_text = str(item.get("text") or "").strip()
        if not raw_text:
            continue
        try:
            start = max(0.0, float(item.get("start") or 0.0))
            end = float(item.get("end") or (start + 1.0))
        except (TypeError, ValueError):
            continue
        if end < start + min_dur:
            end = start + min_dur
        cleaned.append({"start": start, "end": end, "text": raw_text})

    if len(cleaned) <= 1:
        return cleaned

    cleaned.sort(key=lambda s: (s["start"], s["end"]))

    resolved: list[dict[str, Any]] = []
    for seg in cleaned:
        st = seg["start"]
        en = seg["end"]
        if resolved:
            prev = resolved[-1]
            if prev["end"] > st:
                avail = st - prev["start"]
                if avail >= min_dur:
                    gap = 0.01 if avail >= min_dur + 0.02 else 0.0
                    prev["end"] = round(max(prev["start"] + min_dur, st - gap), 3)
                else:
                    # Near-simultaneous starts: split the combined window cleanly without overlap
                    combined_end = max(prev["end"], en)
                    mid = round(prev["start"] + max(min_dur, (combined_end - prev["start"]) * 0.5), 3)
                    prev["end"] = mid
                    st = mid
                    en = max(st + min_dur, combined_end)
            if st < prev["end"]:
                st = prev["end"]
                en = max(st + min_dur, en)
        resolved.append({"start": round(st, 3), "end": round(max(st + min_dur, en), 3), "text": seg["text"]})

    return resolved


def load_job_subtitle_segments(
    job_dir: Path,
    target_language: Optional[str] = None,
) -> tuple[list[dict[str, Any]], str]:
    """
    Load timed subtitle segments for a job.
    Prefers dub_config.json (if matching target_language or empty), then translations/<lang>.json, then asr.json.
    """
    req_lang = normalize_lang_code(target_language) if (target_language or "").strip() else ""

    def _normalize_segments(raw_list: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for item in raw_list:
            if not isinstance(item, dict):
                continue
            text = str(item.get("translated_text") or "").strip() or str(item.get("text") or "").strip()
            if not text:
                continue
            try:
                start = float(item.get("start") or 0.0)
                end = float(item.get("end") or 0.0)
            except (TypeError, ValueError):
                continue
            if end <= start:
                end = start + 1.0
            out.append({"start": max(0.0, start), "end": end, "text": text})
        return sanitize_subtitle_timeline(out)

    # 1. Explicit target_language -> check dub_config.json first if matching (captures manual user edits), then translations/<lang>.json
    dub_cfg_path = job_dir / "dub_config.json"
    if dub_cfg_path.is_file():
        try:
            cfg = json.loads(dub_cfg_path.read_text(encoding="utf-8"))
            cfg_lang = normalize_lang_code(str(cfg.get("target_language") or ""))
            if not req_lang or req_lang == cfg_lang:
                segs = _normalize_segments(cfg.get("segments") or [])
                if segs:
                    return segs, cfg_lang or "vi"
        except Exception:
            pass

    trans_dir = job_dir / "translations"
    if trans_dir.is_dir():
        if req_lang:
            candidate = trans_dir / f"{req_lang}.json"
            if candidate.is_file():
                try:
                    data = json.loads(candidate.read_text(encoding="utf-8"))
                    segs = _normalize_segments(data.get("segments") or [])
                    if segs:
                        return segs, req_lang
                except Exception:
                    pass
        else:
            files = sorted(trans_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
            for candidate in files:
                try:
                    data = json.loads(candidate.read_text(encoding="utf-8"))
                    segs = _normalize_segments(data.get("segments") or [])
                    if segs:
                        return segs, normalize_lang_code(candidate.stem)
                except Exception:
                    pass

    # 2. Fallback to asr.json
    asr_path = job_dir / "asr.json"
    if asr_path.is_file():
        try:
            data = json.loads(asr_path.read_text(encoding="utf-8"))
            segs = _normalize_segments(data.get("segments") or [])
            if segs:
                return segs, normalize_lang_code(str(data.get("source_language") or "vi"))
        except Exception:
            pass

    return [], req_lang or "vi"


def _subtitle_max_chars(res_x: int, res_y: int, clamped_font_scale: float) -> int:
    max_chars = 28 if res_y >= res_x else 42
    if clamped_font_scale > 1.25:
        max_chars = max(18, int(round(max_chars / 1.2)))
    return max_chars


def _estimate_max_wrapped_lines(
    segments: list[dict[str, Any]],
    *,
    style: SubtitleStyle,
    res_x: int,
    res_y: int,
    font_size: int,
    margin_lr: int,
    clamped_font_scale: float,
) -> int:
    max_chars = _subtitle_max_chars(res_x, res_y, clamped_font_scale)
    usable_w = max(60.0, float(res_x - 2 * margin_lr))
    avg_char_px = max(1.0, font_size * 0.42)
    max_lines = 1
    for seg in segments:
        if not isinstance(seg, dict):
            continue
        raw = str(seg.get("translated_text") or "").strip() or str(seg.get("text") or "").strip()
        cleaned = _escape_ass_text(raw)
        if not cleaned:
            continue
        if style in ("karaoke_highlight", "tiktok_pop"):
            body = _format_karaoke_text(cleaned, 2.0, max_chars=max_chars)
            plain_body = re.sub(r"\{\\kf\d+\}", "", body)
        else:
            plain_body = _wrap_ass_lines(cleaned, max_chars=max_chars)
        total_lines = 0
        for ln in plain_body.split(r"\N"):
            ln_clean = ln.strip()
            if not ln_clean:
                continue
            # Account for libass soft-wrapping if an explicit line still exceeds PlayResX - margins
            has_spaces = " " in ln_clean
            char_w = avg_char_px if has_spaces else max(1.0, font_size * 0.92)
            soft = max(1, int(math.ceil((len(ln_clean) * char_w) / usable_w)))
            total_lines += soft
        if total_lines > max_lines:
            max_lines = total_lines
    return max_lines


def estimate_subtitle_vertical_band(
    subtitle: Optional[SubtitleBurnConfig],
    video_width: int,
    video_height: int,
    *,
    segments: Optional[list[dict[str, Any]]] = None,
) -> Optional[tuple[int, int]]:
    """
    Estimate the vertical pixel band (y_top, y_bottom) occupied by active burned subtitles
    so marketing overlays can automatically avoid colliding with them.
    """
    if subtitle is None or not subtitle.enabled or video_width <= 32 or video_height <= 32:
        return None

    preset = CAPTION_PRESETS.get(subtitle.style) or CAPTION_PRESETS["classic_box"]
    res_x = max(160, int(video_width))
    res_y = max(160, int(video_height))
    scale = min(res_x / 1080.0, res_y / 1920.0)
    clamped_font_scale = max(0.6, min(1.6, float(subtitle.font_scale)))
    font_size = max(14, int(round(preset["base_font_size"] * scale * clamped_font_scale)))
    outline = max(1.0, round(preset["outline"] * scale * clamped_font_scale, 1))
    shadow = max(0.0, round(preset["shadow"] * scale * clamped_font_scale, 1))
    margin_lr = max(12, int(round(48 * scale)))

    if segments:
        est_lines = float(
            _estimate_max_wrapped_lines(
                segments,
                style=subtitle.style,
                res_x=res_x,
                res_y=res_y,
                font_size=font_size,
                margin_lr=margin_lr,
                clamped_font_scale=clamped_font_scale,
            )
        )
        max_band_ratio = 0.52
    else:
        est_lines = 3.5
        max_band_ratio = 0.42

    box_pad = outline * (1.35 if preset.get("border_style") == 3 else 1.1) + shadow
    line_step = font_size * 1.18
    band_h = min(
        int(round(res_y * max_band_ratio)),
        max(int(round(font_size * 1.6 + box_pad)), int(round(est_lines * line_step + box_pad * 1.5))),
    )
    edge_pad = int(math.ceil(box_pad))

    if subtitle.position == "top":
        margin_v = max(16, int(round(res_y * 0.12)))
        y_top = max(0, margin_v - edge_pad)
        y_bottom = min(res_y, margin_v + band_h)
        return y_top, y_bottom
    if subtitle.position == "middle":
        half_h = int(math.ceil(band_h / 2.0)) + edge_pad
        y_top = max(0, res_y // 2 - half_h)
        y_bottom = min(res_y, res_y // 2 + half_h)
        return y_top, y_bottom

    # bottom default
    margin_v = max(18, int(round(res_y * 0.14)))
    y_bottom = min(res_y, max(0, res_y - margin_v + edge_pad))
    y_top = max(0, (res_y - margin_v) - band_h)
    return y_top, y_bottom


def resolve_hardsub_aligned_margin_v(
    regions: list[Any],
    video_height: int,
    position: SubtitlePosition = "bottom",
) -> Optional[int]:
    """
    When burning bottom subtitles over a detected hardsub region, return an ASS MarginV
    that aligns the new subtitle band directly over the masked hardsub to prevent ugly
    stacked double-bars (blur stripe above the new subtitle).
    """
    if position != "bottom" or video_height <= 160 or not regions:
        return None
    best_region = None
    best_hits = -1
    for r in regions:
        enabled = getattr(r, "enabled", True) if not isinstance(r, dict) else r.get("enabled", True)
        kind = getattr(r, "kind", "") if not isinstance(r, dict) else r.get("kind", "")
        if not enabled or kind != "hardsub":
            continue
        ry = float(getattr(r, "y", 0) if not isinstance(r, dict) else r.get("y", 0))
        rh = float(getattr(r, "h", 0) if not isinstance(r, dict) else r.get("h", 0))
        center_y = ry + rh / 2.0
        if not (0.55 * video_height <= center_y <= 0.89 * video_height):
            continue
        hits = int(getattr(r, "hit_count", 0) if not isinstance(r, dict) else r.get("hit_count", 0))
        if hits >= best_hits:
            best_hits = hits
            best_region = (ry, rh)
    if best_region is None:
        return None
    ry, rh = best_region
    # Keep bottom edge of new subtitle aligned slightly below the masked hardsub bottom
    target_bottom = min(video_height - int(round(video_height * 0.08)), int(round(ry + rh + max(6.0, video_height * 0.008))))
    margin_v = int(video_height - target_bottom)
    min_mv = max(18, int(round(video_height * 0.08)))
    max_mv = int(round(video_height * 0.36))
    return max(min_mv, min(max_mv, margin_v))


def generate_ass_subtitles(
    segments: list[dict[str, Any]],
    output_ass_path: Path,
    video_width: int,
    video_height: int,
    *,
    style: SubtitleStyle = "classic_box",
    position: SubtitlePosition = "bottom",
    language: str = "vi",
    font_scale: float = 1.0,
    margin_v_override: Optional[int] = None,
) -> Path:
    """Generate a UTF-8 ASS v4+ subtitle file scaled proportionally to video dimensions."""
    preset = CAPTION_PRESETS.get(style) or CAPTION_PRESETS["classic_box"]
    res_x = max(160, int(video_width))
    res_y = max(160, int(video_height))

    scale = min(res_x / 1080.0, res_y / 1920.0)
    clamped_font_scale = max(0.6, min(1.6, float(font_scale)))
    font_size = max(14, int(round(preset["base_font_size"] * scale * clamped_font_scale)))
    outline = max(1.0, round(preset["outline"] * scale * clamped_font_scale, 1))
    shadow = max(0.0, round(preset["shadow"] * scale * clamped_font_scale, 1))
    margin_lr = max(12, int(round(48 * scale)))

    if position == "top":
        alignment = 8
        margin_v = max(16, int(round(res_y * 0.12)))
    elif position == "middle":
        alignment = 5
        margin_v = 0
    else:
        alignment = 2
        margin_v = max(18, int(round(res_y * 0.14)))
    if margin_v_override is not None and position != "middle":
        margin_v = max(16, min(int(margin_v_override), int(round(res_y * 0.45))))

    font_name = resolve_font_family(language)
    header = _ASS_HEADER_TEMPLATE.format(
        res_x=res_x,
        res_y=res_y,
        font_name=font_name,
        font_size=font_size,
        primary_color=preset["primary_color"],
        secondary_color=preset["secondary_color"],
        outline_color=preset["outline_color"],
        back_color=preset["back_color"],
        bold=preset["bold"],
        border_style=preset["border_style"],
        outline=outline,
        shadow=shadow,
        alignment=alignment,
        margin_lr=margin_lr,
        margin_v=margin_v,
    )

    max_chars = _subtitle_max_chars(res_x, res_y, clamped_font_scale)

    events: list[str] = []
    sanitized_segments = sanitize_subtitle_timeline(segments)
    for seg in sanitized_segments:
        raw_text = _escape_ass_text(str(seg.get("text") or ""))
        if not raw_text:
            continue
        start = max(0.0, float(seg.get("start") or 0.0))
        end = max(start + 0.15, float(seg.get("end") or (start + 1.0)))
        if style in ("karaoke_highlight", "tiktok_pop"):
            body = _format_karaoke_text(raw_text, end - start, max_chars=max_chars)
        else:
            body = _wrap_ass_lines(raw_text, max_chars=max_chars)
        events.append(
            f"Dialogue: 0,{_format_ass_time(start)},{_format_ass_time(end)},Default,,0,0,0,,{body}"
        )

    output_ass_path.parent.mkdir(parents=True, exist_ok=True)
    output_ass_path.write_text(header + "\n".join(events) + "\n", encoding="utf-8")
    return output_ass_path


def build_ass_filter_expr(ass_path: Path, fonts_dir: Optional[Path] = None) -> str:
    """Return an FFmpeg subtitles filter expression safely escaped for Windows paths."""
    resolved_fonts = fonts_dir or resolve_fonts_dir()
    esc_ass = escape_ffmpeg_filter_path(ass_path)
    esc_fonts = escape_ffmpeg_filter_path(resolved_fonts)
    return f"subtitles='{esc_ass}':fontsdir='{esc_fonts}'"
