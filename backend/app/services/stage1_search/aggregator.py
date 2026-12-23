from __future__ import annotations

import asyncio
import re
import uuid
from pathlib import Path
from typing import Optional
from urllib.parse import quote

import httpx

from app.config import settings

from app.core.job_store import JobRecord, JobStore
from app.core.media_export import export_standard_mp4, probe_video, validate_short_vertical
from app.core.offline_translator import translate_text_offline
from app.models.search import (
    Platform,
    PlatformStatus,
    SearchRequest,
    SearchResponse,
    SelectVideoResponse,
    UnifiedVideoItem,
)
from app.services.stage1_search.affiliate_filter import (
    build_affiliate_search_query,
    filter_and_rank_affiliate_items,
)
from app.services.stage1_search.bilibili_provider import (
    download_bilibili_video,
    search_bilibili_videos,
)
from app.services.stage1_search.douyin_provider import (
    download_douyin_video,
    extract_douyin_url,
    search_douyin_videos,
)
from app.services.stage1_search.fb_ads_provider import (
    download_facebook_ad_video,
    extract_fb_ads_url,
    search_facebook_ads,
)
from app.services.stage1_search.filters import format_duration, normalize_and_filter_items
from app.services.stage1_search.open_video_provider import (
    download_coverr_video,
    download_mixkit_video,
    download_peertube_video,
    search_coverr_videos,
    search_mixkit_videos,
    search_peertube_videos,
)
from app.services.stage1_search.social_ydl_provider import (
    download_social_video,
    extract_facebook_reels_url,
    extract_instagram_url,
    extract_pinterest_url,
    extract_tiktok_url,
    extract_vimeo_url,
    extract_x_twitter_url,
    extract_xiaohongshu_url,
    search_instagram_videos,
    search_pinterest_videos,
    search_social_direct_url,
)
from app.services.stage1_search.stock_provider import (
    download_stock_video,
    search_pexels_videos,
    search_pixabay_videos,
)
from app.services.stage1_search.youtube_provider import (
    download_youtube_video,
    search_youtube_shorts,
)

_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_VI_DIACRITIC_RE = re.compile(
    r"[ăâđêôơưĂÂĐÊÔƠƯàáảãạằắẳẵặầấẩẫậèéẻẽẹềếểễệìíỉĩịòóỏõọồốổỗộờớởỡợùúủũụừứửữựỳýỷỹỵ]"
)
_URL_RE = re.compile(r"https?://", re.IGNORECASE)
_ZH_TRANSLATE_CACHE: dict[str, str] = {}
_MULTI_TRANSLATE_CACHE: dict[tuple[str, str], str] = {}

_OPEN_STOCK_PLATFORMS = ("coverr", "mixkit", "peertube", "pexels", "pixabay")
_SOCIAL_URL_PLATFORMS = ("instagram", "pinterest", "tiktok", "xiaohongshu", "facebook_reels", "vimeo", "x_twitter")

_VI_TO_EN_GLOSSARY: dict[str, str] = {
    "nông sản sạch": "organic vegetables",
    "nông sản": "agriculture farm",
    "rau sạch": "fresh vegetables",
    "rau củ": "vegetables",
    "hoa quả": "fresh fruits",
    "trái cây": "fresh fruits",
    "nông nghiệp": "agriculture",
    "thu hoạch": "harvest farm",
    "hải sản": "seafood",
    "cà phê": "coffee",
    "trà sữa": "bubble tea",
    "gạo": "rice harvest",
    "ẩm thực": "cooking food",
    "nấu ăn": "cooking",
    "món ăn": "food dish",
    "đồ ăn": "food",
    "mỹ phẩm": "skincare cosmetics",
    "làm đẹp": "beauty skincare",
    "chăm sóc da": "skincare",
    "dưỡng da": "skincare",
    "son môi": "lipstick",
    "nước hoa": "perfume",
    "kem đánh răng": "toothpaste",
    "bàn chải": "toothbrush",
    "sữa rửa mặt": "facial cleanser",
    "dầu gội": "shampoo",
    "sữa tắm": "body wash",
    "kem chống nắng": "sunscreen",
    "thời trang": "fashion outfit",
    "quần áo": "clothing fashion",
    "giày dép": "shoes",
    "túi xách": "handbag",
    "đồ gia dụng": "home appliances",
    "nhà cửa": "home decor",
    "nội thất": "interior design",
    "công nghệ": "technology gadget",
    "điện thoại": "smartphone",
    "tai nghe": "headphones",
    "máy tính": "laptop computer",
    "thú cưng": "pets cute",
    "chó mèo": "dogs cats",
    "du lịch": "travel",
    "thiên nhiên": "nature",
    "sức khỏe": "fitness health",
    "thể thao": "sports workout",
    "tập gym": "gym workout",
    "xe hơi": "car",
    "ô tô": "car",
    "xe máy": "motorcycle",
    "trồng cây": "gardening plants",
    "hoa": "flowers",
}

