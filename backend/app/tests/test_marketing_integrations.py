from __future__ import annotations

import json
import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import resolve_ffmpeg_path, settings
from app.core.job_store import JobStore
from app.core.media_export import probe_video
from app.main import app
from app.models.dubbing import TranscriptSegment
from app.services.claim_validator import clean_segment_texts, validate_segment_texts
from app.services.stage2_dubbing.edge_style_presets import (
    is_edge_style_voice,
    list_edge_style_voice_options,
    resolve_edge_style_voice,
)
from app.services.stage3_masking.subtitle_burner import (
    CAPTION_PRESETS,
    generate_ass_subtitles,
    resolve_font_file,
    resolve_fonts_dir,
)


def _create_synthetic_vertical_mp4(path: Path, duration: float = 2.0) -> None:
    ffmpeg = resolve_ffmpeg_path()
    assert ffmpeg, "ffmpeg must be available for Stage 3 integration tests"
    path.parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(
        [
            ffmpeg,
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"color=c=0x1e293b:s=360x640:d={duration}:r=25",
            "-f",
            "lavfi",
            "-i",
            f"sine=f=440:d={duration}",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-shortest",
            "-movflags",
            "+faststart",
            str(path),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"ffmpeg synthetic clip failed: {proc.stderr}"


def test_edge_style_presets_listed_and_resolved() -> None:
    presets = list_edge_style_voice_options()
    assert len(presets) >= 6
    sample_id = "edge-style:vi-VN-HoaiMyNeural:energetic"
    assert is_edge_style_voice(sample_id)

    base, rate, pitch = resolve_edge_style_voice(sample_id, "+0%", "+0Hz")
    assert base == "vi-VN-HoaiMyNeural"
    assert rate == "+12%"
    assert pitch == "+6Hz"

    # Explicit non-default override stays intact
    base2, rate2, pitch2 = resolve_edge_style_voice(sample_id, "-10%", "+2Hz")
    assert base2 == "vi-VN-HoaiMyNeural"
    assert rate2 == "-10%"
    assert pitch2 == "+2Hz"

    client = TestClient(app)
    resp = client.get("/api/dubbing/languages")
    assert resp.status_code == 200
    voices = resp.json()["voices"]
    assert any(v["provider"] == "edge_style" and v["short_name"] == sample_id for v in voices)


def test_claim_validator_detects_and_cleans_without_duplication() -> None:
    segs = [
        TranscriptSegment(
            id=1,
            start=0.0,
            end=2.0,
            text="Sản phẩm này chữa khỏi bệnh 100% đảm bảo kỳ diệu, số 1 thế giới!",
        ),
        TranscriptSegment(
            id=2,
            start=2.0,
            end=4.0,
            text="Miracle magic pill cures acne, no side effects!",
        ),
        TranscriptSegment(
            id=3,
            start=4.0,
            end=6.0,
            text="Dịu nhẹ, phù hợp sử dụng mỗi ngày.",
        ),
    ]
    is_clean, violations = validate_segment_texts(segs)
    assert is_clean is False
    matched_list = [v.matched for v in violations]
    # Verify our re.finditer fix produces clean exact matches without duplication
    assert not any("khỏi khỏi" in m.lower() or "đảm bảo đảm bảo" in m.lower() for m in matched_list)
    assert any(v.reason == "medical_cure_vi" and v.severity == "block" for v in violations)
    assert any(v.reason == "medical_cure_en" and v.severity == "block" for v in violations)
    assert any(v.reason == "superlative_claim_vi" and v.severity == "warn" for v in violations)

    cleaned, before_violations, engine = clean_segment_texts(segs, use_llm=False)
    assert engine == "rule_based"
    assert len(before_violations) == len(violations)
    is_clean_after, after_violations = validate_segment_texts(cleaned)
    assert is_clean_after is True
    assert len(after_violations) == 0


def test_subtitle_presets_and_fonts_bundled(tmp_path: Path) -> None:
    fonts_dir = resolve_fonts_dir()
    assert (fonts_dir / "NotoSans-Bold.ttf").is_file()
    assert (fonts_dir / "NotoSansKhmer-Bold.ttf").is_file()
    assert resolve_font_file("vi") is not None
    assert resolve_font_file("km") is not None

    segs = [
        {"start": 0.0, "end": 1.2, "text": "Xin chào các bạn! Hôm nay review siêu phẩm."},
        {"start": 1.2, "end": 2.4, "text": "Giá chỉ 99k, giao hàng nhanh toàn quốc."},
    ]
    for style in CAPTION_PRESETS:
        out_ass = tmp_path / f"sub_{style}.ass"
        generate_ass_subtitles(
            segs,
            out_ass,
            360,
            640,
            style=style,  # type: ignore[arg-type]
            position="bottom",
            language="vi",
        )
        content = out_ass.read_text(encoding="utf-8")
        assert "[Events]" in content
        assert "Dialogue:" in content
        if style == "karaoke_highlight":
            assert "\\kf" in content


def test_stage3_render_with_hardsub_overlays_and_skip_stage(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(settings, "data_dir", str(tmp_path))
    store = JobStore()
    job = store.create_job(source_item={"platform": "youtube", "id": "mkt_test", "title": "Marketing Test"})
    job_dir = store.get_job_dir(job.job_id)

    source_mp4 = job_dir / "source.mp4"
    _create_synthetic_vertical_mp4(source_mp4, duration=2.0)
    meta = probe_video(source_mp4)
    job.probe_meta = meta
    store.save_job(job)

    # Seed translations/vi.json so hardsub burning picks it up
    trans_dir = job_dir / "translations"
    trans_dir.mkdir(parents=True, exist_ok=True)
    (trans_dir / "vi.json").write_text(
        json.dumps(
            {
                "target_language": "vi",
                "segments": [
                    {
                        "id": 0,
                        "start": 0.1,
                        "end": 1.8,
                        "speaker_id": "SPEAKER_00",
                        "text": "Hello",
                        "translated_text": "Sản phẩm siêu hot: giá chỉ 99K!",
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    client = TestClient(app)

    # 1. Validate claims API endpoint
    c_resp = client.post(
        f"/api/dubbing/{job.job_id}/validate-claims",
        json={
            "segments": [
                {"id": 1, "start": 0.0, "end": 1.5, "text": "Cam kết chữa khỏi 100% đảm bảo"}
            ],
            "auto_clean": True,
            "use_llm": False,
        },
    )
    assert c_resp.status_code == 200
    c_data = c_resp.json()
    assert c_data["is_clean"] is True
    assert len(c_data["violations"]) >= 1
    assert c_data["rewrite_engine"] == "rule_based"

    # 2. Skip stage 2 endpoint
    s2_resp = client.post(f"/api/jobs/{job.job_id}/skip-stage", json={"stage": "stage2"})
    assert s2_resp.status_code == 200
    assert s2_resp.json()["current_stage"] == "stage2_done"
    assert s2_resp.json()["status"] == "dubbed_skipped"

    # 3. Stage 3 state exposes available subtitle languages
    st3_resp = client.get(f"/api/masking/{job.job_id}/state")
    assert st3_resp.status_code == 200
    st3 = st3_resp.json()
    assert st3["has_subtitles"] is True
    assert "vi" in st3["available_subtitle_languages"]

    # 4. Full Stage 3 render: mask + karaoke hardsub + all 3 marketing overlays (including Vietnamese + punctuation)
    render_resp = client.post(
        f"/api/masking/{job.job_id}/render",
        json={
            "regions": [
                {
                    "id": "r1",
                    "kind": "hardsub",
                    "label": "Old sub",
                    "x": 20,
                    "y": 500,
                    "w": 320,
                    "h": 80,
                    "method": "boxblur",
                    "blur_strength": 10,
                    "enabled": True,
                }
            ],
            "use_stage2_audio": False,
            "subtitle": {
                "enabled": True,
                "style": "karaoke_highlight",
                "position": "bottom",
                "target_language": "vi",
                "font_scale": 1.0,
            },
            "overlay": {
                "watermark_text": "@ShopTest: VN",
                "watermark_position": "top_right",
                "price_badge_text": "Chỉ 99K - 50% OFF",
                "price_badge_position": "top_left",
                "social_proof_text": "4.9/5 | Đã bán 12,000+",
                "social_proof_position": "top_center",
            },
        },
    )
    assert render_resp.status_code == 200, render_resp.text
    r_data = render_resp.json()
    assert r_data["regions_applied"] == 1
    assert r_data["subtitle_burned"] is True
    assert r_data["overlays_applied"] == 3
    assert (job_dir / "master_subtitles.ass").is_file()
    assert not list(job_dir.glob("_overlay_*.txt")), "Temp overlay textfiles must be cleaned up"

    master_meta = probe_video(job_dir / "master.mp4")
    assert master_meta.video_codec == "h264"
    assert master_meta.pix_fmt == "yuv420p"
    assert master_meta.audio_codec == "aac"
    assert master_meta.is_vertical_9_16 is True

    # 5. Skip stage 3 endpoint cleanly produces valid master.mp4
    (job_dir / "master.mp4").unlink()
    s3_resp = client.post(f"/api/jobs/{job.job_id}/skip-stage", json={"stage": "stage3"})
    assert s3_resp.status_code == 200
    assert s3_resp.json()["current_stage"] == "stage3_done"
    assert (job_dir / "master.mp4").is_file()
    skipped_meta = probe_video(job_dir / "master.mp4")
    assert skipped_meta.video_codec == "h264"
    assert skipped_meta.is_vertical_9_16 is True
