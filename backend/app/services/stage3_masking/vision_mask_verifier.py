from __future__ import annotations

import base64
import json
import re
from typing import Any

import cv2
import httpx
import numpy as np

from app.config import settings
from app.models.masking import MaskRegion
from app.services.stage2_dubbing.translator import _ollama_model_matches

_UNMISTAKABLE_PLATFORM_RE = re.compile(
    r"(tiktok|douyin|抖音|bilibili|b[il1]{2,}b[il1]{2,}|b站|哔哩哔哩|youtube|capcut|kuaishou|xiaohongshu)",
    re.IGNORECASE,
)
_FOREIGN_SCRIPT_RE = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")

_DROP_CATEGORIES = {"ui_hud", "product_scene", "title_banner", "background_noise"}
_KEEP_CATEGORIES = {"watermark", "foreign_subtitle", "same_lang_subtitle"}


def unload_ollama_model(base_url: str, model: str) -> None:
    """Best-effort unload of an Ollama model from RAM/VRAM to avoid co-loading text + vision models."""
    url = (base_url or "").strip().rstrip("/")
    name = (model or "").strip()
    if not url or not name:
        return
    try:
        httpx.post(
            f"{url}/api/generate",
            json={"model": name, "keep_alive": 0},
            timeout=5.0,
        )
    except Exception:
        pass


def is_ollama_model_installed(base_url: str, model: str) -> bool:
    """Return True if the requested Ollama model tag is present on the local server."""
    url = (base_url or "").strip().rstrip("/")
    wanted = (model or "").strip()
    if not url or not wanted:
        return False
    try:
        resp = httpx.get(f"{url}/api/tags", timeout=2.5)
        if resp.status_code != 200:
            return False
        payload = resp.json()
        models = payload.get("models") or []
        names = [str(m.get("name") or m.get("model") or "") for m in models if isinstance(m, dict)]
        return any(_ollama_model_matches(name, wanted) for name in names)
    except Exception:
        return False