_VI_TO_ZH_GLOSSARY: dict[str, str] = {
    "nông sản sạch": "有机农产品",
    "nông sản": "农产品",
    "rau sạch": "有机蔬菜",
    "rau củ": "蔬菜",
    "hoa quả": "水果",
    "trái cây": "水果",
    "nông nghiệp": "农业",
    "thu hoạch": "丰收",
    "hải sản": "海鲜",
    "cà phê": "咖啡",
    "trà sữa": "奶茶",
    "gạo": "大米",
    "ẩm thực": "美食",
    "nấu ăn": "做饭",
    "món ăn": "美食",
    "đồ ăn": "小吃",
    "mỹ phẩm": "化妆品",
    "làm đẹp": "美妆",
    "chăm sóc da": "护肤",
    "dưỡng da": "护肤",
    "son môi": "口红",
    "nước hoa": "香水",
    "kem đánh răng": "牙膏",
    "bàn chải": "牙刷",
    "sữa rửa mặt": "洗面奶",
    "dầu gội": "洗发水",
    "sữa tắm": "沐浴露",
    "kem chống nắng": "防晒霜",
    "thời trang": "穿搭",
    "quần áo": "服装",
    "giày dép": "鞋子",
    "túi xách": "包包",
    "đồ gia dụng": "家居好物",
    "nhà cửa": "家居",
    "nội thất": "室内设计",
    "công nghệ": "数码科技",
    "điện thoại": "手机",
    "tai nghe": "耳机",
    "máy tính": "电脑",
    "thú cưng": "宠物",
    "chó mèo": "猫狗",
    "du lịch": "旅游",
    "thiên nhiên": "自然风光",
    "sức khỏe": "健康养生",
    "thể thao": "运动健身",
    "tập gym": "健身",
    "xe hơi": "汽车",
    "ô tô": "汽车",
    "xe máy": "摩托车",
    "trồng cây": "种菜",
    "hoa": "鲜花",
}


def _glossary_translate(clean: str, target_lang: str) -> Optional[str]:
    low = " ".join(clean.lower().split())
    glossary = _VI_TO_ZH_GLOSSARY if target_lang.lower().startswith("zh") else _VI_TO_EN_GLOSSARY
    if not (target_lang.lower().startswith("zh") or target_lang.lower().startswith("en")):
        return None
    if low in glossary:
        return glossary[low]
    # Prefer longest matching phrase inside the query
    for phrase in sorted(glossary.keys(), key=len, reverse=True):
        if phrase in low:
            return glossary[phrase]
    return None


def _cache_zh(key: str, val: Optional[str]) -> Optional[str]:
    clean_val = str(val or "").strip()
    if clean_val and _CJK_RE.search(clean_val):
        _ZH_TRANSLATE_CACHE[key] = clean_val
        _MULTI_TRANSLATE_CACHE[(key, "zh-CN")] = clean_val
        return clean_val
    return None


