from __future__ import annotations

import json
import pytest
import httpx

from app.services.stage1_search import aggregator, bilibili_provider, youtube_provider


def test_translate_query_to_zh_cn_gtx_and_cache(monkeypatch) -> None:
    aggregator._ZH_TRANSLATE_CACHE.clear()
    calls = {"count": 0}

    class FakeResp:
        status_code = 200

        def json(self):
            return [[["护肤精华液", "skincare serum", None, None, 10]], None, "en"]

    def fake_get(url, params=None, timeout=None):
        calls["count"] += 1
        assert "translate.googleapis.com" in url
        return FakeResp()

    monkeypatch.setattr(aggregator.httpx, "get", fake_get)

    first = aggregator._translate_query_to_zh_cn("skincare serum")
    second = aggregator._translate_query_to_zh_cn("Skincare Serum")
    assert first == "护肤精华液"
    assert second == "护肤精华液"
    assert calls["count"] == 1
    assert aggregator._translate_query_to_zh_cn("https://v.douyin.com/abc") is None
    assert aggregator._translate_query_to_zh_cn("护肤精华") is None


def test_youtube_html_shorts_discovery_and_strict_probe(monkeypatch) -> None:
    results_html = (
        '<html><script>var ytInitialData = {"url":"/shorts/abc12345678",'
        '"b":"/shorts/abc12345678","c":"/shorts/tooLong9999","d":"/shorts/horiz123456"};</script></html>'
    )

    player_valid = {
        "videoDetails": {
            "videoId": "abc12345678",
            "title": "Vertical Skincare Routine",
            "lengthSeconds": "32",
            "author": "GlowLab",
            "channelId": "UC123",
            "viewCount": "45000",
        },
        "microformat": {
            "playerMicroformatRenderer": {
                "publishDate": "2026-10-01",
                "viewCount": "45000",
            }
        },
        "streamingData": {
            "adaptiveFormats": [
                {"width": 1080, "height": 1920, "url": "https://example.com/v1080.mp4"}
            ]
        },
    }
    player_too_long = {
        "videoDetails": {
            "videoId": "tooLong9999",
            "title": "66s Short",
            "lengthSeconds": "66",
            "author": "A",
        },
        "streamingData": {"formats": [{"width": 1080, "height": 1920}]},
    }
    player_horizontal = {
        "videoDetails": {
            "videoId": "horiz123456",
            "title": "16:9 Clip",
            "lengthSeconds": "25",
            "author": "B",
        },
        "streamingData": {"formats": [{"width": 1280, "height": 720}]},
    }

    def fake_get(url, params=None, headers=None, timeout=None, follow_redirects=None):
        req = httpx.Request("GET", url)
        if "/results" in url:
            return httpx.Response(200, text=results_html, request=req)
        if "abc12345678" in url:
            return httpx.Response(
                200,
                text=f"<script>var ytInitialPlayerResponse = {json.dumps(player_valid)};</script>",
                request=req,
            )
        if "tooLong9999" in url:
            return httpx.Response(
                200,
                text=f"<script>var ytInitialPlayerResponse = {json.dumps(player_too_long)};</script>",
                request=req,
            )
        return httpx.Response(
            200,
            text=f"<script>var ytInitialPlayerResponse = {json.dumps(player_horizontal)};</script>",
            request=req,
        )

    monkeypatch.setattr(youtube_provider.httpx, "get", fake_get)

    items, status = youtube_provider.search_youtube_shorts("skincare serum", limit=5)
    assert status.ok is True
    assert status.mode == "shorts_html"
    assert len(items) == 1
    assert items[0].id == "abc12345678"
    assert items[0].width == 1080 and items[0].height == 1920
    assert items[0].duration == 32.0
    assert items[0].is_vertical is True


@pytest.mark.asyncio
async def test_bilibili_multipage_finds_short_videos_on_page_2(monkeypatch) -> None:
    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, params=None):
            req = httpx.Request("GET", url)
            if "search/type" not in url:
                return httpx.Response(200, text="ok", request=req)
            page = (params or {}).get("page", 1)
            if page == 1:
                rows = [{"bvid": "BV1LONG000001", "duration": "04:20"}]
            elif page == 2:
                rows = [
                    {"bvid": "BV1SHORT00001", "duration": "00:42"},
                    {"bvid": "BV1SHORT00002", "duration": "00:55"},
                ]
            else:
                rows = []
            return httpx.Response(200, json={"code": 0, "data": {"result": rows}}, request=req)

    monkeypatch.setattr(bilibili_provider.httpx, "AsyncClient", FakeAsyncClient)

    bvids = await bilibili_provider._search_bilibili_candidate_bvids_api("护肤精华液", limit=4)
    assert "BV1LONG000001" not in bvids
    assert bvids == ["BV1SHORT00001", "BV1SHORT00002"]


