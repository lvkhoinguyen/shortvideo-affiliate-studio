from __future__ import annotations

import asyncio
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from app.config import settings
from app.main import app
from app.models.search import UnifiedVideoItem
from app.services.stage1_search import aggregator, open_video_provider, social_ydl_provider
from app.services.stage1_search.filters import normalize_and_filter_items


def _make_mock_async_client(handler):
    real_async_client = httpx.AsyncClient

    class _PatchedAsyncClient(real_async_client):
        def __init__(self, *args, **kwargs):
            kwargs["transport"] = httpx.MockTransport(handler)
            super().__init__(*args, **kwargs)

    return _PatchedAsyncClient


def _make_mock_sync_client(handler):
    real_client = httpx.Client

    class _PatchedClient(real_client):
        def __init__(self, *args, **kwargs):
            kwargs["transport"] = httpx.MockTransport(handler)
            super().__init__(*args, **kwargs)

    return _PatchedClient


def test_coverr_search_vertical_first_and_landscape_supplement(monkeypatch, tmp_path: Path):
    seen_referer: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if "coverr.co/api/videos" in str(request.url):
            if request.url.params.get("filter") == "is_vertical:true":
                return httpx.Response(
                    200,
                    json={
                        "hits": [
                            {
                                "id": "cv_vert_1",
                                "title": "Vertical Organic Farm",
                                "duration": "12.5",
                                "is_vertical": True,
                                "max_width": 1080,
                                "max_height": 1920,
                                "base_filename": "farm-vert-1",
                                "poster": "https://cdn.coverr.co/videos/farm-vert-1/thumbnail?width=1920",
                                "thumbnail": "https://cdn.coverr.co/videos/farm-vert-1/thumbnail?width=640",
                                "views": 500,
                                "slug": "vertical-organic-farm",
                            },
                            {
                                "id": "cv_too_long",
                                "title": "Long Farm Doc",
                                "duration": "90.0",
                                "is_vertical": True,
                                "base_filename": "farm-long",
                            },
                        ]
                    },
                )
            return httpx.Response(
                200,
                json={
                    "hits": [
                        {
                            "id": "cv_vert_1",
                            "title": "Duplicate Vert",
                            "duration": "12.5",
                            "is_vertical": True,
                            "max_width": 1080,
                            "max_height": 1920,
                            "base_filename": "farm-vert-1",
                        },
                        {
                            "id": "cv_land_2",
                            "title": "Mist Over Field",
                            "duration": "16.2",
                            "is_vertical": False,
                            "max_width": 1920,
                            "max_height": 1080,
                            "base_filename": "mist-field-2",
                            "thumbnail": "https://cdn.coverr.co/videos/mist-field-2/thumbnail?width=640",
                            "views": 1200,
                            "slug": "mist-over-field",
                        },
                    ]
                },
            )
        if "cdn.coverr.co" in str(request.url):
            seen_referer.append(request.headers.get("referer", ""))
            return httpx.Response(
                200,
                headers={"content-type": "video/mp4"},
                content=b"\x00\x00\x00 ftypisom" + b"0" * 8192,
            )
        return httpx.Response(404)

    monkeypatch.setattr(open_video_provider.httpx, "AsyncClient", _make_mock_async_client(handler))
    monkeypatch.setattr(open_video_provider.httpx, "Client", _make_mock_sync_client(handler))

    items, status = asyncio.run(
        open_video_provider.search_coverr_videos("farm", limit=5, allow_landscape=True)
    )
    assert status.ok is True
    assert len(items) == 2
    assert items[0].id == "cv_vert_1"
    assert items[0].is_vertical is True
    assert items[0].will_auto_crop_9_16 is False
    assert items[0].preview_url == "https://cdn.coverr.co/videos/farm-vert-1/1080p.mp4"
    assert items[1].id == "cv_land_2"
    assert items[1].is_vertical is False
    assert items[1].will_auto_crop_9_16 is True

    # Strictly vertical only
    items_v, _ = asyncio.run(
        open_video_provider.search_coverr_videos("farm", limit=5, allow_landscape=False)
    )
    assert [it.id for it in items_v] == ["cv_vert_1"]

    # Stream resolve & download pass Referer: https://coverr.co/
    stream_url, hdrs = open_video_provider.resolve_coverr_stream(items[0].url, preview_url=items[0].preview_url)
    assert stream_url == items[0].preview_url
    assert hdrs.get("Referer") == "https://coverr.co/"

    dl = open_video_provider.download_coverr_video(items[0].url, tmp_path, preview_url=items[0].preview_url)
    assert dl.exists() and dl.stat().st_size > 4096
    assert seen_referer == ["https://coverr.co/"]


