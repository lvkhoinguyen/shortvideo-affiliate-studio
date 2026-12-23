from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import httpx
import yt_dlp
from fastapi.testclient import TestClient

from app.config import settings
from app.main import app
from app.models.search import PlatformStatus, SearchRequest, UnifiedVideoItem
from app.services.stage1_search import aggregator, social_ydl_provider, stock_provider
from app.services.stage1_search.filters import normalize_and_filter_items


def test_direct_url_extractors_and_routing(monkeypatch):
    assert (
        social_ydl_provider.extract_instagram_url("https://www.instagram.com/reel/Cx123AbCd_9/?igsh=1")
        == "https://www.instagram.com/reel/Cx123AbCd_9/"
    )
    assert (
        social_ydl_provider.extract_pinterest_url("https://www.pinterest.com/pin/98765432109876/")
        == "https://www.pinterest.com/pin/98765432109876/"
    )
    assert social_ydl_provider.extract_pinterest_url("https://pin.it/5AbCdEf") == "https://pin.it/5AbCdEf"

    called_platforms: list[str] = []

    async def fake_run(platform, query, limit, country, **kwargs):
        called_platforms.append(platform)
        return (
            platform,
            [
                UnifiedVideoItem(
                    id="ig_reel_1",
                    platform=platform,
                    title="IG Square Clip",
                    url="https://www.instagram.com/reel/Cx123AbCd_9/",
                    preview_url="https://cdn.example.com/reel.mp4",
                    duration=18.0,
                    width=1080,
                    height=1080,
                    raw_meta={"direct_url": True},
                )
            ],
            PlatformStatus(ok=True, count=1, mode="yt-dlp-url"),
        )

    monkeypatch.setattr(aggregator, "_run_platform_search", fake_run)

    res = asyncio.run(
        aggregator.unified_search(
            SearchRequest(
                query="https://www.instagram.com/reel/Cx123AbCd_9/",
                platforms=["youtube", "douyin"],
                limit_per_platform=5,
            )
        )
    )
    assert called_platforms == ["instagram"]
    assert res.total == 1
    assert res.items[0].platform == "instagram"
    assert res.items[0].will_auto_crop_9_16 is True


def test_social_ydl_extract_and_pinterest_parse(monkeypatch):
    class FakeYDL:
        def __init__(self, opts: dict[str, Any]):
            self.opts = opts

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def extract_info(self, url: str, download: bool = False):
            return {
                "id": "Cx123AbCd_9",
                "title": "Serum review #skincare",
                "webpage_url": url,
                "duration": 24,
                "thumbnail": "https://img.example.com/ig.jpg",
                "uploader": "beauty_vn",
                "view_count": 125000,
                "upload_date": "20261201",
                "formats": [
                    {"ext": "mp4", "vcodec": "h264", "acodec": "aac", "width": 720, "height": 1280, "url": "https://cdn.example.com/720.mp4"},
                    {"ext": "mp4", "vcodec": "h264", "acodec": "aac", "width": 1080, "height": 1920, "url": "https://cdn.example.com/1080.mp4"},
                ],
            }

    monkeypatch.setattr(yt_dlp, "YoutubeDL", FakeYDL)
    items, status = asyncio.run(
        social_ydl_provider.search_instagram_videos("https://www.instagram.com/reel/Cx123AbCd_9/", limit=5)
    )
    assert status.ok is True
    assert status.mode == "yt-dlp-url"
    assert len(items) == 1
    assert items[0].platform == "instagram"
    assert items[0].width == 1080 and items[0].height == 1920
    assert items[0].preview_url == "https://cdn.example.com/1080.mp4"

    # Pinterest pin parser
    pin_item = social_ydl_provider._parse_pinterest_pin(
        {
            "id": "555111",
            "grid_title": "Aesthetic Desk Setup",
            "pinner": {"username": "decorlab"},
            "images": {"736x": {"url": "https://i.pinimg.com/736x/a.jpg"}},
            "videos": {
                "video_list": {
                    "V_720P": {
                        "url": "https://v1.pinimg.com/videos/mc/720p/a.mp4",
                        "width": 720,
                        "height": 1280,
                        "duration": 15000,
                    }
                }
            },
        }
    )
    assert pin_item is not None
    assert pin_item.platform == "pinterest"
    assert pin_item.duration == 15.0
    assert pin_item.preview_url == "https://v1.pinimg.com/videos/mc/720p/a.mp4"


