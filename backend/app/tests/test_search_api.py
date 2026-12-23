from __future__ import annotations

import io
from PIL import Image
from fastapi.testclient import TestClient

from app.main import app
from app.models.search import ImageAnalysisResponse, PlatformStatus, UnifiedVideoItem
from app.services.stage1_search import aggregator


def test_health_endpoint():
    client = TestClient(app)
    resp = client.get("/api/health")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"
    assert data["ffmpeg_ok"] is True
    assert data["ffprobe_ok"] is True


def test_post_search_filters_non_vertical_and_over_60s(monkeypatch):
    async def fake_run_platform(platform, query, limit, country, *, allow_bilibili_landscape=False):
        if platform == "youtube":
            return (
                "youtube",
                [
                    UnifiedVideoItem(
                        id="yt_ok",
                        platform="youtube",
                        title="Valid Short",
                        url="https://youtube.com/shorts/yt_ok",
                        duration=25.0,
                        width=1080,
                        height=1920,
                    ),
                    UnifiedVideoItem(
                        id="yt_wide",
                        platform="youtube",
                        title="Landscape Video",
                        url="https://youtube.com/watch?v=yt_wide",
                        duration=25.0,
                        width=1920,
                        height=1080,
                    ),
                ],
                PlatformStatus(ok=True, count=2, mode="mock"),
            )
        if platform == "douyin":
            return (
                "douyin",
                [
                    UnifiedVideoItem(
                        id="dy_ok",
                        platform="douyin",
                        title="Valid Douyin",
                        url="https://www.douyin.com/video/70001",
                        duration=40.0,
                        width=720,
                        height=1280,
                    ),
                    UnifiedVideoItem(
                        id="dy_long",
                        platform="douyin",
                        title="Too Long Douyin",
                        url="https://www.douyin.com/video/70002",
                        duration=75.0,
                        width=720,
                        height=1280,
                    ),
                ],
                PlatformStatus(ok=True, count=2, mode="mock"),
            )
        if platform == "bilibili":
            return (
                "bilibili",
                [
                    UnifiedVideoItem(
                        id="BV1xx411c7mD",
                        platform="bilibili",
                        title="Valid Bilibili Vertical",
                        url="https://www.bilibili.com/video/BV1xx411c7mD",
                        duration=30.0,
                        width=720,
                        height=1280,
                    ),
                    UnifiedVideoItem(
                        id="BV1xx411c7mE",
                        platform="bilibili",
                        title="Bilibili Landscape",
                        url="https://www.bilibili.com/video/BV1xx411c7mE",
                        duration=30.0,
                        width=1280,
                        height=720,
                    ),
                ],
                PlatformStatus(ok=True, count=2, mode="mock"),
            )
        return (
            "facebook_ads",
            [
                UnifiedVideoItem(
                    id="fb_ok",
                    platform="facebook_ads",
                    title="Valid FB Ad",
                    url="https://fb.com/ads/1",
                    preview_url="https://cdn.fb.com/ad.mp4",
                    duration=15.0,
                    width=720,
                    height=1280,
                )
            ],
            PlatformStatus(ok=True, count=1, mode="mock"),
        )

    monkeypatch.setattr(aggregator, "_run_platform_search", fake_run_platform)
    monkeypatch.setattr(aggregator, "_translate_query_to_zh_cn", lambda q: "迷你榨汁机")

    client = TestClient(app)
    resp = client.post(
        "/api/search",
        json={
            "query": "máy xay sinh tố mini",
            "platforms": ["youtube", "douyin", "bilibili", "facebook_ads"],
            "limit_per_platform": 5,
            "country": "VN",
            "auto_translate_cn": True,
            "allow_bilibili_landscape": False,
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["cn_query_used"] == "迷你榨汁机"
    assert body["total"] == 4
    assert [(x["platform"], x["id"]) for x in body["items"]] == [
        ("youtube", "yt_ok"),
        ("douyin", "dy_ok"),
        ("bilibili", "BV1xx411c7mD"),
        ("facebook_ads", "fb_ok"),
    ]


def test_analyze_image_endpoint(monkeypatch):
    def fake_analyze(image_bytes: bytes, mime_type: str = "image/jpeg"):
        return ImageAnalysisResponse(
            product_name="Bình giữ nhiệt Lock&Lock",
            category="Gia dụng",
            visual_features=["Thép không gỉ", "Nắp bật"],
            search_keywords=["bình giữ nhiệt", "insulated tumbler", "review bình giữ nhiệt"],
            suggested_hashtags=["#binhgiunhiet"],
            recommended_query="bình giữ nhiệt",
        )

    monkeypatch.setattr("app.api.search.analyze_product_image", fake_analyze)

    buf = io.BytesIO()
    Image.new("RGB", (64, 64), color="red").save(buf, format="PNG")
    buf.seek(0)

    client = TestClient(app)
    resp = client.post(
        "/api/search/analyze-image",
        files={"file": ("product.png", buf.getvalue(), "image/png")},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["product_name"] == "Bình giữ nhiệt Lock&Lock"
    assert data["recommended_query"] == "bình giữ nhiệt"
