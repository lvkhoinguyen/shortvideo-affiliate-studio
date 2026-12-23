from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Literal, Optional

from app.config import settings
from app.models.dubbing import TranscriptSegment

ClaimSeverity = Literal["block", "warn"]


@dataclass
class ClaimViolation:
    segment_id: int
    field: str
    matched: str
    reason: str
    severity: ClaimSeverity
    suggestion: str


# (regex_pattern, reason_tag, severity, deterministic_safe_replacement)
# Adapted from neivnek/marketing core/claim_validator.py, extended & fixed to use re.finditer (no duplicate capture groups).
BANNED_RULES: list[tuple[str, str, ClaimSeverity, str]] = [
    # Vietnamese — block
    (r"(?i)\b(?:chữa\s*(?:khỏi|bệnh|hẳn)|trị\s*(?:dứt|khỏi|hẳn))\b", "medical_cure_vi", "block", "hỗ trợ cải thiện"),
    (r"(?i)\b100\s*%\s*(?:đảm\s*bảo|chắc\s*chắn|hiệu\s*quả)\b", "absolute_guarantee_vi", "block", "được nhiều khách hàng tin dùng"),
    (r"(?i)\b(?:kỳ\s*diệu|thần\s*kỳ|phép\s*màu|thần\s*dược)\b", "miracle_claim_vi", "block", "ấn tượng"),
    (r"(?i)\b(?:không\s*có\s*tác\s*dụng\s*phụ|hoàn\s*toàn\s*an\s*toàn)\b", "safety_absolute_vi", "block", "dịu nhẹ, phù hợp sử dụng hàng ngày"),
    (r"(?i)\b(?:giảm\s*cân\s*cấp\s*tốc|trắng\s*da\s*sau\s*1\s*đêm|hiệu\s*quả\s*tức\s*thì)\b", "unrealistic_result_vi", "block", "hỗ trợ chăm sóc đều đặn theo thời gian"),
    # Vietnamese — warn
    (r"(?i)\b(?:đảm\s*bảo\s*(?:hoàn\s*tiền|refund)\s*100\s*%)\b", "refund_guarantee_vi", "warn", "chính sách hỗ trợ đổi trả theo quy định"),
    (r"(?i)\b(?:số\s*1\s*(?:thế\s*giới|việt\s*nam)|tốt\s*nhất\s*thế\s*giới|vô\s*địch)\b", "superlative_claim_vi", "warn", "được ưa chuộng hàng đầu"),
    (r"(?i)(?<!\w)(?:số\s*1)(?!\w)", "superlative_vi", "warn", "nổi bật"),
    # English — block
    (r"(?i)\b(?:guaranteed?\s+cure|definitive\s+treatment|cure[sd]?)\b", "medical_cure_en", "block", "helps support"),
    (r"(?i)\b100\s*%\s*(?:guaranteed?|effective|safe)\b", "absolute_guarantee_en", "block", "trusted by many customers"),
    (r"(?i)\b(?:miracle|magic\s+pill|wonder\s+drug|instant\s+fix)\b", "miracle_claim_en", "block", "noticeable"),
    (r"(?i)\b(?:no\s+side\s+effects|completely\s+safe)\b", "safety_absolute_en", "block", "gentle for daily use"),
    # English — warn
    (r"(?i)(?:#1\s+in\s+the\s+world|\bbest\s+in\s+the\s+world\b)", "superlative_en", "warn", "a customer favorite"),
    # Khmer — block
    (r"ព្យាបាល|ជាសះស្បើយ|ជាទូទាត់", "medical_cure_km", "block", "ជួយគាំទ្រ"),
    (r"ធានា\s*១០០|ចាំបាច់\s*ជោគជ័យ", "absolute_guarantee_km", "block", "ទទួលបានការទុកចិត្ត"),
    (r"អស្ចារ្យ|អព្ភូតហេតុ|ឱសថ\s*វេទ", "miracle_claim_km", "block", "គួរឱ្យចាប់អារម្មណ៍"),
    (r"គ្មាន\s*ផល\s*ប៉ះពាល់", "safety_absolute_km", "block", "ទន់ភ្លន់សម្រាប់ប្រើប្រចាំថ្ងៃ"),
]

