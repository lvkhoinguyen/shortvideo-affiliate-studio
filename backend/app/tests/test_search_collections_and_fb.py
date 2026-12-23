from __future__ import annotations

import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import resolve_ffmpeg_path, settings
from app.main import app
from app.models.search import PlatformStatus, UnifiedVideoItem
from app.services.stage1_search import aggregator
from app.services.stage1_search.fb_ads_provider import (
    build_fb_ads_library_url,
    extract_fb_ads_url,
)
from app.services.stage1_search.filters import normalize_and_filter_items


def _create_mp4(path: Path, width: int, height: int, duration: float = 2.0) -> Path:
    ffmpeg = resolve_ffmpeg_path()
    assert ffmpeg
    proc = subprocess.run(
        [
            ffmpeg,
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"color=c=blue:s={width}x{height}:d={duration}",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:duration={duration}",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            str(path),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    return path


def test_fb_ads_url_extract_and_build():
    raw_url = (
        "https://www.facebook.com/ads/library/?active_status=active"
        "&ad_type=political_and_issue_ads&country=ALL&is_targeted_country=false"
        "&media_type=all&sort_data[mode]=total_impressions&sort_data[direction]=desc"
    )
    assert extract_fb_ads_url(f"  {raw_url}  ") == raw_url
    assert extract_fb_ads_url("skincare serum") is None

    # Direct URL is preserved verbatim
    assert build_fb_ads_library_url(raw_url, country="VN") == raw_url

    # Query + political + impressions sort builds the expected URL
    built = build_fb_ads_library_url(
        "",
        country="ALL",
        ad_type="political_and_issue_ads",
        sort_by="total_impressions",
    )
    assert "ad_type=political_and_issue_ads" in built
    assert "country=ALL" in built
    assert "media_type=video" in built
    assert "sort_data[mode]=total_impressions" in built
    assert "sort_data[direction]=desc" in built
    assert "&q=" not in built

    built_kw = build_fb_ads_library_url("máy rửa mặt", country="VN", ad_type="all", sort_by="relevance")
    assert "ad_type=all" in built_kw
    assert "country=VN" in built_kw
    assert "q=m%C3%A1y" in built_kw


def test_normalize_and_filter_items_fb_ads_landscape():
    square_fb = UnifiedVideoItem(
        id="fb_sq",
        platform="facebook_ads",
        title="Square FB Ad",
        url="https://cdn.example.com/sq.mp4",
        duration=20.0,
        width=1080,
        height=1080,
    )
    wide_fb = UnifiedVideoItem(
        id="fb_wide",
        platform="facebook_ads",
        title="Wide FB Ad",
        url="https://cdn.example.com/wide.mp4",
        duration=25.0,
        width=1280,
        height=720,
    )
    vert_fb = UnifiedVideoItem(
        id="fb_vert",
        platform="facebook_ads",
        title="Vertical FB Ad",
        url="https://cdn.example.com/vert.mp4",
        duration=15.0,
        width=720,
        height=1280,
    )

    strict_only = normalize_and_filter_items([square_fb, wide_fb, vert_fb], allow_fb_ads_landscape=False)
    assert [x.id for x in strict_only] == ["fb_vert"]
    assert strict_only[0].is_vertical is True
    assert strict_only[0].will_auto_crop_9_16 is False

    with_crop = normalize_and_filter_items([square_fb, wide_fb, vert_fb], allow_fb_ads_landscape=True)
    assert [x.id for x in with_crop] == ["fb_sq", "fb_wide", "fb_vert"]
    assert with_crop[0].is_vertical is False
    assert with_crop[0].will_auto_crop_9_16 is True
    assert with_crop[1].will_auto_crop_9_16 is True
    assert with_crop[2].is_vertical is True
    assert with_crop[2].will_auto_crop_9_16 is False


def test_search_collection_lifecycle_and_fb_select(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", str(tmp_path / "data"))

    call_counter = {"n": 0}

    async def fake_run_platform(
        platform,
        query,
        limit,
        country,
        *,
        allow_bilibili_landscape=False,
        allow_fb_ads_landscape=False,
        fb_ad_type="all",
        fb_sort_by="relevance",
    ):
        call_counter["n"] += 1
        if platform == "youtube":
            if call_counter["n"] <= 2:
                return (
                    "youtube",
                    [
                        UnifiedVideoItem(
                            id="yt_1",
                            platform="youtube",
                            title="Serum Review #1",
                            url="https://youtube.com/shorts/yt_1",
                            channel="BeautyLab",
                            duration=22.0,
                            width=1080,
                            height=1920,
                            views=15000,
                        )
                    ],
                    PlatformStatus(ok=True, count=1, mode="shorts_html"),
                )
            return (
                "youtube",
                [
                    UnifiedVideoItem(
                        id="yt_1",
                        platform="youtube",
                        title="Serum Review #1",
                        url="https://youtube.com/shorts/yt_1",
                        channel="BeautyLab",
                        duration=22.0,
                        width=1080,
                        height=1920,
                        views=15000,
                    ),
                    UnifiedVideoItem(
                        id="yt_2",
                        platform="youtube",
                        title="Serum Review #2",
                        url="https://youtube.com/shorts/yt_2",
                        channel="GlowVN",
                        duration=30.0,
                        width=1080,
                        height=1920,
                        views=32000,
                    ),
                ],
                PlatformStatus(ok=True, count=2, mode="shorts_html"),
            )
        if platform == "facebook_ads":
            return (
                "facebook_ads",
                [
                    UnifiedVideoItem(
                        id="fb_sq_1",
                        platform="facebook_ads",
                        title="FB Skincare Square Ad",
                        url="https://cdn.example.com/fb_sq_1.mp4",
                        preview_url="https://cdn.example.com/fb_sq_1.mp4",
                        channel="Skincare Brand",
                        duration=18.0,
                        width=1080,
                        height=1080,
                    )
                ],
                PlatformStatus(ok=True, count=1, mode="playwright_fallback"),
            )
        return platform, [], PlatformStatus(ok=True, count=0, mode="mock")

    monkeypatch.setattr(aggregator, "_run_platform_search", fake_run_platform)
    monkeypatch.setattr(aggregator, "_translate_query_to_zh_cn", lambda q: "精华液")
    monkeypatch.setattr(aggregator, "_translate_query", lambda q, tl: "skincare serum")

    client = TestClient(app)

    # 1. Empty query rejected when not political FB Ads
    bad = client.post(
        "/api/search",
        json={"query": "   ", "platforms": ["youtube"], "fb_ad_type": "all"},
    )
    assert bad.status_code == 400

    # 2. Search & persist collection
    r1 = client.post(
        "/api/search",
        json={
            "query": "skincare serum",
            "platforms": ["youtube", "facebook_ads"],
            "limit_per_platform": 20,
            "country": "VN",
            "allow_fb_ads_landscape": True,
            "save_collection": True,
            "collection_topic": "Skincare Batch",
        },
    )
    assert r1.status_code == 200, r1.text
    b1 = r1.json()
    cid = b1["collection_id"]
    assert cid
    assert len(b1["collection"]["items"]) == 2

    # 3. Append more to same collection -> deduplicates yt_1 and fb_sq_1, adds yt_2
    r2 = client.post(
        "/api/search",
        json={
            "query": "skincare serum",
            "platforms": ["youtube", "facebook_ads"],
            "limit_per_platform": 20,
            "country": "VN",
            "allow_fb_ads_landscape": True,
            "save_collection": True,
            "collection_id": cid,
        },
    )
    assert r2.status_code == 200, r2.text
    b2 = r2.json()
    assert b2["collection_id"] == cid
    assert len(b2["collection"]["items"]) == 3

    # 4. List collections
    listed = client.get("/api/search/collections").json()
    assert len(listed) == 1
    assert listed[0]["collection_id"] == cid
    assert listed[0]["topic"] == "Skincare Batch"
    assert listed[0]["total_count"] == 3
    assert listed[0]["pending_count"] == 3

    # 5. Update item review_status & note
    u1 = client.patch(
        f"/api/search/collections/{cid}/items/youtube/yt_1",
        json={"review_status": "approved", "note": "Hook tot"},
    )
    assert u1.status_code == 200
    assert u1.json()["review_status"] == "approved"
    assert u1.json()["note"] == "Hook tot"

    u2 = client.patch(
        f"/api/search/collections/{cid}/items/youtube/yt_2",
        json={"review_status": "rejected"},
    )
    assert u2.status_code == 200

    # 6. Export CSV filtered by approved
    csv_resp = client.get(f"/api/search/collections/{cid}/export?format=csv&status=approved")
    assert csv_resp.status_code == 200
    csv_text = csv_resp.content.decode("utf-8-sig")
    assert "yt_1" in csv_text
    assert "Hook tot" in csv_text
    assert "yt_2" not in csv_text

    # 7. Select FB Ads square item with collection_id -> auto-cropped to 9:16 and marked approved + job_id
    async def fake_download_fb(item, dest_dir: Path) -> Path:
        return _create_mp4(dest_dir / "raw_fb.mp4", 1080, 1080, 2.0)

    monkeypatch.setattr(aggregator, "_download_raw_for_item", fake_download_fb)
    fb_item = next(e["item"] for e in b2["collection"]["items"] if e["item"]["id"] == "fb_sq_1")
    sel = client.post(
        "/api/search/select",
        json={
            "item": fb_item,
            "auto_crop_to_9_16": True,
            "collection_id": cid,
        },
    )
    assert sel.status_code == 200, sel.text
    sel_body = sel.json()
    assert sel_body["probe_meta"]["height"] > sel_body["probe_meta"]["width"]

    col_after = client.get(f"/api/search/collections/{cid}").json()
    fb_entry = next(e for e in col_after["items"] if e["item"]["id"] == "fb_sq_1")
    assert fb_entry["review_status"] == "approved"
    assert fb_entry["job_id"] == sel_body["job_id"]

    # 8. Remove rejected items
    cleaned = client.patch(
        f"/api/search/collections/{cid}",
        json={"remove_rejected": True},
    )
    assert cleaned.status_code == 200
    assert [e["item"]["id"] for e in cleaned.json()["items"]] == ["yt_1", "fb_sq_1"]

    # 9. Empty query allowed when political_and_issue_ads + facebook_ads
    top_fb = client.post(
        "/api/search",
        json={
            "query": "",
            "platforms": ["facebook_ads"],
            "fb_ad_type": "political_and_issue_ads",
            "fb_sort_by": "total_impressions",
            "country": "ALL",
            "allow_fb_ads_landscape": True,
            "save_collection": True,
        },
    )
    assert top_fb.status_code == 200, top_fb.text
    top_cid = top_fb.json()["collection_id"]
    assert top_fb.json()["collection"]["topic"] == "Top Facebook Ads"

    # 10. Delete collections
    assert client.delete(f"/api/search/collections/{cid}").status_code == 200
    assert client.delete(f"/api/search/collections/{top_cid}").status_code == 200
    assert client.get(f"/api/search/collections/{cid}").status_code == 404