def _translate_query(query: str, target_lang: str) -> Optional[str]:
    """Translate search keywords cleanly across Chinese, Vietnamese, and English."""
    clean = query.strip()
    if not clean or _URL_RE.search(clean):
        return None

    lang = target_lang.strip() or "en"
    if lang.lower().startswith("zh") and _CJK_RE.search(clean):
        return None

    cache_key = clean.lower()
    if lang == "zh-CN" and cache_key in _ZH_TRANSLATE_CACHE:
        return _ZH_TRANSLATE_CACHE[cache_key]
    if (cache_key, lang) in _MULTI_TRANSLATE_CACHE:
        return _MULTI_TRANSLATE_CACHE[(cache_key, lang)]

    def _accept(candidate: Optional[str]) -> Optional[str]:
        txt = str(candidate or "").strip()
        if not txt or txt.lower() == cache_key:
            return None
        if lang == "zh-CN":
            return _cache_zh(cache_key, txt)
        _MULTI_TRANSLATE_CACHE[(cache_key, lang)] = txt
        return txt

    # 1. Primary: Google Translate gtx endpoint
    try:
        resp = httpx.get(
            "https://translate.googleapis.com/translate_a/single",
            params={
                "client": "gtx",
                "sl": "auto",
                "tl": lang,
                "dt": "t",
                "q": clean,
            },
            timeout=6.0,
        )
        if resp.status_code == 200:
            payload = resp.json()
            if isinstance(payload, list) and payload and isinstance(payload[0], list):
                joined = "".join(
                    str(part[0]) for part in payload[0] if isinstance(part, list) and part and part[0]
                )
                hit = _accept(joined)
                if hit:
                    return hit
    except Exception:
        pass

    # 1.5 Fallback: clients5 dict-chrome-ex endpoint
    try:
        c5 = httpx.get(
            "https://clients5.google.com/translate_a/t",
            params={"client": "dict-chrome-ex", "sl": "auto", "tl": lang, "q": clean},
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"},
            timeout=6.0,
        )
        if c5.status_code == 200:
            payload = c5.json()
            txt = ""
            if isinstance(payload, list) and payload:
                first = payload[0]
                txt = str(first[0] if isinstance(first, list) and first else first)
            hit = _accept(txt)
            if hit:
                return hit
    except Exception:
        pass

    # 2. Fallback: Gemini if configured
    if settings.gemini_api_key.strip():
        try:
            from app.core.gemini_client import generate_gemini_text

            ai_text = generate_gemini_text(
                (
                    f"Translate this short-video product search keyword into concise natural {lang} "
                    "search keywords. Return ONLY the translated keyword phrase, nothing else:\n"
                    f"{clean}"
                ),
                max_tokens=256,
                timeout=20.0,
            )
            hit = _accept(ai_text)
            if hit:
                return hit
        except Exception:
            pass

    # 2.5 Fallback: Local Ollama LLM if reachable (no API key needed)
    if settings.ollama_model.strip():
        try:
            from app.services.stage2_dubbing.translator import _is_ollama_reachable

            base_url = settings.ollama_base_url.strip().rstrip("/")
            if base_url and _is_ollama_reachable(base_url):
                o_resp = httpx.post(
                    f"{base_url}/api/chat",
                    json={
                        "model": settings.ollama_model.strip(),
                        "messages": [
                            {
                                "role": "user",
                                "content": (
                                    f"Translate this short-video search keyword into concise natural {lang} "
                                    f"search keywords. Return ONLY the translated keyword phrase:\n{clean}"
                                ),
                            }
                        ],
                        "stream": False,
                        "options": {"temperature": 0.1, "num_ctx": 1024},
                    },
                    timeout=8.0,
                )
                if o_resp.status_code == 200:
                    o_txt = str(((o_resp.json().get("message") or {}).get("content")) or "").strip()
                    o_txt = o_txt.splitlines()[0].strip(" \"'`") if o_txt else ""
                    hit = _accept(o_txt)
                    if hit:
                        return hit
        except Exception:
            pass

    # 3. Fallback: deep_translator
    try:
        from deep_translator import GoogleTranslator

        translated = GoogleTranslator(source="auto", target=lang).translate(clean)
        hit = _accept(translated)
        if hit:
            return hit
    except Exception:
        pass

    # 4. Fallback: MyMemory API
    try:
        if _CJK_RE.search(clean):
            src_lang = "zh-CN"
        elif _VI_DIACRITIC_RE.search(clean):
            src_lang = "vi"
        else:
            src_lang = "en"
        mm_target = "en" if lang.lower().startswith("en") else lang
        if src_lang != mm_target:
            mm = httpx.get(
                f"https://api.mymemory.translated.net/get?q={quote(clean)}&langpair={src_lang}|{mm_target}",
                timeout=6.0,
            )
            if mm.status_code == 200:
                txt = ((mm.json().get("responseData") or {}).get("translatedText")) or ""
                hit = _accept(txt)
                if hit:
                    return hit
    except Exception:
        pass

    # 5. Exact built-in Vietnamese e-commerce glossary (high-precision search keywords)
    exact_glossary = (_VI_TO_ZH_GLOSSARY if lang.lower().startswith("zh") else _VI_TO_EN_GLOSSARY).get(
        " ".join(clean.lower().split())
    )
    if exact_glossary:
        hit = _accept(exact_glossary)
        if hit:
            return hit

    # 6. Offline neural translation fallback (Argos Translate via CTranslate2, 100% free & local)
    try:
        offline_hit = translate_text_offline(clean, lang)
        if offline_hit:
            hit = _accept(offline_hit)
            if hit:
                return hit
    except Exception:
        pass

    # 7. Substring glossary fallback when all MT engines are unavailable
    glossary_hit = _glossary_translate(clean, lang)
    if glossary_hit:
        return _accept(glossary_hit)

    return None


def _translate_query_to_zh_cn(query: str) -> Optional[str]:
    """Translate Vietnamese/English product query into Simplified Chinese for Douyin & Bilibili."""
    clean = query.strip()
    if not clean or _URL_RE.search(clean) or _CJK_RE.search(clean):
        return None
    return _translate_query(clean, "zh-CN")


