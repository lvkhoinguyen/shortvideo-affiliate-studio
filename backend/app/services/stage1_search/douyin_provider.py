from __future__ import annotations

import re
import shutil
from pathlib import Path
from typing import Any, Optional
from urllib.parse import quote

import httpx
import yt_dlp

from app.config import resolve_ffmpeg_path, settings
from app.models.search import PlatformStatus, UnifiedVideoItem
from app.services.stage1_search.filters import format_duration, format_views

_DOUYIN_URL_RE = re.compile(
    r"https?://(?:v\.douyin\.com/[A-Za-z0-9_-]+/?|(?:www\.)?douyin\.com/(?:video|note)/\d+|(?:www\.)?iesdouyin\.com/share/video/\d+)",
    re.IGNORECASE,
)

_DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def extract_douyin_url(text: str) -> Optional[str]:
    """Extract a Douyin video/share URL from raw URL or Chinese share text."""
    if not text:
        return None
    m = _DOUYIN_URL_RE.search(text.strip())
    return m.group(0) if m else None


def _base_ydl_opts() -> dict[str, Any]:
    headers: dict[str, str] = {
        "User-Agent": _DEFAULT_UA,
        "Referer": "https://www.douyin.com/",
    }
    if settings.douyin_cookie.strip():
        headers["Cookie"] = settings.douyin_cookie.strip()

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


def _resolve_short_douyin_url(url: str) -> str:
    if "v.douyin.com" not in url.lower():
        return url
    try:
        headers = {"User-Agent": _DEFAULT_UA}
        if settings.douyin_cookie.strip():
            headers["Cookie"] = settings.douyin_cookie.strip()
        with httpx.Client(timeout=12.0, follow_redirects=True, headers=headers) as client:
            resp = client.get(url)
            final_url = str(resp.url)
            if "douyin.com/video/" in final_url:
                return final_url.split("?", 1)[0]
            return final_url
    except Exception:
        return url


def _extract_aweme_list(payload: Any) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    if isinstance(payload, dict):
        if isinstance(payload.get("aweme_info"), dict):
            found.append(payload["aweme_info"])
        if isinstance(payload.get("data"), list):
            for entry in payload["data"]:
                if isinstance(entry, dict):
                    if isinstance(entry.get("aweme_info"), dict):
                        found.append(entry["aweme_info"])
                    elif entry.get("aweme_id") and entry.get("video"):
                        found.append(entry)
        if isinstance(payload.get("aweme_list"), list):
            found.extend(x for x in payload["aweme_list"] if isinstance(x, dict))
        for val in payload.values():
            if isinstance(val, (dict, list)):
                found.extend(_extract_aweme_list(val))
    elif isinstance(payload, list):
        for entry in payload:
            if isinstance(entry, (dict, list)):
                found.extend(_extract_aweme_list(entry))
    return found


def _parse_douyin_aweme(raw: dict[str, Any]) -> Optional[UnifiedVideoItem]:
    vid = str(raw.get("aweme_id") or raw.get("id") or "")
    video = raw.get("video") or {}
    if not vid or not isinstance(video, dict):
        return None

    width = video.get("width")
    height = video.get("height")
    duration = float(video.get("duration") or 0)
    if duration > 1000:
        duration = round(duration / 1000.0, 2)

    if not width or not height or int(height) <= int(width) or duration <= 0 or duration > 60:
        return None

    author = raw.get("author") or {}
    sec_uid = author.get("sec_uid") or ""
    nickname = author.get("nickname") or "Douyin Creator"
    stats = raw.get("statistics") or {}
    views = stats.get("play_count") or stats.get("digg_count")

    play_addr = ""
    if isinstance(video.get("play_addr"), dict):
        urls = video["play_addr"].get("url_list") or []
        play_addr = urls[0] if urls else ""

    cover = ""
    for cov_key in ("origin_cover", "cover"):
        cov = video.get(cov_key)
        if isinstance(cov, dict) and cov.get("url_list"):
            cover = cov["url_list"][0]
            break

    return UnifiedVideoItem(
        id=vid,
        platform="douyin",
        title=raw.get("desc") or f"Douyin #{vid}",
        url=f"https://www.douyin.com/video/{vid}",
        preview_url=play_addr or None,
        thumbnail=cover,
        channel=str(nickname),
        channel_url=f"https://www.douyin.com/user/{sec_uid}" if sec_uid else "",
        duration=duration,
        duration_formatted=format_duration(duration),
        width=int(width),
        height=int(height),
        aspect_ratio=round(int(height) / int(width), 3),
        is_vertical=True,
        views=int(views) if views is not None else None,
        views_formatted=format_views(int(views)) if views is not None else "",
        raw_meta={"extractor": "douyin_playwright"},
    )


