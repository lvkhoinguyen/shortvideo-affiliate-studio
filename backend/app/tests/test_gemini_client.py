from __future__ import annotations

import io
import types
from typing import Any

import pytest
from PIL import Image

from app.config import settings
from app.core import gemini_client


def _make_png_bytes() -> bytes:
    img = Image.new("RGB", (4, 4), color=(255, 0, 0))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_bmp_bytes() -> bytes:
    img = Image.new("RGB", (4, 4), color=(0, 255, 0))
    buf = io.BytesIO()
    img.save(buf, format="BMP")
    return buf.getvalue()


class _DummyResponse:
    def __init__(self, status_code: int, payload: dict[str, Any], text: str = "") -> None:
        self.status_code = status_code
        self._payload = payload
        self.text = text

    def json(self) -> dict[str, Any]:
        return self._payload


def test_proxy_text_and_multimodal_routing(monkeypatch) -> None:
    calls: list[dict[str, Any]] = []

    def fake_post(url: str, *, headers: dict[str, str], json: dict[str, Any], timeout: float):
        calls.append({"url": url, "headers": headers, "json": json, "timeout": timeout})
        return _DummyResponse(
            200,
            {
                "content": [
                    {"type": "thinking", "thinking": "internal"},
                    {"type": "text", "text": "Hello "},
                    {"type": "text", "text": "World"},
                ]
            },
        )

    monkeypatch.setattr(gemini_client.httpx, "post", fake_post)
    monkeypatch.setattr(settings, "gemini_api_key", "sk-ant-test-key")
    monkeypatch.setattr(settings, "gemini_base_url", "https://1gw.gwai.cloud/")
    monkeypatch.setattr(settings, "gemini_model", "gemini-4-neon")

    text_out = gemini_client.generate_gemini_text("Say hi", max_tokens=128, timeout=15.0)
    assert text_out == "Hello World"
    assert calls[0]["url"] == "https://1gw.gwai.cloud/v1/messages"
    assert calls[0]["headers"]["x-api-key"] == "sk-ant-test-key"
    assert calls[0]["headers"]["anthropic-version"] == "2023-06-01"
    assert calls[0]["json"]["model"] == "gemini-4-neon"
    assert calls[0]["json"]["messages"] == [{"role": "user", "content": "Say hi"}]

    # Multimodal with BMP -> normalized to PNG
    img_out = gemini_client.generate_gemini_text(
        "Describe image",
        image_bytes=_make_bmp_bytes(),
        mime_type="image/bmp",
        base_url="https://1gw.gwai.cloud/v1",
    )
    assert img_out == "Hello World"
    assert calls[1]["url"] == "https://1gw.gwai.cloud/v1/messages"
    msg_content = calls[1]["json"]["messages"][0]["content"]
    assert isinstance(msg_content, list)
    assert msg_content[0]["type"] == "image"
    assert msg_content[0]["source"]["media_type"] == "image/png"
    assert msg_content[1] == {"type": "text", "text": "Describe image"}


def test_proxy_missing_base_url_raises_for_sk_ant(monkeypatch) -> None:
    monkeypatch.setattr(settings, "gemini_api_key", "sk-ant-api03-test")
    monkeypatch.setattr(settings, "gemini_base_url", "")
    monkeypatch.setattr(settings, "gemini_model", "")

    with pytest.raises(ValueError, match="GEMINI_BASE_URL"):
        gemini_client.generate_gemini_text("hello")


def test_official_google_genai_sdk_path(monkeypatch) -> None:
    captured: dict[str, Any] = {}

    class FakeModels:
        def generate_content(self, *, model: str, contents: Any):
            captured["model"] = model
            captured["contents"] = contents
            return types.SimpleNamespace(text="official-ok")

    class FakeClient:
        def __init__(self, api_key: str) -> None:
            captured["api_key"] = api_key
            self.models = FakeModels()

    import google.genai as real_genai

    monkeypatch.setattr(real_genai, "Client", FakeClient)
    monkeypatch.setattr(settings, "gemini_api_key", "AIzaFakeKey123")
    monkeypatch.setattr(settings, "gemini_base_url", "")
    monkeypatch.setattr(settings, "gemini_model", "")

    out = gemini_client.generate_gemini_text(
        "Identify",
        image_bytes=_make_png_bytes(),
        mime_type="image/png",
    )
    assert out == "official-ok"
    assert captured["api_key"] == "AIzaFakeKey123"
    assert captured["model"] == gemini_client.DEFAULT_GOOGLE_GEMINI_MODEL
    assert isinstance(captured["contents"], list)
    assert len(captured["contents"]) == 2
