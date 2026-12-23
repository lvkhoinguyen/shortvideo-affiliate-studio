from __future__ import annotations

import json
import re
from typing import Any

from app.config import settings
from app.models.variants import SceneShot, VariantPlan, VariantScriptSegment
from app.services.claim_validator import clean_plain_text
from app.services.stage2_dubbing.language_resolver import normalize_lang_code
from app.services.stage2_dubbing.translator import _loads_resilient_json, _normalize_json_value


_EMOJI_RE = re.compile(r"[\U00010000-\U0010ffff\u2600-\u27bf\ufe0f]+")
_VI_DIACRITIC_RE = re.compile(
    r"[ăâđêôơưĂÂĐÊÔƠƯàáảãạằắẳẵặầấẩẫậèéẻẽẹềếểễệìíỉĩịòóỏõọồốổỗộờớởỡợùúủũụừứửữựỳýỷỹỵ]"
)
_NON_LATIN_SCRIPT_RE = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af\u0400-\u04ff\u0e00-\u0e7f\u1780-\u17ff]")
_EN_PROSE_WORDS = {
    "the", "is", "are", "was", "were", "your", "my", "our", "this", "that", "these", "those",
    "how", "why", "what", "when", "where", "for", "with", "from", "into", "onto", "about",
    "skin", "feeling", "routine", "review", "tight", "dull", "best", "top", "tutorial", "tips",
    "morning", "night", "daily", "winter", "summer", "you", "and", "or", "to", "of", "in", "on",
    "asmr", "skincare", "makeup", "unboxing", "haul", "shorts", "video",
}
_DANGLING_TAIL_WORDS = {
    "+", "-", "/", "&", "và", "của", "cho", "với", "là", "tại", "ở", "trong", "để", "như",
    "mà", "hay", "hoặc", "nhưng", "rất", "cực", "kể", "bị", "được", "các", "những", "một",
    "hôm", "nay", "ngày", "này", "đó", "đây", "đấy", "kia", "vẫn", "đang", "sẽ", "đã",
    "and", "or", "but", "to", "for", "with", "of", "in", "on", "at", "the", "a", "an", "is", "are",
}
_VI_CLAUSE_SPLIT_WORDS = {
    "ngắt", "hôm", "ngày", "cách", "hướng", "khi", "đừng", "nhưng", "mà", "vì", "nên",
    "để", "giúp", "cho", "cùng", "bạn", "tôi", "mình", "xem", "bị", "được",
}


def _strip_dangling_tail(txt: str) -> str:
    words = txt.split()
    while len(words) > 1 and words[-1].lower().strip(".,;:!?") in _DANGLING_TAIL_WORDS:
        words.pop()
    return " ".join(words).rstrip(".,;:!?-~|/*_+& ")


def _clean_speech_text(raw: str, max_words: int = 0) -> str:
    """Strip URLs, hashtags, mentions, emojis, and excess punctuation for clean TTS speech."""
    txt = re.sub(r"https?://\S+", "", raw or "")
    txt = re.sub(r"[#@]\S+", "", txt)
    txt = _EMOJI_RE.sub(" ", txt)
    txt = re.sub(r"\s+", " ", txt).strip()
    txt = txt.strip(".,;:!?-~|/*_+ ")
    if max_words > 0 and txt:
        words = txt.split()
        if len(words) > max_words:
            # Prefer keeping the first complete sentence/clause if it fits cleanly
            first_sent = re.split(r"(?<=[.!?])\s+", txt)[0].strip()
            if first_sent and 3 <= len(first_sent.split()) <= max_words:
                txt = first_sent.rstrip(".,;:!? ")
            else:
                txt = _strip_dangling_tail(" ".join(words[:max_words]))
        else:
            txt = _strip_dangling_tail(txt)
    return txt