def _pick_representative_frame(
    reg: MaskRegion,
    frames: list[tuple[float, np.ndarray]],
) -> np.ndarray:
    """Choose the frame closest to the midpoint of the region's longest active interval."""
    if not frames:
        raise ValueError("No sampled frames available for vision verification.")
    if len(frames) == 1:
        return frames[0][1]

    target_ts: float | None = None
    valid_intervals = [
        (float(s), float(e))
        for s, e in (reg.active_intervals or [])
        if float(e) > float(s)
    ]
    if valid_intervals:
        longest = max(valid_intervals, key=lambda iv: iv[1] - iv[0])
        target_ts = 0.5 * (longest[0] + longest[1])
    elif float(reg.end_time) > float(reg.start_time):
        target_ts = 0.5 * (float(reg.start_time) + float(reg.end_time))

    if target_ts is None:
        return frames[len(frames) // 2][1]

    best_frame = min(frames, key=lambda item: abs(float(item[0]) - target_ts))[1]
    return best_frame


def _build_composite_inspection_image(frame: np.ndarray, reg: MaskRegion) -> str:
    """
    Build a side-by-side inspection JPEG (base64):
    - Left panel: full frame (max height 448px) with a crisp 3px red rectangle around the candidate box.
    - Right panel: zoomed crop (260px wide x same height) with 35% context padding and thin red box outline.
    """
    fh, fw = frame.shape[:2]
    max_h = 384
    scale = min(1.0, max_h / float(max(1, fh)))
    left_w = max(64, int(round(fw * scale)))
    left_h = max(64, int(round(fh * scale)))
    left = cv2.resize(frame, (left_w, left_h), interpolation=cv2.INTER_AREA)

    rx1 = max(0, min(int(reg.x), fw - 1))
    ry1 = max(0, min(int(reg.y), fh - 1))
    rx2 = max(rx1 + 1, min(int(reg.x + reg.w), fw))
    ry2 = max(ry1 + 1, min(int(reg.y + reg.h), fh))

    lx1 = max(0, min(int(round(rx1 * scale)), left_w - 1))
    ly1 = max(0, min(int(round(ry1 * scale)), left_h - 1))
    lx2 = max(lx1 + 1, min(int(round(rx2 * scale)), left_w - 1))
    ly2 = max(ly1 + 1, min(int(round(ry2 * scale)), left_h - 1))
    cv2.rectangle(left, (lx1, ly1), (lx2, ly2), (0, 0, 255), 3)

    # Right panel: zoomed crop with 35% context margin
    bw = max(1, rx2 - rx1)
    bh = max(1, ry2 - ry1)
    pad_x = max(16, int(round(bw * 0.35)))
    pad_y = max(16, int(round(bh * 0.35)))
    cx1 = max(0, rx1 - pad_x)
    cy1 = max(0, ry1 - pad_y)
    cx2 = min(fw, rx2 + pad_x)
    cy2 = min(fh, ry2 + pad_y)

    crop = frame[cy1:cy2, cx1:cx2].copy()
    # Draw thin red outline showing the exact candidate mask region inside the crop
    ix1 = max(0, rx1 - cx1)
    iy1 = max(0, ry1 - cy1)
    ix2 = max(ix1 + 1, min(crop.shape[1] - 1, rx2 - cx1))
    iy2 = max(iy1 + 1, min(crop.shape[0] - 1, ry2 - cy1))
    thickness = max(2, int(round(max(crop.shape[0], crop.shape[1]) / 180.0)))
    cv2.rectangle(crop, (ix1, iy1), (ix2, iy2), (0, 0, 255), thickness)

    right_w = 220
    right = np.full((left_h, right_w, 3), 24, dtype=np.uint8)
    ch, cw = crop.shape[:2]
    cscale = min(right_w / float(max(1, cw)), left_h / float(max(1, ch)))
    nw = max(1, int(round(cw * cscale)))
    nh = max(1, int(round(ch * cscale)))
    resized_crop = cv2.resize(crop, (nw, nh), interpolation=cv2.INTER_AREA if cscale < 1.0 else cv2.INTER_CUBIC)
    off_x = (right_w - nw) // 2
    off_y = (left_h - nh) // 2
    right[off_y : off_y + nh, off_x : off_x + nw] = resized_crop

    divider = np.full((left_h, 4, 3), 255, dtype=np.uint8)
    composite = np.concatenate([left, divider, right], axis=1)

    ok, buf = cv2.imencode(".jpg", composite, [int(cv2.IMWRITE_JPEG_QUALITY), 80])
    if not ok:
        raise RuntimeError("Không thể mã hóa JPEG để gửi Vision AI.")
    return base64.b64encode(buf.tobytes()).decode("ascii")


def _zone_label(reg: MaskRegion, height: int) -> str:
    cy = (reg.y + reg.h / 2.0) / float(max(1, height))
    if cy < 0.16:
        return "top-edge"
    if cy < 0.45:
        return "upper-middle"
    if cy < 0.70:
        return "center"
    return "bottom"


def _parse_vision_decision(raw: str) -> tuple[str, str, str] | None:
    """Parse (category, action, reason) from vision model JSON or loose text."""
    text = (raw or "").strip()
    if not text:
        return None
    cleaned = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL | re.IGNORECASE).strip()
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, re.DOTALL | re.IGNORECASE)
    if fence:
        cleaned = fence.group(1)
    else:
        brace = re.search(r"(\{.*\})", cleaned, re.DOTALL)
        if brace:
            cleaned = brace.group(1)
    try:
        obj = json.loads(cleaned)
        if isinstance(obj, dict):
            cat = str(obj.get("category") or "").strip().lower()
            act = str(obj.get("action") or "").strip().upper()
            reason = str(obj.get("reason") or "").strip()
            if cat in _DROP_CATEGORIES:
                return cat, "KEEP_CLEAN", reason
            if cat in _KEEP_CATEGORIES:
                if act == "KEEP_CLEAN":
                    return cat, "KEEP_CLEAN", reason
                return cat, "MASK", reason
            if act in ("MASK", "KEEP_CLEAN"):
                return cat or ("watermark" if act == "MASK" else "background_noise"), act, reason
    except Exception:
        pass

    upper = text.upper()
    if "KEEP_CLEAN" in upper or "KEEP CLEAN" in upper:
        return "background_noise", "KEEP_CLEAN", text[:120]
    if re.search(r"\bMASK\b", upper):
        return "watermark", "MASK", text[:120]
    return None


def _is_unmistakable_edge_platform_watermark(reg: MaskRegion, height: int) -> bool:
    texts = [str(t or "").strip() for t in (reg.sample_texts or []) if str(t or "").strip()]
    if not texts:
        return False
    cy_ratio = (reg.y + reg.h / 2.0) / float(max(1, height))
    if not (cy_ratio < 0.16 or cy_ratio > 0.84):
        return False
    return any(_UNMISTAKABLE_PLATFORM_RE.search(t) for t in texts)


