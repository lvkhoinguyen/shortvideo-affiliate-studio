from __future__ import annotations

import io
import subprocess
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import resolve_ffmpeg_path, settings
from app.core.job_store import JobStore
from app.core.media_export import probe_video
from app.main import app
from app.models.variants import SceneShot
from app.services.stage2_dubbing import tts_sync
from app.services.stage5_variants.scene_detector import (
    _assign_transcript_snippets,
    _merge_short_scenes,
    detect_video_scenes,
)
from app.services.stage5_variants.storyboard_planner import _sanitize_plans, plan_logical_variants
from app.services.stage5_variants.variant_builder import build_variant_videos


def _create_multi_scene_vertical_mp4(path: Path) -> Path:
    """Create a 4.5s 720x1280 MP4 with 3 sharply distinct scenes (red, green, blue)."""
    ffmpeg = resolve_ffmpeg_path()
    assert ffmpeg
    cmd = [
        ffmpeg,
        "-y",
        "-f",
        "lavfi",
        "-i",
        "color=c=red:s=720x1280:d=1.5",
        "-f",
        "lavfi",
        "-i",
        "color=c=green:s=720x1280:d=1.5",
        "-f",
        "lavfi",
        "-i",
        "color=c=blue:s=720x1280:d=1.5",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=440:duration=4.5",
        "-filter_complex",
        "[0:v][1:v][2:v]concat=n=3:v=1:a=0[v]",
        "-map",
        "[v]",
        "-map",
        "3:a",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-movflags",
        "+faststart",
        str(path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stderr
    return path


def _make_fake_mp3(duration: float = 0.9) -> bytes:
    ffmpeg = resolve_ffmpeg_path()
    assert ffmpeg
    proc = subprocess.run(
        [
            ffmpeg,
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=360:duration={duration}",
            "-c:a",
            "libmp3lame",
            "-b:a",
            "96k",
            "-f",
            "mp3",
            "pipe:1",
        ],
        capture_output=True,
        check=False,
    )
    assert proc.returncode == 0
    return proc.stdout


def test_pyscenedetect_splits_multi_scene_video_and_caches(tmp_path: Path):
    store = JobStore(jobs_root=tmp_path / "jobs")
    job = store.create_job(job_id="job_scene_test")
    job_dir = store.get_job_dir(job.job_id)
    _create_multi_scene_vertical_mp4(job_dir / "master.mp4")

    res1 = detect_video_scenes(job, job_dir, force_redetect=False, threshold=20.0)
    assert res1.cached is False
    assert len(res1.scenes) >= 3
    assert (job_dir / "scenes.json").exists()

    res2 = detect_video_scenes(job, job_dir, force_redetect=False)
    assert res2.cached is True
    assert len(res2.scenes) == len(res1.scenes)


def test_storyboard_planner_reorders_and_rewrites_coherently(monkeypatch):
    monkeypatch.setattr(settings, "gemini_api_key", "")
    monkeypatch.setattr(settings, "groq_api_key", "")
    monkeypatch.setattr(settings, "ollama_model", "")

    scenes = [
        SceneShot(scene_id=0, start=0.0, end=1.5, duration=1.5, role_hint="hook", transcript_snippet="Mở đầu sản phẩm"),
        SceneShot(scene_id=1, start=1.5, end=3.0, duration=1.5, role_hint="body", transcript_snippet="Chất liệu bền đẹp"),
        SceneShot(scene_id=2, start=3.0, end=4.5, duration=1.5, role_hint="cta", transcript_snippet="Mua ngay hôm nay"),
    ]
    plans, engine = plan_logical_variants(scenes, count=3, target_language="vi", original_title="Bình giữ nhiệt")
    assert engine == "heuristic_fallback"
    assert len(plans) == 3

    for p in plans:
        assert p.scene_order != [0, 1, 2]
        assert sorted(p.scene_order) == [0, 1, 2]
        assert [seg.scene_id for seg in p.script_segments] == p.scene_order
        assert all(seg.text.strip() for seg in p.script_segments)

    # Also test sanitizer handles LLM output missing a scene or returning identity order
    sanitized = _sanitize_plans(
        [{"strategy": "LLM Hook", "scene_order": [0, 1, 2], "script_segments": [{"scene_id": 2, "role": "hook", "text": "Câu hook mới"}]}],
        scenes,
        count=1,
        target_language="vi",
        engine="gemini",
    )
    assert sanitized[0].scene_order != [0, 1, 2]
    assert sorted(sanitized[0].scene_order) == [0, 1, 2]


def test_stage5_api_generate_variants_and_batch_zip_download(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", str(tmp_path / "data"))
    monkeypatch.setattr(settings, "gemini_api_key", "")
    monkeypatch.setattr(settings, "groq_api_key", "")

    store = JobStore()
    job = store.create_job(job_id="job_stage5_api", source_item={"title": "Bình giữ nhiệt mini"})
    job_dir = store.get_job_dir(job.job_id)
    master = _create_multi_scene_vertical_mp4(job_dir / "master.mp4")
    job.probe_meta = probe_video(master)
    job.artifacts["master"] = "master.mp4"
    job.artifacts["stage5_input"] = "master.mp4"
    store.save_job(job)

    async def fake_synth(voice_id: str, text: str, rate: str = "+0%", pitch: str = "+0Hz") -> bytes:
        return _make_fake_mp3(0.9)

    monkeypatch.setattr(tts_sync, "synthesize_voice_sample", fake_synth)

    client = TestClient(app)

    # 1. Detect scenes
    d1 = client.post(f"/api/variants/{job.job_id}/detect-scenes", json={"threshold": 20.0})
    assert d1.status_code == 200, d1.text
    assert len(d1.json()["scenes"]) >= 3

    # 2. Generate 2 variants with subtle visual variations
    g1 = client.post(
        f"/api/variants/{job.job_id}/generate",
        json={
            "count": 2,
            "target_language": "vi",
            "voice_id": "vi-VN-HoaiMyNeural",
            "keep_bgm": False,
            "enable_visual_variations": True,
            "append": False,
        },
    )
    assert g1.status_code == 200, g1.text
    body = g1.json()
    assert body["scenes_cached"] is True
    assert body["generated_count"] == 2
    variants = body["variants"]
    assert len(variants) == 2

    for v in variants:
        meta = v["probe_meta"]
        assert meta["width"] == 720
        assert meta["height"] == 1280
        assert meta["video_codec"] == "h264"
        assert meta["audio_codec"] == "aac"
        assert meta["pix_fmt"] == "yuv420p"
        assert meta["has_faststart"] is True
        assert (job_dir / "variants" / v["filename"]).exists()

    # 3. Single download
    dl1 = client.post(
        f"/api/variants/{job.job_id}/download-batch",
        json={"variant_ids": [variants[0]["variant_id"]], "as_zip": False},
    )
    assert dl1.status_code == 200
    assert dl1.headers["content-type"] == "video/mp4"
    assert len(dl1.content) > 1000

    # 4. Batch ZIP download of 2 variants
    dl_zip = client.post(
        f"/api/variants/{job.job_id}/download-batch",
        json={"variant_ids": [variants[0]["variant_id"], variants[1]["variant_id"]], "as_zip": True},
    )
    assert dl_zip.status_code == 200
    assert dl_zip.headers["content-type"] == "application/zip"
    with zipfile.ZipFile(io.BytesIO(dl_zip.content), "r") as zf:
        names = zf.namelist()
        assert f"{job.job_id}_variant_01.mp4" in names
        assert f"{job.job_id}_variant_02.mp4" in names
        assert "scripts_summary.json" in names

    # 5. State check
    st = client.get(f"/api/variants/{job.job_id}/state")
    assert st.status_code == 200
    assert len(st.json()["variants"]) == 2


def test_scene_detector_merges_micro_scenes_and_deduplicates_transcripts():
    # 20 micro-cuts across 18.9s should be merged down to <= 8 coherent shots
    step = 18.9 / 20.0
    micro_bounds = [(round(i * step, 3), round((i + 1) * step, 3)) for i in range(20)]
    merged = _merge_short_scenes(micro_bounds, duration=18.9)
    assert 3 <= len(merged) <= 8
    assert all((e - s) >= 1.5 for s, e in merged)

    # A 4.5s 3-scene video must stay 3 scenes
    three_bounds = [(0.0, 1.5), (1.5, 3.0), (3.0, 4.5)]
    assert _merge_short_scenes(three_bounds, duration=4.5) == three_bounds

    # A 6s transcript line overlapping 4 scenes should only be assigned to the single scene with max overlap
    lines = [(0.0, 6.0, "Quy trình chăm sóc da buổi sáng #skincare #shorts")]
    snippets = _assign_transcript_snippets(lines, merged)
    non_empty = [s for s in snippets if s]
    assert len(non_empty) == 1
    assert "#" not in non_empty[0]


def test_heuristic_planner_strips_hashtags_and_avoids_duplicate_lines(monkeypatch):
    monkeypatch.setattr(settings, "gemini_api_key", "")
    monkeypatch.setattr(settings, "groq_api_key", "")
    monkeypatch.setattr(settings, "ollama_model", "")

    scenes = [
        SceneShot(scene_id=0, start=0.0, end=2.2, duration=2.2, role_hint="hook", transcript_snippet="Chăm sóc da sạch sâu #skincare"),
        SceneShot(scene_id=1, start=2.2, end=4.4, duration=2.2, role_hint="body", transcript_snippet=""),
        SceneShot(scene_id=2, start=4.4, end=6.6, duration=2.2, role_hint="body", transcript_snippet=""),
        SceneShot(scene_id=3, start=6.6, end=8.8, duration=2.2, role_hint="body", transcript_snippet="Chăm sóc da sạch sâu #skincare"),
        SceneShot(scene_id=4, start=8.8, end=11.0, duration=2.2, role_hint="body", transcript_snippet=""),
        SceneShot(scene_id=5, start=11.0, end=12.0, duration=1.0, role_hint="body", transcript_snippet=""),
        SceneShot(scene_id=6, start=12.0, end=14.5, duration=2.5, role_hint="body", transcript_snippet=""),
        SceneShot(scene_id=7, start=14.5, end=17.0, duration=2.5, role_hint="cta", transcript_snippet=""),
    ]
    plans, engine = plan_logical_variants(
        scenes,
        count=3,
        target_language="vi",
        original_title="ASMR skincare routine✨#asmr #asmrskincare #shorts",
    )
    assert engine == "heuristic_fallback"
    assert len(plans) == 3

    for p in plans:
        texts = [seg.text for seg in p.script_segments]
        assert all("#" not in t for t in texts)
        assert all(len(t.split()) <= 16 for t in texts)
        body_texts = [seg.text for seg in p.script_segments if seg.role == "body"]
        assert len(set(body_texts)) >= 4


def test_variant_builder_enforces_short_duration_and_caps_freeze_frames(tmp_path: Path, monkeypatch):
    import asyncio

    monkeypatch.setattr(settings, "data_dir", str(tmp_path / "data"))
    monkeypatch.setattr(settings, "gemini_api_key", "")
    monkeypatch.setattr(settings, "groq_api_key", "")

    store = JobStore()
    job = store.create_job(job_id="job_stage5_cap", source_item={"title": "Test cap"})
    job_dir = store.get_job_dir(job.job_id)
    master = _create_multi_scene_vertical_mp4(job_dir / "master.mp4")

    # Simulate 6 short scenes (0.75s each) over a 4.5s source video with long 4.5s TTS per scene
    scenes = [
        SceneShot(
            scene_id=i,
            start=round(i * 0.75, 3),
            end=round((i + 1) * 0.75, 3),
            duration=0.75,
            role_hint="hook" if i == 0 else ("cta" if i == 5 else "body"),
            transcript_snippet=f"Cảnh {i}",
        )
        for i in range(6)
    ]
    plans, _ = plan_logical_variants(scenes, count=1, target_language="vi", original_title="Bình giữ nhiệt")

    async def fake_long_synth(voice_id: str, text: str, rate: str = "+0%", pitch: str = "+0Hz") -> bytes:
        return _make_fake_mp3(4.5)

    monkeypatch.setattr(tts_sync, "synthesize_voice_sample", fake_long_synth)

    variants = asyncio.run(
        build_variant_videos(
            job=job,
            job_dir=job_dir,
            source_video=master,
            scenes=scenes,
            plans=plans,
            target_language="vi",
            voice_id="vi-VN-HoaiMyNeural",
            keep_bgm=False,
            enable_visual_variations=True,
            append=False,
        )
    )
    assert len(variants) == 1
    meta = variants[0].probe_meta
    assert meta.is_short is True
    assert meta.duration <= 12.0
    assert meta.video_codec == "h264"
    assert meta.audio_codec == "aac"
    assert meta.pix_fmt == "yuv420p"
    assert meta.width == 720 and meta.height == 1280
