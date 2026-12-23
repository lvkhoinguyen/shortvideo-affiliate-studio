from __future__ import annotations

import hashlib
import json
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional
from urllib.parse import quote

import httpx
import yt_dlp

from app.config import resolve_ffmpeg_path, settings
from app.models.search import Platform, PlatformStatus, UnifiedVideoItem
from app.services.stage1_search.filters import format_duration, format_views

_DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


@dataclass(frozen=True)
class _SocialSpec:
    platform: Platform
    label: str
    referer: str
    cookie_attr: str
    prefix: str
    url_re: re.Pattern[str]
    short_hosts: tuple[str, ...] = ()


_SPECS: dict[str, _SocialSpec] = {
    "instagram": _SocialSpec(
        platform="instagram",
        label="Instagram Reels",
        referer="https://www.instagram.com/",
        cookie_attr="instagram_cookie",
        prefix="ig",
        url_re=re.compile(
            r"https?://(?:"
            r"(?:www\.)?instagram\.com/(?:reel|reels|p|tv)/[A-Za-z0-9_-]+/?"
            r"|instagr\.am/(?:reel|p)/[A-Za-z0-9_-]+/?"
            r")",
            re.IGNORECASE,
        ),
        short_hosts=("instagr.am/",),
    ),
    "pinterest": _SocialSpec(
        platform="pinterest",
        label="Pinterest",
        referer="https://www.pinterest.com/",
        cookie_attr="pinterest_cookie",
        prefix="pin",
        url_re=re.compile(
            r"https?://(?:"
            r"(?:[a-z]{2}\.|www\.)?pinterest\.[a-z.]+/pin/[^/?#\s]+/?"
            r"|pin\.it/[A-Za-z0-9_-]+/?"
            r")",
            re.IGNORECASE,
        ),
        short_hosts=("pin.it/",),
    ),
    "tiktok": _SocialSpec(
        platform="tiktok",
        label="TikTok",
        referer="https://www.tiktok.com/",
        cookie_attr="tiktok_cookie",
        prefix="tt",
        url_re=re.compile(
            r"https?://(?:"
            r"(?:www\.|m\.)?tiktok\.com/@[^/\s?#]+/video/\d+[^\s]*"
            r"|(?:www\.|m\.)?tiktok\.com/(?:t|v)/[A-Za-z0-9_-]+/?"
            r"|(?:vm|vt)\.tiktok\.com/[A-Za-z0-9_-]+/?"
            r")",
            re.IGNORECASE,
        ),
        short_hosts=("vm.tiktok.com/", "vt.tiktok.com/", "tiktok.com/t/"),
    ),
    "xiaohongshu": _SocialSpec(
        platform="xiaohongshu",
        label="Xiaohongshu (小红书)",
        referer="https://www.xiaohongshu.com/",
        cookie_attr="xiaohongshu_cookie",
        prefix="xhs",
        url_re=re.compile(
            r"https?://(?:"
            r"(?:www\.)?xiaohongshu\.com/(?:explore|discovery/item|user/profile/[^/\s?#]+)/[A-Za-z0-9]+[^\s]*"
            r"|xhslink\.com/[A-Za-z0-9/_-]+/?"
            r")",
            re.IGNORECASE,
        ),
        short_hosts=("xhslink.com/",),
    ),
    "facebook_reels": _SocialSpec(
        platform="facebook_reels",
        label="Facebook Reels",
        referer="https://www.facebook.com/",
        cookie_attr="",
        prefix="fbreel",
        url_re=re.compile(
            r"https?://(?:"
            r"(?:www\.|m\.|web\.)?facebook\.com/(?:reel|reels|watch|[^/\s?#]+/videos)/[^\s]+"
            r"|fb\.watch/[A-Za-z0-9_-]+/?"
            r")",
            re.IGNORECASE,
        ),
        short_hosts=("fb.watch/",),
    ),
    "vimeo": _SocialSpec(
        platform="vimeo",
        label="Vimeo",
        referer="https://vimeo.com/",
        cookie_attr="",
        prefix="vimeo",
        url_re=re.compile(
            r"https?://(?:www\.|player\.)?vimeo\.com/(?:video/)?\d+[^\s]*",
            re.IGNORECASE,
        ),
    ),
    "x_twitter": _SocialSpec(
        platform="x_twitter",
        label="X / Twitter",
        referer="https://x.com/",
        cookie_attr="",
        prefix="x",
        url_re=re.compile(
            r"https?://(?:www\.|mobile\.)?(?:x\.com|twitter\.com)/[^/\s?#]+/status/\d+[^\s]*",
            re.IGNORECASE,
        ),
    ),
}