_COMPILED_RULES = [
    (re.compile(pattern), reason, severity, replacement)
    for pattern, reason, severity, replacement in BANNED_RULES
]


def _scan_text(segment_id: int, field: str, text: str) -> list[ClaimViolation]:
    if not text:
        return []
    found: list[ClaimViolation] = []
    seen_spans: list[tuple[int, int]] = []
    for regex, reason, severity, replacement in _COMPILED_RULES:
        for match in regex.finditer(text):
            start, end = match.span()
            if any(not (end <= s or start >= e) for s, e in seen_spans):
                continue
            seen_spans.append((start, end))
            found.append(
                ClaimViolation(
                    segment_id=segment_id,
                    field=field,
                    matched=match.group(0).strip(),
                    reason=reason,
                    severity=severity,
                    suggestion=replacement,
                )
            )
    return found


def _apply_deterministic_cleanup(text: str) -> str:
    if not text:
        return text
    cleaned = text
    for regex, _reason, _severity, replacement in _COMPILED_RULES:
        cleaned = regex.sub(replacement, cleaned)
    # Collapse duplicate spaces introduced by replacements
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned).strip()
    return cleaned


def validate_segment_texts(segments: list[TranscriptSegment]) -> tuple[bool, list[ClaimViolation]]:
    """Scan translated_text (if present) else text across segments for Meta/TikTok ad policy risks."""
    violations: list[ClaimViolation] = []
    for seg in segments:
        if (seg.translated_text or "").strip():
            violations.extend(_scan_text(seg.id, "translated_text", seg.translated_text))
        elif (seg.text or "").strip():
            violations.extend(_scan_text(seg.id, "text", seg.text))
    is_clean = not any(v.severity == "block" for v in violations)
    return is_clean, violations


def validate_plain_texts(texts: list[str]) -> list[ClaimViolation]:
    """Scan plain narration strings (e.g. Stage 5 storyboard shots)."""
    violations: list[ClaimViolation] = []
    for idx, txt in enumerate(texts):
        violations.extend(_scan_text(idx, "text", txt))
    return violations


def clean_plain_text(text: str) -> str:
    """Deterministically rewrite risky ad claims in a single string."""
    return _apply_deterministic_cleanup(text)


def _rewrite_with_gemini(
    segments: list[TranscriptSegment],
    risky_ids: set[int],
) -> Optional[dict[int, str]]:
    if not settings.gemini_api_key.strip() or not risky_ids:
        return None
    try:
        from app.core.gemini_client import generate_gemini_text

        payload = []
        for seg in segments:
            if seg.id in risky_ids:
                content = (seg.translated_text or "").strip() or (seg.text or "").strip()
                payload.append({"id": seg.id, "text": content})
        if not payload:
            return None

        prompt = (
            "Bạn là chuyên viên kiểm duyệt quảng cáo Meta/TikTok.\n"
            "Hãy viết lại các câu thoại dưới đây để LOẠI BỎ mọi cam kết tuyệt đối, tuyên bố chữa khỏi bệnh, "
            "từ ngữ phóng đại ('kỳ diệu', '100% đảm bảo', 'không tác dụng phụ', 'số 1 thế giới'). "
            "Giữ nguyên ngôn ngữ gốc, giữ giọng điệu bán hàng tự nhiên và độ dài tương đương.\n"
            'Trả về DUY NHẤT JSON object dạng {"rewrites": [{"id": 0, "text": "..."}]}.\n\n'
            f"Danh sách câu:\n{json.dumps(payload, ensure_ascii=False)}"
        )
        raw = generate_gemini_text(prompt, max_tokens=2048, timeout=30.0)
        cleaned = raw.strip()
        fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, re.DOTALL)
        if fence:
            cleaned = fence.group(1)
        else:
            obj = re.search(r"(\{.*\})", cleaned, re.DOTALL)
            if obj:
                cleaned = obj.group(1)
        data = json.loads(cleaned)
        rewrites = data.get("rewrites") or []
        mapping: dict[int, str] = {}
        for item in rewrites:
            if isinstance(item, dict) and "id" in item and item.get("text"):
                mapping[int(item["id"])] = str(item["text"]).strip()
        return mapping or None
    except Exception:
        return None