def test_pexels_and_pixabay_require_key_and_parse_results(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(settings, "pexels_api_key", "")
    monkeypatch.setattr(settings, "pixabay_api_key", "")

    px_empty, px_status = asyncio.run(stock_provider.search_pexels_videos("serum", limit=5))
    assert px_empty == []
    assert px_status.ok is False and px_status.mode == "api_key_required"
    assert "PEXELS_API_KEY" in (px_status.warning or "")

    pb_empty, pb_status = asyncio.run(stock_provider.search_pixabay_videos("serum", limit=5))
    assert pb_empty == []
    assert pb_status.ok is False and pb_status.mode == "api_key_required"
    assert "PIXABAY_API_KEY" in (pb_status.warning or "")

    monkeypatch.setattr(settings, "pexels_api_key", "px_test_key")
    monkeypatch.setattr(settings, "pixabay_api_key", "pb_test_key")

    def fake_handler(request: httpx.Request) -> httpx.Response:
        if "api.pexels.com" in str(request.url):
            return httpx.Response(
                200,
                json={
                    "videos": [
                        {
                            "id": 101,
                            "url": "https://www.pexels.com/video/101/",
                            "image": "https://images.pexels.com/101.jpg",
                            "duration": 19,
                            "user": {"name": "Alice", "url": "https://www.pexels.com/@alice"},
                            "video_files": [
                                {"link": "https://cdn.pexels.com/101_4k.mp4", "file_type": "video/mp4", "width": 2160, "height": 3840},
                                {"link": "https://cdn.pexels.com/101_hd.mp4", "file_type": "video/mp4", "width": 1080, "height": 1920},
                            ],
                        },
                        {
                            "id": 102,
                            "url": "https://www.pexels.com/video/102/",
                            "duration": 95,
                            "video_files": [
                                {"link": "https://cdn.pexels.com/102.mp4", "file_type": "video/mp4", "width": 1080, "height": 1920}
                            ],
                        },
                    ]
                },
            )
        if "pixabay.com/api/videos" in str(request.url):
            return httpx.Response(
                200,
                json={
                    "hits": [
                        {
                            "id": 202,
                            "pageURL": "https://pixabay.com/videos/id-202/",
                            "tags": "skincare drop serum",
                            "duration": 14,
                            "views": 9000,
                            "user": "Bob",
                            "videos": {
                                "large": {"url": "https://cdn.pixabay.com/202_wide.mp4", "width": 1920, "height": 1080, "thumbnail": "t1"},
                                "medium": {"url": "https://cdn.pixabay.com/202_vert.mp4", "width": 720, "height": 1280, "thumbnail": "t2"},
                            },
                        }
                    ]
                },
            )
        return httpx.Response(200, content=b"\x00\x00\x00\x18ftypmp42" + b"0" * 5000, headers={"content-type": "video/mp4"})

    orig_async_client = httpx.AsyncClient
    monkeypatch.setattr(
        stock_provider.httpx,
        "AsyncClient",
        lambda **kwargs: orig_async_client(transport=httpx.MockTransport(fake_handler), **kwargs),
    )

    px_items, px_ok = asyncio.run(stock_provider.search_pexels_videos("skincare", limit=5))
    assert px_ok.ok is True and len(px_items) == 1
    assert px_items[0].preview_url == "https://cdn.pexels.com/101_hd.mp4"
    assert px_items[0].width == 1080 and px_items[0].height == 1920

    pb_items, pb_ok = asyncio.run(stock_provider.search_pixabay_videos("skincare", limit=5))
    assert pb_ok.ok is True and len(pb_items) == 1
    assert pb_items[0].preview_url == "https://cdn.pixabay.com/202_vert.mp4"

    # Direct landscape URL auto-crop flag in filters
    kept = normalize_and_filter_items(
        [
            UnifiedVideoItem(
                id="pin_sq",
                platform="pinterest",
                title="Square pin",
                url="https://www.pinterest.com/pin/1/",
                duration=12.0,
                width=1000,
                height=1000,
                raw_meta={"direct_url": True},
            )
        ]
    )
    assert len(kept) == 1
    assert kept[0].will_auto_crop_9_16 is True

    # Download stock video helper
    orig_client = httpx.Client
    monkeypatch.setattr(
        stock_provider.httpx,
        "Client",
        lambda **kwargs: orig_client(transport=httpx.MockTransport(fake_handler), **kwargs),
    )
    dl = stock_provider.download_stock_video("https://cdn.pexels.com/101_hd.mp4", tmp_path, prefix="pexels")
    assert dl.exists() and dl.stat().st_size > 4096


def test_system_settings_persists_new_source_keys(monkeypatch, tmp_path: Path):
    from app.api import system as system_api

    temp_env = tmp_path / ".env"
    temp_env.write_text("", encoding="utf-8")
    monkeypatch.setattr(system_api, "_env_path", lambda: temp_env)

    orig_vals = {
        attr: getattr(settings, attr)
        for attr in ("pexels_api_key", "pixabay_api_key", "instagram_cookie", "pinterest_cookie")
    }
    try:
        client = TestClient(app)
        cur = client.get("/api/system/settings").json()
        cur.update(
            {
                "pexels_api_key": "px_123",
                "pixabay_api_key": "pb_456",
                "instagram_cookie": "sessionid=xyz",
                "pinterest_cookie": "_pinterest_sess=uvw",
            }
        )
        resp = client.put("/api/system/settings", json=cur)
        assert resp.status_code == 200
        body = resp.json()
        assert body["pexels_api_key"] == "px_123"
        assert body["pixabay_api_key"] == "pb_456"
        assert body["pinterest_cookie"] == "_pinterest_sess=uvw"
        env_text = temp_env.read_text(encoding="utf-8")
        assert "PEXELS_API_KEY=px_123" in env_text
        assert "PIXABAY_API_KEY=pb_456" in env_text
        assert 'PINTEREST_COOKIE="_pinterest_sess=uvw"' in env_text
    finally:
        for attr, val in orig_vals.items():
            setattr(settings, attr, val)
