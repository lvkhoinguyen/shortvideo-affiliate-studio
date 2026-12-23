from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
import types
from pathlib import Path

from app.config import ensure_ffmpeg_in_path, resolve_ffmpeg_path, settings
from app.core.job_store import JobStore
from app.core.media_export import probe_video
from app.models.dubbing import TranscriptSegment
from app.models.masking import MarketingOverlayConfig, MaskRegion, SubtitleBurnConfig
from app.models.variants import SceneShot
from app.services.stage2_dubbing import tts_sync
from app.services.stage2_dubbing.asr_diarizer import (
    deoverlap_segments,
    reflow_fragmented_segments,
)
from app.services.stage2_dubbing.translator import (
    _postprocess_translation,
    _protect_untranslatable_spans,
    _restore_protected_spans,
)
from app.services.stage3_masking.box_tracker import RawDetection, stabilize_mask_regions
from app.services.stage3_masking.overlay_builder import build_marketing_overlay_filters
from app.services.stage3_masking.subtitle_burner import (
    estimate_subtitle_vertical_band,
    generate_ass_subtitles,
    sanitize_subtitle_timeline,
)
from app.services.stage3_masking.video_masker import (
    build_mask_filter_complex,
    render_masked_master_ex,
)
from app.services.stage5_variants.storyboard_planner import plan_logical_variants
from app.services.stage5_variants.variant_builder import build_variant_videos


def _parse_ass_time(ts: str) -> float:
    h, m, rest = ts.split(":")
    s, cs = rest.split(".")
    return int(h) * 3600 + int(m) * 60 + int(s) + int(cs) / 100.0


def test_asr_reflow_fixes_overlapping_mid_sentence_youtube_captions() -> None:
    raw = [
        TranscriptSegment(id=0, start=0.12, end=4.04, text="Winter skin feeling tight and dull? Tell"),
        TranscriptSegment(id=1, start=1.80, end=6.80, text="me below. The Ordinary Hyaluronic Acid"),
        TranscriptSegment(id=2, start=4.04, end=8.60, text="2% + B5 Serum. Press a few drops onto"),
        TranscriptSegment(id=3, start=6.80, end=10.84, text="damp skin morning and night. Plump,"),
        TranscriptSegment(id=4, start=8.60, end=14.44, text="hydrated skin that looks fresh and dewy."),
        TranscriptSegment(id=5, start=10.84, end=14.44, text="Exact product is linked in my bio."),
    ]
    out = reflow_fragmented_segments(raw, force=True, duration=15.0)
    assert len(out) >= 4
    # Strictly monotonic & zero overlap
    for i in range(len(out)):
        assert 0.0 <= out[i].start < out[i].end <= 15.0
        if i + 1 < len(out):
            assert out[i].end <= out[i + 1].start

    joined = " ".join(s.text for s in out)
    assert "The Ordinary Hyaluronic Acid 2% + B5 Serum." in joined
    assert "Press a few drops onto damp skin morning and night." in joined
    # No segment should end with dangling orphan "Tell" or "Plump,"
    assert not any(s.text.endswith("Tell") or s.text.endswith("Plump,") for s in out)


def test_asr_reflow_preserves_clean_segments_and_handles_edge_cases() -> None:
    # Already clean non-overlapping Whisper segments must stay untouched
    clean = [
        TranscriptSegment(id=0, start=0.1, end=1.3, text="Hello world"),
        TranscriptSegment(id=1, start=1.5, end=2.7, text="Buy this now"),
    ]
    res = reflow_fragmented_segments(clean, force=False, duration=3.0)
    assert len(res) == 2
    assert res[0].text == "Hello world"
    assert res[1].text == "Buy this now"
    assert res[0].end <= res[1].start

    # Empty & noise-only tags
    assert reflow_fragmented_segments([], duration=5.0) == []
    noise_only = [
        TranscriptSegment(id=0, start=0.0, end=1.0, text="[Music]"),
        TranscriptSegment(id=1, start=1.0, end=2.0, text="♪ ♪"),
    ]
    assert deoverlap_segments(noise_only, duration=3.0) == []

    # Decimals & abbreviations must not cause bogus splits
    abbrev = [
        TranscriptSegment(id=0, start=0.0, end=2.5, text="Dr. Smith recommends 2.5% retinol. Use"),
        TranscriptSegment(id=1, start=1.5, end=4.0, text="it nightly for smooth skin."),
    ]
    res_ab = reflow_fragmented_segments(abbrev, force=True, duration=5.0)
    assert any("Dr. Smith recommends 2.5% retinol." in s.text for s in res_ab)
    assert all(res_ab[i].end <= res_ab[i + 1].start for i in range(len(res_ab) - 1))

    # CJK punctuation splitting
    cjk = [
        TranscriptSegment(id=0, start=0.0, end=2.5, text="这款保温杯非常好用。每天"),
        TranscriptSegment(id=1, start=1.4, end=4.0, text="都能保热十二小时！"),
    ]
    res_cjk = reflow_fragmented_segments(cjk, force=True, duration=4.5)
    assert len(res_cjk) == 2
    assert res_cjk[0].text == "这款保温杯非常好用。"
    assert res_cjk[1].text == "每天都能保热十二小时！"
    assert res_cjk[0].end <= res_cjk[1].start


def test_translator_protects_brands_and_specs_across_niches() -> None:
    # Skincare brand + formula
    prot1, map1 = _protect_untranslatable_spans("The Ordinary Hyaluronic Acid 2% + B5 Serum.", "vi")
    assert map1
    assert "The Ordinary" not in prot1
    assert _restore_protected_spans(prot1, map1) == "The Ordinary Hyaluronic Acid 2% + B5 Serum."

    # Tech product mid-sentence
    prot2, map2 = _protect_untranslatable_spans("Check out this Apple Watch Ultra 2 with USB-C charging.", "vi")
    assert any("Apple Watch Ultra 2" in v for v in map2.values())
    assert any("USB-C" in v for v in map2.values())
    # Whitespace/case-tolerant restoration after MT
    mangled = prot2.lower().replace("zxq", "zxq ").replace("qxz", " qxz")
    restored2 = _restore_protected_spans(mangled, map2)
    assert restored2 is not None
    assert "Apple Watch Ultra 2" in restored2 and "USB-C" in restored2

    # Missing placeholder returns None so caller triggers safe fallback
    assert _restore_protected_spans("missing placeholder text", {"0": "Dyson Airwrap"}) is None

    # Regular prose & ALL-CAPS shouting are NOT over-protected
    p_prose, m_prose = _protect_untranslatable_spans("Winter skin feeling tight and dull? Tell me below.", "vi")
    assert m_prose == {}
    assert p_prose == "Winter skin feeling tight and dull? Tell me below."

    p_caps, m_caps = _protect_untranslatable_spans("BUY THIS AMAZING DEAL RIGHT NOW!", "vi")
    assert m_caps == {}
    assert p_caps == "BUY THIS AMAZING DEAL RIGHT NOW!"

    # Generic numbered labels ("Line 0", "Step 1", "Day 3") must NOT be treated as brands
    for generic in ("Line 0", "Step 1", "Day 3"):
        p_gen, m_gen = _protect_untranslatable_spans(generic, "vi")
        assert m_gen == {}, f"Unexpectedly protected {generic!r}: {m_gen}"
        assert p_gen == generic

    # CamelCase brands + model numbers ARE protected
    p_cam, m_cam = _protect_untranslatable_spans("New iPhone 16 Pro Max camera test.", "vi")
    assert any("iPhone 16 Pro Max" in v for v in m_cam.values())

    # Post-processing capitalizes lowercase start and fixes punctuation spacing
    assert _postprocess_translation("làn da căng mọng , rất mượt .") == "Làn da căng mọng, rất mượt."
    assert _postprocess_translation("iPhone 16 rất đẹp") == "iPhone 16 rất đẹp"


