from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from app.core.job_store import JobRecord
from app.models.masking import MaskRegion
from app.models.search import PlatformStatus, SearchRequest
from app.models.variants import SceneShot
from app.services.stage1_search.aggregator import _translate_query, unified_search
from app.services.stage2_dubbing.asr_diarizer import (
    _clean_caption_text,
    _infer_title_language_hint,
    _try_youtube_transcript,
)
from app.services.stage3_masking.subtitle_burner import (
    generate_ass_subtitles,
    resolve_hardsub_aligned_margin_v,
)
from app.services.stage5_variants.storyboard_planner import (
    _clean_full_snippet,
    _clean_topic,
    _heuristic_plans,
)
from app.services.stage5_variants.variant_builder import _split_variant_caption_chunks


def test_bug02_mymemory_uses_vi_src_and_warns_when_cn_translation_fails():
    # 1. MyMemory should pass vi|zh-CN for Vietnamese text when Google endpoints fail
    captured: list[str] = []

    class FakeResp:
        def __init__(self, status_code: int, payload: dict):
            self.status_code = status_code
            self._payload = payload

        def json(self):
            return self._payload

    def fake_get(url: str, *args, **kwargs):
        captured.append(url)
        if "mymemory" in url:
            return FakeResp(200, {"responseData": {"translatedText": "农产品"}})
        return FakeResp(429, {})

    with patch("app.services.stage1_search.aggregator.httpx.get", side_effect=fake_get):
        with patch("app.services.stage1_search.aggregator.settings.gemini_api_key", ""):
            with patch("deep_translator.GoogleTranslator.translate", side_effect=RuntimeError("429")):
                res = _translate_query("nông sản sạch", "zh-CN")
    assert res == "农产品"
    assert any("langpair=vi|zh-CN" in u for u in captured)

    # 2. unified_search should attach a clear warning on bilibili/douyin when CN translation fails
    import asyncio

    req = SearchRequest(
        query="nông sản",
        platforms=["bilibili"],
        limit_per_platform=5,
        auto_translate_cn=True,
    )

    async def fake_run(platform, query, limit, country, **kwargs):
        return platform, [], PlatformStatus(ok=True, count=0, mode="bilibili_api", warning=None)

    with patch("app.services.stage1_search.aggregator._translate_query_to_zh_cn", return_value=None):
        with patch("app.services.stage1_search.aggregator._run_platform_search", side_effect=fake_run):
            resp = asyncio.run(unified_search(req))
    assert resp.platform_status["bilibili"].warning is not None
    assert "tiếng Trung" in resp.platform_status["bilibili"].warning


def test_bug04_title_hint_and_youtube_track_priority_and_vi_noise_cleanup():
    assert _infer_title_language_hint("Rau khoai lang ngắt ngọn hôm nay") == "vi"
    assert _infer_title_language_hint("Fresh sweet potato greens") is None
    assert _infer_title_language_hint("新鲜农产品") == "zh"

    assert "[âm nhạc]" not in _clean_caption_text("Xin chào [âm nhạc] mọi người [vỗ tay]")

    class FakeTrack:
        def __init__(self, code: str, generated: bool):
            self.language_code = code
            self.is_generated = generated

        def fetch(self):
            return [SimpleNamespace(text=f"line-{self.language_code}", start=0.0, duration=2.0)]

    class FakeYTT:
        def list(self, vid: str):
            return [
                FakeTrack("en", True),
                FakeTrack("id", True),
                FakeTrack("vi", True),
            ]

    job = JobRecord(
        job_id="job_test",
        created_at="2026-12-20T00:00:00Z",
        updated_at="2026-12-20T00:00:00Z",
        source_item={
            "id": "GjWPIGKrBNk",
            "platform": "youtube",
            "title": "Rau khoai lang ngắt ngọn hôm nay",
            "url": "https://www.youtube.com/shorts/GjWPIGKrBNk",
        },
    )
    with patch("youtube_transcript_api.YouTubeTranscriptApi", return_value=FakeYTT()):
        picked = _try_youtube_transcript(job)
    assert picked is not None
    lang, segs = picked
    assert lang == "vi"
    assert segs[0].text == "line-vi"


def test_bug05_hardsub_aligned_margin_v(tmp_path: Path):
    reg = MaskRegion(
        id="hardsub_1",
        kind="hardsub",
        label="sub",
        x=185,
        y=1464,
        w=710,
        h=96,
        norm_x=0.17,
        norm_y=0.76,
        norm_w=0.66,
        norm_h=0.05,
        hit_count=41,
    )
    mv = resolve_hardsub_aligned_margin_v([reg], 1920, "bottom")
    assert mv is not None
    assert 330 <= mv <= 360

    ass_path = tmp_path / "aligned.ass"
    generate_ass_subtitles(
        [{"start": 0.0, "end": 2.0, "text": "Rau lang sạch"}],
        ass_path,
        1080,
        1920,
        style="classic_box",
        position="bottom",
        language="vi",
        margin_v_override=mv,
    )
    content = ass_path.read_text(encoding="utf-8")
    assert f",{mv},1\n" in content


def test_bug06_clean_topic_and_natural_vietnamese_variants():
    assert _clean_topic("Rau khoai lang ngắt ngọn hôm nay, mai mọc lại ngọn mới", True) == "Rau khoai lang"
    assert _clean_full_snippet("Đố anh chị cây gì ngắt ngọn hôm nay, mấy hôm sau mọc lại ngọn mới?", 10, True, allow_partial_sentence=False) == ""

    scenes = [
        SceneShot(
            scene_id=0,
            start=0.0,
            end=8.0,
            duration=8.0,
            role_hint="hook",
            transcript_snippet="Đố anh chị cây gì ngắt ngọn hôm nay, mấy hôm sau mọc lại ngọn mới? Tôi hái cả rổ, mai ra luống vẫn xanh kín.",
        ),
        SceneShot(
            scene_id=1,
            start=8.0,
            end=16.0,
            duration=8.0,
            role_hint="body",
            transcript_snippet="Quê tôi gọi là rau lang, có nơi gọi dây lang. Bò đến đâu đốt chạm đất là bén rễ trắng đến đấy.",
        ),
        SceneShot(
            scene_id=2,
            start=16.0,
            end=24.0,
            duration=8.0,
            role_hint="cta",
            transcript_snippet="Tôi luộc ngọn non, vớt ra đĩa, chấm kho quẹt. Ngày xưa nhà nghèo ăn trừ bữa, giờ thành món quý.",
        ),
    ]
    plans = _heuristic_plans(scenes, 3, "vi", "Rau khoai lang ngắt ngọn hôm nay, mai mọc lại ngọn mới")
    assert len(plans) == 3
    forbidden = ("phiên bản phù hợp", "ưu đãi hôm nay", "ngắt ngọn hôm.", "hôm nay, mấy theo dõi", "hôm được săn đón")
    for p in plans:
        for seg in p.script_segments:
            low = seg.text.lower()
            for bad in forbidden:
                assert bad not in low, f"Unexpected phrase '{bad}' in: {seg.text}"


def test_bug07_split_variant_caption_chunks():
    text = "Nhắc đến rau khoai lang, nhiều người rất thích. Tôi luộc ngọn non, vớt ra đĩa, chấm kho quẹt."
    cues = _split_variant_caption_chunks(text, 0.0, 5.0, max_chars=56)
    assert len(cues) >= 2
    assert cues[0]["start"] == 0.0
    assert cues[-1]["end"] == 5.0
    for c in cues:
        assert len(str(c["text"])) <= 60