def test_mixkit_jsonld_parsing_and_vertical_detection(monkeypatch):
    sample_html = """
    <html><head>
    <script type="application/ld+json">
    {"@context":"https://schema.org","@graph":[
      {
        "@type":"VideoObject",
        "@id":"https://mixkit.co/free-stock-video/fresh-tomatoes-111/#video",
        "name":"Fresh tomatoes harvest",
        "isAccessibleForFree":true,
        "thumbnailUrl":"https://assets.mixkit.co/videos/111/111-thumb-720-0.jpg",
        "uploadDate":"2024-05-10T00:00:00+00:00",
        "contentUrl":"https://assets.mixkit.co/videos/111/111-720.mp4"
      },
      {
        "@type":"VideoObject",
        "@id":"https://mixkit.co/free-stock-video/vertical-sprout-222/#video",
        "name":"Vertical sprout growing",
        "isAccessibleForFree":true,
        "thumbnailUrl":"https://assets.mixkit.co/videos/222/222-thumb-720-0.jpg",
        "uploadDate":"2024-06-11T00:00:00+00:00",
        "contentUrl":"https://assets.mixkit.co/videos/222/222-1080.mp4"
      },
      {
        "@type":"VideoObject",
        "@id":"https://mixkit.co/free-stock-video/paid-clip-333/#video",
        "name":"Paid clip",
        "isAccessibleForFree":false,
        "contentUrl":"https://assets.mixkit.co/videos/333/333-720.mp4"
      }
    ]}
    </script>
    </head><body>
      <div class="item-grid-video-player item-grid-video-player--vertical" data-item-grid--video-player-item-id-value="222"></div>
    </body></html>
    """

    requested_slugs: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested_slugs.append(str(request.url))
        if "/discover/fresh-vegetables/" in str(request.url):
            return httpx.Response(404)
        if "/discover/vegetables/" in str(request.url):
            return httpx.Response(200, text=sample_html)
        return httpx.Response(404)

    monkeypatch.setattr(open_video_provider.httpx, "AsyncClient", _make_mock_async_client(handler))
    items, status = asyncio.run(
        open_video_provider.search_mixkit_videos("fresh vegetables", limit=5, allow_landscape=True)
    )
    assert status.ok is True
    assert len(items) == 2
    assert any("/discover/vegetables/" in u for u in requested_slugs)
    # Vertical clip should be sorted first
    assert items[0].id == "222"
    assert items[0].is_vertical is True
    assert items[0].will_auto_crop_9_16 is False
    assert items[1].id == "111"
    assert items[1].is_vertical is False
    assert items[1].will_auto_crop_9_16 is True


def test_peertube_search_and_instance_api_resolution(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        if "sepiasearch.org/api/v1/search/videos" in str(request.url):
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "uuid": "pt-land-1",
                            "name": "Horizontal Farm",
                            "duration": 25,
                            "views": 100,
                            "url": "https://diode.zone/videos/watch/pt-land-1",
                            "thumbnailUrl": "https://sepiasearch.org/t1.jpg",
                            "aspectRatio": 1.777,
                            "isLive": False,
                            "nsfw": False,
                            "account": {"host": "diode.zone", "displayName": "Diode"},
                        },
                        {
                            "uuid": "pt-vert-2",
                            "name": "Vertical April Harvest",
                            "duration": 44,
                            "views": 50,
                            "url": "https://lone.earth/videos/watch/pt-vert-2",
                            "thumbnailUrl": "https://sepiasearch.org/t2.jpg",
                            "aspectRatio": 0.566,
                            "isLive": False,
                            "nsfw": False,
                            "account": {"host": "lone.earth", "displayName": "Lone"},
                        },
                        {
                            "uuid": "pt-nsfw-3",
                            "name": "Filtered NSFW",
                            "duration": 20,
                            "url": "https://example.org/videos/watch/pt-nsfw-3",
                            "nsfw": True,
                        },
                    ]
                },
            )
        if "lone.earth/api/v1/videos/pt-vert-2" in str(request.url):
            return httpx.Response(
                200,
                json={
                    "files": [
                        {"resolution": {"id": 480}, "fileDownloadUrl": "https://lone.earth/dl/480.mp4"},
                        {"resolution": {"id": 1080}, "fileDownloadUrl": "https://lone.earth/dl/1080.mp4"},
                    ]
                },
            )
        return httpx.Response(404)

    monkeypatch.setattr(open_video_provider.httpx, "AsyncClient", _make_mock_async_client(handler))
    monkeypatch.setattr(open_video_provider.httpx, "Client", _make_mock_sync_client(handler))

    items, status = asyncio.run(
        open_video_provider.search_peertube_videos("harvest", limit=5, allow_landscape=True)
    )
    assert status.ok is True
    assert len(items) == 2
    assert items[0].id == "pt-vert-2"
    assert items[0].is_vertical is True
    assert items[0].width is not None and items[0].height is not None and items[0].height > items[0].width
    assert items[1].id == "pt-land-1"
    assert items[1].will_auto_crop_9_16 is True

    stream_url, hdrs = open_video_provider.resolve_peertube_stream(items[0].url)
    assert stream_url == "https://lone.earth/dl/1080.mp4"
    assert hdrs.get("Referer") == "https://lone.earth/"


