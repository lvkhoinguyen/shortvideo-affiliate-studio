from __future__ import annotations

import base64
import io
from typing import Optional

import httpx
from PIL import Image

from app.config import settings

DEFAULT_GOOGLE_GEMINI_MODEL = "gemini-2.5-flash"
DEFAULT_PROXY_GEMINI_MODEL = "gemini-4-neon"

_ALLOWED_ANTHROPIC_IMAGE_TYPES = {
    "image/jpeg",
    "image/png",
    "image/gif",
    "image/webp",
}


def _normalize_image_for_anthropic(image_bytes: bytes, mime_type: str) -> tuple[bytes, str]:
    """Ensure image bytes and MIME type conform to Anthropic Messages image blocks."""
    norm_mime = (mime_type or "image/jpeg").strip().lower().split(";", 1)[0]
    if norm_mime == "image/jpg":
        norm_mime = "image/jpeg"
    if norm_mime in _ALLOWED_ANTHROPIC_IMAGE_TYPES:
        return image_bytes, norm_mime

    with Image.open(io.BytesIO(image_bytes)) as img:
        converted = img.convert("RGBA" if img.mode in ("RGBA", "LA", "P") else "RGB")
        buf = io.BytesIO()
        converted.save(buf, format="PNG")
        return buf.getvalue(), "image/png"


def _build_anthropic_messages_url(base_url: str) -> str:
    """Resolve an Anthropic-compatible /v1/messages endpoint from a base URL."""
    cleaned = base_url.strip().rstrip("/")
    if cleaned.endswith("/v1/messages"):
        return cleaned
    if cleaned.endswith("/v1"):
        return f"{cleaned}/messages"
    return f"{cleaned}/v1/messages"


def generate_gemini_text(
    prompt: str,
    *,
    image_bytes: Optional[bytes] = None,
    mime_type: str = "image/jpeg",
    api_key: Optional[str] = None,
    base_url: Optional[str] = None,
    model: Optional[str] = None,
    max_tokens: int = 4096,
    timeout: float = 90.0,
) -> str:
    """Generate text (optionally with an image) via Anthropic proxy or official Google GenAI."""
    resolved_key = (api_key if api_key is not None else settings.gemini_api_key).strip()
    if not resolved_key:
        raise ValueError("Thiếu GEMINI_API_KEY trong file .env.")

    resolved_base = (base_url if base_url is not None else settings.gemini_base_url).strip()
    resolved_model = (model if model is not None else settings.gemini_model).strip()

    use_proxy = bool(resolved_base) or resolved_key.startswith("sk-ant-")
    if use_proxy:
        if not resolved_base:
            raise ValueError(
                "API key dạng sk-ant-... cần cấu hình GEMINI_BASE_URL (ví dụ: https://1gw.gwai.cloud)."
            )

        endpoint = _build_anthropic_messages_url(resolved_base)
        chosen_model = resolved_model or DEFAULT_PROXY_GEMINI_MODEL

        if image_bytes is not None:
            norm_bytes, norm_mime = _normalize_image_for_anthropic(image_bytes, mime_type)
            b64 = base64.b64encode(norm_bytes).decode("ascii")
            content: object = [
                {
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": norm_mime,
                        "data": b64,
                    },
                },
                {"type": "text", "text": prompt},
            ]
        else:
            content = prompt

        resp = httpx.post(
            endpoint,
            headers={
                "x-api-key": resolved_key,
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
                "user-agent": "claude-code/1.0",
            },
            json={
                "model": chosen_model,
                "max_tokens": max_tokens,
                "messages": [{"role": "user", "content": content}],
            },
            timeout=timeout,
        )
        if resp.status_code >= 400:
            raise RuntimeError(f"Gemini proxy HTTP {resp.status_code}: {resp.text[:300]}")

        data = resp.json()
        blocks = data.get("content") or []
        parts = [
            str(block.get("text") or "")
            for block in blocks
            if isinstance(block, dict) and block.get("type") == "text"
        ]
        return "".join(parts)

    from google import genai

    client = genai.Client(api_key=resolved_key)
    chosen_model = resolved_model or DEFAULT_GOOGLE_GEMINI_MODEL

    if image_bytes is not None:
        from google.genai import types

        contents: object = [
            types.Part.from_bytes(data=image_bytes, mime_type=mime_type or "image/jpeg"),
            prompt,
        ]
    else:
        contents = prompt

    response = client.models.generate_content(model=chosen_model, contents=contents)
    return getattr(response, "text", "") or ""
