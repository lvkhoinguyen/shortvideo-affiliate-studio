from __future__ import annotations

import base64
import re
from pathlib import Path

import cv2
import httpx
import numpy as np

from app.config import settings
from app.models.dubbing import TranscriptSegment
from app.services.claim_validator import clean_plain_text
from app.services.stage2_dubbing.translator import (
    _has_repetition_collapse,
    _is_ollama_reachable,
)
from app.services.stage3_masking.vision_mask_verifier import (
    is_ollama_model_installed,
    unload_ollama_model,
)
from app.services.stage5_variants.storyboard_planner import _clean_topic

_CART_CTA_RE = re.compile(
    r"(giỏ\s*hàng|góc\s*trái|link|mua\s*ngay|săn\s*deal|đặt\s*hàng|ưu\s*đãi|bấm\s*ngay|tham\s*khảo\s*ngay)",
    re.IGNORECASE,
)


def _is_sparse_or_silent_transcript(segments: list[TranscriptSegment], duration: float) -> bool:
    if duration < 5.0:
        return False
    if not segments:
        return True
    total_words = sum(
        len(((s.translated_text or s.text or "").strip()).split())
        for s in segments
    )
    if len(segments) <= 2 and total_words < 14:
        return True
    if (total_words / max(duration, 1.0)) < 0.9:
        return True
    return False


def _has_cart_cta(text: str) -> bool:
    return bool(_CART_CTA_RE.search(text or ""))


def _describe_video_product_with_vision(
    source_mp4: Path,
    duration: float,
    product_hint: str,
) -> str:
    """Inspect 3 keyframes (15%, 50%, 82%) with local Ollama Vision to describe the demonstrated product."""
    base_url = settings.ollama_base_url.strip().rstrip("/")
    vision_model = settings.ollama_vision_model.strip()
    if not source_mp4.exists() or not base_url or not vision_model:
        return ""
    if not is_ollama_model_installed(base_url, vision_model):
        return ""

    cap = cv2.VideoCapture(str(source_mp4))
    if not cap.isOpened():
        return ""

    tiles: list[np.ndarray] = []
    try:
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
        total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        eff_dur = float(duration or (total_frames / fps if total_frames > 0 and fps > 0 else 0.0))
        ratios = (0.15, 0.50, 0.82)
        for ratio in ratios:
            if total_frames > 1:
                idx = max(0, min(total_frames - 1, int(round(total_frames * ratio))))
                cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
            elif eff_dur > 0:
                cap.set(cv2.CAP_PROP_POS_MSEC, eff_dur * ratio * 1000.0)
            ok, frame = cap.read()
            if not ok or frame is None:
                continue
            fh, fw = frame.shape[:2]
            scale = min(240.0 / float(max(1, fh)), 180.0 / float(max(1, fw)))
            nw = max(32, int(round(fw * scale)))
            nh = max(32, int(round(fh * scale)))
            tile = cv2.resize(frame, (nw, nh), interpolation=cv2.INTER_AREA)
            if tile.shape[0] != 240 or tile.shape[1] != 180:
                canvas = np.zeros((240, 180, 3), dtype=np.uint8)
                oy = (240 - nh) // 2
                ox = (180 - nw) // 2
                canvas[oy : oy + nh, ox : ox + nw] = tile
                tile = canvas
            tiles.append(tile)
    finally:
        cap.release()

    if not tiles:
        return ""

    strip = np.concatenate(tiles, axis=1)
    ok, buf = cv2.imencode(".jpg", strip, [int(cv2.IMWRITE_JPEG_QUALITY), 80])
    if not ok:
        return ""
    b64_img = base64.b64encode(buf.tobytes()).decode("ascii")

    text_model = settings.ollama_model.strip()
    if text_model and text_model != vision_model:
        unload_ollama_model(base_url, text_model)

    try:
        hint = f" (gợi ý sản phẩm: {product_hint})" if product_hint else ""
        prompt = (
            f"Đây là 3 khung hình đại diện của một video ngắn bán hàng{hint}. "
            "Hãy mô tả ngắn gọn đúng 2 câu tiếng Việt về: sản phẩm vật lý đang xuất hiện, "
            "đặc điểm nhìn thấy được (màu sắc, kiểu dáng, tính năng nổi bật) và cách người quay đang sử dụng/test nó. "
            "Không bịa thông tin không có trong hình."
        )
        resp = httpx.post(
            f"{base_url}/api/chat",
            json={
                "model": vision_model,
                "messages": [
                    {"role": "system", "content": "Trả lời ngắn gọn 2 câu tiếng Việt mô tả đúng hình ảnh."},
                    {"role": "user", "content": prompt, "images": [b64_img]},
                ],
                "stream": False,
                "think": False,
                "keep_alive": "90s",
                "options": {"temperature": 0.1, "num_ctx": 2048},
            },
            timeout=180.0,
        )
        resp.raise_for_status()
        data = resp.json()
        raw = str(((data.get("message") or {}).get("content")) or data.get("response") or "").strip()
        raw = re.sub(r"<think>.*?</think>", "", raw, flags=re.DOTALL | re.IGNORECASE).strip()
        return raw[:400]
    except Exception:
        return ""
    finally:
        unload_ollama_model(base_url, vision_model)