def test_direct_url_detection_all_new_platforms():
    cases = [
        ("https://www.tiktok.com/@farmboy/video/7400000000000000001", "tiktok"),
        ("https://vm.tiktok.com/ZMabc123/", "tiktok"),
        ("https://www.xiaohongshu.com/explore/66abcdef0000000012345678", "xiaohongshu"),
        ("http://xhslink.com/a/AbCdEf123", "xiaohongshu"),
        ("https://www.facebook.com/reel/123456789012345/", "facebook_reels"),
        ("https://fb.watch/abCD1234/", "facebook_reels"),
        # Facebook Ads Library MUST take priority over Facebook Reels
        ("https://www.facebook.com/ads/library/?active_status=all&q=serum", "facebook_ads"),
        ("https://vimeo.com/123456789", "vimeo"),
        ("https://x.com/example/status/1800000000000000000", "x_twitter"),
        ("https://twitter.com/example/status/1800000000000000000", "x_twitter"),
        ("https://www.youtube.com/shorts/GjWPIGKrBNk", "youtube"),
        ("https://youtu.be/GjWPIGKrBNk", "youtube"),
        ("https://www.instagram.com/reel/C8abcXYZ/", "instagram"),
        ("https://pin.it/abc123XYZ", "pinterest"),
    ]
    for url, expected in cases:
        assert aggregator._detect_direct_url_platform(url) == expected, f"Failed for {url}"

    # Verify helper extractors directly
    assert social_ydl_provider.extract_tiktok_url("check https://vt.tiktok.com/ZSabc12/") == "https://vt.tiktok.com/ZSabc12/"
    assert social_ydl_provider.extract_xiaohongshu_url("xhs https://xhslink.com/A1b2C3") == "https://xhslink.com/A1b2C3"
    assert social_ydl_provider.extract_facebook_reels_url("https://fb.watch/xyz99/") == "https://fb.watch/xyz99/"
    assert social_ydl_provider.extract_vimeo_url("https://vimeo.com/987654") == "https://vimeo.com/987654"
    assert social_ydl_provider.extract_x_twitter_url("https://x.com/user/status/999111") == "https://x.com/user/status/999111"


def test_glossary_fallback_translation_when_network_fails(monkeypatch):
    def fail_get(*args, **kwargs):
        raise RuntimeError("network rate-limited")

    monkeypatch.setattr(aggregator.httpx, "get", fail_get)
    monkeypatch.setattr(aggregator, "translate_text_offline", lambda *args, **kwargs: None)
    monkeypatch.setattr(settings, "gemini_api_key", "")
    aggregator._ZH_TRANSLATE_CACHE.clear()
    aggregator._MULTI_TRANSLATE_CACHE.clear()

    en = aggregator._translate_query("nông sản", "en")
    zh = aggregator._translate_query("nông sản", "zh-CN")
    assert en == "agriculture farm"
    assert zh == "农产品"


def test_filters_allow_open_landscape_toggle():
    items = [
        UnifiedVideoItem(
            id="c1",
            platform="coverr",
            title="Wide farm",
            url="https://coverr.co/videos/wide-farm",
            duration=15.0,
            width=1920,
            height=1080,
            is_vertical=False,
        ),
        UnifiedVideoItem(
            id="c2",
            platform="coverr",
            title="Tall farm",
            url="https://coverr.co/videos/tall-farm",
            duration=12.0,
            width=1080,
            height=1920,
            is_vertical=True,
        ),
    ]

    kept = normalize_and_filter_items(items, allow_open_landscape=True)
    assert [it.id for it in kept] == ["c1", "c2"]
    assert kept[0].is_vertical is False and kept[0].will_auto_crop_9_16 is True
    assert kept[1].is_vertical is True and kept[1].will_auto_crop_9_16 is False

    strict = normalize_and_filter_items(items, allow_open_landscape=False)
    assert [it.id for it in strict] == ["c2"]


def test_system_settings_persist_tiktok_and_xhs_cookies(monkeypatch, tmp_path: Path):
    from app.api import system as system_api

    fake_env = tmp_path / ".env"
    monkeypatch.setattr(system_api, "_env_path", lambda: fake_env)
    for attr in ("tiktok_cookie", "xiaohongshu_cookie"):
        monkeypatch.setattr(settings, attr, "")

    with TestClient(app) as client:
        resp = client.put(
            "/api/system/settings",
            json={
                "tiktok_cookie": "ttwid=abc123",
                "xiaohongshu_cookie": "web_session=xyz789",
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["tiktok_cookie"] == "ttwid=abc123"
        assert body["xiaohongshu_cookie"] == "web_session=xyz789"
        env_text = fake_env.read_text(encoding="utf-8")
        assert "TIKTOK_COOKIE=" in env_text
        assert "XIAOHONGSHU_COOKIE=" in env_text
