from __future__ import annotations

import re

import httpx

from app.config import settings
from app.models.masking import MaskRegion
from app.services.stage2_dubbing.translator import _is_ollama_reachable
from app.services.stage3_masking.box_tracker import _WATERMARK_RE

_UI_OR_PRODUCT_LABEL_RE = re.compile(
    r"\b("
    r"profile\s*settings?|restore(\s*curr\w*)?|dpi(\s*adjustment)?|macro|buttons?|backl?ight|"
    r"battery|wheel\s*up|wheel\s*down|wheel|scroll|middle\s*click|left\s*cli\w*|right\s*cli\w*|brightness|"
    r"polling(\s*rate)?|interval|inberval|advance|led\s*loop|performanc\w*|typing|mouse(\s*settings?)?|"
    r"pointer\s*options?|poirtes|porter|recoil|nwts|off\s*1x|2x|rgb|led|est\.\s*\d{4}|"
    r"alienware|alicnware|edifier|rog|inphic|dareu|logitech|razer|steelseries|corsair|"
    r"wireless|gaming|relaxed|page|level\s*\d+|mode:|backr?vard"
    r")\b",
    re.IGNORECASE,
)


def is_obvious_ui_or_product_region(region: MaskRegion) -> bool:
    """Return True when a detected text region is clearly software UI or a product/brand label."""
    texts = [str(t or "").strip() for t in (region.sample_texts or []) if str(t or "").strip()]
    if not texts:
        return False
    if any(_WATERMARK_RE.search(t) for t in texts):
        return False
    if any("[logo/icon tĩnh]" in t.lower() for t in texts):
        return False

    ui_hits = sum(1 for t in texts if _UI_OR_PRODUCT_LABEL_RE.search(t))
    if region.kind == "watermark" and ui_hits >= 1:
        return True
    if ui_hits >= max(1, (len(texts) + 1) // 2) and all(len(t.split()) <= 5 for t in texts):
        return True
    return False


def _zone_hint(region: MaskRegion, height: int) -> str:
    cy = (region.y + region.h / 2.0) / float(max(1, height))
    if cy < 0.18:
        return "top-edge"
    if cy > 0.72:
        return "bottom"
    return "middle"


def filter_mask_regions_with_llm(
    regions: list[MaskRegion],
    width: int,
    height: int,
) -> tuple[list[MaskRegion], bool]:
    """
    Filter out software UI / product / brand text regions using deterministic rules
    plus optional local Ollama (e.g. qwen2.5:1.5b) semantic classification.
    Returns (kept_regions, llm_used).
    """
    if not regions:
        return [], False

    always_keep: list[MaskRegion] = []
    candidates: list[MaskRegion] = []
    for reg in regions:
        texts = [str(t or "").strip() for t in (reg.sample_texts or []) if str(t or "").strip()]
        if reg.id.startswith("logo_") or any(_WATERMARK_RE.search(t) for t in texts):
            always_keep.append(reg)
            continue
        if is_obvious_ui_or_product_region(reg):
            continue
        candidates.append(reg)

    if not candidates:
        return always_keep, False

    llm_used = False
    drop_indices: set[int] = set()
    base_url = settings.ollama_base_url.strip().rstrip("/")
    model = settings.ollama_model.strip()

    if base_url and model and _is_ollama_reachable(base_url):
        lines = []
        for idx, reg in enumerate(candidates):
            zone = _zone_hint(reg, height)
            sample = " | ".join((reg.sample_texts or [])[:4])
            lines.append(f"{idx}: kind={reg.kind}, zone={zone}, text={sample}")
        prompt = (
            "Classify each OCR text region from a short video as KEEP or DROP.\n"
            "- KEEP: spoken dialogue subtitles/captions, or channel/platform watermarks (@user, TikTok, bilibili, douyin).\n"
            "- DROP: software UI menus/buttons (Settings, DPI, Macro, Battery, Button), brand logos on physical objects, specs, random OCR noise.\n"
            "Reply ONLY one decision per line in exact format '0: KEEP' or '0: DROP'. No extra text.\n\n"
            + "\n".join(lines)
        )
        try:
            resp = httpx.post(
                f"{base_url}/api/chat",
                json={
                    "model": model,
                    "messages": [
                        {
                            "role": "system",
                            "content": "Respond strictly with lines like '0: KEEP' or '1: DROP'.",
                        },
                        {"role": "user", "content": prompt},
                    ],
                    "stream": False,
                    "keep_alive": "90s",
                    "options": {"temperature": 0.1, "repeat_penalty": 1.1, "num_ctx": 2048},
                },
                timeout=20.0,
            )
            resp.raise_for_status()
            data = resp.json()
            content = str(((data.get("message") or {}).get("content")) or data.get("response") or "").strip()
            parsed_any = False
            for raw_line in content.splitlines():
                m = re.match(r"^\s*(\d+)\s*[:\.\-\)]\s*(KEEP|DROP)\b", raw_line.strip(), re.IGNORECASE)
                if not m:
                    continue
                parsed_any = True
                idx = int(m.group(1))
                decision = m.group(2).upper()
                if 0 <= idx < len(candidates) and decision == "DROP":
                    drop_indices.add(idx)
            if parsed_any:
                llm_used = True
        except Exception:
            llm_used = False

    kept = list(always_keep)
    for idx, reg in enumerate(candidates):
        if idx not in drop_indices:
            kept.append(reg)

    # Preserve original ordering stability: hardsubs first, then watermarks, then graphic logos
    order_key = {"hardsub": 0, "watermark": 1}
    kept.sort(key=lambda r: (1 if r.id.startswith("logo_") else 0, order_key.get(r.kind, 2), r.y))
    return kept, llm_used
