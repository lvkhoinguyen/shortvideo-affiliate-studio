from __future__ import annotations

import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import resolve_ffmpeg_path, settings
from app.main import app
from app.services.stage1_search import aggregator
from app.services.stage1_search.bilibili_provider import (
    _parse_bili_duration,
    _parse_bilibili_view_data,
    extract_bilibili_url,
)
from app.services.stage1_search.douyin_provider import (
    _parse_douyin_aweme,
    extract_douyin_url,
)
from app.services.stage3_masking.box_tracker import RawDetection, stabilize_mask_regions


def _make_landscape_mp4(path: Path, width: int = 1280, height: int = 720, duration: float = 2.0) -> Path:
    ffmpeg = resolve_ffmpeg_path()
    assert ffmpeg
    proc = subprocess.run(
        [
            ffmpeg,
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"color=c=teal:s={width}x{height}:d={duration}",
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


def test_extract_douyin_and_bilibili_urls_from_share_text():
    dy_share = "8.97 复制打开抖音，看看【好物评测】的作品 https://v.douyin.com/iRNB2xyz/ 一起看"
    assert extract_douyin_url(dy_share) == "https://v.douyin.com/iRNB2xyz/"
    assert extract_douyin_url("https://www.douyin.com/video/7355123456789012345") == (
        "https://www.douyin.com/video/7355123456789012345"
    )
    assert extract_douyin_url("bình giữ nhiệt") is None

    bili_share = "快来看这个视频 https://www.bilibili.com/video/BV1xx411c7mD/?spm_id_from=333"
    assert extract_bilibili_url(bili_share) == "https://www.bilibili.com/video/BV1xx411c7mD"
    assert extract_bilibili_url("https://b23.tv/abc123XYZ") == "https://b23.tv/abc123XYZ"
    assert extract_bilibili_url("máy xay mini") is None


def test_parse_douyin_and_bilibili_payloads_and_rotation():
    # Douyin vertical <=60s accepted; horizontal or >60s rejected
    dy_ok = _parse_douyin_aweme({
        "aweme_id": "730001",
        "desc": "保温杯测评",
        "video": {
            "width": 720,
            "height": 1280,
            "duration": 18500,
            "play_addr": {"url_list": ["https://v26.douyinvod.com/demo.mp4"]},
            "cover": {"url_list": ["https://p3.douyinpic.com/cover.jpg"]},
        },
        "author": {"nickname": "好物君", "sec_uid": "MS4w"},
        "statistics": {"play_count": 120000},
    })
    assert dy_ok is not None
    assert dy_ok.platform == "douyin"
    assert dy_ok.duration == 18.5
    assert dy_ok.is_vertical is True

    dy_horiz = _parse_douyin_aweme({
        "aweme_id": "730002",
        "video": {"width": 1920, "height": 1080, "duration": 15000},
    })
    assert dy_horiz is None

    # Bilibili rotation=90 swaps 1920x1080 -> 1080x1920 (vertical!)
    assert _parse_bili_duration("00:42") == 42.0
    bili_rot = _parse_bilibili_view_data({
        "bvid": "BV1rot90",
        "title": "<em>保温杯</em>竖屏开箱",
        "duration": 35,
        "dimension": {"width": 1920, "height": 1080, "rotate": 90},
        "pic": "//i0.hdslb.com/bfs/archive/demo.jpg",
        "owner": {"name": "UP主", "mid": 12345},
        "stat": {"view": 54000},
    })
    assert bili_rot is not None
    assert bili_rot.width == 1080 and bili_rot.height == 1920
    assert bili_rot.is_vertical is True
    assert bili_rot.will_auto_crop_9_16 is False
    assert bili_rot.thumbnail == "https://i0.hdslb.com/bfs/archive/demo.jpg"
    assert bili_rot.title == "保温杯竖屏开箱"

    # Bilibili landscape rejected by default, accepted when allow_landscape=True
    bili_land_payload = {
        "bvid": "BV1land169",
        "title": "16:9 横屏测评",
        "duration": 25,
        "dimension": {"width": 1280, "height": 720, "rotate": 0},
        "owner": {"name": "TechUP"},
        "stat": {"view": 9000},
    }
    assert _parse_bilibili_view_data(bili_land_payload, allow_landscape=False) is None
    bili_land = _parse_bilibili_view_data(bili_land_payload, allow_landscape=True)
    assert bili_land is not None
    assert bili_land.is_vertical is False
    assert bili_land.will_auto_crop_9_16 is True


def test_bilibili_landscape_auto_crop_to_9_16_on_select(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", str(tmp_path / "data"))

    async def fake_download_bili(item, dest_dir: Path) -> Path:
        return _make_landscape_mp4(dest_dir / "raw_bili.mp4", width=1280, height=720, duration=2.0)

    monkeypatch.setattr(aggregator, "_download_raw_for_item", fake_download_bili)

    client = TestClient(app)
    resp = client.post(
        "/api/search/select",
        json={
            "auto_crop_to_9_16": True,
            "item": {
                "id": "BV1landCrop",
                "platform": "bilibili",
                "title": "Bilibili Landscape Clip",
                "url": "https://www.bilibili.com/video/BV1landCrop",
                "duration": 2.0,
                "width": 1280,
                "height": 720,
                "is_vertical": False,
                "will_auto_crop_9_16": True,
            },
        },
    )
    assert resp.status_code == 200, resp.text
    meta = resp.json()["probe_meta"]
    assert meta["height"] > meta["width"]
    assert meta["width"] == 404
    assert meta["height"] == 720
    assert meta["video_codec"] == "h264"
    assert meta["audio_codec"] == "aac"
    assert meta["pix_fmt"] == "yuv420p"
    assert meta["has_faststart"] is True


def test_auto_translate_cn_and_cjk_watermarks():
    # Should skip URLs and already-Chinese queries
    assert aggregator._translate_query_to_zh_cn("https://v.douyin.com/abc") is None
    assert aggregator._translate_query_to_zh_cn("保温杯推荐") is None

    # Stage 3 watermark classifier handles Douyin & Bilibili CJK tags
    dets = [
        RawDetection(timestamp=0.0, x=40, y=500, w=200, h=40, text="抖音号: 12345", score=0.92),
        RawDetection(timestamp=0.0, x=40, y=560, w=220, h=40, text="哔哩哔哩 bilibili", score=0.90),
    ]
    regions = stabilize_mask_regions(dets, width=720, height=1280, duration=5.0)
    assert len(regions) >= 1
    assert all(r.kind == "watermark" for r in regions)


def test_douyin_download_falls_back_to_preview_url(tmp_path: Path, monkeypatch):
    from app.services.stage1_search import douyin_provider

    monkeypatch.setattr(settings, "douyin_cookie", "ttwid=abc")

    class FailingYDL:
        def __init__(self, opts):
            self.opts = opts

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def extract_info(self, url, download=True):
            raise RuntimeError("403 blocked")

    captured: dict = {}
    payload = b"\x00\x00\x00\x18ftypmp42" + b"0" * 5000

    class DummyStreamResp:
        status_code = 200
        headers = {"content-type": "video/mp4"}

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def iter_bytes(self, chunk_size=1024):
            yield payload

    class DummyClient:
        def __init__(self, **kwargs):
            captured["headers"] = kwargs.get("headers", {})

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def stream(self, method, url):
            captured["method"] = method
            captured["url"] = url
            return DummyStreamResp()

    monkeypatch.setattr(douyin_provider.yt_dlp, "YoutubeDL", FailingYDL)
    monkeypatch.setattr(douyin_provider.httpx, "Client", DummyClient)

    out = douyin_provider.download_douyin_video(
        "https://www.douyin.com/video/730001",
        tmp_path,
        preview_url="https://v26.douyinvod.com/direct.mp4",
    )
    assert out.name == "raw_dy_direct.mp4"
    assert out.exists()
    assert out.read_bytes() == payload
    assert captured["url"] == "https://v26.douyinvod.com/direct.mp4"
    assert captured["headers"]["Referer"] == "https://www.douyin.com/"
    assert captured["headers"]["Cookie"] == "ttwid=abc"


def test_upload_local_video_endpoint_vertical_and_landscape_crop(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", str(tmp_path / "data"))
    client = TestClient(app)

    vert_path = _make_landscape_mp4(tmp_path / "vert.mp4", width=360, height=640, duration=2.0)
    resp_vert = client.post(
        "/api/search/upload-video",
        files={"file": ("douyin_clip.mp4", vert_path.read_bytes(), "video/mp4")},
        data={"auto_crop_to_9_16": "true"},
    )
    assert resp_vert.status_code == 200, resp_vert.text
    body_vert = resp_vert.json()
    assert body_vert["job"]["source_item"]["platform"] == "local"
    assert body_vert["job"]["source_item"]["title"] == "douyin_clip"
    assert body_vert["probe_meta"]["is_vertical_9_16"] is True
    assert body_vert["probe_meta"]["has_faststart"] is True

    land_path = _make_landscape_mp4(tmp_path / "land.mp4", width=640, height=360, duration=2.0)
    resp_crop = client.post(
        "/api/search/upload-video",
        files={"file": ("land_clip.mp4", land_path.read_bytes(), "video/mp4")},
        data={"auto_crop_to_9_16": "true"},
    )
    assert resp_crop.status_code == 200, resp_crop.text
    meta_crop = resp_crop.json()["probe_meta"]
    assert meta_crop["height"] > meta_crop["width"]
    assert meta_crop["height"] == 360

    resp_nocrop = client.post(
        "/api/search/upload-video",
        files={"file": ("land_clip.mp4", land_path.read_bytes(), "video/mp4")},
        data={"auto_crop_to_9_16": "false"},
    )
    assert resp_nocrop.status_code == 422
