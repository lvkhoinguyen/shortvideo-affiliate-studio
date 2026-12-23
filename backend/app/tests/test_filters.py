from __future__ import annotations

from app.models.search import UnifiedVideoItem
from app.services.stage1_search.filters import (
    format_duration,
    format_views,
    is_valid_short_vertical,
    normalize_and_filter_items,
)


def _make_item(
    *,
    vid: str = "v1",
    platform: str = "youtube",
    width: int | None = 720,
    height: int | None = 1280,
    duration: float = 15.0,
) -> UnifiedVideoItem:
    return UnifiedVideoItem(
        id=vid,
        platform=platform,  # type: ignore[arg-type]
        title=f"Video {vid}",
        url=f"https://example.com/{vid}",
        duration=duration,
        width=width,
        height=height,
    )


def test_is_valid_short_vertical_bounds():
    assert is_valid_short_vertical(720, 1280, 30.0) is True
    assert is_valid_short_vertical(1080, 1920, 60.0) is True
    # Boundary failures
    assert is_valid_short_vertical(720, 1280, 0.0) is False
    assert is_valid_short_vertical(720, 1280, -1.0) is False
    assert is_valid_short_vertical(720, 1280, 60.1) is False
    assert is_valid_short_vertical(1280, 720, 30.0) is False  # horizontal
    assert is_valid_short_vertical(1080, 1080, 30.0) is False  # square
    assert is_valid_short_vertical(None, 1280, 30.0) is False
    assert is_valid_short_vertical(720, None, 30.0) is False


def test_normalize_and_filter_items_all_platforms_and_dedup():
    raw = [
        _make_item(vid="yt1", platform="youtube", width=1080, height=1920, duration=45.0),
        _make_item(vid="yt1", platform="youtube", width=1080, height=1920, duration=45.0),  # duplicate
        _make_item(vid="yt_horiz", platform="youtube", width=1920, height=1080, duration=30.0),
        _make_item(vid="dy1", platform="douyin", width=576, height=1024, duration=18.0),
        _make_item(vid="dy_long", platform="douyin", width=720, height=1280, duration=65.0),
        _make_item(vid="bl1", platform="bilibili", width=720, height=1280, duration=22.0),
        _make_item(vid="bl_horiz", platform="bilibili", width=1280, height=720, duration=22.0),
        _make_item(vid="fb1", platform="facebook_ads", width=720, height=1280, duration=28.0),
        _make_item(vid="fb_missing_dim", platform="facebook_ads", width=None, height=None, duration=20.0),
    ]

    filtered = normalize_and_filter_items(raw)
    assert [(x.platform, x.id) for x in filtered] == [
        ("youtube", "yt1"),
        ("douyin", "dy1"),
        ("bilibili", "bl1"),
        ("facebook_ads", "fb1"),
    ]

    # When allow_bilibili_landscape=True, bl_horiz is included with will_auto_crop_9_16=True
    filtered_with_bili = normalize_and_filter_items(raw, allow_bilibili_landscape=True)
    assert ("bilibili", "bl_horiz") in [(x.platform, x.id) for x in filtered_with_bili]
    bili_h = next(x for x in filtered_with_bili if x.id == "bl_horiz")
    assert bili_h.will_auto_crop_9_16 is True
    assert bili_h.is_vertical is False
    assert all(x.is_vertical is True for x in filtered)
    assert all((x.height or 0) > (x.width or 0) for x in filtered)
    assert all(0 < x.duration <= 60.0 for x in filtered)
    assert filtered[0].aspect_ratio == round(1920 / 1080, 3)


def test_format_helpers():
    assert format_duration(45) == "00:45"
    assert format_duration(65) == "01:05"
    assert format_views(1_500_000) == "1.5M"
    assert format_views(12_300) == "12.3K"
