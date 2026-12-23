from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np
import soundfile as sf
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw, ImageFont

from app.config import resolve_ffmpeg_path, settings
from app.core.job_store import JobStore
from app.core.media_export import probe_video
from app.main import app
from app.models.masking import MaskRegion
from app.services.stage3_masking.box_tracker import RawDetection, stabilize_mask_regions
from app.services.stage3_masking.ocr_detector import detect_mask_regions, detect_static_graphic_logos
from app.services.stage3_masking.video_inpaint import inpaint_video_regions
from app.services.stage3_masking.video_masker import compute_smart_edge_crop, render_masked_master


def _create_text_vertical_mp4(path: Path, duration: float = 2.0) -> Path:
    """Create a real 720x1280 MP4 with burned-in top-left channel tag & bottom subtitle."""
    ffmpeg = resolve_ffmpeg_path()
    assert ffmpeg

    img = Image.new("RGB", (720, 1280), color=(30, 60, 110))
    draw = ImageDraw.Draw(img)
    font = ImageFont.load_default(size=42)
    # Top-left channel watermark
    draw.rectangle([24, 36, 360, 110], fill=(15, 15, 15))
    draw.text((38, 50), "@SHOP_DEMO", fill=(255, 255, 255), font=font)
    # Bottom hardsub
    draw.rectangle([70, 1020, 650, 1110], fill=(10, 10, 10))
    draw.text((110, 1040), "SALE 50% TODAY", fill=(255, 240, 80), font=font)

    png_path = path.with_suffix(".png")
    img.save(png_path)

    cmd = [
        ffmpeg,
        "-y",
        "-loop",
        "1",
        "-i",
        str(png_path),
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=440:duration={duration}",
        "-t",
        str(duration),
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-shortest",
        str(path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    png_path.unlink(missing_ok=True)
    assert proc.returncode == 0, proc.stderr
    return path


def test_box_tracker_stabilizes_hardsubs_and_separates_watermarks():
    dets = [
        RawDetection(timestamp=0.0, x=140, y=1040, w=420, h=55, text="Hello world", score=0.92),
        RawDetection(timestamp=1.0, x=110, y=1048, w=500, h=58, text="Second line", score=0.89),
        RawDetection(timestamp=0.0, x=30, y=45, w=210, h=44, text="@mychannel", score=0.95),
        RawDetection(timestamp=1.0, x=34, y=48, w=206, h=42, text="@mychannel", score=0.91),
    ]
    regions = stabilize_mask_regions(dets, width=720, height=1280, duration=5.0, padding_px=10)
    assert len(regions) == 2

    sub = next(r for r in regions if r.kind == "hardsub")
    wm = next(r for r in regions if r.kind == "watermark")

    assert sub.always_on is True
    assert sub.hit_count == 2
    assert sub.x <= 100 and (sub.x + sub.w) >= 620
    assert wm.x <= 24 and wm.y <= 38
    assert "Hello world" in sub.sample_texts
    assert "@mychannel" in wm.sample_texts


def test_rapidocr_detects_burned_in_text_on_video(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings, "ollama_vision_model", "")
    monkeypatch.setattr(settings, "ollama_model", "")
    job_dir = tmp_path / "job_ocr"
    job_dir.mkdir(parents=True)
    _create_text_vertical_mp4(job_dir / "source.mp4", duration=2.0)

    res = detect_mask_regions(
        "job_ocr",
        job_dir,
        sample_fps=1.0,
        padding_px=10,
        min_confidence=0.40,
    )
    assert res.cached is False
    assert res.video_width == 720
    assert res.video_height == 1280
    assert res.frames_scanned >= 1
    assert len(res.regions) >= 1
    assert (job_dir / "mask_regions.json").exists()
    assert (job_dir / "mask_preview_frame.jpg").exists()

    joined_texts = " ".join(t for r in res.regions for t in r.sample_texts).upper()
    assert ("SALE" in joined_texts) or ("SHOP" in joined_texts) or ("TODAY" in joined_texts)


def test_render_master_all_mask_methods_and_edge_boxes(tmp_path: Path):
    job_dir = tmp_path / "job_render"
    job_dir.mkdir(parents=True)
    _create_text_vertical_mp4(job_dir / "source.mp4", duration=2.0)

    # Stage 2 dubbed audio
    sr = 44100
    t = np.linspace(0, 2.0, sr * 2, endpoint=False, dtype=np.float32)
    audio = np.stack([0.25 * np.sin(2 * np.pi * 300 * t), 0.25 * np.sin(2 * np.pi * 300 * t)], axis=1)
    sf.write(str(job_dir / "audio_final.wav"), audio, sr)

    regions = [
        # Edge-touching delogo at x=0, y=0
        MaskRegion(id="r1", kind="watermark", label="Edge Delogo", x=0, y=0, w=180, h=60, method="delogo", enabled=True),
        # Thin boxblur region (h=12px) to prove radius clamp prevents FFmpeg failure
        MaskRegion(id="r2", kind="hardsub", label="Thin Blur", x=80, y=1020, w=560, h=12, method="boxblur", blur_strength=35, enabled=True),
        # Drawbox region
        MaskRegion(id="r3", kind="manual", label="Solid Box", x=100, y=1050, w=500, h=60, method="drawbox", enabled=True),
        # Disabled region should be skipped cleanly
        MaskRegion(id="r4", kind="manual", label="Disabled", x=50, y=500, w=100, h=100, method="boxblur", enabled=False),
    ]

    master_mp4, meta, applied, audio_src = render_masked_master(
        job_dir,
        regions,
        use_stage2_audio=True,
    )
    assert master_mp4.exists()
    assert applied == 3
    assert audio_src == "stage2_audio_final"
    assert meta.width == 720
    assert meta.height == 1280
    assert meta.video_codec == "h264"
    assert meta.audio_codec == "aac"
    assert meta.pix_fmt == "yuv420p"
    assert meta.has_faststart is True


def test_stage3_api_detect_cache_update_and_render(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", str(tmp_path / "data"))
    monkeypatch.setattr(settings, "ollama_vision_model", "")
    monkeypatch.setattr(settings, "ollama_model", "")

    store = JobStore()
    job = store.create_job(job_id="job_stage3_api")
    job_dir = store.get_job_dir(job.job_id)
    source_mp4 = _create_text_vertical_mp4(job_dir / "source.mp4", duration=2.0)
    job.probe_meta = probe_video(source_mp4)
    job.artifacts["source"] = "source.mp4"
    store.save_job(job)

    client = TestClient(app)

    # 1. Detect (first run -> uncached)
    d1 = client.post(f"/api/masking/{job.job_id}/detect", json={"sample_fps": 1.0})
    assert d1.status_code == 200, d1.text
    assert d1.json()["cached"] is False
    regions = d1.json()["regions"]
    assert len(regions) >= 1

    # 2. Detect again -> cached=True
    d2 = client.post(f"/api/masking/{job.job_id}/detect", json={})
    assert d2.status_code == 200
    assert d2.json()["cached"] is True

    # 3. Update regions via PUT
    edited = [{**regions[0], "method": "drawbox", "enabled": True}]
    u1 = client.put(f"/api/masking/{job.job_id}/regions", json={"regions": edited})
    assert u1.status_code == 200
    assert u1.json()[0]["method"] == "drawbox"

    # 4. Render Master
    r1 = client.post(
        f"/api/masking/{job.job_id}/render",
        json={"regions": u1.json(), "use_stage2_audio": False},
    )
    assert r1.status_code == 200, r1.text
    body = r1.json()
    assert body["probe_meta"]["video_codec"] == "h264"
    assert body["probe_meta"]["audio_codec"] == "aac"
    assert body["probe_meta"]["has_faststart"] is True
    assert body["job"]["current_stage"] == "stage3_done"
    assert (job_dir / "master.mp4").exists()

    # 5. State check
    st = client.get(f"/api/masking/{job.job_id}/state")
    assert st.status_code == 200
    assert st.json()["has_master"] is True
    assert st.json()["has_mask_regions"] is True


def test_box_tracker_filters_tilted_and_drifting_product_labels_and_defaults_to_inpaint():
    dets = [
        # Tilted label on handheld bottle (should be filtered out)
        RawDetection(timestamp=0.0, x=220, y=540, w=140, h=40, text="MARVIS", score=0.92, tilt_deg=18.0),
        RawDetection(timestamp=0.5, x=222, y=542, w=140, h=40, text="MARVIS", score=0.90, tilt_deg=17.5),
        RawDetection(timestamp=1.0, x=220, y=541, w=140, h=40, text="MARVIS", score=0.91, tilt_deg=19.0),
        RawDetection(timestamp=1.5, x=221, y=540, w=140, h=40, text="MARVIS", score=0.89, tilt_deg=18.2),
        # Moving product label drifting across frames even with high hit ratio (should be filtered out)
        RawDetection(timestamp=0.0, x=200, y=720, w=160, h=38, text="CREAM", score=0.90, tilt_deg=0.5),
        RawDetection(timestamp=0.5, x=215, y=725, w=160, h=38, text="CREAM", score=0.90, tilt_deg=0.5),
        RawDetection(timestamp=1.0, x=230, y=732, w=160, h=38, text="CREAM", score=0.90, tilt_deg=0.5),
        RawDetection(timestamp=1.5, x=245, y=738, w=160, h=38, text="CREAM", score=0.90, tilt_deg=0.5),
        # Isolated 1-2 digit quiz/infographic numbers (should be filtered out)
        RawDetection(timestamp=0.0, x=60, y=900, w=50, h=48, text="1", score=0.96, tilt_deg=0.0),
        RawDetection(timestamp=0.5, x=60, y=900, w=50, h=48, text="l", score=0.92, tilt_deg=0.0),
        RawDetection(timestamp=1.0, x=60, y=900, w=50, h=48, text="1", score=0.95, tilt_deg=0.0),
        RawDetection(timestamp=1.5, x=60, y=900, w=50, h=48, text="1", score=0.94, tilt_deg=0.0),
        RawDetection(timestamp=0.0, x=620, y=900, w=58, h=48, text="10", score=0.96, tilt_deg=0.0),
        RawDetection(timestamp=0.5, x=620, y=900, w=58, h=48, text="10", score=0.96, tilt_deg=0.0),
        RawDetection(timestamp=1.0, x=620, y=900, w=58, h=48, text="10", score=0.96, tilt_deg=0.0),
        RawDetection(timestamp=1.5, x=620, y=900, w=58, h=48, text="10", score=0.96, tilt_deg=0.0),
        # Real static digital hardsub at bottom center (must be kept with method='inpaint')
        RawDetection(timestamp=0.0, x=140, y=1040, w=440, h=52, text="Câu thoại 1", score=0.95, tilt_deg=0.0),
        RawDetection(timestamp=0.5, x=138, y=1040, w=444, h=52, text="Câu thoại 2", score=0.94, tilt_deg=0.0),
        RawDetection(timestamp=1.0, x=142, y=1040, w=436, h=52, text="Câu thoại 3", score=0.96, tilt_deg=0.0),
        RawDetection(timestamp=1.5, x=140, y=1040, w=440, h=52, text="Câu thoại 4", score=0.95, tilt_deg=0.0),
    ]
    regions = stabilize_mask_regions(
        dets,
        width=720,
        height=1280,
        duration=4.0,
        frames_scanned=8,
        sample_fps=2.0,
    )
    assert len(regions) == 1
    assert regions[0].kind == "hardsub"
    assert regions[0].method == "inpaint"
    assert "Câu thoại 1" in regions[0].sample_texts


def test_detect_static_graphic_logos_catches_corner_icon_on_moving_video():
    width, height = 360, 640
    frames: list[tuple[float, np.ndarray]] = []
    yy, xx = np.mgrid[0:height, 0:width]
    for i in range(8):
        # Strongly shifting diagonal stripe background so background motion is high
        bg = (((xx + yy + i * 28) // 18) % 2 * 180 + 30).astype(np.uint8)
        frame = np.stack([bg, (bg // 2).astype(np.uint8), (255 - bg).astype(np.uint8)], axis=2)
        # Fixed crisp geometric logo icon in top-right corner (no readable text)
        frame[28:72, 272:332] = (245, 245, 245)
        frame[36:64, 282:322] = (20, 40, 220)
        frames.append((i * 0.5, frame))

    logos = detect_static_graphic_logos(
        frames,
        width=width,
        height=height,
        duration=4.0,
        existing_regions=[],
        padding_px=6,
    )
    assert len(logos) >= 1
    hit = logos[0]
    assert hit.kind == "watermark"
    assert hit.method == "inpaint"
    assert hit.x >= 240 and hit.y <= 90


def test_smart_edge_crop_and_upgraded_inpaint_render_valid_mp4(tmp_path: Path):
    job_dir = tmp_path / "job_smart_crop"
    job_dir.mkdir(parents=True)
    source_mp4 = _create_text_vertical_mp4(job_dir / "source.mp4", duration=1.5)

    edge_wm = MaskRegion(
        id="wm_top",
        kind="watermark",
        label="Top Edge Logo",
        x=20,
        y=10,
        w=180,
        h=40,
        method="inpaint",
        enabled=True,
    )
    body_sub = MaskRegion(
        id="sub_1",
        kind="hardsub",
        label="Bottom Sub",
        x=80,
        y=1020,
        w=560,
        h=90,
        method="inpaint",
        enabled=True,
    )
    crop_rect, remapped, cropped_count = compute_smart_edge_crop([edge_wm, body_sub], 720, 1280)
    assert crop_rect is not None
    assert cropped_count == 1
    assert len(remapped) == 1
    assert remapped[0].id == "sub_1"

    master_mp4, meta, applied, _audio_src = render_masked_master(
        job_dir,
        [edge_wm, body_sub],
        use_stage2_audio=False,
        smart_crop_edge_watermarks=True,
    )
    assert master_mp4.exists()
    assert applied == 2
    assert meta.width == 720
    assert meta.height == 1280
    assert meta.video_codec == "h264"
    assert meta.audio_codec == "aac"
    assert meta.has_faststart is True

    # Also test direct upgraded inpaint_video_regions call
    direct_out = job_dir / "direct_inpaint.mp4"
    inpaint_video_regions(source_mp4, direct_out, [body_sub], keep_source_audio=True)
    dmeta = probe_video(direct_out)
    assert dmeta.video_codec == "h264"
    assert dmeta.audio_codec == "aac"
    assert dmeta.width == 720 and dmeta.height == 1280


def test_anti_overmasking_blocks_tall_ui_clusters_and_middle_watermarks():
    # Stacked UI lines spanning >50% height (like mouse software screen recordings)
    dets = [
        RawDetection(timestamp=0.0, x=180, y=450, w=500, h=70, text="INPHIC W1", score=0.95),
        RawDetection(timestamp=0.5, x=200, y=540, w=460, h=70, text="Macro", score=0.95),
        RawDetection(timestamp=1.0, x=210, y=640, w=440, h=70, text="Button", score=0.95),
        RawDetection(timestamp=1.5, x=190, y=760, w=480, h=70, text="Profile Settings", score=0.95),
        RawDetection(timestamp=2.0, x=200, y=880, w=460, h=70, text="DPIAdjustment", score=0.95),
        RawDetection(timestamp=2.5, x=190, y=1000, w=480, h=70, text="Wheel Up", score=0.95),
        # Also a mid-screen non-watermark label
        RawDetection(timestamp=0.0, x=300, y=900, w=320, h=60, text="EDIFIER", score=0.95),
        RawDetection(timestamp=0.5, x=300, y=900, w=320, h=60, text="EDIFIER", score=0.95),
        RawDetection(timestamp=1.0, x=300, y=900, w=320, h=60, text="EDIFIER", score=0.95),
        RawDetection(timestamp=1.5, x=300, y=900, w=320, h=60, text="EDIFIER", score=0.95),
    ]
    regions = stabilize_mask_regions(dets, width=1080, height=1920, duration=4.0, frames_scanned=8, sample_fps=2.0)
    for r in regions:
        assert r.h <= 0.18 * 1920


def test_llm_mask_filter_keeps_subs_and_watermarks_drops_software_ui(monkeypatch):
    from app.services.stage3_masking import llm_mask_filter

    monkeypatch.setattr(settings, "ollama_model", "qwen2.5:1.5b")
    monkeypatch.setattr(llm_mask_filter, "_is_ollama_reachable", lambda url: False)

    regions = [
        MaskRegion(id="hardsub_1", kind="hardsub", label="Sub", x=100, y=1450, w=880, h=110, sample_texts=["Trước khi mua chuột", "nhớ xem kỹ nhé"]),
        MaskRegion(id="watermark_1", kind="watermark", label="WM", x=20, y=20, w=200, h=60, sample_texts=["TikTok", "@shop_demo"]),
        MaskRegion(id="watermark_2", kind="watermark", label="UI", x=700, y=100, w=300, h=80, sample_texts=["Profile Settings", "Restore Curr"]),
        MaskRegion(id="hardsub_2", kind="hardsub", label="UI2", x=250, y=500, w=400, h=90, sample_texts=["DPIAdjustment", "Level1"]),
        MaskRegion(id="logo_1", kind="watermark", label="Logo", x=20, y=20, w=80, h=80, sample_texts=["[Logo/Icon tĩnh]"]),
    ]
    kept, llm_used = llm_mask_filter.filter_mask_regions_with_llm(regions, 1080, 1920)
    kept_ids = {r.id for r in kept}
    assert llm_used is False
    assert "hardsub_1" in kept_ids
    assert "watermark_1" in kept_ids
    assert "logo_1" in kept_ids
    assert "watermark_2" not in kept_ids
    assert "hardsub_2" not in kept_ids


def test_stage5_plan_logical_variants_uses_ollama_and_falls_back(monkeypatch):
    from app.models.variants import SceneShot
    from app.services.stage5_variants import storyboard_planner

    scenes = [
        SceneShot(scene_id=0, start=0.0, end=4.0, duration=4.0, transcript_snippet="Mở hộp chuột không dây mới"),
        SceneShot(scene_id=1, start=4.0, end=8.0, duration=4.0, transcript_snippet="Bấm rất êm và nhẹ tay"),
    ]
    monkeypatch.setattr(settings, "gemini_api_key", "")
    monkeypatch.setattr(settings, "groq_api_key", "")
    monkeypatch.setattr(settings, "ollama_model", "qwen2.5:1.5b")

    monkeypatch.setattr(
        storyboard_planner,
        "_polish_heuristic_plans_with_ollama",
        lambda plans, lang, title: [
            p.model_copy(update={"planner_engine": "ollama:qwen2.5:1.5b"}) for p in plans
        ],
    )
    plans, engine = storyboard_planner.plan_logical_variants(scenes, 2, "vi", "Chuột không dây")
    assert engine == "ollama:qwen2.5:1.5b"
    assert len(plans) == 2

    monkeypatch.setattr(
        storyboard_planner,
        "_polish_heuristic_plans_with_ollama",
        lambda plans, lang, title: None,
    )
    plans2, engine2 = storyboard_planner.plan_logical_variants(scenes, 2, "vi", "Chuột không dây")
    assert engine2 == "heuristic_fallback"
    assert len(plans2) == 2


def test_watermark_regex_and_ui_filter_drop_hud_and_short_handles():
    from app.services.stage3_masking.box_tracker import _WATERMARK_RE
    from app.services.stage3_masking.llm_mask_filter import is_obvious_ui_or_product_region

    assert _WATERMARK_RE.search("@u") is None
    assert _WATERMARK_RE.search("@38") is None
    assert _WATERMARK_RE.search("@shop_demo") is not None
    assert _WATERMARK_RE.search("TikTok") is not None
    assert _WATERMARK_RE.search("bilibili") is not None

    reg_mouse_ui = MaskRegion(
        id="hardsub_1",
        kind="hardsub",
        label="UI",
        x=246,
        y=797,
        w=588,
        h=166,
        sample_texts=["left Click-", "Right Click", "LED", "DPI Loop", "noise"],
    )
    reg_windows_ui = MaskRegion(
        id="hardsub_2",
        kind="hardsub",
        label="Win",
        x=82,
        y=404,
        w=916,
        h=283,
        sample_texts=["cac ban choi game", "Poirtes", "heel to scroll"],
    )
    reg_real_sub = MaskRegion(
        id="hardsub_3",
        kind="hardsub",
        label="Sub",
        x=110,
        y=1011,
        w=500,
        h=88,
        sample_texts=["前段时间有宝子问", "我是怎么护肤的"],
    )
    assert is_obvious_ui_or_product_region(reg_mouse_ui) is True
    assert is_obvious_ui_or_product_region(reg_windows_ui) is True
    assert is_obvious_ui_or_product_region(reg_real_sub) is False


def test_vision_mask_verifier_keeps_watermarks_and_foreign_subs_drops_ui_and_noise(monkeypatch):
    import json
    from app.services.stage3_masking import vision_mask_verifier

    monkeypatch.setattr(settings, "ollama_base_url", "http://127.0.0.1:11434")
    monkeypatch.setattr(settings, "ollama_vision_model", "qwen2.5vl:3b")
    monkeypatch.setattr(settings, "ollama_model", "qwen2.5:1.5b")
    monkeypatch.setattr(vision_mask_verifier, "is_ollama_model_installed", lambda url, m: True)

    unloaded: list[str] = []
    monkeypatch.setattr(vision_mask_verifier, "unload_ollama_model", lambda url, m: unloaded.append(m))

    responses = {
        "foreign_sub": {"category": "foreign_subtitle", "action": "MASK", "reason": "Chinese bottom dialogue"},
        "ui_hud": {"category": "ui_hud", "action": "KEEP_CLEAN", "reason": "Windows settings window"},
        "product": {"category": "product_scene", "action": "KEEP_CLEAN", "reason": "Printed brand on mouse"},
        "title": {"category": "title_banner", "action": "KEEP_CLEAN", "reason": "Vietnamese display title"},
        "fake_logo": {"category": "background_noise", "action": "KEEP_CLEAN", "reason": "Foliage edge"},
        "mid_same_lang": {"category": "same_lang_subtitle", "action": "MASK", "reason": "Mid-screen VI text"},
    }

    class _FakeResp:
        def __init__(self, payload: dict):
            self._payload = payload

        def raise_for_status(self):
            return None

        def json(self):
            return {"message": {"content": json.dumps(self._payload)}}

    def _fake_post(url: str, json: dict, timeout: float = 90.0):
        content = json["messages"][1]["content"]
        for key, resp_obj in responses.items():
            if f"sample_texts='{key}'" in content:
                return _FakeResp(resp_obj)
        return _FakeResp({"category": "background_noise", "action": "KEEP_CLEAN", "reason": "default"})

    monkeypatch.setattr(vision_mask_verifier.httpx, "post", _fake_post)

    dummy_frame = np.zeros((1920, 1080, 3), dtype=np.uint8)
    frames = [(1.0, dummy_frame)]
    regions = [
        MaskRegion(id="wm_edge", kind="watermark", label="WM", x=10, y=10, w=200, h=60, sample_texts=["bilibili"]),
        MaskRegion(id="sub_zh", kind="hardsub", label="ZH", x=100, y=1480, w=880, h=100, sample_texts=["foreign_sub"]),
        MaskRegion(id="ui_box", kind="hardsub", label="UI", x=100, y=600, w=800, h=200, sample_texts=["ui_hud"]),
        MaskRegion(id="prod_box", kind="hardsub", label="P", x=300, y=750, w=400, h=150, sample_texts=["product"]),
        MaskRegion(id="title_box", kind="hardsub", label="T", x=150, y=450, w=760, h=90, sample_texts=["title"]),
        MaskRegion(id="logo_1", kind="watermark", label="L", x=500, y=200, w=80, h=60, sample_texts=["fake_logo"]),
        MaskRegion(id="mid_vi", kind="hardsub", label="MV", x=100, y=800, w=800, h=120, sample_texts=["mid_same_lang"]),
    ]

    kept, used, audit = vision_mask_verifier.verify_mask_regions_with_vision(
        regions, frames, 1080, 1920, source_language="vi", target_language="vi"
    )
    kept_ids = {r.id for r in kept}
    assert used is True
    assert kept_ids == {"wm_edge", "sub_zh"}
    assert len(audit) == 7
    assert "qwen2.5:1.5b" in unloaded
    assert "qwen2.5vl:3b" in unloaded

    zh_sub = MaskRegion(
        id="zh_bot",
        kind="hardsub",
        label="ZH",
        x=110,
        y=1011,
        w=500,
        h=88,
        sample_texts=["前段时间有宝子问", "我是怎么进行护肤的"],
    )
    assert vision_mask_verifier._is_unmistakable_foreign_bottom_hardsub(zh_sub, 1280, "zh", "vi") is True
    assert vision_mask_verifier._is_unmistakable_foreign_bottom_hardsub(zh_sub, 1280, "zh", "zh") is False