async def _run_platform_search(
    platform: Platform,
    query: str,
    limit: int,
    country: str,
    *,
    allow_bilibili_landscape: bool = False,
    allow_fb_ads_landscape: bool = False,
    allow_open_landscape: bool = True,
    fb_ad_type: str = "all",
    fb_sort_by: str = "relevance",
) -> tuple[Platform, list[UnifiedVideoItem], PlatformStatus]:
    timeout_s = max(40.0, min(150.0, 28.0 + limit * 1.5))
    fb_timeout_s = max(50.0, min(180.0, 35.0 + limit * 2.0))
    try:
        if platform == "youtube":
            items, status = await asyncio.wait_for(
                asyncio.to_thread(search_youtube_shorts, query, limit),
                timeout=timeout_s,
            )
            return platform, items, status
        if platform == "douyin":
            items, status = await asyncio.wait_for(
                search_douyin_videos(query, limit),
                timeout=timeout_s,
            )
            return platform, items, status
        if platform == "bilibili":
            items, status = await asyncio.wait_for(
                search_bilibili_videos(query, limit, allow_landscape=allow_bilibili_landscape),
                timeout=timeout_s,
            )
            return platform, items, status
        if platform == "facebook_ads":
            items, status = await asyncio.wait_for(
                search_facebook_ads(
                    query,
                    limit=limit,
                    country=country,
                    allow_landscape=allow_fb_ads_landscape,
                    ad_type=fb_ad_type,
                    sort_by=fb_sort_by,
                ),
                timeout=fb_timeout_s,
            )
            return platform, items, status
        if platform == "instagram":
            items, status = await asyncio.wait_for(
                search_instagram_videos(query, limit=limit),
                timeout=timeout_s,
            )
            return platform, items, status
        if platform == "pinterest":
            items, status = await asyncio.wait_for(
                search_pinterest_videos(query, limit=limit),
                timeout=timeout_s,
            )
            return platform, items, status
        if platform == "pexels":
            items, status = await asyncio.wait_for(
                search_pexels_videos(query, limit=limit, allow_landscape=allow_open_landscape),
                timeout=timeout_s,
            )
            return platform, items, status
        if platform == "pixabay":
            items, status = await asyncio.wait_for(
                search_pixabay_videos(query, limit=limit, allow_landscape=allow_open_landscape),
                timeout=timeout_s,
            )
            return platform, items, status
        if platform == "coverr":
            items, status = await asyncio.wait_for(
                search_coverr_videos(query, limit=limit, allow_landscape=allow_open_landscape),
                timeout=timeout_s,
            )
            return platform, items, status
        if platform == "mixkit":
            items, status = await asyncio.wait_for(
                search_mixkit_videos(query, limit=limit, allow_landscape=allow_open_landscape),
                timeout=timeout_s,
            )
            return platform, items, status
        if platform == "peertube":
            items, status = await asyncio.wait_for(
                search_peertube_videos(query, limit=limit, allow_landscape=allow_open_landscape),
                timeout=timeout_s,
            )
            return platform, items, status
        if platform in ("tiktok", "xiaohongshu", "facebook_reels", "vimeo", "x_twitter"):
            items, status = await asyncio.wait_for(
                search_social_direct_url(platform, query, limit=limit),
                timeout=timeout_s,
            )
            return platform, items, status
        return platform, [], PlatformStatus(ok=False, count=0, mode="unsupported", warning=f"Unknown platform {platform}")
    except asyncio.TimeoutError:
        return platform, [], PlatformStatus(ok=False, count=0, mode="timeout", warning=f"{platform} quá thời gian chờ.")
    except Exception as exc:
        return platform, [], PlatformStatus(ok=False, count=0, mode="error", warning=f"{platform} lỗi: {exc}")


def _detect_direct_url_platform(query: str) -> Optional[Platform]:
    if extract_fb_ads_url(query):
        return "facebook_ads"
    if extract_tiktok_url(query):
        return "tiktok"
    if extract_xiaohongshu_url(query):
        return "xiaohongshu"
    if extract_instagram_url(query):
        return "instagram"
    if extract_pinterest_url(query):
        return "pinterest"
    if extract_facebook_reels_url(query):
        return "facebook_reels"
    if extract_vimeo_url(query):
        return "vimeo"
    if extract_x_twitter_url(query):
        return "x_twitter"
    if extract_douyin_url(query):
        return "douyin"
    if re.search(r"https?://(?:www\.|m\.)?(?:bilibili\.com/video/|b23\.tv/)", query, re.IGNORECASE):
        return "bilibili"
    if re.search(
        r"https?://(?:(?:www\.|m\.)?youtube\.com/(?:shorts/|watch\?v=)|youtu\.be/)",
        query,
        re.IGNORECASE,
    ):
        return "youtube"
    return None