def test_ass_subtitle_generator_guarantees_non_overlapping_events(tmp_path: Path) -> None:
    overlapping = [
        {"start": 0.12, "end": 4.04, "text": "Câu thứ nhất dài"},
        {"start": 1.80, "end": 6.80, "text": "Câu thứ hai chồng lên"},
        {"start": 1.80, "end": 5.00, "text": "Câu trùng thời điểm bắt đầu"},
        {"start": 4.04, "end": 8.60, "text": "Câu thứ tư"},
    ]
    sanitized = sanitize_subtitle_timeline(overlapping)
    assert len(sanitized) == 4
    for i in range(len(sanitized) - 1):
        assert sanitized[i]["end"] <= sanitized[i + 1]["start"]

    ass_path = tmp_path / "non_overlap.ass"
    generate_ass_subtitles(
        overlapping,
        ass_path,
        720,
        1280,
        style="karaoke_highlight",
        position="bottom",
        language="vi",
    )
    dialogues = [ln for ln in ass_path.read_text(encoding="utf-8").splitlines() if ln.startswith("Dialogue:")]
    assert len(dialogues) == 4
    spans = []
    for line in dialogues:
        parts = line.split(",", 9)
        spans.append((_parse_ass_time(parts[1]), _parse_ass_time(parts[2])))
    for i in range(len(spans) - 1):
        assert spans[i][0] < spans[i][1]
        assert spans[i][1] <= spans[i + 1][0], f"Overlap detected: {spans[i]} vs {spans[i+1]}"


def test_box_tracker_filters_product_labels_expands_hardsub_and_time_gates() -> None:
    dets: list[RawDetection] = []
    # Persistent #ad watermark across 30 frames (0.0 -> 14.5s at 2fps)
    for i in range(30):
        dets.append(RawDetection(timestamp=i * 0.5, x=650, y=18, w=55, h=29, text="#ad", score=0.98))

    # Dynamic centered hardsub ONLY during 0.5s -> 11.5s (clean beauty shot 12.0s -> 15.0s!)
    words = [
        "Winter", "feeling", "tight", "Tell", "below", "Ordinary", "Hyaluronic",
        "Acid", "B5", "serum", "few", "onto", "skin", "morning", "night",
        "fresh", "dewy", "Exact", "product", "bio",
    ]
    for idx, word in enumerate(words):
        ts = 0.5 + idx * 0.55
        w = 390 if word == "Hyaluronic" else 180
        x = 360 - w // 2
        dets.append(RawDetection(timestamp=ts, x=x, y=732, w=w, h=74, text=word, score=0.99))

    # False-positive moving physical bottle label ("Ordinary.") in 2 frames at y=970
    dets.append(RawDetection(timestamp=0.8, x=221, y=967, w=110, h=64, text="Ordinary.", score=0.98))
    dets.append(RawDetection(timestamp=1.2, x=236, y=974, w=108, h=61, text="Ordinary.", score=0.98))

    regions = stabilize_mask_regions(
        dets,
        width=720,
        height=1280,
        duration=15.0,
        padding_px=10,
        frames_scanned=30,
        sample_fps=2.0,
    )
    # Bottle label MUST be filtered out -> only 1 hardsub + 1 watermark!
    assert len(regions) == 2
    sub = next(r for r in regions if r.kind == "hardsub")
    wm = next(r for r in regions if r.kind == "watermark")

    # Wide word "Hyaluronic" (165..555) + outline margin must be fully covered symmetrically
    assert sub.x <= 135
    assert (sub.x + sub.w) >= 585
    # Temporal gating: clean closing frames (12.5..15.0) must NOT be blurred
    assert sub.always_on is False
    assert len(sub.active_intervals) >= 1
    assert sub.end_time < 13.5
    # Persistent watermark stays always_on
    assert wm.always_on is True

    # Default detection method is now seamless 'inpaint' (handled by OpenCV, not FFmpeg filter_complex)
    assert all(r.method == "inpaint" for r in regions)
    ffmpeg_regions = [r.model_copy(update={"method": "boxblur"}) for r in regions]
    fc, lbl = build_mask_filter_complex(ffmpeg_regions, 720, 1280)
    assert fc is not None and lbl == "vout"
    assert "enable='between(t," in fc
    assert "boxblur=" in fc and ":2:" in fc


def test_overlay_safe_zone_margins_survive_stage5_max_zoom() -> None:
    cfg = MarketingOverlayConfig(
        watermark_text="@ReviewChuanVN",
        watermark_position="top_right",
        price_badge_text="Deal Hot - Freeship",
        price_badge_position="top_left",
        social_proof_text="* 4.9/5 | Review thực tế",
        social_proof_position="top_center",
    )
    for w, h in [(720, 1280), (1080, 1920), (360, 640)]:
        filters = build_marketing_overlay_filters(cfg, w, h, language="vi")
        assert len(filters) == 3

        # Extract x, y, boxborderw for price_badge (top_left) and social_proof (top_center)
        price_f = filters[1]
        social_f = filters[2]

        bx = int(re.search(r":x=(\d+)", price_f).group(1))  # type: ignore[union-attr]
        by = int(re.search(r":y=(\d+)", price_f).group(1))  # type: ignore[union-attr]
        bbw = int(re.search(r":boxborderw=(\d+)", price_f).group(1))  # type: ignore[union-attr]
        # Outer edge of box (x - bbw, y - bbw) must survive 6% zoom (3% crop per edge)
        assert (bx - bbw) >= int(w * 0.035)
        assert (by - bbw) >= int(h * 0.045)

        sy = int(re.search(r":y=(\d+)", social_f).group(1))  # type: ignore[union-attr]
        sbw = int(re.search(r":boxborderw=(\d+)", social_f).group(1))  # type: ignore[union-attr]
        # Social proof sits cleanly below the top-left badge without collision
        assert (sy - sbw) > (by + bbw)