def _is_unmistakable_foreign_bottom_hardsub(
    reg: MaskRegion,
    height: int,
    src_norm: str,
    tgt_norm: str,
) -> bool:
    if reg.kind != "hardsub":
        return False
    h_denom = float(max(1, height))
    cy_ratio = (reg.y + reg.h / 2.0) / h_denom
    if cy_ratio < 0.70 or (reg.h / h_denom) > 0.13:
        return False
    texts = [str(t or "").strip() for t in (reg.sample_texts or []) if str(t or "").strip()]
    if len(texts) < 2:
        return False
    has_foreign_script = tgt_norm not in ("zh", "ja", "ko") and any(_FOREIGN_SCRIPT_RE.search(t) for t in texts)
    if has_foreign_script:
        return True
    if src_norm and tgt_norm and src_norm != tgt_norm and len(texts) >= 3:
        return True
    return False


def _conservative_fallback_keep(reg: MaskRegion, width: int, height: int) -> bool:
    """When a single Vision HTTP call fails/times out, drop risky mid-frame & static logos conservatively."""
    if reg.id.startswith("logo_"):
        return False
    cy_ratio = (reg.y + reg.h / 2.0) / float(max(1, height))
    if reg.kind == "hardsub" and 0.20 <= cy_ratio <= 0.65:
        return False
    return True


