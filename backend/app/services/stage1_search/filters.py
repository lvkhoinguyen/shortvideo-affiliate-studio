from __future__ import annotations

from typing import Optional

from app.models.search import UnifiedVideoItem


def format_duration(seconds: Optional[float]) -> str:
    if not seconds or seconds <= 0:
        return "00:00"
    total = int(round(seconds))
    m, s = divmod(total, 60)
    h, m = divmod(m, 60)
    if h > 0:
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def format_views(views: Optional[int]) -> str:
    if views is None or views <= 0:
        return ""
    if views >= 1_000_000:
        return f"{views / 1_000_000:.1f}M"
    if views >= 1_000:
        return f"{views / 1_000:.1f}K"
    return f"{views:,}"


def is_valid_short_vertical(
    width: Optional[int],
    height: Optional[int],
    duration: Optional[float],
    max_duration: float = 60.0,
) -> bool:
    """Enforce strict 9:16 vertical orientation (height > width) and short duration (0 < d <= 60s)."""
    if duration is None or duration <= 0 or duration > max_duration:
        return False
    if width is None or height is None or width <= 0 or height <= 0:
        return False
    return height > width


_OPEN_LANDSCAPE_PLATFORMS = frozenset({"coverr", "mixkit", "peertube", "pexels", "pixabay"})


def normalize_and_filter_items(
    items: list[UnifiedVideoItem],
    max_duration: float = 60.0,
    allow_bilibili_landscape: bool = False,
    allow_fb_ads_landscape: bool = False,
    allow_open_landscape: bool = True,
) -> list[UnifiedVideoItem]:
    """Deduplicate by (platform, id) and enforce vertical <=60s filter (with optional landscape auto-crop)."""
    seen: set[tuple[str, str]] = set()
    filtered: list[UnifiedVideoItem] = []

    for item in items:
        key = (item.platform, item.id)
        if key in seen:
            continue

        is_strict_vertical = is_valid_short_vertical(
            item.width, item.height, item.duration, max_duration=max_duration
        )
        has_valid_landscape_dims = (
            item.duration is not None
            and 0 < item.duration <= max_duration
            and item.width is not None
            and item.height is not None
            and item.width > 0
            and item.height > 0
            and item.width >= item.height
        )
        is_bili_landscape = allow_bilibili_landscape and item.platform == "bilibili" and has_valid_landscape_dims
        is_fb_landscape = allow_fb_ads_landscape and item.platform == "facebook_ads" and has_valid_landscape_dims
        is_open_landscape = (
            allow_open_landscape
            and item.platform in _OPEN_LANDSCAPE_PLATFORMS
            and has_valid_landscape_dims
        )
        is_direct_url_landscape = bool((item.raw_meta or {}).get("direct_url")) and has_valid_landscape_dims
        will_auto_crop = bool(
            is_bili_landscape or is_fb_landscape or is_open_landscape or is_direct_url_landscape
        )

        if not is_strict_vertical and not will_auto_crop:
            continue
        seen.add(key)

        width = int(item.width or 0)
        height = int(item.height or 0)
        aspect_ratio = round(height / width, 3) if width > 0 else None

        filtered.append(
            item.model_copy(
                update={
                    "aspect_ratio": aspect_ratio,
                    "is_vertical": is_strict_vertical,
                    "will_auto_crop_9_16": will_auto_crop,
                    "duration_formatted": item.duration_formatted or format_duration(item.duration),
                    "views_formatted": item.views_formatted or format_views(item.views),
                }
            )
        )
    return filtered