def _looks_like_foreign_prose(text: str) -> bool:
    if not text:
        return True
    if _NON_LATIN_SCRIPT_RE.search(text):
        return True
    if _VI_DIACRITIC_RE.search(text):
        return False
    if "?" in text or "!" in text:
        return True
    words = [w.lower().strip(".,;:!?()[]\"'") for w in text.split() if w.strip()]
    if not words:
        return True
    en_hits = sum(1 for w in words if w in _EN_PROSE_WORDS)
    if en_hits >= 2 or (len(words) >= 3 and en_hits >= 1) or len(words) >= 4:
        return True
    return False


def _clean_topic(raw_title: str, is_vi: bool) -> str:
    cleaned_raw = re.sub(r"https?://\S+", "", raw_title or "")
    cleaned_raw = re.sub(r"[#@]\S+", "", cleaned_raw)
    cleaned_raw = _EMOJI_RE.sub(" ", cleaned_raw)
    cleaned_raw = re.sub(r"\s+", " ", cleaned_raw).strip()

    if is_vi and _looks_like_foreign_prose(cleaned_raw):
        return "sản phẩm này"

    # Strip trailing title dividers / clauses (e.g. "Bình giữ nhiệt | Review", "Rau khoai lang ngắt ngọn hôm nay, ...")
    primary_part = re.split(r"[|•—–?!,;:]", cleaned_raw)[0].strip()
    topic = _clean_speech_text(primary_part or cleaned_raw, max_words=6)
    if is_vi and topic:
        words = topic.split()
        # Avoid cutting a descriptive Vietnamese sentence mid-phrase (e.g. "Rau khoai lang ngắt ngọn hôm")
        if len(words) >= 4:
            for idx in range(2, len(words)):
                if words[idx].lower().strip(".,;:!?") in _VI_CLAUSE_SPLIT_WORDS:
                    topic = " ".join(words[:idx])
                    break
        topic = _strip_dangling_tail(topic)
    if len(topic) > 42:
        clipped = _strip_dangling_tail(topic[:42].rsplit(" ", 1)[0].strip())
        topic = clipped or topic[:42].strip()
    if is_vi and _looks_like_foreign_prose(topic):
        return "nội dung này"
    return topic or ("nội dung này" if is_vi else "this topic")


def _extract_usable_body_snippet(snippet: str, max_words: int, is_vi: bool) -> str:
    """Return a clean, coherent snippet suitable for a body shot, or empty string if fragmented."""
    raw = re.sub(r"https?://\S+", "", snippet or "")
    raw = re.sub(r"[#@]\S+", "", raw)
    raw = _EMOJI_RE.sub(" ", raw)
    raw = re.sub(r"\s+", " ", raw).strip()
    if not raw:
        return ""
    # Reject mid-sentence lowercase continuations (e.g. "tôi bên dưới...", "da ẩm...")
    first_alpha = next((ch for ch in raw if ch.isalpha()), "")
    if first_alpha and first_alpha.islower():
        return ""
    if is_vi and _looks_like_foreign_prose(raw):
        return ""
    clean = _clean_speech_text(raw, max_words=max_words)
    if len(clean.split()) < 3:
        return ""
    return clean


def _extract_json_object(text: str) -> dict[str, Any]:
    cleaned = text.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, re.DOTALL)
    if fence:
        cleaned = fence.group(1)
    else:
        obj = re.search(r"(\{.*\})", cleaned, re.DOTALL)
        if obj:
            cleaned = obj.group(1)
    data = _loads_resilient_json(cleaned)
    if not isinstance(data, dict):
        raise ValueError("Storyboard planner did not return a JSON object.")
    normalized = _normalize_json_value(data)
    return normalized if isinstance(normalized, dict) else data