_BRIEF_STRIP_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(?:tôi|mình|em|bạn|chúng tôi)\s+(?:muốn|cần|đang muốn|định|thích)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:hãy\s+)?(?:tìm|kiếm|tạo|làm|sản xuất|lên|viết|dựng)\s+(?:giúp\s+|cho\s+(?:tôi|mình)\s+)?(?:các\s+|những\s+|một\s+|1\s+)?(?:kênh|video|clip|nội dung|short|shorts|bài|chủ đề|đề tài)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:để\s+|giúp\s+|nhằm\s+|mục tiêu\s+|dùng để\s+)?(?:đăng|up|upload)\s+(?:lên\s+)?(?:tiktok|youtube|shorts|reels|facebook|fb)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:kiếm tiền|bật kiếm tiền|mở kiếm tiền|tăng\s*\d*[kK]?\s*follow(?:ers?)?|đạt\s*\d*[kK]?\s*follow(?:ers?)?|làm affiliate|bán affiliate|affiliate|gắn giỏ hàng|tiktok shop|chốt đơn)\b",
        re.IGNORECASE,
    ),
    re.compile(r"\b(?:trên|lên|của)\s+(?:tiktok|youtube|shorts|reels|facebook|fb)\b", re.IGNORECASE),
    re.compile(r"\b(?:về chủ đề|chủ đề là|về đề tài|đề tài là|về việc|như là|ví dụ như|ví dụ|review về|giới thiệu về)\b", re.IGNORECASE),
    re.compile(r"\b(?:i want to|make a|create a|short videos? about|for tiktok|tiktok affiliate|monetize|get \d+k? followers?|please find|search for)\b", re.IGNORECASE),
)
_BRIEF_STOP_WORDS = {
    "và", "hoặc", "hay", "là", "của", "cho", "với", "những", "các", "một", "cái", "này", "đó",
    "để", "giúp", "mà", "như", "rất", "được", "trong", "ngoài", "trên", "dưới", "khi", "về",
    "thì", "sẽ", "đã", "đang", "có", "nhiều", "ít", "thật", "hãy", "tôi", "mình", "bạn", "đến",
    "từ", "lên", "xuống", "ra", "vào", "kênh", "video", "clip", "tiktok", "shorts", "reels",
    "the", "a", "an", "to", "for", "of", "in", "on", "with", "about", "that", "this", "and", "or",
}


def extract_search_query_from_brief(raw_input: str) -> tuple[str, bool]:
    """
    Distill a long free-form topic/goal description into a concise 2-5 word search query.
    Returns (effective_query, was_distilled). Leaves URLs and short keywords untouched.
    """
    clean = " ".join((raw_input or "").split()).strip()
    if not clean or _URL_RE.search(clean):
        return clean, False
    words = clean.split()
    if len(words) <= 5:
        return clean, False

    # Optional Gemini extraction when configured
    if settings.gemini_api_key.strip():
        try:
            from app.core.gemini_client import generate_gemini_text

            ai_kw = generate_gemini_text(
                (
                    "Rút gọn mô tả đề tài làm video ngắn sau thành ĐÚNG 1 cụm từ khóa tìm kiếm "
                    "ngắn gọn (2 đến 5 từ, giữ nguyên ngôn ngữ chính của mô tả). "
                    "Chỉ trả về cụm từ khóa, không giải thích hay dấu ngoặc kép:\n"
                    f"{clean}"
                ),
                max_tokens=64,
                timeout=15.0,
            )
            ai_clean = " ".join(re.sub(r'["\'`.,;!?#]+', " ", (ai_kw or "")).split()).strip()
            if 1 <= len(ai_clean.split()) <= 6 and ai_clean.lower() != clean.lower():
                return ai_clean, True
        except Exception:
            pass

    working = clean
    for pat in _BRIEF_STRIP_PATTERNS:
        working = pat.sub(" ", working)
    working = re.sub(r"[,.;:!?()\[\]\"']+", " ", working)
    working = " ".join(working.split()).strip()

    tokens = [t for t in working.split() if t.lower() not in _BRIEF_STOP_WORDS and len(t) >= 2]
    # Also strip leading/trailing orphan words in raw fallback
    if not tokens:
        tokens = [t for t in re.sub(r"[,.;:!?()\[\]\"']+", " ", clean).split() if t.lower() not in _BRIEF_STOP_WORDS]
    if not tokens:
        return clean, False

    distilled = " ".join(tokens[:5]).strip()
    if distilled and distilled.lower() != clean.lower():
        return distilled, True
    return clean, False


