from __future__ import annotations

from pathlib import Path

from app.config import settings
from app.models.dubbing import TranscriptSegment
from app.services.stage2_dubbing import translator
from app.services.stage5_variants.tiktok_kit import _extract_hashtags


def test_extract_json_array_supports_list_and_object_wrapper():
    raw_list = '[{"id": 0, "translated_text": "Xin chào"}]'
    assert translator._extract_json_array(raw_list) == [{"id": 0, "translated_text": "Xin chào"}]

    raw_wrapped = '```json\n{"translations": [{"id": 1, "translated_text": "Sữa rửa mặt dịu nhẹ"}]}\n```'
    assert translator._extract_json_array(raw_wrapped) == [
        {"id": 1, "translated_text": "Sữa rửa mặt dịu nhẹ"}
    ]


def test_translate_segments_prefers_ollama_and_falls_back(tmp_path: Path, monkeypatch):
    segs = [
        TranscriptSegment(id=0, start=0.0, end=2.0, text="前段时间有宝子问"),
        TranscriptSegment(id=1, start=2.0, end=4.0, text="氨基酸洁面乳很好用"),
    ]
    monkeypatch.setattr(settings, "gemini_api_key", "")
    monkeypatch.setattr(settings, "groq_api_key", "")
    monkeypatch.setattr(settings, "ollama_model", "qwen2.5:1.5b")
    monkeypatch.setattr(translator, "_is_ollama_reachable", lambda url: True)
    monkeypatch.setattr(
        translator,
        "_translate_with_ollama",
        lambda s, src, tgt, context_hint="": [
            x.model_copy(update={"translated_text": f"VI: {x.text}"}) for x in s
        ],
    )
    google_called = False

    def _fake_google(s, tgt, source_language="en"):
        nonlocal google_called
        google_called = True
        return [x.model_copy(update={"translated_text": f"GT: {x.text}"}) for x in s]

    monkeypatch.setattr(translator, "_translate_with_google_free", _fake_google)

    out, engine, cached = translator.translate_segments_cached(
        tmp_path, "hash1", segs, "zh", "vi", force_retranslate=True
    )
    assert cached is False
    assert engine == "ollama:qwen2.5:1.5b"
    assert google_called is False
    assert out[0].translated_text.startswith("VI:")

    # Fallback when Ollama unreachable
    monkeypatch.setattr(translator, "_is_ollama_reachable", lambda url: False)
    out2, engine2, cached2 = translator.translate_segments_cached(
        tmp_path, "hash2", segs, "zh", "vi", force_retranslate=True
    )
    assert cached2 is False
    assert engine2 == "deep_translator"
    assert google_called is True
    assert out2[0].translated_text.startswith("GT:")


def test_preprocess_source_segment_text_fixes_ocr_currency_and_nickname():
    assert translator._preprocess_source_segment_text("前段时间有宝子间", "zh", ["香菜"]) == "前段时间有粉丝问"
    assert translator._preprocess_source_segment_text("才只30块钱", "zh", ["香菜"]) == "才只30元人民币"
    assert translator._preprocess_source_segment_text("香菜是怎么进行护肤的", "zh", ["爱吃香菜", "香菜"]) == "我是怎么进行护肤的"


def test_polish_vietnamese_mt_phrases_and_repetition_guard():
    assert translator._polish_vietnamese_mt_phrases("Một là chất tẩy rửa axit amin") == "Một là sữa rửa mặt amino acid"
    assert translator._polish_vietnamese_mt_phrases("Dễ dàng sản xuất dầu") == "rất dễ đổ dầu"
    assert translator._polish_vietnamese_mt_phrases("Nửa mẫu ruộng hoa") == "hãng Banmu Huatian"
    assert translator._polish_vietnamese_mt_phrases("Giá chỉ 30 RMB") == "Giá chỉ 30 tệ"
    assert translator._polish_vietnamese_mt_phrases("Chỉ 30 nhân dân tệ") == "Chỉ 30 tệ"
    assert translator._polish_vietnamese_mt_phrases("Bảo tử hỏi") == "các bạn hỏi"

    assert translator._has_repetition_collapse(
        ["câu 1", "câu 2", "câu 3", "câu 4"],
        ["trùng lặp", "trùng lặp", "trùng lặp", "trùng lặp"],
    ) is True
    assert translator._has_repetition_collapse(
        ["câu 1", "câu 2", "câu 3", "câu 4"],
        ["dịch 1", "dịch 2", "dịch 3", "dịch 4"],
    ) is False
    assert translator._is_small_ollama_model("qwen2.5:1.5b") is True
    assert translator._is_small_ollama_model("qwen2.5:3b") is False


def test_tiktok_hashtags_do_not_misclassify_skincare_as_nongsan():
    tags = _extract_hashtags(
        "Skincare routine cho nam",
        "Cách dùng rau mùi hay sữa rửa mặt amino acid cho da dầu mụn",
        "growth_follow",
    )
    assert "#nongsan" not in tags
    assert "#nongsansach" not in tags
    assert "#lamvuon" not in tags
    assert "#amthuc" not in tags
    assert "#skincare" in tags

    mouse_tags = _extract_hashtags(
        "Review chuột gaming không dây",
        "Test bắn súng FPS với DPI cao và tính năng chống rung, đánh răng không liên quan",
        "growth_follow",
    )
    assert "#amthuc" not in mouse_tags
    assert "#congnghe" in mouse_tags
    assert "#gear" in mouse_tags
    assert "#gaming" in mouse_tags


def test_claim_validator_uses_ollama_fallback_without_gemini(monkeypatch):
    import json
    from app.services import claim_validator
    from app.services.stage2_dubbing import translator as tr_mod

    monkeypatch.setattr(settings, "gemini_api_key", "")
    monkeypatch.setattr(settings, "ollama_base_url", "http://127.0.0.1:11434")
    monkeypatch.setattr(settings, "ollama_model", "qwen2.5:1.5b")
    monkeypatch.setattr(tr_mod, "_is_ollama_reachable", lambda url, m=None: True)

    class _FakeResp:
        def raise_for_status(self):
            return None

        def json(self):
            return {
                "message": {
                    "content": json.dumps(
                        {"rewrites": [{"id": 0, "text": "Sản phẩm được nhiều người tin dùng mỗi ngày."}]}
                    )
                }
            }

    import httpx

    monkeypatch.setattr(httpx, "post", lambda *a, **kw: _FakeResp())
    segs = [
        TranscriptSegment(
            id=0,
            start=0.0,
            end=3.0,
            text="100% đảm bảo hiệu quả kỳ diệu",
            translated_text="100% đảm bảo hiệu quả kỳ diệu",
        )
    ]
    cleaned, violations, engine = claim_validator.clean_segment_texts(segs, use_llm=True)
    assert len(violations) >= 1
    assert engine == "ollama"
    assert "tin dùng" in cleaned[0].translated_text