def _build_planner_prompt(
    scenes: list[SceneShot],
    count: int,
    target_language: str,
    original_title: str,
    tiktok_goal: str = "growth_follow",
    product_cta_hint: str = "",
) -> str:
    is_vi = normalize_lang_code(target_language) == "vi"
    topic = _clean_topic(original_title, is_vi)
    goal_desc = {
        "growth_follow": "Tăng Follow hướng tới 1.000 follow (CTA mềm kêu gọi theo dõi, lưu video, bình luận).",
        "affiliate_review": (
            "Bán hàng TikTok Shop Affiliate (CTA tự nhiên chỉ link/giỏ hàng, tuyệt đối không phóng đại công dụng)."
            + (f" Gợi ý CTA: {product_cta_hint.strip()}" if product_cta_hint.strip() else "")
        ),
        "balanced": "Cân bằng giữa kéo tương tác/Follow và giới thiệu sản phẩm tinh tế.",
    }.get(tiktok_goal, "Tăng Follow hướng tới 1.000 follow.")
    scenes_desc = [
        {
            "scene_id": s.scene_id,
            "duration_sec": round(s.duration, 2),
            "role_hint": s.role_hint,
            "original_snippet": _clean_speech_text(s.transcript_snippet, max_words=12),
        }
        for s in scenes
    ]
    return (
        f"Bạn là đạo diễn sáng tạo video ngắn 9:16 (áp dụng khung ABCD: Attention/Hook - Branding/Body - Connection - Direction/CTA).\n"
        f"Hãy tạo đúng {count} biến thể video mới bằng ngôn ngữ '{target_language}' từ danh sách cảnh quay gốc dưới đây.\n"
        f"Tiêu đề / chủ đề video gốc: {topic}\n"
        f"Mục tiêu TikTok: {goal_desc}\n\n"
        "YÊU CẦU BẮT BUỘC:\n"
        "1. Mỗi biến thể phải **đảo thứ tự cảnh (`scene_order[]`)** khác với thứ tự gốc [0, 1, 2...] (nếu có >=2 cảnh) và khác với các biến thể còn lại.\n"
        "2. Viết lại lời thoại hoàn toàn mới (`script_segments[]`) tương ứng từng cảnh trong `scene_order[]`, đảm bảo **mạch lạc, logic, chuyển ý tự nhiên, không lặp lại ý giữa các cảnh** (Hook cuốn hút -> Body thuyết phục -> CTA rõ ràng).\n"
        "3. KHÔNG đưa `#hashtag`, `@mention` hay emoji vào lời thoại. Độ dài mỗi câu tối đa khoảng 3 từ cho mỗi giây `duration_sec`, để tổng thời lượng đọc khớp với video gốc (<= 60 giây).\n"
        "4. Trả về DUY NHẤT một JSON object hợp lệ theo schema:\n"
        "{\n"
        '  "variants": [\n'
        "    {\n"
        '      "strategy": "Tên chiến lược ngắn (VD: Hook Kết Quả Trước)",\n'
        '      "title": "Tiêu đề ngắn cho biến thể",\n'
        '      "scene_order": [2, 0, 1],\n'
        '      "script_segments": [\n'
        '        {"scene_id": 2, "role": "hook", "text": "..."},\n'
        '        {"scene_id": 0, "role": "body", "text": "..."},\n'
        '        {"scene_id": 1, "role": "cta", "text": "..."}\n'
        "      ]\n"
        "    }\n"
        "  ]\n"
        "}\n\n"
        f"Danh sách cảnh gốc:\n{json.dumps(scenes_desc, ensure_ascii=False)}"
    )


def _generate_distinct_orders(scene_ids: list[int], count: int) -> list[list[int]]:
    n = len(scene_ids)
    if n <= 1:
        return [list(scene_ids) for _ in range(count)]

    candidates: list[list[int]] = []
    # Strategy A: CTA/final payoff shot first as visual Hook, then original opening & middle
    candidates.append([scene_ids[-1]] + scene_ids[:-1])
    # Strategy B: Reverse order
    candidates.append(list(reversed(scene_ids)))
    # Strategy C: Middle body shot first as pattern interrupt
    if n >= 3:
        mid = n // 2
        candidates.append([scene_ids[mid]] + scene_ids[:mid] + scene_ids[mid + 1 :])
        # Strategy D: Pairwise swap
        swapped = list(scene_ids)
        swapped[0], swapped[1] = swapped[1], swapped[0]
        if n >= 4:
            swapped[2], swapped[3] = swapped[3], swapped[2]
        candidates.append(swapped)

    # Rotate further if count > len(candidates)
    for shift in range(1, n + count):
        rotated = scene_ids[shift % n :] + scene_ids[: shift % n]
        candidates.append(rotated)

    identity = list(scene_ids)
    out: list[list[int]] = []
    seen: set[tuple[int, ...]] = set()
    for cand in candidates:
        if cand == identity:
            continue
        t = tuple(cand)
        if t not in seen:
            seen.add(t)
            out.append(cand)
        if len(out) >= count:
            break

    while len(out) < count:
        idx = len(out)
        base = candidates[idx % len(candidates)]
        out.append(list(base))
    return out[:count]