def extract_instagram_url(text: str) -> Optional[str]:
    """Extract an Instagram Reel/Post URL from text."""
    m = _SPECS["instagram"].url_re.search((text or "").strip())
    return m.group(0) if m else None


def extract_pinterest_url(text: str) -> Optional[str]:
    """Extract a Pinterest Pin or pin.it short URL from text."""
    m = _SPECS["pinterest"].url_re.search((text or "").strip())
    return m.group(0) if m else None


def extract_tiktok_url(text: str) -> Optional[str]:
    """Extract a TikTok video or short URL from text."""
    m = _SPECS["tiktok"].url_re.search((text or "").strip())
    return m.group(0) if m else None


def extract_xiaohongshu_url(text: str) -> Optional[str]:
    """Extract a Xiaohongshu / RED note or xhslink short URL from text."""
    m = _SPECS["xiaohongshu"].url_re.search((text or "").strip())
    return m.group(0) if m else None


def extract_facebook_reels_url(text: str) -> Optional[str]:
    """Extract a Facebook Reels / Watch / fb.watch URL from text."""
    m = _SPECS["facebook_reels"].url_re.search((text or "").strip())
    return m.group(0) if m else None


def extract_vimeo_url(text: str) -> Optional[str]:
    """Extract a Vimeo video URL from text."""
    m = _SPECS["vimeo"].url_re.search((text or "").strip())
    return m.group(0) if m else None


def extract_x_twitter_url(text: str) -> Optional[str]:
    """Extract an X/Twitter status video URL from text."""
    m = _SPECS["x_twitter"].url_re.search((text or "").strip())
    return m.group(0) if m else None


def extract_social_url(platform: str, text: str) -> Optional[str]:
    spec = _SPECS.get(platform)
    if not spec or not text:
        return None
    m = spec.url_re.search(text.strip())
    return m.group(0) if m else None


def _get_cookie(spec: _SocialSpec) -> str:
    if not spec.cookie_attr:
        return ""
    return str(getattr(settings, spec.cookie_attr, "") or "").strip()


def _base_ydl_opts(spec: _SocialSpec) -> dict[str, Any]:
    headers: dict[str, str] = {
        "User-Agent": _DEFAULT_UA,
        "Referer": spec.referer,
    }
    cookie = _get_cookie(spec)
    if cookie:
        headers["Cookie"] = cookie

    opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "ignoreerrors": True,
        "nocheckcertificate": True,
        "socket_timeout": 20,
        "http_headers": headers,
    }
    ffmpeg_path = resolve_ffmpeg_path()
    if ffmpeg_path:
        opts["ffmpeg_location"] = ffmpeg_path
    node_path = shutil.which("node")
    if node_path:
        opts["js_runtimes"] = {"node": {"path": node_path}}
    return opts


def _resolve_short_url(spec: _SocialSpec, url: str) -> str:
    lower = url.lower()
    if not any(h in lower for h in spec.short_hosts):
        return url
    try:
        headers = {"User-Agent": _DEFAULT_UA, "Referer": spec.referer}
        cookie = _get_cookie(spec)
        if cookie:
            headers["Cookie"] = cookie
        with httpx.Client(timeout=12.0, follow_redirects=True, headers=headers) as client:
            resp = client.get(url)
            final_url = str(resp.url)
            return final_url.split("?", 1)[0] if final_url.startswith("http") else url
    except Exception:
        return url


