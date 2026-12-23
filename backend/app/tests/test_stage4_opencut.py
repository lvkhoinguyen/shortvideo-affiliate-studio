from __future__ import annotations

import asyncio
import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import resolve_ffmpeg_path, settings
from app.core.job_store import JobStore
from app.core.media_export import export_standard_mp4, probe_video
from app.main import app
from app.models.opencut import OpenCutHealthResponse
from app.services.stage4_opencut import opencut_bridge


def _make_nonstandard_avi(path: Path, duration: float = 1.5) -> Path:
    ffmpeg = resolve_ffmpeg_path()
    assert ffmpeg
    cmd = [
        ffmpeg,
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"color=c=orange:s=720x1280:d={duration}",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=440:duration={duration}",
        "-c:v",
        "mpeg4",
        "-c:a",
        "mp3",
        str(path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stderr
    return path


def _make_standard_mp4(path: Path, duration: float = 1.5) -> Path:
    raw = path.with_suffix(".raw.avi")
    _make_nonstandard_avi(raw, duration=duration)
    export_standard_mp4(raw, path, verify=True)
    raw.unlink(missing_ok=True)
    return path


def test_prepare_sidecar_reuses_standard_and_transcodes_nonstandard(tmp_path: Path):
    # 1. Standard master.mp4 -> reused without sidecar transcode
    job_std = tmp_path / "job_std"
    job_std.mkdir(parents=True)
    master = _make_standard_mp4(job_std / "master.mp4")

    out_path, meta, created = opencut_bridge.prepare_sidecar_for_opencut(job_std)
    assert out_path == master
    assert created is False
    assert meta.video_codec == "h264"
    assert meta.has_faststart is True

    # 2. Non-standard source (e.g., mpeg4/mp3 AVI saved as source.mp4) -> transcodes sidecar
    job_nonstd = tmp_path / "job_nonstd"
    job_nonstd.mkdir(parents=True)
    _make_nonstandard_avi(job_nonstd / "source.mp4")

    sc_path, sc_meta, sc_created = opencut_bridge.prepare_sidecar_for_opencut(job_nonstd)
    assert sc_created is True
    assert sc_path.name == "opencut_sidecar.mp4"
    assert sc_path.exists()
    assert sc_meta.video_codec == "h264"
    assert sc_meta.audio_codec == "aac"
    assert sc_meta.pix_fmt == "yuv420p"
    assert sc_meta.has_faststart is True


def test_launch_opencut_running_autostart_and_missing(tmp_path: Path, monkeypatch):
    job_dir = tmp_path / "job_launch"
    job_dir.mkdir(parents=True)
    _make_standard_mp4(job_dir / "master.mp4")

    # (a) Already running
    async def fake_health_running(base_url=None, timeout=2.0):
        return OpenCutHealthResponse(
            running=True,
            url="http://localhost:3000",
            health_endpoint="http://localhost:3000/api/health",
            opencut_dir_configured=False,
            opencut_dir_exists=False,
            message="OK",
        )

    monkeypatch.setattr(opencut_bridge, "check_opencut_health", fake_health_running)
    res_running = asyncio.run(opencut_bridge.launch_in_opencut(job_dir))
    assert res_running.ok is True
    assert res_running.running is True
    assert res_running.started_new_process is False
    assert res_running.editor_url is not None
    assert "?importPath=" in res_running.editor_url

    # (b) Offline + configured dir -> auto-start & poll until healthy
    fake_oc_dir = tmp_path / "OpenCut"
    fake_oc_dir.mkdir()
    monkeypatch.setattr(settings, "opencut_dir", str(fake_oc_dir))

    calls = {"n": 0}

    async def fake_health_autostart(base_url=None, timeout=2.0):
        calls["n"] += 1
        is_up = calls["n"] >= 2
        return OpenCutHealthResponse(
            running=is_up,
            url="http://localhost:3000",
            health_endpoint="http://localhost:3000/api/health" if is_up else None,
            opencut_dir_configured=True,
            opencut_dir_exists=True,
            message="auto",
        )

    monkeypatch.setattr(opencut_bridge, "check_opencut_health", fake_health_autostart)
    monkeypatch.setattr(opencut_bridge, "start_opencut_local", lambda d, start_cmd=None: None)

    res_auto = asyncio.run(opencut_bridge.launch_in_opencut(job_dir, auto_start=True, wait_seconds=3.0))
    assert res_auto.ok is True
    assert res_auto.started_new_process is True

    # (c) Offline + unconfigured dir -> clean ok=False guidance without crash
    monkeypatch.setattr(settings, "opencut_dir", "")

    async def fake_health_offline(base_url=None, timeout=2.0):
        return OpenCutHealthResponse(
            running=False,
            url="http://localhost:3000",
            health_endpoint=None,
            opencut_dir_configured=False,
            opencut_dir_exists=False,
            message="OpenCut chưa chạy tại http://localhost:3000.",
        )

    monkeypatch.setattr(opencut_bridge, "check_opencut_health", fake_health_offline)
    res_off = asyncio.run(opencut_bridge.launch_in_opencut(job_dir, auto_start=True))
    assert res_off.ok is False
    assert res_off.running is False
    assert "http://localhost:3000" in res_off.message


def test_stage4_api_finalize_upload_and_path_import(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", str(tmp_path / "data"))

    store = JobStore()
    job = store.create_job(job_id="job_stage4_api")
    job_dir = store.get_job_dir(job.job_id)
    master = _make_standard_mp4(job_dir / "master.mp4")
    job.probe_meta = probe_video(master)
    job.artifacts["master"] = "master.mp4"
    store.save_job(job)

    async def fake_health(base_url=None, timeout=2.0):
        return OpenCutHealthResponse(
            running=False,
            url="http://localhost:3000",
            opencut_dir_configured=False,
            opencut_dir_exists=False,
            message="Offline",
        )

    monkeypatch.setattr(opencut_bridge, "check_opencut_health", fake_health)

    client = TestClient(app)

    # 1. State check
    st1 = client.get(f"/api/opencut/{job.job_id}/state")
    assert st1.status_code == 200
    assert st1.json()["has_master"] is True
    assert st1.json()["active_stage5_input"] == "master.mp4"

    # 2. Finalize directly with master.mp4
    fin = client.post(f"/api/opencut/{job.job_id}/finalize", json={"source": "master"})
    assert fin.status_code == 200, fin.text
    assert fin.json()["stage5_input"] == "master.mp4"
    assert fin.json()["job"]["current_stage"] == "stage4_done"

    # 3. Upload OpenCut export file -> standardizes into opencut_export.mp4 & sets stage5_input
    oc_raw = _make_nonstandard_avi(tmp_path / "oc_export_upload.avi")
    up = client.post(
        f"/api/opencut/{job.job_id}/import-upload",
        files={"file": ("opencut_out.avi", oc_raw.read_bytes(), "video/x-msvideo")},
    )
    assert up.status_code == 200, up.text
    assert up.json()["stage5_input"] == "opencut_export.mp4"
    assert up.json()["probe_meta"]["video_codec"] == "h264"
    assert up.json()["probe_meta"]["audio_codec"] == "aac"
    assert (job_dir / "opencut_export.mp4").exists()

    # 4. Import OpenCut export by local path
    oc_local = _make_standard_mp4(tmp_path / "oc_local.mp4")
    ip = client.post(
        f"/api/opencut/{job.job_id}/import-path",
        json={"file_path": str(oc_local)},
    )
    assert ip.status_code == 200, ip.text
    assert ip.json()["stage5_input"] == "opencut_export.mp4"