def _clean_full_snippet(
    snippet: str,
    max_words: int,
    is_vi: bool,
    *,
    allow_partial_sentence: bool = True,
) -> str:
    """Keep complete, coherent sentences from a scene snippet up to max_words."""
    raw = re.sub(r"https?://\S+", "", snippet or "")
    raw = re.sub(r"[#@]\S+", "", raw)
    raw = _EMOJI_RE.sub(" ", raw)
    raw = re.sub(r"\s+", " ", raw).strip()
    if not raw:
        return ""
    first_alpha = next((ch for ch in raw if ch.isalpha()), "")
    if first_alpha and first_alpha.islower():
        return ""
    if is_vi and _looks_like_foreign_prose(raw):
        return ""
    words = raw.split()
    if len(words) <= max_words:
        return raw.strip()
    # Keep as many complete sentences as fit within max_words
    sents = [s.strip() for s in re.split(r"(?<=[.!?])\s+", raw) if s.strip()]
    kept: list[str] = []
    used = 0
    for s in sents:
        wc = len(s.split())
        if kept and used + wc > max_words:
            break
        if not kept and wc > max_words:
            return _clean_speech_text(s, max_words=max_words) if allow_partial_sentence else ""
        kept.append(s)
        used += wc
    return " ".join(kept).strip()


