from __future__ import annotations

import json
from pathlib import Path

from app.config import settings
from app.models.batch import BatchStartRequest
from app.models.dubbing import TranscriptSegment
from app.models.search import UnifiedVideoItem
from app.services.stage1_search import affiliate_filter
from app.services.stage2_dubbing import affiliate_scripter


def _item(
    vid: str,
    platform: str,
    title: str,
    duration: float = 24.0,
    is_vertical: bool = True,
) -> UnifiedVideoItem:
    return UnifiedVideoItem(
        id=vid,
        platform=platform,  # type: ignore[arg-type]
        title=title,
        url=f"https://example.com/{vid}",
        channel="ShopTest",
        duration=duration,
        duration_formatted=f"00:{int(duration):02d}",
        width=1080 if is_vertical else 1920,
        height=1920 if is_vertical else 1080,
        is_vertical=is_vertical,
    )


def test_build_affiliate_search_query_expands_product_terms():
    assert affiliate_filter.build_affiliate_search_query("chuột không dây", "youtube") == "chuột không dây review đập hộp"
    assert affiliate_filter.build_affiliate_search_query("wireless mouse", "youtube") == "wireless mouse product review unboxing"
    assert affiliate_filter.build_affiliate_search_query("无线鼠标", "bilibili") == "无线鼠标 开箱测评"
    assert affiliate_filter.build_affiliate_search_query("chuột không dây", "facebook_ads") == "chuột không dây"
    assert affiliate_filter.build_affiliate_search_query("chuột không dây", "coverr") == "chuột không dây"
    assert affiliate_filter.build_affiliate_search_query("review chuột không dây", "youtube") == "review chuột không dây"


def test_filter_and_rank_affiliate_items_drops_memes_and_tutorials(monkeypatch):
    monkeypatch.setattr(settings, "ollama_model", "")

    items = [
        _item("meme", "youtube", "Chuột hamster cấm dùng hài bựa trước khi dùng chuột máy tính"),
        _item("tut", "youtube", "Tips tinh chỉnh chuột Windows Settings tắt gia tốc game FPS"),
        _item("review", "youtube", "Review đập hộp chuột không dây giá rẻ đáng mua nhất"),
        _item("ad", "facebook_ads", "Chuột không dây chính hãng giảm giá Shopee"),
    ]
    ranked = affiliate_filter.filter_and_rank_affiliate_items(items, "chuột không dây")
    ids = [it.id for it in ranked]
    assert "ad" in ids and "review" in ids
    assert "meme" not in ids
    assert "tut" not in ids
    assert ids[0] == "ad"

    # Also test limit_cap=1 with mocked Ollama scorer
    monkeypatch.setattr(settings, "ollama_model", "qwen2.5:1.5b")
    monkeypatch.setattr(affiliate_filter, "_is_ollama_reachable", lambda url, m=None: True)

    class _FakeResp:
        def raise_for_status(self):
            return None

        def json(self):
            return {"message": {"content": "0: 9\n1: 8\n2: 1\n3: 2"}}

    monkeypatch.setattr(affiliate_filter.httpx, "post", lambda *a, **kw: _FakeResp())
    best = affiliate_filter.filter_and_rank_affiliate_items(items, "chuột không dây", limit_cap=1)
    assert len(best) == 1
    assert best[0].id in ("ad", "review")


def test_affiliate_scripter_handles_silent_and_speech_clips(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings, "ollama_model", "")
    monkeypatch.setattr(settings, "ollama_vision_model", "")

    # 1. Sparse/silent clip -> generates full 4-part Hook -> USP -> Price -> CTA script
    sparse = [TranscriptSegment(id=0, start=0.0, end=2.0, text="get ready", translated_text="get ready")]
    out_silent, engine_silent = affiliate_scripter.build_affiliate_sales_script(
        tmp_path,
        sparse,
        duration=16.0,
        target_language="vi",
        product_name="Chuột không dây P6",
        product_usp="bấm siêu êm, pin sạc dùng cả tuần",
        product_price="149K",
    )
    assert engine_silent == "template_affiliate"
    assert len(out_silent) == 4
    assert "Chuột không dây P6" in out_silent[0].translated_text
    assert "149K" in out_silent[2].translated_text
    assert "giỏ hàng" in out_silent[-1].translated_text.lower()
    for s in out_silent:
        assert s.end > s.start

    # 2. Speech review clip -> preserves turns, cleans banned claims, appends Cart CTA
    speech = [
        TranscriptSegment(
            id=0,
            start=0.0,
            end=4.0,
            speaker_id="SPEAKER_00",
            text="Chuột này 100% đảm bảo hiệu quả kỳ diệu.",
            translated_text="Chuột này 100% đảm bảo hiệu quả kỳ diệu.",
        ),
        TranscriptSegment(
            id=1,
            start=4.1,
            end=8.0,
            speaker_id="SPEAKER_01",
            text="Pin dùng thoải mái cả tuần, cầm cực êm tay luôn.",
            translated_text="Pin dùng thoải mái cả tuần, cầm cực êm tay luôn.",
        ),
        TranscriptSegment(
            id=2,
            start=8.1,
            end=12.0,
            speaker_id="SPEAKER_00",
            text="Thiết kế công thái học nhẹ nhàng, phù hợp làm việc lẫn chơi game.",
            translated_text="Thiết kế công thái học nhẹ nhàng, phù hợp làm việc lẫn chơi game.",
        ),
    ]
    out_speech, engine_speech = affiliate_scripter.build_affiliate_sales_script(
        tmp_path,
        speech,
        duration=15.0,
        target_language="vi",
        product_name="Chuột không dây P6",
    )
    assert engine_speech == "affiliate_cta_enhanced"
    assert "100% đảm bảo" not in out_speech[0].translated_text.lower()
    assert "kỳ diệu" not in out_speech[0].translated_text.lower()
    assert "giỏ hàng" in out_speech[-1].translated_text.lower()
    assert out_speech[0].speaker_id == "SPEAKER_00"
    assert out_speech[1].speaker_id == "SPEAKER_01"


def test_batch_request_supports_affiliate_fields():
    req = BatchStartRequest(
        items=[_item("v1", "youtube", "Review chuột không dây")],
        affiliate_mode=True,
        product_name="Chuột P6",
        product_price="149K",
        product_usp="Pin trâu",
        burn_subtitles=True,
        subtitle_style="tiktok_pop",
        enable_affiliate_overlay=True,
    )
    assert req.affiliate_mode is True
    assert req.subtitle_style == "tiktok_pop"
    assert req.burn_subtitles is True
    assert req.enable_affiliate_overlay is True
    payload = json.loads(req.model_dump_json())
    assert payload["product_price"] == "149K"