def verify_mask_regions_with_vision(
    regions: list[MaskRegion],
    frames: list[tuple[float, np.ndarray]],
    width: int,
    height: int,
    *,
    source_language: str = "",
    target_language: str = "vi",
) -> tuple[list[MaskRegion], bool, list[dict[str, Any]]]:
    """
    Inspect every candidate mask box visually with local Ollama Vision (e.g. qwen2.5vl:3b).
    Returns (kept_regions, vision_used, audit_log).
    """
    if not regions or not frames:
        return regions, False, []

    base_url = settings.ollama_base_url.strip().rstrip("/")
    vision_model = settings.ollama_vision_model.strip()
    if not base_url or not vision_model or not is_ollama_model_installed(base_url, vision_model):
        return regions, False, []

    src_norm = (source_language or "").strip().lower()[:2]
    tgt_norm = (target_language or "vi").strip().lower()[:2]
    same_language = bool(src_norm and tgt_norm and src_norm == tgt_norm)

    kept: list[MaskRegion] = []
    audit_log: list[dict[str, Any]] = []
    vision_called_ok = False
    fastpath_used = False
    vision_loaded = False
    text_model = settings.ollama_model.strip()

    try:
        for reg in regions:
            cy_ratio = (reg.y + reg.h / 2.0) / float(max(1, height))
            w_pct = round((reg.w / float(max(1, width))) * 100.0, 1)
            h_pct = round((reg.h / float(max(1, height))) * 100.0, 1)
            zone = _zone_label(reg, height)

            if _is_unmistakable_edge_platform_watermark(reg, height):
                kept.append(reg)
                fastpath_used = True
                audit_log.append(
                    {
                        "id": reg.id,
                        "kind": reg.kind,
                        "zone": zone,
                        "decision": "MASK",
                        "category": "watermark",
                        "reason": "edge_platform_watermark_fastpath",
                        "texts": (reg.sample_texts or [])[:4],
                    }
                )
                continue

            if _is_unmistakable_foreign_bottom_hardsub(reg, height, src_norm, tgt_norm):
                kept.append(reg)
                fastpath_used = True
                audit_log.append(
                    {
                        "id": reg.id,
                        "kind": reg.kind,
                        "zone": zone,
                        "decision": "MASK",
                        "category": "foreign_subtitle",
                        "reason": "foreign_bottom_hardsub_fastpath",
                        "texts": (reg.sample_texts or [])[:4],
                    }
                )
                continue

            if not vision_loaded:
                # Unload text LLM first so both models never compete for RAM on 16GB laptops
                if text_model and text_model != vision_model:
                    unload_ollama_model(base_url, text_model)
                vision_loaded = True

            sample_texts = " | ".join((reg.sample_texts or [])[:4]) or "[graphic logo]"
            prompt = (
                "Inspect the RED rectangle in this composite image.\n"
                "LEFT = full video frame showing where the box sits. RIGHT = zoomed-in crop of the box.\n"
                f"Metadata: kind={reg.kind}, zone={zone}, cy={round(cy_ratio * 100, 1)}%, "
                f"box_size={w_pct}%x{h_pct}%, sample_texts={sample_texts!r}, "
                f"source_language={src_norm or 'unknown'}, target_language={tgt_norm}, same_language={same_language}.\n\n"
                "Decide whether this region should be MASKED (blurred/inpainted out) or KEEP_CLEAN (left untouched).\n"
                "MASK ONLY IF:\n"
                "- watermark: real platform/creator watermark or channel ID/logo (TikTok, Douyin, Bilibili, @channelname, corner creator icon).\n"
                "- foreign_subtitle: burned-in spoken dialogue subtitles in a foreign language (Chinese/English/Japanese/Korean) that must be erased before dubbing.\n"
                "- same_lang_subtitle: ONLY a clean bottom spoken-dialogue subtitle bar (cy >= 72% and h <= 12%); NEVER upper/middle display titles or callouts.\n\n"
                "KEEP_CLEAN (DO NOT MASK) IF:\n"
                "- ui_hud: Windows/macOS/Android/iOS settings window, mouse driver app, menu, button, game HUD/crosshair/scoreboard/timer.\n"
                "- product_scene: text or logo physically printed on a product, box, mousepad, keyboard, wall, poster, shirt, or monitor.\n"
                "- title_banner: on-screen video title header, hook banner, or instructional label/callout (e.g. 'LUA CHON HANG DAU', 'Cam dung nhe!', 'Dung duoc nhe!').\n"
                "- background_noise: ordinary scene objects, plants, furniture, lights, or edges falsely detected as a static logo.\n\n"
                'Reply ONLY valid JSON (put reason first): {"reason": "short visual description of what is inside the red box", '
                '"category": "watermark|foreign_subtitle|same_lang_subtitle|ui_hud|product_scene|title_banner|background_noise", '
                '"action": "MASK|KEEP_CLEAN"}'
            )

            try:
                frame = _pick_representative_frame(reg, frames)
                b64_img = _build_composite_inspection_image(frame, reg)
                resp = httpx.post(
                    f"{base_url}/api/chat",
                    json={
                        "model": vision_model,
                        "messages": [
                            {
                                "role": "system",
                                "content": "You are a strict video QA inspector. Output ONLY a single JSON object.",
                            },
                            {
                                "role": "user",
                                "content": prompt,
                                "images": [b64_img],
                            },
                        ],
                        "stream": False,
                        "think": False,
                        "keep_alive": "180s",
                        "options": {"temperature": 0.0, "num_ctx": 2048},
                    },
                    timeout=180.0,
                )
                resp.raise_for_status()
                data = resp.json()
                raw_content = str(((data.get("message") or {}).get("content")) or data.get("response") or "").strip()
                parsed = _parse_vision_decision(raw_content)
                if parsed is None:
                    raise ValueError(f"Unparseable vision output: {raw_content[:120]}")
                category, action, reason = parsed
                vision_called_ok = True

                # Enforce strict guardrails on model output
                keep_mask = action == "MASK" and category not in _DROP_CATEGORIES
                if keep_mask and (category == "same_lang_subtitle" or (same_language and reg.kind == "hardsub")):
                    if cy_ratio < 0.70 or (reg.h / float(max(1, height))) > 0.13:
                        keep_mask = False
                        reason = f"guardrail_mid_same_lang_title ({reason})"

                if keep_mask:
                    kept.append(reg)
                audit_log.append(
                    {
                        "id": reg.id,
                        "kind": reg.kind,
                        "zone": zone,
                        "decision": "MASK" if keep_mask else "KEEP_CLEAN",
                        "category": category,
                        "reason": reason[:180],
                        "texts": (reg.sample_texts or [])[:4],
                    }
                )
            except Exception as exc:
                keep_mask = _conservative_fallback_keep(reg, width, height)
                if keep_mask:
                    kept.append(reg)
                audit_log.append(
                    {
                        "id": reg.id,
                        "kind": reg.kind,
                        "zone": zone,
                        "decision": "MASK" if keep_mask else "KEEP_CLEAN",
                        "category": "fallback_error",
                        "reason": str(exc)[:180],
                        "texts": (reg.sample_texts or [])[:4],
                    }
                )
    finally:
        # Always free Vision RAM so Whisper/TTS/FFmpeg have headroom
        if vision_loaded:
            unload_ollama_model(base_url, vision_model)

    return kept, (vision_called_ok or fastpath_used), audit_log