def _pick_fallback_line(
    role: str,
    variant_idx: int,
    body_idx: int,
    duration_sec: float,
    snippet: str,
    topic: str,
    is_vi: bool,
    used_snippets: set[str],
    tiktok_goal: str = "growth_follow",
    product_cta_hint: str = "",
) -> str:
    max_words = max(3, int(round(max(duration_sec, 0.8) * 3.0)))
    topic_label = topic[0].lower() + topic[1:] if (is_vi and len(topic) >= 2 and topic[0].isupper() and not topic[:2].isupper()) else topic
    clean_full = _clean_full_snippet(snippet, max_words=max_words, is_vi=is_vi)
    snip_key = clean_full.lower()

    if is_vi:
        hooks = [
            f"Bạn đã biết điều thú vị này về {topic_label} chưa?",
            f"Ít ai để ý điểm đặc biệt này của {topic_label}.",
            f"Cùng xem kỹ {topic_label} qua góc quay này nhé.",
            f"Nhìn kỹ {topic_label}, nhiều người xem xong đều bất ngờ.",
        ]
        short_bodies = [
            "Xem kỹ nhé.",
            "Rất ấn tượng.",
            "Nhìn chi tiết này.",
            "Cận cảnh rất rõ.",
            "Rất đáng chú ý.",
            "Gần gũi và thực tế.",
        ]
        bodies = [
            "Nhìn cận cảnh từng chi tiết rất rõ nét và tự nhiên.",
            "Góc quay này giúp bạn dễ hình dung từng bước thực tế.",
            "Càng xem kỹ càng thấy những điểm rất đáng chú ý.",
            "Rất đơn giản, gần gũi và dễ áp dụng ngay hằng ngày.",
            "Từng khung hình đều thể hiện rõ vẻ đẹp tự nhiên.",
            "Một chia sẻ nhỏ nhưng cực kỳ hữu ích khi áp dụng.",
        ]
        if tiktok_goal == "affiliate_review":
            custom_cta = product_cta_hint.strip()
            ctas = [
                custom_cta or "Link tham khảo ở góc trái màn hình nhé.",
                "Bấm giỏ hàng góc trái để xem chi tiết nhé.",
                "Lưu lại và xem trong giỏ hàng khi cần nhé.",
            ]
        elif tiktok_goal == "balanced":
            ctas = [
                "Lưu lại và chia sẻ cho bạn bè nhé.",
                "Theo dõi kênh và xem thêm ở giỏ hàng nhé.",
                "Bạn thấy sao? Bình luận chia sẻ cùng nhé.",
            ]
        else:
            ctas = [
                "Lưu lại và chia sẻ cho bạn bè nhé.",
                "Theo dõi kênh để xem thêm mẹo hay nhé.",
                "Bạn thấy sao? Bình luận chia sẻ cùng nhé.",
            ]
        if clean_full and snip_key not in used_snippets:
            if role == "body":
                used_snippets.add(snip_key)
                return clean_full
            if role == "hook" and len(clean_full.split()) <= max(4, max_words - 4):
                used_snippets.add(snip_key)
                return clean_full
            if role == "hook" and duration_sec >= 5.0:
                lead_ins = [
                    f"Nhắc đến {topic_label}, nhiều người rất thích.",
                    f"Xem nhanh điều thú vị về {topic_label}.",
                    f"Đây là điểm rất hay về {topic_label}.",
                    f"Cùng xem kỹ {topic_label} nhé.",
                ]
                lead = lead_ins[variant_idx % len(lead_ins)]
                rem_words = max(4, max_words - len(lead.split()))
                trimmed_snip = _clean_full_snippet(snippet, max_words=rem_words, is_vi=True, allow_partial_sentence=False)
                if trimmed_snip:
                    used_snippets.add(trimmed_snip.lower())
                    return f"{lead} {trimmed_snip}".strip()
            if role == "cta" and duration_sec >= 5.0:
                tail = ctas[variant_idx % len(ctas)]
                rem_words = max(4, max_words - len(tail.split()))
                trimmed_snip = _clean_full_snippet(snippet, max_words=rem_words, is_vi=True, allow_partial_sentence=False)
                if trimmed_snip:
                    used_snippets.add(trimmed_snip.lower())
                    return f"{trimmed_snip} {tail}".strip()

        if role == "hook":
            cand = hooks[variant_idx % len(hooks)]
        elif role == "cta":
            cand = ctas[variant_idx % len(ctas)]
        elif duration_sec < 1.2:
            cand = short_bodies[(body_idx + variant_idx) % len(short_bodies)]
        else:
            cand = bodies[(body_idx + variant_idx) % len(bodies)]
    else:
        if clean_full and snip_key not in used_snippets and role == "body":
            used_snippets.add(snip_key)
            return clean_full
        hooks = [
            f"Wait, look closely at {topic}.",
            f"Here is what makes {topic} stand out right away.",
            f"Stop scrolling if you love {topic}.",
            f"Let us take a closer look at {topic} right now.",
        ]
        short_bodies = [
            "Watch closely.",
            "Super clean.",
            "Look at that.",
            "Really nice.",
            "So clear.",
            "So practical.",
        ]
        bodies = [
            "Check out how natural every detail looks up close.",
            "This angle makes every step easy to follow.",
            "Simple, practical, and easy to enjoy every day.",
            "Look closely at the texture and fresh details here.",
            "A closer look reveals why people love this.",
            "A quick everyday tip worth remembering.",
        ]
        ctas = [
            "Save this and share it with someone who needs it.",
            "Follow for more practical tips like this every day.",
            "What do you think? Share your thoughts in the comments.",
        ]
        if role == "hook":
            cand = hooks[variant_idx % len(hooks)]
        elif role == "cta":
            cand = ctas[variant_idx % len(ctas)]
        elif duration_sec < 1.2:
            cand = short_bodies[(body_idx + variant_idx) % len(short_bodies)]
        else:
            cand = bodies[(body_idx + variant_idx) % len(bodies)]

    return _clean_speech_text(cand, max_words=max_words) or cand