def test_bilibili_html5_playurl_and_preview_stream_proxy(monkeypatch) -> None:
    from fastapi.testclient import TestClient

    from app.api import search as search_api
    from app.main import app

    search_api._PREVIEW_STREAM_CACHE.clear()

    class FakeSyncClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get(self, url, params=None):
            req = httpx.Request("GET", url)
            if "web-interface/view" in url:
                return httpx.Response(200, json={"code": 0, "data": {"cid": 998877}}, request=req)
            if "player/playurl" in url:
                return httpx.Response(
                    200,
                    json={"code": 0, "data": {"durl": [{"url": "https://cdn.example.com/video.mp4"}]}},
                    request=req,
                )
            return httpx.Response(200, text="ok", request=req)

    monkeypatch.setattr(bilibili_provider.httpx, "Client", FakeSyncClient)
    stream_url, hdrs = bilibili_provider.resolve_bilibili_stream("https://www.bilibili.com/video/BV1CQCYzZEuu")
    assert stream_url == "https://cdn.example.com/video.mp4"
    assert "bilibili.com" in hdrs["Referer"]

    class FakeStreamAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        def build_request(self, method, url, headers=None):
            return httpx.Request(method, url, headers=headers)

        async def send(self, request, stream=False):
            return httpx.Response(
                206,
                content=b"FAKE_MP4_BYTES",
                headers={"content-type": "video/mp4", "content-range": "bytes 0-13/14"},
                request=request,
            )

        async def aclose(self):
            return None

    monkeypatch.setattr(search_api.httpx, "AsyncClient", FakeStreamAsyncClient)
    client = TestClient(app)
    resp = client.get(
        "/api/search/preview-stream",
        params={"platform": "bilibili", "url": "https://www.bilibili.com/video/BV1CQCYzZEuu"},
    )
    assert resp.status_code == 206
    assert resp.content == b"FAKE_MP4_BYTES"


@pytest.mark.asyncio
async def test_cjk_bidirectional_search_supplements_youtube(monkeypatch) -> None:
    from app.models.search import PlatformStatus, SearchRequest, UnifiedVideoItem

    seen_calls: list[tuple[str, str]] = []

    async def fake_run_platform(platform, query, limit, country, *, allow_bilibili_landscape=False):
        seen_calls.append((platform, query))
        if platform == "bilibili":
            return (
                "bilibili",
                [
                    UnifiedVideoItem(
                        id="BV1TEST00001",
                        platform="bilibili",
                        title="护肤精华测评",
                        url="https://www.bilibili.com/video/BV1TEST00001",
                        channel="UP",
                        duration=20.0,
                        duration_formatted="00:20",
                        width=720,
                        height=1280,
                        is_vertical=True,
                    )
                ],
                PlatformStatus(ok=True, count=1, mode="bilibili_api"),
            )
        if platform == "youtube":
            # Only return YT result on translated English query
            if query == "skincare essence":
                return (
                    "youtube",
                    [
                        UnifiedVideoItem(
                            id="YT123456789",
                            platform="youtube",
                            title="Skincare Essence Short",
                            url="https://www.youtube.com/shorts/YT123456789",
                            channel="YT",
                            duration=25.0,
                            duration_formatted="00:25",
                            width=1080,
                            height=1920,
                            is_vertical=True,
                        )
                    ],
                    PlatformStatus(ok=True, count=1, mode="shorts_html"),
                )
            return "youtube", [], PlatformStatus(ok=True, count=0, mode="shorts_html")
        return platform, [], PlatformStatus(ok=True, count=0, mode="mock")

    monkeypatch.setattr(aggregator, "_run_platform_search", fake_run_platform)
    monkeypatch.setattr(
        aggregator,
        "_translate_query",
        lambda q, target_lang: "skincare essence" if target_lang == "en" else None,
    )

    res = await aggregator.unified_search(
        SearchRequest(
            query="护肤精华",
            platforms=["youtube", "bilibili"],
            limit_per_platform=4,
            auto_translate_cn=True,
        )
    )
    assert res.cn_query_used == "护肤精华"
    assert res.total == 2
    assert ("bilibili", "护肤精华") in seen_calls
    assert ("youtube", "护肤精华") in seen_calls
    assert ("youtube", "skincare essence") in seen_calls


def test_open_external_url_endpoint(monkeypatch) -> None:
    import webbrowser
    from fastapi.testclient import TestClient

    from app.main import app

    opened: list[str] = []
    monkeypatch.setattr(webbrowser, "open", lambda u: opened.append(u) or True)

    client = TestClient(app)
    bad = client.post("/api/system/open-url", json={"url": "javascript:alert(1)"})
    assert bad.status_code == 400

    ok = client.post("/api/system/open-url", json={"url": "https://www.bilibili.com/video/BV1CQCYzZEuu"})
    assert ok.status_code == 200
    assert opened == ["https://www.bilibili.com/video/BV1CQCYzZEuu"]


@pytest.mark.asyncio
async def test_unified_search_limit_one_returns_single_item_across_platforms(monkeypatch) -> None:
    from app.models.search import PlatformStatus, SearchRequest, UnifiedVideoItem
    from app.services.stage1_search import aggregator

    async def fake_run_platform(platform, query, limit, country="VN", allow_bilibili_landscape=False, **kwargs):
        items = [
            UnifiedVideoItem(
                id=f"{platform}_1",
                platform=platform,
                title=f"{platform} clip 1",
                url=f"https://example.com/{platform}/1",
                channel="Test",
                duration=20.0,
                duration_formatted="00:20",
                width=1080,
                height=1920,
                is_vertical=True,
            ),
            UnifiedVideoItem(
                id=f"{platform}_2",
                platform=platform,
                title=f"{platform} clip 2",
                url=f"https://example.com/{platform}/2",
                channel="Test",
                duration=22.0,
                duration_formatted="00:22",
                width=1080,
                height=1920,
                is_vertical=True,
            ),
        ]
        return platform, items, PlatformStatus(ok=True, count=len(items), mode="mock")

    monkeypatch.setattr(aggregator, "_run_platform_search", fake_run_platform)
    res = await aggregator.unified_search(
        SearchRequest(
            query="test mouse",
            platforms=["youtube", "bilibili"],
            limit_per_platform=1,
            auto_translate_cn=False,
        )
    )
    assert res.total == 1
    assert len(res.items) == 1