def _allocate_slots(duration: float, n_parts: int) -> list[tuple[float, float]]:
    start_t = 0.2
    end_t = max(start_t + 1.8, float(duration) - 0.25)
    span = end_t - start_t
    if n_parts == 3:
        weights = [0.28, 0.42, 0.30]
    else:
        weights = [0.24, 0.34, 0.22, 0.20]
    slots: list[tuple[float, float]] = []
    cursor = start_t
    for i, w in enumerate(weights):
        seg_end = end_t if i == len(weights) - 1 else round(cursor + span * w, 3)
        slots.append((round(cursor, 3), max(round(cursor + 0.5, 3), seg_end)))
        cursor = seg_end + 0.04
    return slots


def _build_template_lines(
    n_parts: int,
    product_display: str,
    product_usp: str,
    product_price: str,
    cta: str,
) -> list[str]:
    usp_txt = product_usp.strip() or "thiết kế gọn đẹp, dùng thực tế cực tiện và bền bỉ"
    price_txt = (
        f"Mức giá hiện đang rất hời, chỉ {product_price.strip()}."
        if product_price.strip()
        else "Mức giá đang có ưu đãi rất hời cho người mua sớm."
    )
    if n_parts == 3:
        return [
            f"Nếu bạn đang tìm {product_display} đáng tiền thì đừng bỏ qua em này.",
            f"Điểm ăn tiền là {usp_txt}. {price_txt}",
            cta,
        ]
    return [
        f"Mọi người ơi, đang tìm {product_display} xịn mà dễ dùng thì xem ngay em này nhé.",
        f"Trên tay thực tế rất chắc chắn, nổi bật với {usp_txt}.",
        f"Dùng hàng ngày cực ổn áp. {price_txt}",
        cta,
    ]