def _pick_stream_and_dims(info: dict[str, Any]) -> tuple[Optional[str], Optional[int], Optional[int]]:
    width = info.get("width")
    height = info.get("height")
    formats = info.get("formats") or []

    mp4_url: Optional[str] = None
    best_h = -1
    for fmt in formats:
        f_url = fmt.get("url")
        if not isinstance(f_url, str) or not f_url.startswith("http"):
            continue
        ext = str(fmt.get("ext") or "").lower()
        vcodec = fmt.get("vcodec")
        acodec = fmt.get("acodec")
        if vcodec in (None, "none"):
            continue
        fh = int(fmt.get("height") or 0)
        fw = int(fmt.get("width") or 0)
        if (not width or not height) and fw > 0 and fh > 0:
            width, height = fw, fh
        if ext == "mp4" and acodec not in (None, "none") and fh > best_h:
            best_h = fh
            mp4_url = f_url
            if fw > 0 and fh > 0:
                width, height = fw, fh

    direct = info.get("url")
    if not mp4_url and isinstance(direct, str) and direct.startswith("http"):
        mp4_url = direct

    return (
        mp4_url,
        int(width) if width else None,
        int(height) if height else None,
    )


def _format_upload_date(raw: Optional[str]) -> str:
    if raw and len(raw) == 8 and raw.isdigit():
        return f"{raw[6:8]}/{raw[4:6]}/{raw[0:4]}"
    return raw or ""


def _ydl_info_to_item(
    spec: _SocialSpec,
    info: dict[str, Any],
    fallback_url: str,
    *,
    is_direct_url: bool = True,
) -> Optional[UnifiedVideoItem]:
    stream_url, width, height = _pick_stream_and_dims(info)
    page_url = str(info.get("webpage_url") or fallback_url)
    vid = str(info.get("id") or hashlib.sha1(page_url.encode("utf-8")).hexdigest()[:12])
    duration = float(info.get("duration") or 0.0)
    if duration <= 0:
        # Some short Reels/Pins omit duration in metadata; default conservatively so filter passes and ffprobe checks real duration on download.
        duration = 15.0 if is_direct_url else 0.0
    if duration <= 0 or duration > 60.0:
        return None

    # Default 9:16 estimate only when direct-pasted yt-dlp metadata lacks dims; real ffprobe runs on download.
    if is_direct_url and (not width or not height):
        width, height = 720, 1280
    if not width or not height:
        return None

    views = info.get("view_count") or info.get("like_count")
    is_vert = height > width
    aspect = round(height / width, 3)

    return UnifiedVideoItem(
        id=vid,
        platform=spec.platform,
        title=str(info.get("title") or info.get("description") or f"{spec.label} #{vid}")[:240],
        url=page_url,
        preview_url=stream_url,
        thumbnail=str(info.get("thumbnail") or ""),
        channel=str(info.get("uploader") or info.get("channel") or spec.label),
        channel_url=str(info.get("uploader_url") or info.get("channel_url") or ""),
        duration=round(duration, 2),
        duration_formatted=format_duration(duration),
        width=width,
        height=height,
        aspect_ratio=aspect,
        is_vertical=is_vert,
        will_auto_crop_9_16=bool(is_direct_url and not is_vert),
        views=int(views) if views is not None else None,
        views_formatted=format_views(int(views)) if views is not None else "",
        upload_date=_format_upload_date(info.get("upload_date")),
        raw_meta={"extractor": f"{spec.platform}_yt_dlp", "direct_url": is_direct_url},
    )


def _extract_direct_url_items(spec: _SocialSpec, raw_url: str, limit: int = 8) -> tuple[list[UnifiedVideoItem], PlatformStatus]:
    resolved = _resolve_short_url(spec, raw_url)
    opts = _base_ydl_opts(spec)
    opts["skip_download"] = True
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(resolved, download=False)
        if not info:
            return [], PlatformStatus(
                ok=False,
                count=0,
                mode="yt-dlp-url",
                warning=f"Không trích xuất được link {spec.label} (có thể video riêng tư hoặc cần {spec.cookie_attr.upper()} trong Cài đặt).",
            )
        entries = info.get("entries") or [info]
        items: list[UnifiedVideoItem] = []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            it = _ydl_info_to_item(spec, entry, resolved, is_direct_url=True)
            if it is not None:
                items.append(it)
            elif entry.get("duration") and float(entry["duration"]) > 60.0:
                return [], PlatformStatus(
                    ok=False,
                    count=0,
                    mode="yt-dlp-url",
                    warning=f"Video {spec.label} dài {float(entry['duration']):.0f}s (vượt giới hạn <= 60s).",
                )
        return items[:limit], PlatformStatus(ok=True, count=len(items[:limit]), mode="yt-dlp-url")
    except Exception as exc:
        return [], PlatformStatus(
            ok=False,
            count=0,
            mode="yt-dlp-url",
            warning=f"Lỗi đọc link {spec.label} (có thể cần {spec.cookie_attr.upper()} trong Cài đặt): {exc}",
        )