def test_storyboard_fallback_avoids_raw_english_titles_and_broken_fragments(monkeypatch) -> None:
    monkeypatch.setattr(settings, "gemini_api_key", "")
    monkeypatch.setattr(settings, "groq_api_key", "")
    monkeypatch.setattr(settings, "ollama_model", "")

    scenes = [
        SceneShot(scene_id=0, start=0.0, end=3.5, duration=3.5, role_hint="hook", transcript_snippet="tôi bên dưới. Axit Hyaluronic thông thường 2% +"),
        SceneShot(scene_id=1, start=3.5, end=7.0, duration=3.5, role_hint="body", transcript_snippet="da ẩm vào buổi sáng và buổi tối. đầy đặn,"),
        SceneShot(scene_id=2, start=7.0, end=11.0, duration=4.0, role_hint="body", transcript_snippet="Thoa vài giọt lên da ẩm sáng và tối giúp da căng mịn."),
        SceneShot(scene_id=3, start=11.0, end=15.0, duration=4.0, role_hint="cta", transcript_snippet="Exact product is linked in my bio."),
    ]
    plans, engine = plan_logical_variants(
        scenes,
        count=2,
        target_language="vi",
        original_title="Winter Skin Feeling Tight? ❄️ The Ordinary Hyaluronic Acid 2% + B5 #Shorts",
    )
    assert engine == "heuristic_fallback"
    assert len(plans) == 2

    for p in plans:
        for seg in p.script_segments:
            assert "Winter Skin" not in seg.text
            assert not seg.text.endswith("+")
            assert not seg.text.startswith("tôi bên dưới")
            assert not seg.text.startswith("da ẩm")