def _generate_sales_lines_with_ollama(
    n_parts: int,
    slots: list[tuple[float, float]],
    product_display: str,
    visual_desc: str,
    product_usp: str,
    product_price: str,
    cta: str,
) -> list[str] | None:
    base_url = settings.ollama_base_url.strip().rstrip("/")
    model = settings.ollama_model.strip()
    if not base_url or not model or not _is_ollama_reachable(base_url, model):
        return None

    roles = (
        ["Hook 3s đầu đánh trúng nhu cầu", "Demo & Điểm ăn tiền", "CTA chốt đơn giỏ hàng"]
        if n_parts == 3
        else [
            "Hook 3s đầu gây chú ý",
            "Demo cận cảnh & Điểm ăn tiền (USP)",
            "Cảm nhận thực tế & Giá/Ưu đãi",
            "CTA kêu gọi bấm giỏ hàng góc trái",
        ]
    )
    slot_guides = []
    for i, ((st, en), role) in enumerate(zip(slots, roles)):
        max_w = max(7, min(22, int(round((en - st) * 3.0))))
        slot_guides.append(f"{i}. ({en - st:.1f}s, tối đa {max_w} từ) {role}")

    prompt = (
        f"Bạn là biên kịch TikTok Shop Affiliate chuyên chốt đơn. Hãy viết đúng {n_parts} câu lời thoại tiếng Việt "
        f"quảng cáo cho sản phẩm: '{product_display}'.\n"
        + (f"- Mô tả hình ảnh thực tế trong video: {visual_desc}\n" if visual_desc else "")
        + (f"- Điểm nổi bật (USP): {product_usp}\n" if product_usp.strip() else "")
        + (f"- Giá / ưu đãi: {product_price}\n" if product_price.strip() else "")
        + f"- Câu CTA cuối nên dựa theo ý: {cta}\n"
        "Cấu trúc từng dòng:\n"
        + "\n".join(slot_guides)
        + "\nYêu cầu: giọng nói tự nhiên, thúc đẩy bấm giỏ hàng góc trái, KHÔNG dùng từ phóng đại/cam kết 100%, "
        f"KHÔNG giải thích. Chỉ trả về đúng {n_parts} dòng định dạng '0. ...' đến '{n_parts - 1}. ...'."
    )
    try:
        resp = httpx.post(
            f"{base_url}/api/chat",
            json={
                "model": model,
                "messages": [
                    {
                        "role": "system",
                        "content": (
                            f"Chỉ trả về đúng {n_parts} dòng đánh số 0. đến {n_parts - 1}. "
                            "Mỗi dòng 1 câu tiếng Việt ngắn gọn tự nhiên."
                        ),
                    },
                    {"role": "user", "content": prompt},
                ],
                "stream": False,
                "keep_alive": "90s",
                "options": {"temperature": 0.35, "repeat_penalty": 1.15, "num_ctx": 2048},
            },
            timeout=60.0,
        )
        resp.raise_for_status()
        data = resp.json()
        content = str(((data.get("message") or {}).get("content")) or data.get("response") or "").strip()
        parsed: dict[int, str] = {}
        for raw_line in content.splitlines():
            m = re.match(r"^\s*(\d+)\s*[\.\)\-:]\s*(.+)$", raw_line.strip())
            if not m:
                continue
            idx = int(m.group(1))
            val = m.group(2).strip().strip('"').strip()
            if 0 <= idx < n_parts and val:
                parsed[idx] = val
        if len(parsed) < n_parts:
            return None
        lines = [parsed[i] for i in range(n_parts)]
        if _has_repetition_collapse([str(i) for i in range(n_parts)], lines):
            return None
        return lines
    except Exception:
        return None