def resolve_social_stream(platform: str, url: str) -> tuple[str, dict[str, str]]:
    """Resolve playable video stream and required HTTP headers for Instagram or Pinterest."""
    spec = _SPECS.get(platform)
    if spec is None:
        raise RuntimeError(f"Nền tảng không hỗ trợ stream: {platform}")
    resolved = _resolve_short_url(spec, url)
    opts = _base_ydl_opts(spec)
    opts["skip_download"] = True
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(resolved, download=False)
    if not info:
        raise RuntimeError(f"Không thể trích xuất luồng phát {spec.label}.")
    stream_url, _, _ = _pick_stream_and_dims(info)
    if not stream_url:
        raise RuntimeError(f"Không tìm thấy luồng MP4 {spec.label}.")
    headers = {str(k): str(v) for k, v in (info.get("http_headers") or {}).items()}
    headers.setdefault("Referer", spec.referer)
    return stream_url, headers


def _download_direct_mp4(spec: _SocialSpec, direct_url: str, dest_dir: Path) -> Optional[Path]:
    out_path = dest_dir / f"raw_{spec.prefix}_direct.mp4"
    headers = {"User-Agent": _DEFAULT_UA, "Referer": spec.referer}
    cookie = _get_cookie(spec)
    if cookie:
        headers["Cookie"] = cookie
    try:
        with httpx.Client(timeout=60.0, follow_redirects=True, headers=headers) as client:
            with client.stream("GET", direct_url) as resp:
                if resp.status_code >= 400:
                    return None
                ctype = (resp.headers.get("content-type") or "").lower()
                if "text/html" in ctype:
                    return None
                with out_path.open("wb") as f:
                    for chunk in resp.iter_bytes(chunk_size=1024 * 128):
                        f.write(chunk)
        if out_path.exists() and out_path.stat().st_size > 4096:
            return out_path
    except Exception:
        pass
    out_path.unlink(missing_ok=True)
    return None


def download_social_video(
    platform: str,
    url: str,
    dest_dir: Path,
    preview_url: Optional[str] = None,
) -> Path:
    """Download video from Instagram Reels or Pinterest via yt-dlp with direct MP4 fallback."""
    spec = _SPECS.get(platform)
    if spec is None:
        raise ValueError(f"Nền tảng không hỗ trợ: {platform}")
    dest_dir.mkdir(parents=True, exist_ok=True)
    if preview_url and preview_url.strip().startswith("http") and (
        url.strip() == preview_url.strip() or ".mp4" in url.lower()
    ):
        direct_file = _download_direct_mp4(spec, preview_url.strip(), dest_dir)
        if direct_file is not None:
            return direct_file
    resolved = _resolve_short_url(spec, url)
    opts = _base_ydl_opts(spec)
    opts.update(
        {
            "outtmpl": str(dest_dir / f"raw_{spec.prefix}_%(id)s.%(ext)s"),
            "format": (
                "bestvideo[vcodec^=avc1][height<=1920][width<=1920]+bestaudio[ext=m4a]/"
                "bestvideo[ext=mp4][height<=1920][width<=1920]+bestaudio[ext=m4a]/"
                "best[ext=mp4][height<=1920][width<=1920]/best[ext=mp4]/best"
            ),
            "merge_output_format": "mp4",
            "retries": 3,
        }
    )

    ydl_err: Optional[Exception] = None
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(resolved, download=True)
            if info:
                prepared = Path(ydl.prepare_filename(info))
                mp4_candidate = prepared.with_suffix(".mp4")
                if mp4_candidate.exists():
                    return mp4_candidate
                if prepared.exists():
                    return prepared
    except Exception as exc:
        ydl_err = exc

    if preview_url and preview_url.strip().startswith("http"):
        direct_file = _download_direct_mp4(spec, preview_url.strip(), dest_dir)
        if direct_file is not None:
            return direct_file

    detail = f" ({ydl_err})" if ydl_err else ""
    raise RuntimeError(f"Không tải được video {spec.label}{detail}")