def _sanitize_plans(
    raw_variants: list[dict[str, Any]],
    scenes: list[SceneShot],
    count: int,
    target_language: str,
    engine: str,
    original_title: str = "",
) -> list[VariantPlan]:
    valid_ids = [s.scene_id for s in scenes]
    valid_set = set(valid_ids)
    scene_map = {s.scene_id: s for s in scenes}
    fallback_orders = _generate_distinct_orders(valid_ids, count)
    is_vi = normalize_lang_code(target_language) == "vi"
    topic = _clean_topic(original_title, is_vi)

    plans: list[VariantPlan] = []
    for i in range(count):
        raw = raw_variants[i] if i < len(raw_variants) and isinstance(raw_variants[i], dict) else {}
        raw_order = raw.get("scene_order") or []
        order = [int(x) for x in raw_order if isinstance(x, (int, float, str)) and str(x).isdigit() and int(x) in valid_set]
        # Deduplicate while preserving order, then append any missing scene ids
        dedup_order: list[int] = []
        for sid in order:
            if sid not in dedup_order:
                dedup_order.append(sid)
        for sid in valid_ids:
            if sid not in dedup_order:
                dedup_order.append(sid)
        if len(valid_ids) >= 2 and dedup_order == valid_ids:
            dedup_order = fallback_orders[i]

        raw_segs = raw.get("script_segments") or []
        seg_text_by_id: dict[int, tuple[str, str]] = {}
        for rs in raw_segs:
            if isinstance(rs, dict) and "scene_id" in rs:
                try:
                    sid = int(rs["scene_id"])
                    seg_text_by_id[sid] = (
                        str(rs.get("role") or "body"),
                        _clean_speech_text(str(rs.get("text") or "")),
                    )
                except Exception:
                    continue

        used_snippets: set[str] = set()
        body_idx = 0
        script_segments: list[VariantScriptSegment] = []
        for pos, sid in enumerate(dedup_order):
            role_default = "hook" if pos == 0 else ("cta" if pos == len(dedup_order) - 1 and len(dedup_order) >= 2 else "body")
            role, txt = seg_text_by_id.get(sid, (role_default, ""))
            if not txt:
                sc = scene_map[sid]
                txt = _pick_fallback_line(
                    role=role_default,
                    variant_idx=i,
                    body_idx=body_idx,
                    duration_sec=sc.duration,
                    snippet=sc.transcript_snippet,
                    topic=topic,
                    is_vi=is_vi,
                    used_snippets=used_snippets,
                )
            if role_default == "body":
                body_idx += 1
            script_segments.append(VariantScriptSegment(scene_id=sid, role=role, text=txt))

        plans.append(
            VariantPlan(
                variant_index=i + 1,
                strategy=str(raw.get("strategy") or f"ABCD Variant #{i + 1}"),
                title=str(raw.get("title") or f"Biến thể #{i + 1}"),
                scene_order=dedup_order,
                script_segments=script_segments,
                planner_engine=engine,
            )
        )
    return plans


