from __future__ import annotations

from unittest.mock import patch

from app.config import settings
from app.core.offline_translator import (
    detect_simple_lang,
    is_offline_translator_ready,
    translate_text_offline,
)
from app.models.dubbing import TranscriptSegment
from app.services.stage1_search import aggregator
from app.services.stage2_dubbing import translator as stage2_translator


def test_detect_simple_lang():
    assert detect_simple_lang("kem đánh răng") == "vi"
    assert detect_simple_lang("牙膏美白") == "zh"
    assert detect_simple_lang("organic vegetables") == "en"


def test_offline_argos_live_translations_when_installed():
    if not is_offline_translator_ready():
        return
    en = translate_text_offline("kem đánh răng", "en", source_lang="vi")
    assert en and "tooth" in en.lower(), f"Unexpected vi->en: {en!r}"

    zh = translate_text_offline("kem đánh răng", "zh-CN", source_lang="vi")
    assert zh and any("\u4e00" <= ch <= "\u9fff" for ch in zh), f"Unexpected vi->zh: {zh!r}"

    vi_from_en = translate_text_offline("Fresh organic vegetables", "vi", source_lang="en")
    assert vi_from_en and vi_from_en.lower() != "fresh organic vegetables"

    vi_from_zh = translate_text_offline("这款牙膏美白效果非常好", "vi", source_lang="zh")
    assert vi_from_zh and not any("\u4e00" <= ch <= "\u9fff" for ch in vi_from_zh)


def test_stage1_translate_query_uses_offline_when_online_429(monkeypatch):
    def fail_get(*args, **kwargs):
        raise RuntimeError("HTTP 429")

    monkeypatch.setattr(aggregator.httpx, "get", fail_get)
    monkeypatch.setattr(settings, "gemini_api_key", "")
    monkeypatch.setattr(
        aggregator,
        "translate_text_offline",
        lambda text, lang: "sparkling water" if lang == "en" else "气泡水",
    )
    aggregator._ZH_TRANSLATE_CACHE.clear()
    aggregator._MULTI_TRANSLATE_CACHE.clear()

    assert aggregator._translate_query("nước có ga", "en") == "sparkling water"
    assert aggregator._translate_query("nước có ga", "zh-CN") == "气泡水"


def test_stage2_dubbing_falls_back_to_offline_when_online_blocked(monkeypatch):
    segs = [
        TranscriptSegment(id=0, start=0.0, end=2.0, speaker_id="spk_0", text="Fresh vegetables", translated_text=""),
        TranscriptSegment(id=1, start=2.0, end=4.0, speaker_id="spk_0", text="Very delicious", translated_text=""),
    ]
    offline_calls: list[str] = []

    def fake_offline(text: str, target_lang: str, source_lang: str | None = None):
        offline_calls.append(text)
        return f"[OFFLINE:{text}]"

    monkeypatch.setattr(stage2_translator, "_translate_lines_with_clients5", lambda *a, **kw: None)
    monkeypatch.setattr(stage2_translator, "_translate_lines_with_gtx", lambda *a, **kw: None)
    monkeypatch.setattr(stage2_translator, "_translate_with_mymemory", lambda *a, **kw: None)
    monkeypatch.setattr(stage2_translator, "translate_text_offline", fake_offline)

    with patch("deep_translator.GoogleTranslator.translate", side_effect=RuntimeError("429")):
        out = stage2_translator._translate_with_google_free(segs, "vi", source_language="en")

    assert [s.translated_text for s in out] == ["[OFFLINE:Fresh vegetables]", "[OFFLINE:Very delicious]"]
    assert len(offline_calls) == 2