def _parse_cookie_header(cookie_str: str, domain: str) -> list[dict[str, Any]]:
    cookies: list[dict[str, Any]] = []
    for part in cookie_str.split(";"):
        if "=" not in part:
            continue
        k, v = part.split("=", 1)
        k, v = k.strip(), v.strip()
        if k:
            cookies.append({"name": k, "value": v, "domain": domain, "path": "/"})
    return cookies


def _extract_pinterest_pins(payload: Any) -> list[dict[str, Any]]:
    pins: list[dict[str, Any]] = []
    if isinstance(payload, dict):
        if payload.get("id") and (isinstance(payload.get("videos"), dict) or isinstance(payload.get("story_pin_data"), dict)):
            pins.append(payload)
        for val in payload.values():
            if isinstance(val, (dict, list)):
                pins.extend(_extract_pinterest_pins(val))
    elif isinstance(payload, list):
        for entry in payload:
            if isinstance(entry, (dict, list)):
                pins.extend(_extract_pinterest_pins(entry))
    return pins


def _parse_pinterest_pin(raw: dict[str, Any]) -> Optional[UnifiedVideoItem]:
    pid = str(raw.get("id") or "").strip()
    if not pid:
        return None
    video_list = ((raw.get("videos") or {}).get("video_list") or {})
    if not video_list and isinstance(raw.get("story_pin_data"), dict):
        for page in (raw["story_pin_data"].get("pages") or []):
            for block in (page.get("blocks") or []):
                vlist = ((block.get("video") or {}).get("video_list") or {})
                if vlist:
                    video_list = vlist
                    break
            if video_list:
                break
    if not isinstance(video_list, dict) or not video_list:
        return None

    chosen = None
    for key in ("V_720P", "V_EXP7", "V_EXP6", "V_480P", "V_HLSV4", "V_HLSV3_WEB"):
        cand = video_list.get(key)
        if isinstance(cand, dict) and cand.get("url"):
            chosen = cand
            break
    if chosen is None:
        for cand in video_list.values():
            if isinstance(cand, dict) and cand.get("url"):
                chosen = cand
                break
    if chosen is None:
        return None

    width = int(chosen.get("width") or 0)
    height = int(chosen.get("height") or 0)
    duration = float(chosen.get("duration") or 0.0)
    if duration > 1000:
        duration = round(duration / 1000.0, 2)
    if width <= 0 or height <= 0 or height <= width or duration <= 0 or duration > 60:
        return None

    thumb = ""
    images = raw.get("images") or {}
    for size_key in ("736x", "564x", "474x", "orig"):
        img = images.get(size_key)
        if isinstance(img, dict) and img.get("url"):
            thumb = str(img["url"])
            break
    if not thumb:
        thumb = str(chosen.get("thumbnail") or "")

    pinner = raw.get("pinner") or {}
    username = str(pinner.get("username") or pinner.get("full_name") or "Pinterest")
    title = str(raw.get("grid_title") or raw.get("title") or raw.get("description") or f"Pinterest #{pid}").strip()

    stream_url = str(chosen.get("url") or "")
    return UnifiedVideoItem(
        id=pid,
        platform="pinterest",
        title=title[:240],
        url=f"https://www.pinterest.com/pin/{pid}/",
        preview_url=stream_url if ".mp4" in stream_url.lower() else None,
        thumbnail=thumb,
        channel=username,
        channel_url=f"https://www.pinterest.com/{username}/" if pinner.get("username") else "",
        duration=round(duration, 2),
        duration_formatted=format_duration(duration),
        width=width,
        height=height,
        aspect_ratio=round(height / width, 3),
        is_vertical=True,
        raw_meta={"extractor": "pinterest_playwright"},
    )