def _heuristic_plans(
    scenes: list[SceneShot],
    count: int,
    target_language: str,
    original_title: str,
    tiktok_goal: str = "growth_follow",
    product_cta_hint: str = "",
) -> list[VariantPlan]:
    valid_ids = [s.scene_id for s in scenes]
    orders = _generate_distinct_orders(valid_ids, count)
    scene_map = {s.scene_id: s for s in scenes}
    is_vi = normalize_lang_code(target_language) == "vi"
    topic = _clean_topic(original_title, is_vi)

    strategies_vi = [
        ("Hook Kết Quả Trước", "Mở màn bằng cảnh cao trào nhất rồi mới giải thích chi tiết"),
        ("Hook Vấn Đề → Giải Pháp", "Đảo ngược mạch kể để giữ chân người xem ở 3 giây đầu"),
        ("Tóm Tắt Nhanh → Chốt Đơn", "Dẫn dắt trực diện vào giá trị nổi bật và CTA"),
        ("Góc Nhìn Trải Nghiệm", "Kể lại theo trình tự trải nghiệm thực tế"),
    ]
    strategies_en = [
        ("Result-First Hook", "Lead with the payoff shot before explaining features"),
        ("Pattern Interrupt Flow", "Reorder scenes to maximize 3-second retention"),
        ("Direct Value & CTA", "Highlight core benefit upfront and close cleanly"),
        ("Story Rearrangement", "Fresh pacing keeping narrative coherence"),
    ]

    plans: list[VariantPlan] = []
    for i, order in enumerate(orders):
        strat_name, _ = (strategies_vi if is_vi else strategies_en)[i % 4]
        used_snippets: set[str] = set()
        body_idx = 0
        segs: list[VariantScriptSegment] = []
        for pos, sid in enumerate(order):
            role = "hook" if pos == 0 else ("cta" if pos == len(order) - 1 and len(order) >= 2 else "body")
            sc = scene_map[sid]
            txt = _pick_fallback_line(
                role=role,
                variant_idx=i,
                body_idx=body_idx,
                duration_sec=sc.duration,
                snippet=sc.transcript_snippet,
                topic=topic,
                is_vi=is_vi,
                used_snippets=used_snippets,
                tiktok_goal=tiktok_goal,
                product_cta_hint=product_cta_hint,
            )
            if role == "body":
                body_idx += 1
            segs.append(VariantScriptSegment(scene_id=sid, role=role, text=txt))

        plans.append(
            VariantPlan(
                variant_index=i + 1,
                strategy=strat_name,
                title=f"{strat_name} (#{i + 1})",
                scene_order=order,
                script_segments=segs,
                planner_engine="heuristic_fallback",
            )
        )
    return plans


def _sanitize_plans_claims(plans: list[VariantPlan]) -> list[VariantPlan]:
    """Deterministically clean risky Meta/TikTok ad claims in planned variant scripts."""
    out: list[VariantPlan] = []
    for plan in plans:
        segs = [
            seg.model_copy(update={"text": clean_plain_text(seg.text)})
            for seg in plan.script_segments
        ]
        out.append(plan.model_copy(update={"script_segments": segs}))
    return out


def _polish_heuristic_plans_with_ollama(
    plans: list[VariantPlan],
    target_language: str,
    original_title: str = "",
) -> Optional[list[VariantPlan]]:
    """Use local Ollama (e.g. qwen2.5:1.5b) to polish hook/body/CTA wording without JSON collapse."""
    import httpx
    from app.services.stage2_dubbing.translator import (
        _CJK_RE,
        _has_repetition_collapse,
        _is_ollama_reachable,
        _postprocess_translation,
    )

    base_url = settings.ollama_base_url.strip().rstrip("/")
    model = settings.ollama_model.strip()
    if not base_url or not model or not _is_ollama_reachable(base_url):
        return None

    flat: list[tuple[int, int, str]] = []
    for p_idx, plan in enumerate(plans):
        for s_idx, seg in enumerate(plan.script_segments):
            flat.append((p_idx, s_idx, seg.text.strip()))
    if not flat:
        return None

    target_code = normalize_lang_code(target_language)
    numbered = "\n".join(f"{i}. {txt}" for i, (_, _, txt) in enumerate(flat))
    prompt = (
        f"Hãy biên tập lại các câu kịch bản video ngắn TikTok dưới đây (ngôn ngữ '{target_language}') "
        f"cho tự nhiên, cuốn hút, đúng văn phong nói, giữ nguyên ý chính và đúng số thứ tự (0. đến {len(flat) - 1}.).\n"
        f"Chủ đề video: {original_title or 'video ngắn'}.\n"
        "Mỗi câu đúng 1 dòng, KHÔNG gộp dòng, KHÔNG bỏ dòng, KHÔNG bịa số liệu/cam kết chữa bệnh.\n\n"
        f"{numbered}"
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
                            "Bạn là biên kịch TikTok ngắn gọn, tự nhiên. Chỉ trả về đúng danh sách câu đã biên tập "
                            "dạng '0. ...', mỗi dòng 1 câu."
                        ),
                    },
                    {"role": "user", "content": prompt},
                ],
                "stream": False,
                "options": {"temperature": 0.35, "repeat_penalty": 1.18, "num_ctx": 4096},
            },
            timeout=45.0,
        )
        resp.raise_for_status()
        data = resp.json()
        content = str(((data.get("message") or {}).get("content")) or data.get("response") or "").strip()
    except Exception:
        return None

    parsed: dict[int, str] = {}
    for raw_line in content.splitlines():
        m = re.match(r"^\s*(\d+)\s*[\.\)\-:]\s*(.+)$", raw_line.strip())
        if not m:
            continue
        idx = int(m.group(1))
        if 0 <= idx < len(flat):
            val = _postprocess_translation(m.group(2).strip())
            if val:
                parsed[idx] = val

    if len(parsed) < max(1, int(len(flat) * 0.75)):
        return None

    cand_texts = [parsed.get(i, flat[i][2]) for i in range(len(flat))]
    if _has_repetition_collapse([t for _, _, t in flat], cand_texts):
        return None
    if target_code == "vi":
        cjk_lines = sum(
            1 for t in cand_texts if len(_CJK_RE.findall(t)) >= max(2, int(len(t) * 0.35))
        )
        if cjk_lines > max(1, int(len(flat) * 0.25)):
            return None

    engine_name = f"ollama:{model}"
    out_plans: list[VariantPlan] = []
    pos = 0
    for plan in plans:
        new_segs = []
        for seg in plan.script_segments:
            new_segs.append(seg.model_copy(update={"text": parsed.get(pos, seg.text)}))
            pos += 1
        out_plans.append(plan.model_copy(update={"script_segments": new_segs, "planner_engine": engine_name}))
    return out_plans