def _ydl_info_to_douyin_item(info: dict[str, Any]) -> Optional[UnifiedVideoItem]:
    vid = str(info.get("id") or "")
    width = info.get("width")
    height = info.get("height")
    duration = float(info.get("duration") or 0)
    if not vid or not width or not height or int(height) <= int(width) or duration <= 0 or duration > 60:
        return None
    views = info.get("view_count") or info.get("like_count")
    return UnifiedVideoItem(
        id=vid,
        platform="douyin",
        title=info.get("title") or info.get("description") or f"Douyin {vid}",
        url=info.get("webpage_url") or f"https://www.douyin.com/video/{vid}",
        preview_url=info.get("url") if isinstance(info.get("url"), str) else None,
        thumbnail=info.get("thumbnail") or "",
        channel=info.get("uploader") or info.get("creator") or "Douyin Creator",
        channel_url=info.get("uploader_url") or "",
        duration=duration,
        duration_formatted=format_duration(duration),
        width=int(width),
        height=int(height),
        aspect_ratio=round(int(height) / int(width), 3),
        is_vertical=True,
        views=int(views) if views is not None else None,
        views_formatted=format_views(int(views)) if views is not None else "",
        raw_meta={"extractor": "douyin_yt_dlp"},
    )


def _parse_cookie_header_for_playwright(cookie_str: str) -> list[dict[str, Any]]:
    cookies: list[dict[str, Any]] = []
    for part in cookie_str.split(";"):
        if "=" not in part:
            continue
        k, v = part.split("=", 1)
        k, v = k.strip(), v.strip()
        if k:
            cookies.append({"name": k, "value": v, "domain": ".douyin.com", "path": "/"})
    return cookies