async def search_pinterest_videos(query: str, limit: int = 8) -> tuple[list[UnifiedVideoItem], PlatformStatus]:
    """Search vertical <=60s Pinterest video pins via direct URL or Playwright session."""
    clean_query = query.strip()
    if not clean_query:
        return [], PlatformStatus(ok=True, count=0, mode="pinterest")

    direct_url = extract_pinterest_url(clean_query)
    if direct_url:
        return _extract_direct_url_items(_SPECS["pinterest"], direct_url, limit=limit)

    collected: list[UnifiedVideoItem] = []
    seen_ids: set[str] = set()
    blocked_reason: Optional[str] = None

    try:
        from playwright.async_api import async_playwright

        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            context = await browser.new_context(
                viewport={"width": 1366, "height": 900},
                user_agent=_DEFAULT_UA,
            )
            cookie_str = settings.pinterest_cookie.strip()
            if cookie_str:
                await context.add_cookies(_parse_cookie_header(cookie_str, ".pinterest.com"))

            page = await context.new_page()

            async def on_response(resp: Any) -> None:
                try:
                    u = resp.url
                    if resp.status == 200 and (
                        "BaseSearchResource" in u or "SearchResource" in u or "graphql" in u
                    ):
                        if "json" in resp.headers.get("content-type", ""):
                            data = await resp.json()
                            for raw in _extract_pinterest_pins(data):
                                item = _parse_pinterest_pin(raw)
                                if item and item.id not in seen_ids:
                                    seen_ids.add(item.id)
                                    collected.append(item)
                except Exception:
                    return

            page.on("response", on_response)
            search_url = f"https://www.pinterest.com/search/videos/?q={quote(clean_query)}"
            await page.goto(search_url, wait_until="domcontentloaded", timeout=22000)
            await page.wait_for_timeout(4000)

            title_lower = (await page.title()).lower()
            body_lower = (await page.content()).lower()
            if "forbidden" in title_lower or any(
                m in body_lower for m in ("cf-challenge", "captcha", "verify you are human")
            ):
                blocked_reason = (
                    "Pinterest yêu cầu xác minh hoặc PINTEREST_COOKIE khi tìm kiếm tự động. "
                    "Hãy thêm PINTEREST_COOKIE trong Cài đặt hoặc dán trực tiếp link pin/video Pinterest."
                )
            else:
                max_scrolls = min(6, max(2, limit // 8))
                for _ in range(max_scrolls):
                    if len(collected) >= limit:
                        break
                    prev = len(collected)
                    await page.evaluate("window.scrollBy(0, 1400)")
                    await page.wait_for_timeout(1500)
                    if len(collected) == prev:
                        break

            await browser.close()
    except Exception as exc:
        blocked_reason = f"Pinterest search không khả dụng: {exc}"

    if collected:
        return collected[:limit], PlatformStatus(ok=True, count=len(collected[:limit]), mode="playwright")

    return [], PlatformStatus(
        ok=False,
        count=0,
        mode="playwright",
        warning=blocked_reason
        or "Pinterest chưa trả về video 9:16 (nên cấu hình PINTEREST_COOKIE trong Cài đặt hoặc dán trực tiếp link Pinterest).",
    )


async def search_instagram_videos(query: str, limit: int = 8) -> tuple[list[UnifiedVideoItem], PlatformStatus]:
    """Extract Instagram Reels / Post video when a direct Instagram URL is pasted."""
    clean_query = query.strip()
    if not clean_query:
        return [], PlatformStatus(ok=True, count=0, mode="instagram")

    direct_url = extract_instagram_url(clean_query)
    if direct_url:
        return _extract_direct_url_items(_SPECS["instagram"], direct_url, limit=limit)

    return [], PlatformStatus(
        ok=False,
        count=0,
        mode="url-only",
        warning="Instagram Reels chỉ hỗ trợ dán link trực tiếp (vd: https://www.instagram.com/reel/...) vì tìm kiếm từ khóa yêu cầu đăng nhập.",
    )


async def search_social_direct_url(
    platform: Platform,
    query: str,
    limit: int = 8,
) -> tuple[list[UnifiedVideoItem], PlatformStatus]:
    """Extract video info when a direct URL is pasted for TikTok, Xiaohongshu, FB Reels, Vimeo, or X/Twitter."""
    spec = _SPECS.get(platform)
    if spec is None:
        return [], PlatformStatus(
            ok=False,
            count=0,
            mode="unsupported",
            warning=f"Nền tảng không hỗ trợ: {platform}",
        )
    clean_query = (query or "").strip()
    if not clean_query:
        return [], PlatformStatus(ok=True, count=0, mode=platform)

    direct_url = extract_social_url(platform, clean_query)
    if direct_url:
        return _extract_direct_url_items(spec, direct_url, limit=limit)

    return [], PlatformStatus(
        ok=False,
        count=0,
        mode="url-only",
        warning=f"{spec.label} hiện hỗ trợ dán link video trực tiếp vào ô tìm kiếm.",
    )