def test_stage3_to_stage5_clean_handoff_resyncs_subtitles_and_overlays(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(settings, "data_dir", str(tmp_path / "data"))
    monkeypatch.setattr(settings, "gemini_api_key", "")
    monkeypatch.setattr(settings, "groq_api_key", "")

    ffmpeg = resolve_ffmpeg_path()
    assert ffmpeg

    store = JobStore()
    job = store.create_job(job_id="job_handoff", source_item={"title": "Bình giữ nhiệt thông minh"})
    job_dir = store.get_job_dir(job.job_id)

    # Create synthetic 3s vertical clip
    source_mp4 = job_dir / "source.mp4"
    proc = subprocess.run(
        [
            ffmpeg, "-y",
            "-f", "lavfi", "-i", "color=c=0x263238:s=360x640:d=3.0:r=25",
            "-f", "lavfi", "-i", "sine=f=440:d=3.0",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest",
            "-movflags", "+faststart", str(source_mp4),
        ],
        capture_output=True, text=True, check=False,
    )
    assert proc.returncode == 0, proc.stderr

    # Seed overlapping translations to also prove end-to-end ASS sanitization
    trans_dir = job_dir / "translations"
    trans_dir.mkdir(parents=True, exist_ok=True)
    (trans_dir / "vi.json").write_text(
        json.dumps({
            "target_language": "vi",
            "segments": [
                {"id": 0, "start": 0.0, "end": 2.2, "text": "One", "translated_text": "Câu một trên master"},
                {"id": 1, "start": 1.1, "end": 2.9, "text": "Two", "translated_text": "Câu hai chồng giờ"},
            ],
        }, ensure_ascii=False),
        encoding="utf-8",
    )

    regions = [
        MaskRegion(
            id="hardsub_1",
            kind="hardsub",
            label="Old sub",
            x=40,
            y=380,
            w=280,
            h=60,
            always_on=False,
            start_time=0.0,
            end_time=2.0,
            active_intervals=[(0.0, 2.0)],
            method="boxblur",
            blur_strength=16,
            enabled=True,
        )
    ]
    sub_cfg = SubtitleBurnConfig(enabled=True, style="karaoke_highlight", position="bottom", target_language="vi")
    ovl_cfg = MarketingOverlayConfig(
        watermark_text="@ShopTest",
        price_badge_text="Deal Hot",
        social_proof_text="* 4.9/5 | Uy tín",
    )

    master_mp4, master_meta, applied, _, sub_burned, ovl_cnt = render_masked_master_ex(
        job_dir,
        regions,
        use_stage2_audio=False,
        subtitle=sub_cfg,
        overlay=ovl_cfg,
    )
    assert master_mp4.is_file()
    assert applied == 1 and sub_burned is True and ovl_cnt == 3
    assert (job_dir / "master_nosub.mp4").is_file()
    assert (job_dir / "stage3_render_config.json").is_file()
    assert master_meta.video_codec == "h264"

    # Build a fake MP3 for Stage 5 TTS
    mp3_proc = subprocess.run(
        [
            ffmpeg, "-y", "-f", "lavfi", "-i", "sine=f=360:d=0.9",
            "-c:a", "libmp3lame", "-b:a", "96k", "-f", "mp3", "pipe:1",
        ],
        capture_output=True, check=False,
    )
    assert mp3_proc.returncode == 0
    fake_mp3 = mp3_proc.stdout

    async def fake_synth(voice_id: str, text: str, rate: str = "+0%", pitch: str = "+0Hz") -> bytes:
        return fake_mp3

    monkeypatch.setattr(tts_sync, "synthesize_voice_sample", fake_synth)

    scenes = [
        SceneShot(scene_id=0, start=0.0, end=1.0, duration=1.0, role_hint="hook", transcript_snippet="Mở đầu"),
        SceneShot(scene_id=1, start=1.0, end=2.0, duration=1.0, role_hint="body", transcript_snippet="Chi tiết"),
        SceneShot(scene_id=2, start=2.0, end=3.0, duration=1.0, role_hint="cta", transcript_snippet="Đặt ngay"),
    ]
    plans, _ = plan_logical_variants(scenes, count=1, target_language="vi", original_title="Bình giữ nhiệt")

    variants = asyncio.run(
        build_variant_videos(
            job=job,
            job_dir=job_dir,
            source_video=master_mp4,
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
    v_path = job_dir / "variants" / variants[0].filename
    v_meta = probe_video(v_path)
    assert v_meta.width == 360 and v_meta.height == 640
    assert v_meta.video_codec == "h264" and v_meta.audio_codec == "aac"
    assert v_meta.has_faststart is True
    assert not list((job_dir / "variants" / "_tmp").glob("*")) if (job_dir / "variants" / "_tmp").exists() else True


def test_asr_reflow_handles_mixed_cjk_english_and_non_overlapping_cjk() -> None:
    # Mixed CJK + space-delimited English brand name must still split at CJK sentence end '。'
    mixed = [
        TranscriptSegment(id=0, start=0.0, end=2.5, text="这款 The Ordinary 精华非常好用。每天"),
        TranscriptSegment(id=1, start=1.4, end=4.0, text="早晚涂两滴就行！"),
    ]
    res_mixed = reflow_fragmented_segments(mixed, force=True, duration=4.5)
    assert len(res_mixed) == 2
    assert res_mixed[0].text == "这款 The Ordinary 精华非常好用。"
    assert res_mixed[1].text == "每天早晚涂两滴就行！"
    assert res_mixed[0].end <= res_mixed[1].start

    # Non-overlapping Whisper CJK mid-sentence split must auto-trigger reflow even with force=False
    whisper_cjk = [
        TranscriptSegment(id=0, start=0.0, end=2.0, text="这款保温杯非常好用。每天"),
        TranscriptSegment(id=1, start=2.1, end=4.0, text="都能保热十二小时！"),
    ]
    res_w = reflow_fragmented_segments(whisper_cjk, force=False, duration=4.5)
    assert len(res_w) == 2
    assert res_w[0].text == "这款保温杯非常好用。"
    assert res_w[1].text == "每天都能保热十二小时！"


def test_translator_does_not_overprotect_title_case_prose_and_keeps_specs_intact() -> None:
    # Title-Case English sentences must NOT be treated as untranslatable brand names
    for title_prose in (
        "Best Morning Skincare Routine For Dry Skin",
        "Winter Skin Feeling Tight?",
        "The Best Way To Fix Dry Skin",
        "5 Ways To Save Money Today",
    ):
        prot, mapping = _protect_untranslatable_spans(title_prose, "vi")
        assert mapping == {}, f"Over-protected Title-Case prose {title_prose!r}: {mapping}"
        assert prot == title_prose

    # Plus sign in SPF 50+ and hyphenated model codes (WH-1000XM5) must be preserved completely
    prot_spf, map_spf = _protect_untranslatable_spans("Try La Roche-Posay Anthelios SPF 50+ sunscreen.", "vi")
    assert "SPF 50+" in map_spf.values()
    assert _restore_protected_spans(prot_spf, map_spf) == "Try La Roche-Posay Anthelios SPF 50+ sunscreen."

    prot_sony, map_sony = _protect_untranslatable_spans("Unboxing the new Sony WH-1000XM5 headphones.", "vi")
    assert "Sony WH-1000XM5" in map_sony.values()
    assert _restore_protected_spans(prot_sony, map_sony) == "Unboxing the new Sony WH-1000XM5 headphones."

    # Starter adjective "New" should remain outside the brand placeholder
    prot_ip, map_ip = _protect_untranslatable_spans("New iPhone 16 Pro Max camera test.", "vi")
    assert prot_ip.startswith("New ")
    assert "iPhone 16 Pro Max" in map_ip.values()


def test_box_tracker_eliminates_transient_corner_labels_ocr_typos_and_time_gates_bouncing_watermarks() -> None:
    dets: list[RawDetection] = [
        # Centered hardsub from 0..9.5s (gap 10..15s)
        *[RawDetection(timestamp=i * 0.5, x=260, y=730, w=200, h=70, text=f"word{i}", score=0.98) for i in range(20)],
        # 1-frame wall poster in top 22% (not a watermark)
        RawDetection(timestamp=3.0, x=40, y=100, w=120, h=40, text="SALE", score=0.85),
        # 1-frame far-left bottle label at same y as hardsub (must NOT merge or become always_on watermark)
        RawDetection(timestamp=4.0, x=12, y=735, w=95, h=55, text="BOTTLE", score=0.90),
        # 2-frame centered static product label
        RawDetection(timestamp=6.0, x=305, y=1020, w=110, h=45, text="NIVEA", score=0.92),
        RawDetection(timestamp=6.5, x=310, y=1025, w=110, h=45, text="NIVEA", score=0.92),
        # 3-frame drifting bottle label with 3 different OCR typo readings
        RawDetection(timestamp=1.0, x=210, y=910, w=114, h=64, text="Oordinary.", score=0.88),
        RawDetection(timestamp=1.5, x=230, y=960, w=116, h=63, text="0rdinary.", score=0.91),
        RawDetection(timestamp=2.0, x=255, y=990, w=107, h=58, text="ordinary.", score=0.95),
        # Real bouncing TikTok watermark: top-left 0..5.5s, bottom-right 8..13.5s
        *[RawDetection(timestamp=i * 0.5, x=20, y=20, w=140, h=36, text="@creator", score=0.97) for i in range(12)],
        *[RawDetection(timestamp=8.0 + i * 0.5, x=550, y=1180, w=140, h=36, text="@creator", score=0.97) for i in range(12)],
    ]
    regs = stabilize_mask_regions(dets, width=720, height=1280, duration=15.0, frames_scanned=30, sample_fps=2.0)
    assert len(regs) == 3  # 1 hardsub + 2 bouncing watermark corners; ALL 4 scene labels dropped!
    hardsubs = [r for r in regs if r.kind == "hardsub"]
    watermarks = [r for r in regs if r.kind == "watermark"]
    assert len(hardsubs) == 1
    assert hardsubs[0].w < 300  # Tight centered box, not dragged to far-left
    assert len(watermarks) == 2
    # Bouncing watermarks must be time-gated, NOT always_on across the whole video
    assert all(wm.always_on is False and len(wm.active_intervals) >= 1 for wm in watermarks)
    assert all("SALE" not in wm.sample_texts for wm in watermarks)


def test_subtitle_wrapping_preserves_long_vietnamese_and_wraps_cjk_and_tiny_boxblur_succeeds(tmp_path: Path) -> None:
    from app.services.stage3_masking.subtitle_burner import _format_karaoke_text, _wrap_ass_lines

    long_vi = (
        "Đây là một câu tiếng Việt rất dài dùng để kiểm tra xem phụ đề có bị cắt mất đoạn cuối "
        "khi vượt quá ba dòng trên màn hình dọc hay không nhé các bạn ơi."
    )
    wrapped_vi = _wrap_ass_lines(long_vi, 28)
    assert "các bạn ơi." in wrapped_vi
    kar_vi = _format_karaoke_text(long_vi, 4.0, 28)
    assert "ơi." in kar_vi
    assert all(len(re.sub(r"\{\\kf\d+\}", "", ln)) <= 34 for ln in kar_vi.split(r"\N"))

    long_cjk = "这款保温杯非常好用每天都能保热十二小时而且外观非常时尚轻便适合上班族和学生党随身携带"
    assert r"\N" in _wrap_ass_lines(long_cjk, 28)
    assert r"\N" in _format_karaoke_text(long_cjk, 4.0, 28)

    # Same-corner overlays stack vertically instead of colliding
    cfg = MarketingOverlayConfig(
        watermark_text="@MyShop",
        watermark_position="top_left",
        price_badge_text="Deal 99K",
        price_badge_position="top_left",
        social_proof_text="* 4.9/5",
        social_proof_position="top_center",
    )
    ovl_filters = build_marketing_overlay_filters(cfg, 720, 1280, language="vi")
    wy = int(re.search(r":y=(\d+)", ovl_filters[0]).group(1))  # type: ignore[union-attr]
    py = int(re.search(r":y=(\d+)", ovl_filters[1]).group(1))  # type: ignore[union-attr]
    sy = int(re.search(r":y=(\d+)", ovl_filters[2]).group(1))  # type: ignore[union-attr]
    assert py > wy + 20
    assert sy > py + 20

    # Tiny 4x4 boxblur must succeed in FFmpeg without chroma_radius crash
    ffmpeg = resolve_ffmpeg_path()
    assert ffmpeg
    tiny = MaskRegion(id="tiny", kind="manual", label="tiny", x=20, y=20, w=4, h=4, method="boxblur", blur_strength=22)
    fc, lbl = build_mask_filter_complex([tiny], 360, 640)
    assert fc and lbl
    p = subprocess.run(
        [
            ffmpeg, "-y", "-f", "lavfi", "-i", "color=c=blue:s=360x640:d=0.2:r=10",
            "-filter_complex", fc, "-map", f"[{lbl}]", "-f", "null", "-",
        ],
        capture_output=True, text=True, check=False,
    )
    assert p.returncode == 0, p.stderr


def test_vocal_separator_prepends_resolved_ffmpeg_dir_to_path(tmp_path: Path, monkeypatch) -> None:
    from app.services.stage2_dubbing import vocal_separator

    resolved_ffmpeg = resolve_ffmpeg_path()
    assert resolved_ffmpeg
    ffmpeg_dir = str(Path(resolved_ffmpeg).resolve().parent)
    norm_ffmpeg_dir = os.path.normcase(os.path.normpath(ffmpeg_dir))

    # 1. ensure_ffmpeg_in_path works when PATH is empty and is idempotent
    monkeypatch.setenv("PATH", "")
    assert ensure_ffmpeg_in_path() == resolved_ffmpeg
    entries = [p for p in os.environ["PATH"].split(os.pathsep) if p]
    assert os.path.normcase(os.path.normpath(entries[0])) == norm_ffmpeg_dir
    path_after_first = os.environ["PATH"]
    ensure_ffmpeg_in_path()
    assert os.environ["PATH"] == path_after_first
    assert shutil.which("ffmpeg") is not None

    # 2. _run_audio_separator prepends ffmpeg_dir to PATH BEFORE instantiating Separator
    monkeypatch.setenv("PATH", str(tmp_path))
    observed_in_separator: dict[str, object] = {}

    class _FakeSeparator:
        def __init__(self, output_dir: str, model_file_dir: str, output_format: str = "WAV") -> None:
            self.output_dir = Path(output_dir)
            cur_entries = [p for p in os.environ.get("PATH", "").split(os.pathsep) if p]
            observed_in_separator["first_path_entry"] = cur_entries[0] if cur_entries else ""
            observed_in_separator["which_ffmpeg"] = shutil.which("ffmpeg")

        def load_model(self, model_filename: str) -> None:
            observed_in_separator["model_filename"] = model_filename

        def separate(self, audio_path: str) -> list[str]:
            voc = self.output_dir / "clip_(Vocals).wav"
            inst = self.output_dir / "clip_(Instrumental).wav"
            voc.write_bytes(b"RIFF0000WAVE")
            inst.write_bytes(b"RIFF0000WAVE")
            return [voc.name, inst.name]

    fake_pkg = types.ModuleType("audio_separator")
    fake_sub = types.ModuleType("audio_separator.separator")
    fake_sub.Separator = _FakeSeparator  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "audio_separator", fake_pkg)
    monkeypatch.setitem(sys.modules, "audio_separator.separator", fake_sub)
    monkeypatch.setattr(settings, "data_dir", str(tmp_path / "data"))

    audio_in = tmp_path / "audio_stereo.wav"
    audio_in.write_bytes(b"RIFF0000WAVE")
    bgm_out, voc_out = vocal_separator._run_audio_separator(audio_in, tmp_path / "job_sep")
    assert bgm_out.is_file() and voc_out.is_file()
    assert os.path.normcase(os.path.normpath(str(observed_in_separator["first_path_entry"]))) == norm_ffmpeg_dir
    assert observed_in_separator["which_ffmpeg"] is not None
    assert (
        os.path.normcase(os.path.normpath(str(Path(str(observed_in_separator["which_ffmpeg"])).resolve().parent)))
        == norm_ffmpeg_dir
    )

    # 3. _run_demucs also prepends ffmpeg_dir to PATH before launching demucs subprocess
    monkeypatch.setenv("PATH", str(tmp_path))
    demucs_observed: dict[str, str] = {}

    def _fake_demucs_run(cmd, **kwargs):
        cur_entries = [p for p in os.environ.get("PATH", "").split(os.pathsep) if p]
        demucs_observed["first_path_entry"] = cur_entries[0] if cur_entries else ""
        out_dir = Path(cmd[cmd.index("-o") + 1]) / "htdemucs" / Path(cmd[-1]).stem
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "vocals.wav").write_bytes(b"RIFF0000WAVE")
        (out_dir / "no_vocals.wav").write_bytes(b"RIFF0000WAVE")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(vocal_separator.subprocess, "run", _fake_demucs_run)
    d_bgm, d_voc = vocal_separator._run_demucs(audio_in, tmp_path / "job_demucs")
    assert d_bgm.is_file() and d_voc.is_file()
    assert os.path.normcase(os.path.normpath(demucs_observed["first_path_entry"])) == norm_ffmpeg_dir

    # 4. ensure_ffmpeg_in_path never prepends CWD when resolved binary is missing/bare,
    #    and temp dirs are cleaned up when audio_separator or demucs fails mid-run.
    import app.config as app_config

    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setattr(app_config, "resolve_ffmpeg_path", lambda: "ffmpeg")
    monkeypatch.setattr(app_config, "resolve_ffprobe_path", lambda: None)
    assert app_config.ensure_ffmpeg_in_path() == "ffmpeg"
    assert os.environ["PATH"] == str(tmp_path)

    monkeypatch.setattr(app_config, "resolve_ffmpeg_path", lambda: resolved_ffmpeg)
    monkeypatch.setattr(app_config, "resolve_ffprobe_path", lambda: resolved_ffmpeg)

    class _FailingSeparator(_FakeSeparator):
        def separate(self, audio_path: str) -> list[str]:
            (self.output_dir / "partial.wav").write_bytes(b"partial")
            raise RuntimeError("boom mid-separation")

    fake_sub.Separator = _FailingSeparator  # type: ignore[attr-defined]
    fail_sep_dir = tmp_path / "job_sep_fail"
    try:
        vocal_separator._run_audio_separator(audio_in, fail_sep_dir)
        assert False, "Expected RuntimeError from _FailingSeparator"
    except RuntimeError:
        pass
    assert not (fail_sep_dir / "_sep_tmp").exists()

    def _timeout_demucs(cmd, **kwargs):
        raise subprocess.TimeoutExpired(cmd, timeout=120)

    monkeypatch.setattr(vocal_separator.subprocess, "run", _timeout_demucs)
    fail_demucs_dir = tmp_path / "job_demucs_fail"
    try:
        vocal_separator._run_demucs(audio_in, fail_demucs_dir)
        assert False, "Expected TimeoutExpired from demucs"
    except subprocess.TimeoutExpired:
        pass
    assert not (fail_demucs_dir / "_demucs_tmp").exists()


def test_overlays_avoid_active_subtitle_bands_and_wire_through_stage3_and_stage5(
    tmp_path: Path, monkeypatch
) -> None:
    def _extract_y_and_border(drawtext_expr: str) -> tuple[str, int, int]:
        y_m = re.search(r":y=([^:]+)$", drawtext_expr)
        bw_m = re.search(r":boxborderw=(\d+)", drawtext_expr)
        fs_m = re.search(r":fontsize=(\d+)", drawtext_expr)
        assert y_m and bw_m and fs_m, drawtext_expr
        return y_m.group(1), int(bw_m.group(1)), int(fs_m.group(1))

    for w, h in [(360, 640), (720, 1280), (1080, 1920)]:
        # 1. bottom_center social proof avoids bottom subtitle band
        ovl_bottom = MarketingOverlayConfig(
            social_proof_text="* 4.9/5 | Review thực tế",
            social_proof_position="bottom_center",
        )
        sub_bottom = SubtitleBurnConfig(enabled=True, style="karaoke_highlight", position="bottom", font_scale=1.0)
        sub_band_b = estimate_subtitle_vertical_band(sub_bottom, w, h)
        assert sub_band_b is not None
        sub_top_b, sub_bot_b = sub_band_b

        f_no_sub = build_marketing_overlay_filters(ovl_bottom, w, h, language="vi", subtitle=None)
        f_disabled = build_marketing_overlay_filters(
            ovl_bottom, w, h, language="vi", subtitle=SubtitleBurnConfig(enabled=False, position="bottom")
        )
        f_middle = build_marketing_overlay_filters(
            ovl_bottom, w, h, language="vi", subtitle=SubtitleBurnConfig(enabled=True, position="middle")
        )
        f_with_sub = build_marketing_overlay_filters(ovl_bottom, w, h, language="vi", subtitle=sub_bottom)
        assert f_no_sub == f_disabled == f_middle

        y_no, bw_no, _ = _extract_y_and_border(f_no_sub[0])
        y_yes, bw_yes, fs_yes = _extract_y_and_border(f_with_sub[0])
        pad_no = int(re.match(r"h-th-(\d+)$", y_no).group(1))  # type: ignore[union-attr]
        pad_yes = int(re.match(r"h-th-(\d+)$", y_yes).group(1))  # type: ignore[union-attr]
        assert pad_yes > pad_no
        # Outer bottom edge of social proof box must sit strictly above subtitle top edge
        outer_bottom = h - (pad_yes - bw_yes)
        outer_top = outer_bottom - (fs_yes + 2 * bw_yes)
        assert outer_bottom < sub_top_b, f"bottom_center overlapped bottom sub at {w}x{h}: {outer_bottom} vs {sub_top_b}"
        assert outer_top > 0

        # 2. top_center social proof avoids top subtitle band
        ovl_top = MarketingOverlayConfig(
            social_proof_text="* 4.9/5 | Review thực tế",
            social_proof_position="top_center",
        )
        sub_top_cfg = SubtitleBurnConfig(enabled=True, style="karaoke_highlight", position="top", font_scale=1.0)
        sub_band_t = estimate_subtitle_vertical_band(sub_top_cfg, w, h)
        assert sub_band_t is not None
        _, sub_bot_t = sub_band_t

        ft_no_sub = build_marketing_overlay_filters(ovl_top, w, h, language="vi", subtitle=None)
        ft_with_sub = build_marketing_overlay_filters(ovl_top, w, h, language="vi", subtitle=sub_top_cfg)
        yt_no, _, _ = _extract_y_and_border(ft_no_sub[0])
        yt_yes, bwt_yes, fst_yes = _extract_y_and_border(ft_with_sub[0])
        assert int(yt_yes) > int(yt_no)
        outer_top_t = int(yt_yes) - bwt_yes
        assert outer_top_t > sub_bot_t, f"top_center overlapped top sub at {w}x{h}: {outer_top_t} vs {sub_bot_t}"
        assert outer_top_t + fst_yes + 2 * bwt_yes < h

    # 3. Stacked corner badges on 360x640 do not collide with active top/bottom subtitle bands
    stacked_bottom = MarketingOverlayConfig(
        watermark_text="@Shop",
        watermark_position="bottom_left",
        price_badge_text="99K",
        price_badge_position="bottom_left",
    )
    sb_360 = SubtitleBurnConfig(enabled=True, style="karaoke_highlight", position="bottom")
    st_band_b = estimate_subtitle_vertical_band(sb_360, 360, 640)
    assert st_band_b is not None
    for expr in build_marketing_overlay_filters(stacked_bottom, 360, 640, language="vi", subtitle=sb_360):
        y_s, bw, fs = _extract_y_and_border(expr)
        pad = int(re.match(r"h-th-(\d+)$", y_s).group(1))  # type: ignore[union-attr]
        box_bottom = 640 - (pad - bw)
        box_top = box_bottom - (fs + 2 * bw)
        assert box_bottom <= st_band_b[0] or box_top >= st_band_b[1]

    stacked_top = MarketingOverlayConfig(
        watermark_text="@Shop",
        watermark_position="top_left",
        price_badge_text="99K",
        price_badge_position="top_left",
    )
    st_360 = SubtitleBurnConfig(enabled=True, style="karaoke_highlight", position="top")
    st_band_t = estimate_subtitle_vertical_band(st_360, 360, 640)
    assert st_band_t is not None
    for expr in build_marketing_overlay_filters(stacked_top, 360, 640, language="vi", subtitle=st_360):
        y_s, bw, fs = _extract_y_and_border(expr)
        box_top = int(y_s) - bw
        box_bottom = box_top + (fs + 2 * bw)
        assert box_bottom <= st_band_t[0] or box_top >= st_band_t[1]

    # 4. Verify both video_masker and variant_builder pass active SubtitleBurnConfig to build_marketing_overlay_filters
    from app.services.stage3_masking import video_masker
    from app.services.stage5_variants import variant_builder

    monkeypatch.setattr(settings, "data_dir", str(tmp_path / "data"))
    monkeypatch.setattr(settings, "gemini_api_key", "")
    monkeypatch.setattr(settings, "groq_api_key", "")

    ffmpeg = resolve_ffmpeg_path()
    assert ffmpeg

    store = JobStore()
    job = store.create_job(job_id="job_ovl_sub_wire", source_item={"title": "Test"})
    job_dir = store.get_job_dir(job.job_id)
    source_mp4 = job_dir / "source.mp4"
    p = subprocess.run(
        [
            ffmpeg, "-y",
            "-f", "lavfi", "-i", "color=c=0x1e293b:s=360x640:d=2.0:r=25",
            "-f", "lavfi", "-i", "sine=f=440:d=2.0",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest",
            "-movflags", "+faststart", str(source_mp4),
        ],
        capture_output=True, text=True, check=False,
    )
    assert p.returncode == 0, p.stderr

    trans_dir = job_dir / "translations"
    trans_dir.mkdir(parents=True, exist_ok=True)
    (trans_dir / "vi.json").write_text(
        json.dumps(
            {
                "target_language": "vi",
                "segments": [{"id": 0, "start": 0.0, "end": 1.8, "text": "Hi", "translated_text": "Xin chào"}],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    seen_stage3: list[tuple[SubtitleBurnConfig | None, object]] = []
    seen_stage5: list[tuple[SubtitleBurnConfig | None, object]] = []
    orig_builder = build_marketing_overlay_filters

    def _spy_stage3(*args, **kwargs):
        seen_stage3.append((kwargs.get("subtitle"), kwargs.get("subtitle_segments")))
        return orig_builder(*args, **kwargs)

    def _spy_stage5(*args, **kwargs):
        seen_stage5.append((kwargs.get("subtitle"), kwargs.get("subtitle_segments")))
        return orig_builder(*args, **kwargs)

    monkeypatch.setattr(video_masker, "build_marketing_overlay_filters", _spy_stage3)
    monkeypatch.setattr(variant_builder, "build_marketing_overlay_filters", _spy_stage5)

    sub_cfg = SubtitleBurnConfig(enabled=True, style="karaoke_highlight", position="bottom", target_language="vi")
    ovl_cfg = MarketingOverlayConfig(
        social_proof_text="* 4.9/5 | Uy tín",
        social_proof_position="bottom_center",
    )
    master_mp4, _, _, _, sub_burned, ovl_cnt = render_masked_master_ex(
        job_dir,
        [],
        use_stage2_audio=False,
        subtitle=sub_cfg,
        overlay=ovl_cfg,
    )
    assert sub_burned is True and ovl_cnt == 1
    assert len(seen_stage3) == 1
    assert seen_stage3[0][0] is not None and seen_stage3[0][0].position == "bottom"
    assert isinstance(seen_stage3[0][1], list) and len(seen_stage3[0][1]) == 1

    mp3_proc = subprocess.run(
        [ffmpeg, "-y", "-f", "lavfi", "-i", "sine=f=360:d=0.6", "-c:a", "libmp3lame", "-b:a", "96k", "-f", "mp3", "pipe:1"],
        capture_output=True, check=False,
    )
    assert mp3_proc.returncode == 0
    fake_mp3 = mp3_proc.stdout

    async def _fake_synth(voice_id: str, text: str, rate: str = "+0%", pitch: str = "+0Hz") -> bytes:
        return fake_mp3

    monkeypatch.setattr(tts_sync, "synthesize_voice_sample", _fake_synth)
    scenes = [
        SceneShot(scene_id=0, start=0.0, end=1.0, duration=1.0, role_hint="hook", transcript_snippet="Mở đầu"),
        SceneShot(scene_id=1, start=1.0, end=2.0, duration=1.0, role_hint="cta", transcript_snippet="Đặt ngay"),
    ]
    plans, _ = plan_logical_variants(scenes, count=1, target_language="vi", original_title="Test")
    asyncio.run(
        build_variant_videos(
            job=job,
            job_dir=job_dir,
            source_video=master_mp4,
            scenes=scenes,
            plans=plans,
            target_language="vi",
            voice_id="vi-VN-HoaiMyNeural",
            keep_bgm=False,
            enable_visual_variations=False,
            append=False,
        )
    )
    assert len(seen_stage5) == 1
    assert seen_stage5[0][0] is not None and seen_stage5[0][0].position == "bottom"
    assert isinstance(seen_stage5[0][1], list) and len(seen_stage5[0][1]) >= 2


def test_rendered_overlays_and_long_subtitles_have_zero_pixel_overlap_across_aspect_ratios(
    tmp_path: Path,
) -> None:
    import cv2
    import numpy as np

    from app.services.stage3_masking.subtitle_burner import build_ass_filter_expr

    ffmpeg = resolve_ffmpeg_path()
    assert ffmpeg

    long_vi = (
        "Đây là một câu phụ đề tiếng Việt rất dài có nhiều từ để kiểm tra xem bốn dòng chữ "
        "có đụng vào khung social proof ở phía trên hay phía dưới hay không nhé các bạn ơi."
    )
    cases = [
        (
            "vertical_bot_scale16_4plus_lines",
            720,
            1280,
            SubtitleBurnConfig(enabled=True, style="classic_box", position="bottom", font_scale=1.6),
            MarketingOverlayConfig(
                social_proof_text="* 4.9/5 | Review thực tế",
                social_proof_position="bottom_center",
            ),
            long_vi,
        ),
        (
            "vertical_top_scale16_4plus_lines_stacked",
            720,
            1280,
            SubtitleBurnConfig(enabled=True, style="classic_box", position="top", font_scale=1.6),
            MarketingOverlayConfig(
                watermark_text="@ReviewVN",
                watermark_position="top_left",
                price_badge_text="Deal 99K",
                price_badge_position="top_left",
                social_proof_text="* 4.9/5 | Review thực tế",
                social_proof_position="top_center",
            ),
            long_vi,
        ),
        (
            "landscape_16x9_bot_stacked",
            1280,
            720,
            SubtitleBurnConfig(enabled=True, style="karaoke_highlight", position="bottom", font_scale=1.3),
            MarketingOverlayConfig(
                watermark_text="@ReviewVN",
                watermark_position="bottom_left",
                price_badge_text="Deal 99K",
                price_badge_position="bottom_left",
                social_proof_text="* 4.9/5 | Review thực tế",
                social_proof_position="bottom_center",
            ),
            "Đây là phụ đề thử nghiệm cho video ngang 16:9 với nhiều từ tiếng Việt dài để kiểm tra va chạm.",
        ),
    ]

    for name, w, h, sub_cfg, ovl_cfg, text in cases:
        bg_png = tmp_path / f"{name}_bg.png"
        subprocess.run(
            [ffmpeg, "-y", "-f", "lavfi", "-i", f"color=c=0x00FF00:s={w}x{h}:d=0.1:r=10", "-frames:v", "1", str(bg_png)],
            capture_output=True,
            check=True,
        )
        bg = cv2.imread(str(bg_png)).astype(np.int16)

        segs = [{"start": 0.0, "end": 2.0, "text": text}]
        ovl_filters = build_marketing_overlay_filters(
            ovl_cfg,
            w,
            h,
            language="vi",
            work_dir=tmp_path,
            subtitle=sub_cfg,
            subtitle_segments=segs,
        )
        ovl_masks = []
        for idx, flt in enumerate(ovl_filters):
            p = tmp_path / f"{name}_o{idx}.png"
            subprocess.run(
                [ffmpeg, "-y", "-f", "lavfi", "-i", f"color=c=0x00FF00:s={w}x{h}:d=0.1:r=10", "-vf", flt, "-frames:v", "1", str(p)],
                capture_output=True,
                check=True,
            )
            ovl_masks.append(np.any(np.abs(cv2.imread(str(p)).astype(np.int16) - bg) > 6, axis=2))

        for i in range(len(ovl_masks)):
            for j in range(i + 1, len(ovl_masks)):
                assert int(np.sum(ovl_masks[i] & ovl_masks[j])) == 0, f"Overlay-overlay overlap in {name}"

        ass_path = tmp_path / f"{name}.ass"
        generate_ass_subtitles(
            segs,
            ass_path,
            w,
            h,
            style=sub_cfg.style,
            position=sub_cfg.position,
            language="vi",
            font_scale=sub_cfg.font_scale,
        )
        sub_png = tmp_path / f"{name}_sub.png"
        subprocess.run(
            [
                ffmpeg,
                "-y",
                "-f",
                "lavfi",
                "-i",
                f"color=c=0x00FF00:s={w}x{h}:d=0.1:r=10",
                "-vf",
                build_ass_filter_expr(ass_path),
                "-frames:v",
                "1",
                str(sub_png),
            ],
            capture_output=True,
            check=True,
        )
        sub_mask = np.any(np.abs(cv2.imread(str(sub_png)).astype(np.int16) - bg) > 6, axis=2)
        assert int(np.sum(sub_mask)) > 0
        for idx, m in enumerate(ovl_masks):
            assert int(np.sum(m & sub_mask)) == 0, f"Overlay #{idx} overlapped rendered subtitle in {name}"


def test_stage2_translate_invalidates_stale_dub_config_speakers_after_reanalyze(
    tmp_path: Path, monkeypatch
) -> None:
    from fastapi.testclient import TestClient

    from app.main import app
    from app.models.dubbing import AsrResult, SpeakerProfile
    from app.services.stage2_dubbing import language_resolver

    monkeypatch.setattr(settings, "data_dir", str(tmp_path / "data"))
    store = JobStore()
    job = store.create_job(job_id="job_stale_cfg", source_item={"title": "Test"})
    job_dir = store.get_job_dir(job.job_id)

    # Fresh re-analyzed ASR has 2 female speakers across 3 segments
    fresh_asr = AsrResult(
        job_id=job.job_id,
        source_language="en",
        asr_engine="youtube_transcript",
        diarization_engine="cpu_mfcc_clustering",
        duration=9.0,
        speakers=[
            SpeakerProfile(speaker_id="SPEAKER_00", label="Người nói 1", gender="female", segment_count=2),
            SpeakerProfile(speaker_id="SPEAKER_01", label="Người nói 2", gender="female", segment_count=1),
        ],
        segments=[
            TranscriptSegment(id=0, start=0.0, end=3.0, speaker_id="SPEAKER_00", text="First sentence."),
            TranscriptSegment(id=1, start=3.0, end=6.0, speaker_id="SPEAKER_00", text="Second sentence."),
            TranscriptSegment(id=2, start=6.0, end=9.0, speaker_id="SPEAKER_01", text="Third sentence."),
        ],
        asr_hash="new_hash_5segs",
        cached=False,
    )
    (job_dir / "asr.json").write_text(fresh_asr.model_dump_json(indent=2), encoding="utf-8")

    # Pre-existing stale dub_config.json without asr_hash whose speaker segment_counts (4+2=6)
    # don't match the fresh 3-segment ASR (even if segment list length matched)
    (job_dir / "dub_config.json").write_text(
        json.dumps(
            {
                "target_language": "vi",
                "speakers": [
                    {"speaker_id": "SPEAKER_00", "label": "Người nói 1", "gender": "female", "segment_count": 4},
                    {"speaker_id": "SPEAKER_01", "label": "Người nói 2", "gender": "male", "segment_count": 2},
                ],
                "segments": [
                    {"id": i, "start": float(i), "end": float(i + 1), "speaker_id": "SPEAKER_00", "text": f"old {i}"}
                    for i in range(3)
                ],
            }
        ),
        encoding="utf-8",
    )

    monkeypatch.setattr(
        "app.api.dubbing.translate_segments_cached",
        lambda job_dir, asr_hash, segs, src, tgt, force_retranslate=False: (
            [s.model_copy(update={"translated_text": f"[vi] {s.text}"}) for s in segs],
            "mock_translator",
            False,
        ),
    )

    async def _fake_voices():
        return list(language_resolver._FALLBACK_VOICES)

    monkeypatch.setattr("app.api.dubbing.get_all_voices", _fake_voices)

    client = TestClient(app)
    resp = client.post(f"/api/dubbing/{job.job_id}/translate", json={"target_language": "vi", "force_retranslate": True})
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert [s["gender"] for s in data["speakers"]] == ["female", "female"]
    assert [s["segment_count"] for s in data["speakers"]] == [2, 1]
    saved_cfg = json.loads((job_dir / "dub_config.json").read_text(encoding="utf-8"))
    assert saved_cfg["asr_hash"] == "new_hash_5segs"


