from __future__ import annotations

import io
import json
import re
from typing import Optional

from PIL import Image

from app.config import settings
from app.core.gemini_client import generate_gemini_text
from app.models.search import ImageAnalysisResponse

MAX_IMAGE_BYTES = 10 * 1024 * 1024  # 10 MB

_PROMPT = """Bạn là chuyên gia phân tích sản phẩm cho quảng cáo video ngắn (YouTube Shorts / Douyin / Bilibili / Facebook Ads).
Hãy quan sát ảnh sản phẩm này và trả về DUY NHẤT một JSON object hợp lệ (không markdown fence) theo cấu trúc sau:
{
  "product_name": "Tên sản phẩm ngắn gọn, cụ thể",
  "category": "Ngành hàng (ví dụ: Gia dụng, Mỹ phẩm, Phụ kiện công nghệ...)",
  "visual_features": ["đặc điểm nổi bật 1", "đặc điểm 2", "đặc điểm 3"],
  "search_keywords": ["từ khóa tiếng Việt ngắn", "English concise keyword", "简体中文关键词 (cho Douyin/Bilibili)", "từ khóa tiếng Việt 2"],
  "suggested_hashtags": ["#hashtag1", "#hashtag2", "#hashtag3"],
  "recommended_query": "1 cụm từ khóa tốt nhất (2-5 từ) để tìm video review/quảng cáo sản phẩm này"
}"""


def _parse_json_response(text: str) -> dict:
    cleaned = re.sub(r"<think>.*?</think>", "", text or "", flags=re.DOTALL | re.IGNORECASE).strip()
    fence_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, re.DOTALL)
    if fence_match:
        cleaned = fence_match.group(1)
    else:
        brace_match = re.search(r"(\{.*\})", cleaned, re.DOTALL)
        if brace_match:
            cleaned = brace_match.group(1)
    return json.loads(cleaned)


def _analyze_with_ollama_vision(image_bytes: bytes) -> ImageAnalysisResponse:
    import base64
    import httpx

    from app.services.stage3_masking.vision_mask_verifier import (
        is_ollama_model_installed,
        unload_ollama_model,
    )

    base_url = settings.ollama_base_url.strip().rstrip("/")
    vision_model = settings.ollama_vision_model.strip()
    if not base_url or not vision_model or not is_ollama_model_installed(base_url, vision_model):
        raise ValueError(
            "Thiếu GEMINI_API_KEY và chưa sẵn sàng Ollama Vision local (qwen3-vl:2b-instruct) để phân tích ảnh sản phẩm."
        )

    with Image.open(io.BytesIO(image_bytes)) as img:
        rgb = img.convert("RGB")
        rgb.thumbnail((512, 512))
        buf = io.BytesIO()
        rgb.save(buf, format="JPEG", quality=82)
        b64_img = base64.b64encode(buf.getvalue()).decode("ascii")

    text_model = settings.ollama_model.strip()
    if text_model and text_model != vision_model:
        unload_ollama_model(base_url, text_model)

    try:
        resp = httpx.post(
            f"{base_url}/api/chat",
            json={
                "model": vision_model,
                "messages": [
                    {"role": "system", "content": "Output ONLY a valid JSON object matching the schema."},
                    {"role": "user", "content": _PROMPT, "images": [b64_img]},
                ],
                "stream": False,
                "think": False,
                "keep_alive": "90s",
                "options": {"temperature": 0.1, "num_ctx": 2048},
            },
            timeout=180.0,
        )
        resp.raise_for_status()
        payload = resp.json()
        raw_text = str(((payload.get("message") or {}).get("content")) or payload.get("response") or "").strip()
    finally:
        unload_ollama_model(base_url, vision_model)

    data = _parse_json_response(raw_text)
    keywords = [str(k).strip() for k in (data.get("search_keywords") or []) if str(k).strip()]
    recommended = str(
        data.get("recommended_query") or (keywords[0] if keywords else data.get("product_name") or "")
    ).strip()
    return ImageAnalysisResponse(
        product_name=str(data.get("product_name") or "Sản phẩm"),
        category=str(data.get("category") or "Tổng hợp"),
        visual_features=[str(x) for x in (data.get("visual_features") or [])],
        search_keywords=keywords,
        suggested_hashtags=[str(x) for x in (data.get("suggested_hashtags") or [])],
        recommended_query=recommended,
    )


def analyze_product_image(
    image_bytes: bytes,
    mime_type: str = "image/jpeg",
    gemini_api_key: Optional[str] = None,
) -> ImageAnalysisResponse:
    """Identify product from uploaded image via Gemini Vision, falling back to local Ollama Vision."""
    if not image_bytes:
        raise ValueError("File ảnh trống.")
    if len(image_bytes) > MAX_IMAGE_BYTES:
        raise ValueError("Kích thước ảnh vượt quá giới hạn 10MB.")

    # Verify valid image binary via Pillow
    try:
        with Image.open(io.BytesIO(image_bytes)) as img:
            img.verify()
    except Exception as exc:
        raise ValueError(f"File tải lên không phải ảnh hợp lệ: {exc}") from exc

    api_key = (gemini_api_key or settings.gemini_api_key or "").strip()
    if not api_key:
        return _analyze_with_ollama_vision(image_bytes)

    raw_text = generate_gemini_text(
        _PROMPT,
        image_bytes=image_bytes,
        mime_type=mime_type or "image/jpeg",
        api_key=api_key,
        max_tokens=2048,
    )
    data = _parse_json_response(raw_text)
    keywords = [str(k).strip() for k in (data.get("search_keywords") or []) if str(k).strip()]
    recommended = str(data.get("recommended_query") or (keywords[0] if keywords else data.get("product_name") or "")).strip()

    return ImageAnalysisResponse(
        product_name=str(data.get("product_name") or "Sản phẩm"),
        category=str(data.get("category") or "Tổng hợp"),
        visual_features=[str(x) for x in (data.get("visual_features") or [])],
        search_keywords=keywords,
        suggested_hashtags=[str(x) for x in (data.get("suggested_hashtags") or [])],
        recommended_query=recommended,
    )