async def search_douyin_videos(query: str, limit: int = 8) -> tuple[list[UnifiedVideoItem], PlatformStatus]:
    """Search Douyin vertical <=60s videos via direct share URL or Playwright search."""
    clean_query = query.strip()
    if not clean_query:
        return [], PlatformStatus(ok=True, count=0, mode="yt-dlp")

    # 1. Direct Douyin link / share text pasted
    direct_url = extract_douyin_url(clean_query)
    if direct_url:
        resolved = _resolve_short_douyin_url(direct_url)
        opts = _base_ydl_opts()
        opts["skip_download"] = True
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(resolved, download=False)
            if info:
                entries = info.get("entries") or [info]
                items = [it for e in entries if e and (it := _ydl_info_to_douyin_item(e))]
                return items[:limit], PlatformStatus(ok=True, count=len(items[:limit]), mode="yt-dlp-url")
        except Exception as exc:
            return [], PlatformStatus(
                ok=False,
                count=0,
                mode="yt-dlp-url",
                warning=f"Không trích xuất được link Douyin (có thể cần DOUYIN_COOKIE trong .env): {exc}",
            )

    # 2. Playwright search intercepting Douyin search JSON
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
            if settings.douyin_cookie.strip():
                pw_cookies = _parse_cookie_header_for_playwright(settings.douyin_cookie.strip())
                if pw_cookies:
                    await context.add_cookies(pw_cookies)

            page = await context.new_page()

            async def on_response(resp: Any) -> None:
                try:
                    u = resp.url
                    if ("search" in u or "aweme" in u) and resp.status == 200:
                        ctype = resp.headers.get("content-type", "")
                        if "json" in ctype:
                            data = await resp.json()
                            for raw in _extract_aweme_list(data):
                                item = _parse_douyin_aweme(raw)
                                if item and item.id not in seen_ids:
                                    seen_ids.add(item.id)
                                    collected.append(item)
                except Exception:
                    return

            page.on("response", on_response)
            search_url = f"https://www.douyin.com/search/{quote(clean_query)}?type=video"
            await page.goto(search_url, wait_until="domcontentloaded", timeout=22000)
            await page.wait_for_timeout(4000)

            body_lower = (await page.content()).lower()
            if any(marker in body_lower for marker in ("verifycenter", "captcha", "验证码", "滑块")):
                blocked_reason = (
                    "Douyin yêu cầu xác minh CAPTCHA / đăng nhập khi tìm kiếm tự động. "
                    "Hệ thống không vượt CAPTCHA; bạn có thể cấu hình DOUYIN_COOKIE trong .env hoặc dán trực tiếp link chia sẻ Douyin."
                )
            else:
                max_scrolls = min(8, max(2, limit // 6))
                for _ in range(max_scrolls):
                    if len(collected) >= limit:
                        break
                    prev_count = len(collected)
                    await page.evaluate("window.scrollBy(0, 1400)")
                    await page.wait_for_timeout(1500)
                    if len(collected) == prev_count:
                        await page.wait_for_timeout(500)
                        if len(collected) == prev_count:
                            break

            await browser.close()
    except Exception as exc:
        blocked_reason = f"Douyin Playwright search không khả dụng: {exc}"

    if collected:
        return collected[:limit], PlatformStatus(ok=True, count=len(collected[:limit]), mode="playwright")

    warning = blocked_reason or (
        "Douyin chưa trả về video 9:16 (nên cấu hình DOUYIN_COOKIE trong .env hoặc dán trực tiếp link video Douyin)."
    )
    return [], PlatformStatus(ok=False, count=0, mode="playwright", warning=warning)


def resolve_douyin_stream(url: str) -> tuple[str, dict[str, str]]:
    resolved = _resolve_short_douyin_url(url)
    opts = _base_ydl_opts()
    opts["skip_download"] = True
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(resolved, download=False)
    if not info:
        raise RuntimeError("Không thể trích xuất luồng phát Douyin.")
    stream_url = info.get("url")
    if not stream_url:
        formats = info.get("formats") or []
        mp4s = [f.get("url") for f in formats if f.get("ext") == "mp4" and f.get("url")]
        stream_url = mp4s[-1] if mp4s else None
    if not stream_url:
        raise RuntimeError("Không tìm thấy luồng MP4 Douyin.")
    headers = dict(info.get("http_headers") or {})
    headers.setdefault("Referer", "https://www.douyin.com/")
    return stream_url, headers


def _download_direct_douyin_mp4(direct_url: str, dest_dir: Path) -> Optional[Path]:
    out_path = dest_dir / "raw_dy_direct.mp4"
    headers: dict[str, str] = {
        "User-Agent": _DEFAULT_UA,
        "Referer": "https://www.douyin.com/",
    }
    if settings.douyin_cookie.strip():
        headers["Cookie"] = settings.douyin_cookie.strip()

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

    if out_path.exists():
        out_path.unlink(missing_ok=True)
    return None


def download_douyin_video(url: str, dest_dir: Path, preview_url: Optional[str] = None) -> Path:
    dest_dir.mkdir(parents=True, exist_ok=True)
    resolved = _resolve_short_douyin_url(url)
    opts = _base_ydl_opts()
    opts.update({
        "outtmpl": str(dest_dir / "raw_dy_%(id)s.%(ext)s"),
        "format": (
            "bestvideo[ext=mp4][height<=1920][width<=1920]+bestaudio[ext=m4a]/"
            "bestvideo[height<=1920][width<=1920]+bestaudio/"
            "bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best"
        ),
        "merge_output_format": "mp4",
        "retries": 3,
    })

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
        direct_file = _download_direct_douyin_mp4(preview_url.strip(), dest_dir)
        if direct_file is not None:
            return direct_file

    detail = f" ({ydl_err})" if ydl_err else ""
    raise RuntimeError(
        f"Tải video Douyin thất bại{detail}. Hãy cấu hình DOUYIN_COOKIE trong Cài đặt hoặc dùng tab 'Tải video từ máy'."
    )