async def unified_search(req: SearchRequest) -> SearchResponse:
    """Concurrently search requested platforms with bidirectional VN/ZH/EN support and enforce 9:16 <=60s filtering."""
    raw_query = req.query.strip()
    clean_query, was_distilled = extract_search_query_from_brief(raw_query)
    effective_search_query = clean_query if was_distilled else None
    direct_platform = _detect_direct_url_platform(raw_query)
    effective_platforms: list[Platform] = [direct_platform] if direct_platform else list(req.platforms)
    is_url = bool(_URL_RE.search(raw_query))
    is_cjk = bool(_CJK_RE.search(clean_query))

    cn_query_used: Optional[str] = None
    en_fallback_query: Optional[str] = None
    vi_fallback_query: Optional[str] = None

    if req.auto_translate_cn and not is_url and clean_query:
        has_cn_plat = any(p in ("douyin", "bilibili") for p in effective_platforms)
        has_global_plat = any(
            p in ("youtube", "facebook_ads", "pinterest", *_OPEN_STOCK_PLATFORMS)
            for p in effective_platforms
        )
        if is_cjk:
            if has_cn_plat:
                cn_query_used = clean_query
            if has_global_plat:
                en_fallback_query = await asyncio.to_thread(_translate_query, clean_query, "en")
                if "facebook_ads" in effective_platforms and req.country.upper() == "VN":
                    vi_fallback_query = await asyncio.to_thread(_translate_query, clean_query, "vi")
        else:
            if has_cn_plat:
                cn_query_used = await asyncio.to_thread(_translate_query_to_zh_cn, clean_query)
            if any(p in ("youtube", "pinterest", *_OPEN_STOCK_PLATFORMS) for p in effective_platforms):
                en_fallback_query = await asyncio.to_thread(_translate_query, clean_query, "en")

    async def _search_with_supplement(p: Platform) -> tuple[Platform, list[UnifiedVideoItem], PlatformStatus]:
        base_primary_q = cn_query_used if (p in ("douyin", "bilibili") and cn_query_used) else clean_query
        if p in _OPEN_STOCK_PLATFORMS and en_fallback_query and not is_url:
            base_primary_q = en_fallback_query
        primary_q = (
            build_affiliate_search_query(base_primary_q, p)
            if (req.affiliate_mode and not is_url)
            else base_primary_q
        )
        fetch_limit = (
            max(req.limit_per_platform, 6)
            if (req.affiliate_mode and not is_url and req.limit_per_platform < 6)
            else req.limit_per_platform
        )
        extra_kwargs: dict[str, object] = {}
        if p == "facebook_ads":
            if req.allow_fb_ads_landscape:
                extra_kwargs["allow_fb_ads_landscape"] = True
            if req.fb_ad_type != "all":
                extra_kwargs["fb_ad_type"] = req.fb_ad_type
            if req.fb_sort_by != "relevance":
                extra_kwargs["fb_sort_by"] = req.fb_sort_by
        if p in _OPEN_STOCK_PLATFORMS:
            extra_kwargs["allow_open_landscape"] = req.allow_open_landscape

        plat, items, status = await _run_platform_search(
            p,
            primary_q,
            fetch_limit,
            req.country,
            allow_bilibili_landscape=req.allow_bilibili_landscape,
            **extra_kwargs,
        )
        filtered = normalize_and_filter_items(
            items,
            max_duration=60.0,
            allow_bilibili_landscape=req.allow_bilibili_landscape,
            allow_fb_ads_landscape=req.allow_fb_ads_landscape,
            allow_open_landscape=req.allow_open_landscape,
        )
        if p in _OPEN_STOCK_PLATFORMS:
            filtered.sort(key=lambda it: 0 if it.is_vertical else 1)

        # Supplement if primary query returned fewer items than limit
        if not is_url and clean_query and len(filtered) < fetch_limit:
            supp_q: Optional[str] = None
            if req.affiliate_mode and primary_q != base_primary_q:
                supp_q = base_primary_q
            elif req.auto_translate_cn:
                if p in ("youtube", "pinterest") and en_fallback_query and en_fallback_query.lower() != primary_q.lower():
                    supp_q = en_fallback_query
                elif p in _OPEN_STOCK_PLATFORMS and primary_q != clean_query:
                    supp_q = clean_query
                elif p == "bilibili" and cn_query_used and primary_q != clean_query:
                    supp_q = clean_query
                elif p == "facebook_ads":
                    supp_q = vi_fallback_query or en_fallback_query
                    if supp_q and supp_q.lower() == primary_q.lower():
                        supp_q = None

            if supp_q:
                _, supp_items, supp_status = await _run_platform_search(
                    p,
                    supp_q,
                    fetch_limit,
                    req.country,
                    allow_bilibili_landscape=req.allow_bilibili_landscape,
                    **extra_kwargs,
                )
                combined = normalize_and_filter_items(
                    filtered + supp_items,
                    max_duration=60.0,
                    allow_bilibili_landscape=req.allow_bilibili_landscape,
                    allow_fb_ads_landscape=req.allow_fb_ads_landscape,
                    allow_open_landscape=req.allow_open_landscape,
                )
                if p in _OPEN_STOCK_PLATFORMS:
                    combined.sort(key=lambda it: 0 if it.is_vertical else 1)
                combined = combined[:fetch_limit]
                if len(combined) > len(filtered):
                    filtered = combined
                    status.ok = status.ok or supp_status.ok
                    if len(filtered) > 0:
                        status.warning = None

        filtered = filtered[:fetch_limit]
        status.count = len(filtered)
        if (
            p in ("douyin", "bilibili")
            and req.auto_translate_cn
            and not is_url
            and not is_cjk
            and not cn_query_used
            and not status.warning
        ):
            status.warning = (
                "Không dịch tự động được từ khóa sang tiếng Trung (các dịch vụ dịch miễn phí đang giới hạn tốc độ và chưa có gói dịch offline zh↔vi); "
                "bạn có thể gõ thẳng từ khóa tiếng Trung để kết quả sát nhất."
            )
        return plat, filtered, status

    results = await asyncio.gather(*[_search_with_supplement(p) for p in effective_platforms])

    all_items: list[UnifiedVideoItem] = []
    status_map: dict[Platform, PlatformStatus] = {}
    for platform, filtered_platform_items, status in results:
        status_map[platform] = status
        all_items.extend(filtered_platform_items)

    merged = normalize_and_filter_items(
        all_items,
        max_duration=60.0,
        allow_bilibili_landscape=req.allow_bilibili_landscape,
        allow_fb_ads_landscape=req.allow_fb_ads_landscape,
        allow_open_landscape=req.allow_open_landscape,
    )
    if req.affiliate_mode and not is_url:
        merged = await asyncio.to_thread(
            filter_and_rank_affiliate_items,
            merged,
            clean_query,
            extra_queries=[q for q in (en_fallback_query, cn_query_used) if q],
            limit_cap=(1 if req.limit_per_platform == 1 else 0),
        )
    elif req.limit_per_platform == 1 and len(merged) > 1:
        merged = merged[:1]
    return SearchResponse(
        query=req.query,
        effective_search_query=effective_search_query,
        cn_query_used=cn_query_used,
        total=len(merged),
        items=merged,
        platform_status=status_map,
    )


