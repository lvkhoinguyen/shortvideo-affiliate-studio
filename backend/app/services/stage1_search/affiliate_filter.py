from __future__ import annotations

import re
from typing import Optional

import httpx

from app.config import settings
from app.models.search import Platform, UnifiedVideoItem
from app.services.stage2_dubbing.translator import _is_ollama_reachable

_CJK_RE = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")
_VI_DIACRITIC_RE = re.compile(
    r"[ăâđêôơưĂÂĐÊÔƠƯàáảãạằắẳẵặầấẩẫậèéẻẽẹềếểễệìíỉĩịòóỏõọồốổỗộờớởỡợùúủũụừứửữựỳýỷỹỵ]"
)
_URL_RE = re.compile(r"https?://", re.IGNORECASE)

_HAS_REVIEW_INTENT_RE = re.compile(
    r"(review|unbox|đập\s*hộp|quảng\s*cáo|trải\s*nghiệm|đánh\s*giá|测评|开箱|种草|好物)",
    re.IGNORECASE,
)

_COMMERCIAL_KEYWORDS = (
    "review", "đập hộp", "unbox", "unboxing", "trải nghiệm", "đáng mua", "giá rẻ",
    "deal", "shopee", "tiktok shop", "tiktokshop", "sale", "chính hãng", "săn",
    "test", "hands on", "hands-on", "worth it", "demo", "giới thiệu", "mua",
    "dùng thử", "测评", "开箱", "好物", "推荐", "种草", "实测",
)

_MEME_JUNK_KEYWORDS = (
    "meme", "prank", "troll", "hài", "hamster", "bựa", "thử thách", "challenge",
    "cấm dùng", "độc lạ của chồng", "asmr sleep", "funny",
)

_TUTORIAL_JUNK_KEYWORDS = (
    "windows setting", "mouse setting", "pointer option", "cách chỉnh",
    "tips tinh chỉnh", "tắt gia tốc", "how to fix", "tutorial", "cài đặt",
)

_GAMEPLAY_JUNK_KEYWORDS = (
    "valorant", "csgo", "cs:go", "pubg", "minecraft", "gameplay", "highlight", "montage",
)

_NO_EXPAND_PLATFORMS = {"facebook_ads", "coverr", "mixkit", "peertube", "pexels", "pixabay"}


def build_affiliate_search_query(clean_query: str, platform: Platform) -> str:
    """Expand a bare product keyword into a product-review/unboxing query suitable for affiliate ads."""
    q = (clean_query or "").strip()
    if not q or _URL_RE.search(q) or _HAS_REVIEW_INTENT_RE.search(q):
        return q
    if platform in _NO_EXPAND_PLATFORMS:
        return q
    if platform in ("bilibili", "douyin"):
        return f"{q} 开箱测评" if _CJK_RE.search(q) else q
    if platform in ("youtube", "pinterest"):
        if _VI_DIACRITIC_RE.search(q):
            return f"{q} review đập hộp"
        if _CJK_RE.search(q):
            return f"{q} 开箱测评"
        return f"{q} product review unboxing"
    return q


def _tokenize_query(text: str) -> set[str]:
    cleaned = re.sub(r"[^\w\u3040-\u9fff]+", " ", (text or "").lower())
    return {tok for tok in cleaned.split() if len(tok) >= 2}


def score_affiliate_candidate(
    item: UnifiedVideoItem,
    query_tokens: set[str],
    raw_query_lower: str,
) -> float:
    """Score a candidate video for affiliate sales suitability (higher is better)."""
    score = 50.0
    title_low = (item.title or "").lower()
    channel_low = (item.channel or "").lower()
    haystack = f"{title_low} {channel_low}"

    # Platform boost: ads and Chinese product-demo feeds convert better than random shorts
    if item.platform == "facebook_ads":
        score += 35.0
    elif item.platform in ("douyin", "bilibili"):
        score += 10.0

    # Duration sweet spot for TikTok affiliate clips
    dur = float(item.duration or 0.0)
    if 12.0 <= dur <= 55.0:
        score += 15.0
    elif 0.0 < dur < 8.0:
        score -= 20.0

    if item.is_vertical:
        score += 8.0

    # Commercial / review intent boost
    comm_bonus = 0.0
    for kw in _COMMERCIAL_KEYWORDS:
        if kw in title_low:
            comm_bonus += 22.0 if comm_bonus == 0.0 else 10.0
            if comm_bonus >= 32.0:
                comm_bonus = 32.0
                break
    score += comm_bonus

    # Query token relevance
    if query_tokens:
        matched = sum(1 for tok in query_tokens if tok in haystack)
        score += min(36.0, matched * 12.0)

    # Anti-junk penalties (skip if user explicitly searched for that word)
    if any(kw in title_low and kw not in raw_query_lower for kw in _MEME_JUNK_KEYWORDS):
        score -= 75.0
    if any(kw in title_low and kw not in raw_query_lower for kw in _TUTORIAL_JUNK_KEYWORDS):
        score -= 70.0
    if any(kw in title_low and kw not in raw_query_lower for kw in _GAMEPLAY_JUNK_KEYWORDS):
        score -= 55.0

    return score