def _ensure_closing_cta(
    segments: list[TranscriptSegment],
    duration: float,
    cta: str,
) -> list[TranscriptSegment]:
    cleaned: list[TranscriptSegment] = []
    for seg in segments:
        txt = clean_plain_text((seg.translated_text or seg.text or "").strip())
        if not txt:
            txt = (seg.translated_text or seg.text or "").strip()
        cleaned.append(seg.model_copy(update={"translated_text": txt}))

    if not cleaned:
        return cleaned

    last = cleaned[-1]
    if _has_cart_cta(last.translated_text):
        return cleaned

    short_cta = cta.strip() or "Bấm ngay giỏ hàng góc trái để săn deal nhé!"
    if duration > 0 and (duration - last.end) >= 2.2:
        new_start = round(last.end + 0.05, 3)
        new_end = round(min(duration - 0.1, new_start + 2.8), 3)
        if new_end > new_start + 0.6:
            cleaned.append(
                TranscriptSegment(
                    id=len(cleaned),
                    start=new_start,
                    end=new_end,
                    speaker_id=last.speaker_id,
                    text=short_cta,
                    translated_text=short_cta,
                )
            )
            return cleaned

    if len(last.translated_text.split()) <= 14:
        merged_txt = f"{last.translated_text.rstrip('.!? ')}. {short_cta}"
        cleaned[-1] = last.model_copy(update={"translated_text": clean_plain_text(merged_txt)})
        return cleaned

    last_dur = last.end - last.start
    if last_dur > 4.2:
        split_at = round(last.end - 2.2, 3)
        cleaned[-1] = last.model_copy(update={"end": split_at})
        cleaned.append(
            TranscriptSegment(
                id=len(cleaned),
                start=round(split_at + 0.05, 3),
                end=round(max(split_at + 1.0, last.end), 3),
                speaker_id=last.speaker_id,
                text=short_cta,
                translated_text=short_cta,
            )
        )
    else:
        merged_txt = f"{last.translated_text.rstrip('.!? ')}. {short_cta}"
        cleaned[-1] = last.model_copy(update={"translated_text": clean_plain_text(merged_txt)})
    return cleaned


def build_affiliate_sales_script(
    job_dir: Path,
    segments: list[TranscriptSegment],
    *,
    duration: float,
    target_language: str = "vi",
    product_name: str = "",
    product_usp: str = "",
    product_price: str = "",
    product_cta_hint: str = "",
    source_title: str = "",
) -> tuple[list[TranscriptSegment], str]:
    """
    Transform silent/sparse product clips into full Vietnamese Affiliate sales scripts (Hook -> USP -> CTA)
    using local Vision + Text AI, or enhance speech review clips with claim cleanup and closing cart CTA.
    """
    is_vi = (target_language or "vi").strip().lower().startswith("vi")
    product_display = product_name.strip() or (_clean_topic(source_title, is_vi) if source_title else "sản phẩm này")
    cta = product_cta_hint.strip() or (
        "Link chính hãng kèm ưu đãi mình gắn sẵn ở giỏ hàng góc trái, bấm xem ngay nhé!"
        if is_vi
        else "Check the link in the cart below for the latest deal!"
    )

    if _is_sparse_or_silent_transcript(segments, duration):
        n_parts = 3 if duration < 14.0 else 4
        slots = _allocate_slots(duration, n_parts)
        visual_desc = _describe_video_product_with_vision(job_dir / "source.mp4", duration, product_display)
        ai_lines = _generate_sales_lines_with_ollama(
            n_parts=n_parts,
            slots=slots,
            product_display=product_display,
            visual_desc=visual_desc,
            product_usp=product_usp,
            product_price=product_price,
            cta=cta,
        )
        if ai_lines:
            lines = ai_lines
            engine = "ollama_affiliate_vision" if visual_desc else "ollama_affiliate_script"
        else:
            lines = _build_template_lines(n_parts, product_display, product_usp, product_price, cta)
            engine = "template_affiliate"

        # Ensure closing line carries a real buying CTA
        if not _has_cart_cta(lines[-1]):
            lines[-1] = f"{lines[-1].rstrip('.!? ')}. {cta}"

        out_segs: list[TranscriptSegment] = []
        for idx, ((st, en), raw_txt) in enumerate(zip(slots, lines)):
            safe_txt = clean_plain_text(raw_txt.strip()) or raw_txt.strip()
            out_segs.append(
                TranscriptSegment(
                    id=idx,
                    start=st,
                    end=en,
                    speaker_id="SPEAKER_00",
                    text=safe_txt,
                    translated_text=safe_txt,
                )
            )
        return out_segs, engine

    # Speech / review clip: preserve speaker turns & timestamps, clean claims, append closing CTA
    enhanced = _ensure_closing_cta(segments, duration, cta)
    return enhanced, "affiliate_cta_enhanced"