async def _download_raw_for_item(item: UnifiedVideoItem, dest_dir: Path) -> Path:
    if item.platform == "youtube":
        return await asyncio.to_thread(download_youtube_video, item.url, dest_dir)
    if item.platform == "douyin":
        return await asyncio.to_thread(download_douyin_video, item.url, dest_dir, item.preview_url)
    if item.platform == "bilibili":
        return await asyncio.to_thread(download_bilibili_video, item.url, dest_dir)
    if item.platform == "facebook_ads":
        return await download_facebook_ad_video(item.url, item.preview_url, dest_dir)
    if item.platform in _SOCIAL_URL_PLATFORMS:
        return await asyncio.to_thread(download_social_video, item.platform, item.url, dest_dir, item.preview_url)
    if item.platform in ("pexels", "pixabay"):
        return await asyncio.to_thread(download_stock_video, item.preview_url or item.url, dest_dir, item.platform)
    if item.platform == "coverr":
        return await asyncio.to_thread(download_coverr_video, item.url, dest_dir, item.preview_url)
    if item.platform == "mixkit":
        return await asyncio.to_thread(download_mixkit_video, item.url, dest_dir, item.preview_url)
    if item.platform == "peertube":
        return await asyncio.to_thread(download_peertube_video, item.url, dest_dir, item.preview_url)
    raise ValueError(f"Nền tảng không hỗ trợ: {item.platform}")