def _score_with_ollama(
    candidates: list[UnifiedVideoItem],
    query: str,
) -> dict[int, float]:
    """Ask local text Ollama model to rate affiliate ad suitability 0..10 for each candidate."""
    base_url = settings.ollama_base_url.strip().rstrip("/")
    model = settings.ollama_model.strip()
    if not base_url or not model or not _is_ollama_reachable(base_url, model):
        return {}

    lines = []
    for idx, it in enumerate(candidates):
        safe_title = " ".join((it.title or "").split())[:110]
        lines.append(f"{idx} | {it.platform} | {int(round(it.duration or 0))}s | {safe_title}")

    prompt = (
        f"Rate each short video (0 to 10) for how suitable it is as a TikTok AFFILIATE product ad/review "
        f"for selling: '{query}'.\n"
        "- 0-3: meme, prank, joke, animal meme, OS/Windows/software settings tutorial, pure gameplay, unrelated.\n"
        "- 4-6: neutral mention or generic clip.\n"
        "- 7-10: real product showcase, unboxing, review, hands-on demo, or paid ad.\n"
        "Reply ONLY one score per line in exact format '0: 8'. No explanation.\n\n"
        + "\n".join(lines)
    )
    scores: dict[int, float] = {}
    try:
        resp = httpx.post(
            f"{base_url}/api/chat",
            json={
                "model": model,
                "messages": [
                    {"role": "system", "content": "Output strictly lines like '0: 8' or '1: 2'."},
                    {"role": "user", "content": prompt},
                ],
                "stream": False,
                "keep_alive": "60s",
                "options": {"temperature": 0.1, "repeat_penalty": 1.1, "num_ctx": 2048},
            },
            timeout=25.0,
        )
        resp.raise_for_status()
        data = resp.json()
        content = str(((data.get("message") or {}).get("content")) or data.get("response") or "").strip()
        for raw_line in content.splitlines():
            m = re.match(r"^\s*(\d+)\s*[:\.\-\)]\s*(\d+(?:\.\d+)?)\b", raw_line.strip())
            if not m:
                continue
            idx = int(m.group(1))
            val = max(0.0, min(10.0, float(m.group(2))))
            if 0 <= idx < len(candidates):
                scores[idx] = val
    except Exception:
        return {}
    return scores


def filter_and_rank_affiliate_items(
    items: list[UnifiedVideoItem],
    query: str,
    *,
    extra_queries: Optional[list[str]] = None,
    limit_cap: int = 0,
) -> list[UnifiedVideoItem]:
    """Filter out junk/meme/tutorial videos and rank best affiliate product-review/ad candidates first."""
    if not items:
        return []

    raw_query_lower = " ".join([query or ""] + list(extra_queries or [])).lower()
    query_tokens = _tokenize_query(raw_query_lower)

    scored: list[tuple[float, UnifiedVideoItem]] = [
        (score_affiliate_candidate(it, query_tokens, raw_query_lower), it)
        for it in items
    ]
    scored.sort(key=lambda pair: pair[0], reverse=True)

    ai_scores: dict[int, float] = {}
    top_slice = [pair[1] for pair in scored[:18]]
    if len(items) > 1 and top_slice:
        ai_scores = _score_with_ollama(top_slice, query)

    ranked: list[tuple[float, float, Optional[float], UnifiedVideoItem]] = []
    for idx, (h_score, item) in enumerate(scored):
        ai_s = ai_scores.get(idx)
        final_s = h_score + (ai_s * 8.0 if ai_s is not None else 0.0)
        ranked.append((final_s, h_score, ai_s, item))

    survivors = [
        row
        for row in ranked
        if not ((row[2] is not None and row[2] <= 3.0) or row[1] < 20.0)
    ]
    chosen = survivors if survivors else ranked
    chosen.sort(key=lambda row: row[0], reverse=True)

    result = [row[3] for row in chosen]
    if limit_cap > 0:
        result = result[:limit_cap]
    return result