def _rewrite_with_ollama(
    segments: list[TranscriptSegment],
    risky_ids: set[int],
) -> Optional[dict[int, str]]:
    base_url = settings.ollama_base_url.strip().rstrip("/")
    model = settings.ollama_model.strip()
    if not base_url or not model or not risky_ids:
        return None
    try:
        import httpx
        from app.services.stage2_dubbing.translator import _is_ollama_reachable

        if not _is_ollama_reachable(base_url, model):
            return None

        payload = []
        for seg in segments:
            if seg.id in risky_ids:
                content = (seg.translated_text or "").strip() or (seg.text or "").strip()
                payload.append({"id": seg.id, "text": content})
        if not payload:
            return None

        prompt = (
            "Bạn là chuyên viên kiểm duyệt quảng cáo Meta/TikTok.\n"
            "Hãy viết lại các câu thoại dưới đây để LOẠI BỎ mọi cam kết tuyệt đối, tuyên bố chữa khỏi bệnh, "
            "từ ngữ phóng đại ('kỳ diệu', '100% đảm bảo', 'không tác dụng phụ', 'số 1 thế giới'). "
            "Giữ nguyên ngôn ngữ gốc, giữ giọng điệu bán hàng tự nhiên và độ dài tương đương.\n"
            'Trả về DUY NHẤT JSON object dạng {"rewrites": [{"id": 0, "text": "..."}]}.\n\n'
            f"Danh sách câu:\n{json.dumps(payload, ensure_ascii=False)}"
        )
        resp = httpx.post(
            f"{base_url}/api/chat",
            json={
                "model": model,
                "messages": [
                    {
                        "role": "system",
                        "content": 'Chỉ trả về JSON hợp lệ dạng {"rewrites": [{"id": 0, "text": "..."}]}.',
                    },
                    {"role": "user", "content": prompt},
                ],
                "stream": False,
                "format": "json",
                "keep_alive": "60s",
                "options": {"temperature": 0.2, "repeat_penalty": 1.15, "num_ctx": 2048},
            },
            timeout=45.0,
        )
        resp.raise_for_status()
        data_resp = resp.json()
        raw = str(((data_resp.get("message") or {}).get("content")) or data_resp.get("response") or "").strip()
        cleaned = raw
        fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, re.DOTALL)
        if fence:
            cleaned = fence.group(1)
        else:
            obj = re.search(r"(\{.*\})", cleaned, re.DOTALL)
            if obj:
                cleaned = obj.group(1)
        data = json.loads(cleaned)
        rewrites = data.get("rewrites") or []
        mapping: dict[int, str] = {}
        for item in rewrites:
            if isinstance(item, dict) and "id" in item and item.get("text"):
                mapping[int(item["id"])] = str(item["text"]).strip()
        return mapping or None
    except Exception:
        return None


def clean_segment_texts(
    segments: list[TranscriptSegment],
    *,
    use_llm: bool = True,
) -> tuple[list[TranscriptSegment], list[ClaimViolation], str]:
    """
    Validate and safely rewrite risky claims in segments.
    Returns (cleaned_segments, violations_found_before_clean, rewrite_engine).
    """
    _is_clean, violations = validate_segment_texts(segments)
    if not violations:
        return [s.model_copy() for s in segments], [], "none"

    risky_ids = {v.segment_id for v in violations}
    llm_map: Optional[dict[int, str]] = None
    engine = "rule_based"
    if use_llm:
        llm_map = _rewrite_with_gemini(segments, risky_ids)
        if llm_map:
            engine = "gemini"
        else:
            llm_map = _rewrite_with_ollama(segments, risky_ids)
            if llm_map:
                engine = "ollama"

    cleaned_list: list[TranscriptSegment] = []
    for seg in segments:
        if seg.id not in risky_ids:
            cleaned_list.append(seg.model_copy())
            continue
        use_translated = bool((seg.translated_text or "").strip())
        if llm_map and seg.id in llm_map:
            rewritten = _apply_deterministic_cleanup(llm_map[seg.id])
        else:
            src_txt = seg.translated_text if use_translated else seg.text
            rewritten = _apply_deterministic_cleanup(src_txt)
        if use_translated:
            cleaned_list.append(seg.model_copy(update={"translated_text": rewritten}))
        else:
            cleaned_list.append(seg.model_copy(update={"text": rewritten}))

    return cleaned_list, violations, engine