def plan_logical_variants(
    scenes: list[SceneShot],
    count: int,
    target_language: str,
    original_title: str = "",
    *,
    tiktok_goal: str = "growth_follow",
    product_cta_hint: str = "",
) -> tuple[list[VariantPlan], str]:
    """Use Gemini / Groq / local Ollama LLM (with coherent fallback) to reorder scenes & rewrite scripts."""
    prompt = _build_planner_prompt(
        scenes,
        count,
        target_language,
        original_title,
        tiktok_goal=tiktok_goal,
        product_cta_hint=product_cta_hint,
    )

    if settings.gemini_api_key.strip():
        try:
            from app.core.gemini_client import generate_gemini_text

            raw_text = generate_gemini_text(prompt, max_tokens=4096, timeout=45.0)
            data = _extract_json_object(raw_text)
            raw_vars = list(data.get("variants") or [])
            if raw_vars:
                plans = _sanitize_plans(raw_vars, scenes, count, target_language, "gemini", original_title)
                return _sanitize_plans_claims(plans), "gemini"
        except Exception:
            pass

    if settings.groq_api_key.strip():
        try:
            from groq import Groq

            client = Groq(api_key=settings.groq_api_key.strip())
            completion = client.chat.completions.create(
                model="llama-3.3-70b-versatile",
                messages=[{"role": "user", "content": prompt}],
                temperature=0.7,
            )
            data = _extract_json_object(completion.choices[0].message.content or "")
            raw_vars = list(data.get("variants") or [])
            if raw_vars:
                plans = _sanitize_plans(raw_vars, scenes, count, target_language, "groq", original_title)
                return _sanitize_plans_claims(plans), "groq"
        except Exception:
            pass

    base_plans = _heuristic_plans(
        scenes,
        count,
        target_language,
        original_title,
        tiktok_goal=tiktok_goal,
        product_cta_hint=product_cta_hint,
    )
    if settings.ollama_model.strip():
        polished = _polish_heuristic_plans_with_ollama(base_plans, target_language, original_title)
        if polished:
            return _sanitize_plans_claims(polished), f"ollama:{settings.ollama_model.strip()}"

    return _sanitize_plans_claims(base_plans), "heuristic_fallback"
