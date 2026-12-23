from __future__ import annotations

import base64
import io
import json
import subprocess
import zipfile
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from app.config import resolve_ffmpeg_path, resolve_ffprobe_path
from app.core.job_store import JobRecord, JobStore
from app.core.media_export import export_standard_mp4, probe_video
from app.main import app
from app.models.masking import MaskRegion, SubtitleBurnConfig
from app.models.variants import SceneShot, VariantItem, VariantScriptSegment
from app.services.stage1_search.aggregator import extract_search_query_from_brief
from app.services.stage2_dubbing.elevenlabs_tts import (
    alignment_to_word_timestamps,
    invalidate_elevenlabs_voice_cache,
    is_elevenlabs_voice,
    list_elevenlabs_voice_options,
    parse_rate_to_elevenlabs_speed,
    synthesize_elevenlabs_mp3,
    synthesize_elevenlabs_with_timestamps,
)
from app.services.stage2_dubbing.tts_sync import synthesize_voice_sample
from app.services.stage3_masking.subtitle_burner import generate_ass_subtitles
from app.services.stage3_masking.video_inpaint import inpaint_video_regions
from app.services.stage3_masking.video_masker import render_masked_master_ex
from app.services.stage5_variants.storyboard_planner import _heuristic_plans
from app.services.stage5_variants.tiktok_kit import build_tiktok_publish_kit, evaluate_originality_score


def _make_synthetic_mp4(path: Path, *, with_meta: bool = False, duration: float = 2.0) -> Path:
    ffmpeg = resolve_ffmpeg_path()
    assert ffmpeg
    cmd = [
        ffmpeg,
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"color=c=0x2e7d32:s=360x640:d={duration}:r=15",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=440:duration={duration}",
        "-vf",
        "drawbox=x=280:y=560:w=60:h=40:color=white:t=fill",
    ]
    if with_meta:
        cmd.extend(["-metadata", "title=SOURCE_OLD_TITLE", "-metadata", "comment=SOURCE_TAG"])
    cmd.extend(
        [
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-shortest",
            str(path),
        ]
    )
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=60)
    assert proc.returncode == 0, proc.stderr[-300:]
    return path


def test_elevenlabs_helpers_and_alignment():
    assert is_elevenlabs_voice("elevenlabs:abc123")
    assert not is_elevenlabs_voice("vieneu:Ngọc Huyền")
    assert parse_rate_to_elevenlabs_speed("+15%") == 1.15
    assert parse_rate_to_elevenlabs_speed("-50%") == 0.7
    assert parse_rate_to_elevenlabs_speed("+50%") == 1.2

    words = alignment_to_word_timestamps(
        {
            "characters": list("Xin chào"),
            "character_start_times_seconds": [0.0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7],
            "character_end_times_seconds": [0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.85],
        }
    )
    assert words == [
        {"word": "Xin", "start": 0.0, "end": 0.3},
        {"word": "chào", "start": 0.4, "end": 0.85},
    ]


@pytest.mark.asyncio
async def test_elevenlabs_voice_catalog_and_tts_routing():
    invalidate_elevenlabs_voice_cache()
    with patch("app.services.stage2_dubbing.elevenlabs_tts.settings.elevenlabs_api_key", ""):
        assert list_elevenlabs_voice_options() == []

    fake_voices_resp = MagicMock(status_code=200)
    fake_voices_resp.json.return_value = {
        "voices": [
            {"voice_id": "v1", "name": "Rachel", "labels": {"gender": "female", "accent": "american"}}
        ]
    }
    invalidate_elevenlabs_voice_cache()
    with patch("app.services.stage2_dubbing.elevenlabs_tts.settings.elevenlabs_api_key", "sk_test"):
        with patch("app.services.stage2_dubbing.elevenlabs_tts.httpx.get", return_value=fake_voices_resp):
            opts = list_elevenlabs_voice_options()
    assert any(o.short_name == "elevenlabs:v1" and o.language_code == "vi" and o.provider == "elevenlabs" for o in opts)

    fake_mp3_resp = MagicMock(status_code=200, content=b"ID3FAKEAUDIO")
    fake_ts_resp = MagicMock(status_code=200)
    fake_ts_resp.json.return_value = {
        "audio_base64": base64.b64encode(b"ID3TSAUDIO").decode("ascii"),
        "alignment": {
            "characters": list("Rau sạch"),
            "character_start_times_seconds": [0.0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7],
            "character_end_times_seconds": [0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.9],
        },
    }

    fake_client = AsyncMock()
    fake_client.post = AsyncMock(side_effect=[fake_mp3_resp, fake_ts_resp, fake_mp3_resp])
    fake_client.__aenter__ = AsyncMock(return_value=fake_client)
    fake_client.__aexit__ = AsyncMock(return_value=None)

    with patch("app.services.stage2_dubbing.elevenlabs_tts.settings.elevenlabs_api_key", "sk_test"):
        with patch("app.services.stage2_dubbing.elevenlabs_tts.httpx.AsyncClient", return_value=fake_client):
            raw = await synthesize_elevenlabs_mp3("elevenlabs:v1", "Rau sạch")
            assert raw == b"ID3FAKEAUDIO"
            raw_ts, words = await synthesize_elevenlabs_with_timestamps("elevenlabs:v1", "Rau sạch")
            assert raw_ts == b"ID3TSAUDIO"
            assert len(words) == 2
            routed = await synthesize_voice_sample("elevenlabs:v1", "Rau sạch")
            assert routed == b"ID3FAKEAUDIO"

    invalidate_elevenlabs_voice_cache()


