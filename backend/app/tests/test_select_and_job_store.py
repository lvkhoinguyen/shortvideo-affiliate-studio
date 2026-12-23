from __future__ import annotations

import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import resolve_ffmpeg_path, settings
from app.main import app
from app.services.stage1_search import aggregator


def _create_mp4(path: Path, width: int, height: int, duration: float = 2.0) -> Path:
    ffmpeg = resolve_ffmpeg_path()
    assert ffmpeg
    cmd = [
        ffmpeg,
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"color=c=green:s={width}x{height}:d={duration}",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=520:duration={duration}",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        str(path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stderr
    return path


def test_select_video_creates_job_and_streams_range(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", str(tmp_path / "data"))

    async def fake_download(item, dest_dir: Path) -> Path:
        return _create_mp4(dest_dir / "dl.mp4", 720, 1280, 2.0)

    monkeypatch.setattr(aggregator, "_download_raw_for_item", fake_download)

    client = TestClient(app)
    payload = {
        "item": {
            "id": "yt_demo_1",
            "platform": "youtube",
            "title": "Demo Vertical Short",
            "url": "https://www.youtube.com/shorts/yt_demo_1",
            "duration": 2.0,
            "width": 720,
            "height": 1280,
        }
    }
    resp = client.post("/api/search/select", json=payload)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    job_id = body["job_id"]
    assert body["probe_meta"]["width"] == 720
    assert body["probe_meta"]["height"] == 1280
    assert body["probe_meta"]["video_codec"] == "h264"
    assert body["probe_meta"]["audio_codec"] == "aac"
    assert body["probe_meta"]["has_faststart"] is True

    job_dir = tmp_path / "data" / "jobs" / job_id
    assert (job_dir / "source.mp4").exists()
    assert (job_dir / "source_probe.json").exists()
    assert (job_dir / "job.json").exists()

    # Verify HTTP 206 Range streaming
    stream_resp = client.get(
        f"/api/jobs/{job_id}/media/source.mp4",
        headers={"Range": "bytes=0-1023"},
    )
    assert stream_resp.status_code == 206
    assert "Content-Range" in stream_resp.headers
    assert len(stream_resp.content) == 1024


def test_select_video_rejects_horizontal_and_cleans_up(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", str(tmp_path / "data"))

    async def fake_download_horiz(item, dest_dir: Path) -> Path:
        return _create_mp4(dest_dir / "dl_horiz.mp4", 1280, 720, 2.0)

    monkeypatch.setattr(aggregator, "_download_raw_for_item", fake_download_horiz)

    client = TestClient(app)
    payload = {
        "item": {
            "id": "bad_horiz",
            "platform": "douyin",
            "title": "Horizontal Fake",
            "url": "https://www.douyin.com/video/7000999",
            "duration": 2.0,
            "width": 720,
            "height": 1280,
        }
    }
    resp = client.post("/api/search/select", json=payload)
    assert resp.status_code == 422
    jobs_dir = tmp_path / "data" / "jobs"
    remaining = list(jobs_dir.iterdir()) if jobs_dir.exists() else []
    assert remaining == []