async def _finalize_source_job(
    store: JobStore,
    record: JobRecord,
    raw_file: Path,
    *,
    allow_crop: bool,
) -> tuple[SelectVideoResponse, bool]:
    """Probe raw video, optionally center-crop landscape to 9:16, export standard MP4, and save job."""
    job_dir = store.get_job_dir(record.job_id)
    raw_meta = await asyncio.to_thread(probe_video, raw_file)

    video_filter: Optional[str] = None
    should_crop = allow_crop and raw_meta.width >= raw_meta.height > 0

    if should_crop:
        if raw_meta.duration <= 0 or raw_meta.duration > 60.5:
            raise ValueError(f"Thời lượng video ({raw_meta.duration:.1f}s) vượt quá giới hạn <= 60s.")
        crop_h = (raw_meta.height // 2) * 2
        crop_w = max(2, min(raw_meta.width, int(crop_h * 9 / 16)) // 2 * 2)
        video_filter = f"crop={crop_w}:{crop_h}:(iw-{crop_w})/2:(ih-{crop_h})/2"
    else:
        ok, err_msg = validate_short_vertical(raw_meta, max_duration=60.5)
        if not ok:
            raise ValueError(err_msg or "Video không đạt chuẩn 9:16 hoặc vượt quá 60s.")

    source_mp4 = job_dir / "source.mp4"
    final_meta = await asyncio.to_thread(
        export_standard_mp4,
        raw_file,
        source_mp4,
        video_filter=video_filter,
        copy_video_if_compatible=(video_filter is None),
    )
    ok_final, err_final = validate_short_vertical(final_meta, max_duration=60.5)
    if not ok_final:
        raise ValueError(err_final or "Video sau chuẩn hóa không đạt chuẩn 9:16.")

    probe_path = job_dir / "source_probe.json"
    probe_path.write_text(final_meta.model_dump_json(indent=2), encoding="utf-8")

    record.status = "source_ready"
    record.current_stage = "stage1_done"
    record.probe_meta = final_meta
    record.artifacts["source"] = "source.mp4"
    record.artifacts["source_probe"] = "source_probe.json"
    store.save_job(record)

    resp = SelectVideoResponse(
        job_id=record.job_id,
        job=record,
        probe_meta=final_meta,
        video_url=f"/api/jobs/{record.job_id}/media/source.mp4",
    )
    return resp, should_crop


async def download_and_prepare_job(
    item: UnifiedVideoItem,
    job_store: Optional[JobStore] = None,
    *,
    auto_crop_to_9_16: bool = False,
) -> SelectVideoResponse:
    """Download chosen video into data/jobs/<job_id>/source.mp4, center-crop if landscape allowed, and verify via ffprobe."""
    store = job_store or JobStore()
    record = store.create_job(source_item=item.model_dump())
    job_dir = store.get_job_dir(record.job_id)
    raw_dir = job_dir / "_raw"
    raw_dir.mkdir(parents=True, exist_ok=True)

    try:
        raw_file = await _download_raw_for_item(item, raw_dir)
        allow_crop = bool(item.will_auto_crop_9_16) or bool(auto_crop_to_9_16)
        resp, _ = await _finalize_source_job(store, record, raw_file, allow_crop=allow_crop)

        for f in raw_dir.glob("*"):
            f.unlink(missing_ok=True)
        raw_dir.rmdir()
        return resp
    except Exception:
        store.delete_job(record.job_id)
        raise


async def import_local_video_job(
    raw_file_path: Path,
    original_filename: str,
    job_store: Optional[JobStore] = None,
    *,
    auto_crop_to_9_16: bool = True,
) -> SelectVideoResponse:
    """Validate and standardize a locally uploaded video file into a ready-to-process Job."""
    if not raw_file_path.exists():
        raise FileNotFoundError(f"Không tìm thấy file tải lên: {raw_file_path}")

    store = job_store or JobStore()
    safe_name = Path(original_filename or "upload.mp4").name
    title = Path(safe_name).stem.strip() or "Video tải lên"
    record = store.create_job()

    try:
        resp, should_crop = await _finalize_source_job(
            store,
            record,
            raw_file_path,
            allow_crop=auto_crop_to_9_16,
        )
        final_meta = resp.probe_meta
        record.source_item = {
            "id": uuid.uuid4().hex[:10],
            "platform": "local",
            "title": title,
            "url": f"local://{safe_name}",
            "preview_url": None,
            "thumbnail": "",
            "channel": "Tải từ máy",
            "channel_url": "",
            "duration": final_meta.duration,
            "duration_formatted": format_duration(final_meta.duration),
            "width": final_meta.width,
            "height": final_meta.height,
            "aspect_ratio": final_meta.aspect_ratio,
            "is_vertical": final_meta.is_vertical_9_16,
            "will_auto_crop_9_16": should_crop,
            "views": None,
            "views_formatted": "",
            "upload_date": "",
            "raw_meta": {"extractor": "local_upload", "filename": safe_name},
        }
        store.save_job(record)
        resp.job = record
        return resp
    except Exception:
        store.delete_job(record.job_id)
        raise