def test_extract_search_query_from_brief():
    # URLs and concise queries remain untouched
    q, distilled = extract_search_query_from_brief("nông sản sạch")
    assert q == "nông sản sạch" and not distilled

    url = "https://www.youtube.com/shorts/GjWPIGKrBNk"
    q, distilled = extract_search_query_from_brief(url)
    assert q == url and not distilled

    # Long Vietnamese creator brief gets distilled to concise core topic
    brief = "Tôi muốn làm kênh TikTok review nông sản sạch miền Tây giúp tăng 1000 follow bán affiliate"
    q, distilled = extract_search_query_from_brief(brief)
    assert distilled is True
    assert 2 <= len(q.split()) <= 5
    assert "nông sản" in q.lower()
    assert "1000" not in q.lower()
    assert "affiliate" not in q.lower()


def test_opencv_inpaint_and_tiktok_pop_subtitle(tmp_path: Path):
    src = _make_synthetic_mp4(tmp_path / "src.mp4", with_meta=True, duration=1.5)
    reg = MaskRegion(
        id="wm_inpaint",
        kind="manual",
        label="Logo",
        x=276,
        y=556,
        w=68,
        h=48,
        norm_x=0.77,
        norm_y=0.87,
        norm_w=0.19,
        norm_h=0.075,
        method="inpaint",
        enabled=True,
    )
    out = inpaint_video_regions(src, tmp_path / "inpainted.mp4", [reg], keep_source_audio=True)
    assert out.exists()
    meta = probe_video(out)
    assert meta.width == 360 and meta.height == 640 and meta.audio_codec == "aac"

    # Also test tiktok_pop subtitle generation
    ass = tmp_path / "pop.ass"
    generate_ass_subtitles(
        [{"start": 0.0, "end": 1.5, "text": "Nông sản sạch miền Tây"}],
        ass,
        360,
        640,
        style="tiktok_pop",
        position="bottom",
        language="vi",
    )
    txt = ass.read_text(encoding="utf-8")
    assert r"{\kf" in txt
    assert "&H0000E5FF" in txt

    # Test full Stage 3 render with inpaint + tiktok_pop + loudness norm + metadata strip
    job_dir = tmp_path / "job"
    job_dir.mkdir()
    src_in_job = _make_synthetic_mp4(job_dir / "source.mp4", with_meta=True, duration=1.5)
    (job_dir / "asr.json").write_text(
        json.dumps(
            {
                "source_language": "vi",
                "segments": [{"id": 0, "start": 0.0, "end": 1.4, "text": "Rau khoai lang sạch"}],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    master_mp4, master_meta, applied, audio_src, sub_burned, _ = render_masked_master_ex(
        job_dir,
        [reg],
        use_stage2_audio=False,
        subtitle=SubtitleBurnConfig(enabled=True, style="tiktok_pop", position="bottom", target_language="vi"),
    )
    assert master_mp4.exists()
    assert applied == 1 and sub_burned and audio_src == "original_source"
    assert master_meta.audio_codec == "aac"

    # Verify source metadata tags were stripped
    ffprobe = resolve_ffprobe_path()
    assert ffprobe
    p = subprocess.run(
        [ffprobe, "-v", "quiet", "-print_format", "json", "-show_format", str(master_mp4)],
        capture_output=True,
        text=True,
        check=True,
    )
    tags = (json.loads(p.stdout).get("format") or {}).get("tags") or {}
    assert tags.get("title") != "SOURCE_OLD_TITLE"
    assert tags.get("comment") != "SOURCE_TAG"


def test_strip_metadata_and_loudness_norm(tmp_path: Path):
    src = _make_synthetic_mp4(tmp_path / "meta_src.mp4", with_meta=True, duration=1.5)
    dst = tmp_path / "meta_clean.mp4"
    meta = export_standard_mp4(
        src,
        dst,
        strip_metadata=True,
        normalize_loudness=True,
        verify=True,
    )
    assert meta.video_codec == "h264" and meta.audio_codec == "aac"
    ffprobe = resolve_ffprobe_path()
    assert ffprobe
    p = subprocess.run(
        [ffprobe, "-v", "quiet", "-print_format", "json", "-show_format", str(dst)],
        capture_output=True,
        text=True,
        check=True,
    )
    tags = (json.loads(p.stdout).get("format") or {}).get("tags") or {}
    assert "comment" not in tags


def test_tiktok_goal_plans_and_publish_kit_and_zip(tmp_path: Path, monkeypatch):
    scenes = [
        SceneShot(scene_id=0, start=0.0, end=7.0, duration=7.0, role_hint="hook", transcript_snippet="Rau lang tươi ngon."),
        SceneShot(scene_id=1, start=7.0, end=14.0, duration=7.0, role_hint="body", transcript_snippet="Trồng một lần ăn mãi."),
        SceneShot(scene_id=2, start=14.0, end=21.0, duration=7.0, role_hint="cta", transcript_snippet="Luộc chấm kho quẹt cực ngon."),
    ]
    aff_plans = _heuristic_plans(scenes, 2, "vi", "Rau khoai lang sạch", tiktok_goal="affiliate_review")
    assert any("giỏ hàng" in s.text.lower() or "link" in s.text.lower() for s in aff_plans[0].script_segments)

    store = JobStore(jobs_root=tmp_path / "jobs")
    job = store.create_job(
        job_id="job_tk_test",
        source_item={"platform": "youtube", "id": "abc", "title": "Rau khoai lang sạch"},
    )
    job_dir = store.get_job_dir(job.job_id)
    vpath = _make_synthetic_mp4(job_dir / "variants" / "variant_01.mp4", duration=1.5)
    vmeta = probe_video(vpath)
    (job_dir / "dub_voice.wav").write_bytes(b"RIFF")
    (job_dir / "mask_regions.json").write_text(json.dumps({"regions": [{"enabled": True}]}), encoding="utf-8")

    variant = VariantItem(
        variant_id="variant_01",
        filename="variant_01.mp4",
        video_url=f"/api/jobs/{job.job_id}/media/variants/variant_01.mp4",
        strategy="Hook Kết Quả Trước",
        title="Hook #1",
        scene_order=[2, 0, 1],
        script_segments=[
            VariantScriptSegment(scene_id=2, role="hook", text="Luộc rau lang chấm kho quẹt cực ngon."),
            VariantScriptSegment(scene_id=0, role="body", text="Rau lang tươi ngon hái tại vườn."),
        ],
        visual_preset="zoom_warm",
        planner_engine="heuristic_fallback",
        probe_meta=vmeta,
        created_at="2026-12-20T00:00:00Z",
    )
    (job_dir / "variants" / "manifest.json").write_text(
        json.dumps({"variants": [variant.model_dump()]}, ensure_ascii=False),
        encoding="utf-8",
    )

    score, checks = evaluate_originality_score(job, job_dir, variant)
    assert score >= 90
    assert len(checks) == 10

    kit = build_tiktok_publish_kit(job, job_dir, [variant], tiktok_goal="affiliate_review")
    assert kit.originality_score >= 90
    assert "#nongsan" in kit.hashtags
    assert "#tiktokshop" in kit.hashtags

    # Verify API endpoints & ZIP bundle
    from app.api import variants as variants_api

    monkeypatch.setattr(variants_api, "JobStore", lambda: store)
    client = TestClient(app)

    r_kit = client.get(f"/api/variants/{job.job_id}/tiktok-kit?goal=growth_follow")
    assert r_kit.status_code == 200
    assert r_kit.json()["originality_score"] >= 90

    r_zip = client.post(
        f"/api/variants/{job.job_id}/download-batch",
        json={"variant_ids": ["variant_01"], "as_zip": True},
    )
    assert r_zip.status_code == 200
    with zipfile.ZipFile(io.BytesIO(r_zip.content), "r") as zf:
        names = set(zf.namelist())
        assert "tiktok_publish_kit.json" in names
        assert "tiktok_captions.txt" in names
        assert "scripts_summary.json" in names
