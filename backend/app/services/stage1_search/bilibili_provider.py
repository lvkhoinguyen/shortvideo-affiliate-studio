from __future__ import annotations

import asyncio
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

_BILI_URL_RE = re.compile(
    r"https?://(?:(?:www\.|m\.)?bilibili\.com/video/(?:BV[0-9A-Za-z]+|av\d+)|b23\.tv/[0-9A-Za-z]+)",
    re.IGNORECASE,
)
_BVID_RE = re.compile(r"(BV[0-9A-Za-z]{10,})", re.IGNORECASE)
_HTML_TAG_RE = re.compile(r"<[^>]+>")

_DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def extract_bilibili_url(text: str) -> Optional[str]:
    if not text:
        return None
    m = _BILI_URL_RE.search(text.strip())
    return m.group(0) if m else None


def _bili_headers() -> dict[str, str]:
    headers = {
        "User-Agent": _DEFAULT_UA,
        "Referer": "https://www.bilibili.com/",
        "Origin": "https://www.bilibili.com",
    }
    if settings.bilibili_cookie.strip():
        headers["Cookie"] = settings.bilibili_cookie.strip()
    return headers


def _base_ydl_opts() -> dict[str, Any]:
    opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "ignoreerrors": True,
        "nocheckcertificate": True,
        "socket_timeout": 20,
        "http_headers": _bili_headers(),
    }
    ffmpeg_path = resolve_ffmpeg_path()
    if ffmpeg_path:
        opts["ffmpeg_location"] = ffmpeg_path
    node_path = shutil.which("node")
    if node_path:
        opts["js_runtimes"] = {"node": {"path": node_path}}
    return opts


def _parse_bili_duration(raw: Any) -> float:
    if raw is None:
        return 0.0
    if isinstance(raw, (int, float)):
        return float(raw)
    text = str(raw).strip()
    if ":" in text:
        parts = text.split(":")
        try:
            nums = [float(p) for p in parts]
            if len(nums) == 2:
                return nums[0] * 60 + nums[1]
            if len(nums) == 3:
                return nums[0] * 3600 + nums[1] * 60 + nums[2]
        except ValueError:
            return 0.0
    try:
        return float(text)
    except ValueError:
        return 0.0


def _strip_html(text: str) -> str:
    return _HTML_TAG_RE.sub("", text or "").strip()


def _normalize_pic_url(pic: str) -> str:
    p = (pic or "").strip()
    if p.startswith("//"):
        return "https:" + p
    return p


def _parse_bilibili_view_data(
    data: dict[str, Any],
    *,
    allow_landscape: bool = False,
) -> Optional[UnifiedVideoItem]:
    bvid = str(data.get("bvid") or "")
    if not bvid:
        return None
    duration = _parse_bili_duration(data.get("duration"))
    if duration <= 0 or duration > 60:
        return None

    dim = data.get("dimension") or {}
    width = int(dim.get("width") or 0)
    height = int(dim.get("height") or 0)
    rotate = int(dim.get("rotate") or 0)
    if rotate in (1, 90, 270):
        width, height = height, width

    if width <= 0 or height <= 0:
        return None

    is_vertical = height > width
    if not is_vertical and not allow_landscape:
        return None

    owner = data.get("owner") or {}
    stat = data.get("stat") or {}
    views = stat.get("view")
    mid = owner.get("mid")

    return UnifiedVideoItem(
        id=bvid,
        platform="bilibili",
        title=_strip_html(str(data.get("title") or f"Bilibili {bvid}")),
        url=f"https://www.bilibili.com/video/{bvid}",
        preview_url=None,
        thumbnail=_normalize_pic_url(str(data.get("pic") or "")),
        channel=str(owner.get("name") or "Bilibili UP"),
        channel_url=f"https://space.bilibili.com/{mid}" if mid else "",
        duration=round(duration, 2),
        duration_formatted=format_duration(duration),
        width=width,
        height=height,
        aspect_ratio=round(height / width, 3),
        is_vertical=is_vertical,
        will_auto_crop_9_16=not is_vertical,
        views=int(views) if views is not None else None,
        views_formatted=format_views(int(views)) if views is not None else "",
        raw_meta={"extractor": "bilibili_view_api", "rotate": rotate},
    )


def _ydl_info_to_bilibili_item(
    info: dict[str, Any],
    *,
    allow_landscape: bool = False,
) -> Optional[UnifiedVideoItem]:
    bvid = str(info.get("id") or info.get("webpage_url_basename") or "")
    width = int(info.get("width") or 0)
    height = int(info.get("height") or 0)
    duration = _parse_bili_duration(info.get("duration"))
    if not bvid or width <= 0 or height <= 0 or duration <= 0 or duration > 60:
        return None

    is_vertical = height > width
    if not is_vertical and not allow_landscape:
        return None

    views = info.get("view_count")
    return UnifiedVideoItem(
        id=bvid,
        platform="bilibili",
        title=_strip_html(str(info.get("title") or f"Bilibili {bvid}")),
        url=info.get("webpage_url") or f"https://www.bilibili.com/video/{bvid}",
        preview_url=None,
        thumbnail=_normalize_pic_url(str(info.get("thumbnail") or "")),
        channel=str(info.get("uploader") or "Bilibili UP"),
        channel_url=str(info.get("uploader_url") or ""),
        duration=round(duration, 2),
        duration_formatted=format_duration(duration),
        width=width,
        height=height,
        aspect_ratio=round(height / width, 3),
        is_vertical=is_vertical,
        will_auto_crop_9_16=not is_vertical,
        views=int(views) if views is not None else None,
        views_formatted=format_views(int(views)) if views is not None else "",
        raw_meta={"extractor": "bilibili_yt_dlp"},
    )


async def _fetch_bvid_view_info(client: httpx.AsyncClient, bvid: str) -> Optional[dict[str, Any]]:
    try:
        resp = await client.get(
            "https://api.bilibili.com/x/web-interface/view",
            params={"bvid": bvid},
        )
        if resp.status_code != 200:
            return None
        payload = resp.json()
        if payload.get("code") == 0 and isinstance(payload.get("data"), dict):
            return payload["data"]
    except Exception:
        return None
    return None


async def _search_bilibili_candidate_bvids_api(query: str, limit: int) -> list[str]:
    bvids: list[str] = []
    seen: set[str] = set()
    target_candidates = min(max(limit * 3, 24), 150)
    max_pages = min(10, max(4, limit // 4 + 2))
    # Try Bilibili public search API across multiple pages (duration=1 is <=10 mins; scan for <=60s)
    try:
        async with httpx.AsyncClient(timeout=12.0, headers=_bili_headers(), follow_redirects=True) as client:
            await client.get("https://www.bilibili.com/")
            for page in range(1, max_pages + 1):
                resp = await client.get(
                    "https://api.bilibili.com/x/web-interface/search/type",
                    params={
                        "search_type": "video",
                        "keyword": query,
                        "duration": 1,
                        "page": page,
                        "page_size": 30,
                    },
                )
                if resp.status_code != 200:
                    break
                payload = resp.json()
                results = ((payload.get("data") or {}).get("result")) or []
                if not results:
                    break
                for row in results:
                    if not isinstance(row, dict):
                        continue
                    dur = _parse_bili_duration(row.get("duration"))
                    bvid = str(row.get("bvid") or "")
                    if bvid and bvid not in seen and 0 < dur <= 60:
                        seen.add(bvid)
                        bvids.append(bvid)
                    if len(bvids) >= target_candidates:
                        break
                if len(bvids) >= target_candidates:
                    break
    except Exception:
        pass
    return bvids


def _search_bilibili_candidate_bvids_ytdlp(query: str, limit: int) -> list[str]:
    opts = _base_ydl_opts()
    opts["extract_flat"] = True
    opts["skip_download"] = True
    bvids: list[str] = []
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            data = ydl.extract_info(f"bilisearch{max(limit * 3, 15)}:{query}", download=False)
        for entry in (data or {}).get("entries") or []:
            if not entry:
                continue
            vid = str(entry.get("id") or "")
            dur = _parse_bili_duration(entry.get("duration"))
            if vid and (dur <= 0 or dur <= 60):
                bvids.append(vid)
    except Exception:
        pass
    return bvids


async def _search_bilibili_candidate_bvids_playwright(query: str, limit: int) -> list[str]:
    bvids: list[str] = []
    seen: set[str] = set()
    try:
        from playwright.async_api import async_playwright

        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            context = await browser.new_context(viewport={"width": 1366, "height": 900}, user_agent=_DEFAULT_UA)
            page = await context.new_page()
            url = f"https://search.bilibili.com/video?keyword={quote(query)}&duration=1"
            await page.goto(url, wait_until="domcontentloaded", timeout=20000)
            await page.wait_for_timeout(3000)
            hrefs: list[str] = await page.evaluate(
                """() => Array.from(document.querySelectorAll('a[href*="/video/BV"]')).map(a => a.getAttribute('href') || '')"""
            )
            for h in hrefs:
                m = _BVID_RE.search(h)
                if m:
                    bvid = m.group(1)
                    if bvid not in seen:
                        seen.add(bvid)
                        bvids.append(bvid)
                if len(bvids) >= limit * 3:
                    break
            await browser.close()
    except Exception:
        pass
    return bvids


async def search_bilibili_videos(
    query: str,
    limit: int = 8,
    *,
    allow_landscape: bool = False,
) -> tuple[list[UnifiedVideoItem], PlatformStatus]:
    """Search Bilibili videos <=60s (strict 9:16 by default, or landscape auto-crop if enabled)."""
    clean_query = query.strip()
    if not clean_query:
        return [], PlatformStatus(ok=True, count=0, mode="bilibili_api")

    # 1. Direct Bilibili URL pasted
    direct_url = extract_bilibili_url(clean_query)
    if direct_url:
        opts = _base_ydl_opts()
        opts["skip_download"] = True
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(direct_url, download=False)
            if info:
                entries = info.get("entries") or [info]
                items = [
                    it
                    for e in entries
                    if e and (it := _ydl_info_to_bilibili_item(e, allow_landscape=allow_landscape))
                ]
                return items[:limit], PlatformStatus(ok=True, count=len(items[:limit]), mode="yt-dlp-url")
        except Exception as exc:
            return [], PlatformStatus(
                ok=False,
                count=0,
                mode="yt-dlp-url",
                warning=f"Lỗi đọc link Bilibili: {exc}",
            )

    # 2. Candidate BV IDs via Bilibili search API -> yt-dlp bilisearch -> Playwright fallback
    mode = "bilibili_api"
    bvids = await _search_bilibili_candidate_bvids_api(clean_query, limit)
    if not bvids:
        mode = "yt-dlp-bilisearch"
        bvids = await asyncio.to_thread(_search_bilibili_candidate_bvids_ytdlp, clean_query, limit)
    if not bvids:
        mode = "playwright"
        bvids = await _search_bilibili_candidate_bvids_playwright(clean_query, limit)

    if not bvids:
        return [], PlatformStatus(
            ok=False,
            count=0,
            mode=mode,
            warning="Bilibili không trả về video phù hợp (có thể thử bật tùy chọn cho phép video ngang Bilibili hoặc dán trực tiếp link BV).",
        )

    # Deduplicate candidate BVIDs preserving order
    unique_bvids = list(dict.fromkeys(bvids))[: min(max(limit * 3, 24), 150)]

    sem = asyncio.Semaphore(8)

    async def _guarded_view(client: httpx.AsyncClient, bvid: str) -> Optional[dict[str, Any]]:
        async with sem:
            return await _fetch_bvid_view_info(client, bvid)

    async with httpx.AsyncClient(timeout=12.0, headers=_bili_headers(), follow_redirects=True) as client:
        try:
            await client.get("https://www.bilibili.com/")
        except Exception:
            pass
        view_results = await asyncio.gather(
            *[_guarded_view(client, bvid) for bvid in unique_bvids],
            return_exceptions=True,
        )

    all_parsed: list[UnifiedVideoItem] = []
    for res in view_results:
        if not isinstance(res, dict):
            continue
        parsed = _parse_bilibili_view_data(res, allow_landscape=allow_landscape)
        if parsed:
            all_parsed.append(parsed)

    # Sort native 9:16 vertical items first, then landscape auto-crop items
    all_parsed.sort(key=lambda item: (0 if item.is_vertical else 1))
    items = all_parsed[:limit]

    warning: Optional[str] = None
    if unique_bvids and not items and not allow_landscape:
        warning = "Tìm thấy video ngắn Bilibili nhưng là khung ngang; hãy bật 'Bilibili: tự crop 16:9 -> 9:16'."

    return items, PlatformStatus(ok=True, count=len(items), mode=mode, warning=warning)


def _extract_bvid_from_url(client: httpx.Client, url: str) -> Optional[str]:
    m = _BVID_RE.search(url)
    if m:
        return m.group(1)
    if "b23.tv" in url.lower():
        try:
            resp = client.get(url)
            m2 = _BVID_RE.search(str(resp.url))
            if m2:
                return m2.group(1)
        except Exception:
            return None
    return None


def _resolve_bilibili_html5_playurl(url: str) -> Optional[tuple[str, dict[str, str]]]:
    try:
        with httpx.Client(timeout=12.0, headers=_bili_headers(), follow_redirects=True) as client:
            bvid = _extract_bvid_from_url(client, url)
            if not bvid:
                return None
            try:
                client.get("https://www.bilibili.com/")
            except Exception:
                pass
            v_resp = client.get(
                "https://api.bilibili.com/x/web-interface/view",
                params={"bvid": bvid},
            )
            if v_resp.status_code != 200:
                return None
            v_json = v_resp.json()
            cid = (v_json.get("data") or {}).get("cid")
            if not cid:
                return None

            p_resp = client.get(
                "https://api.bilibili.com/x/player/playurl",
                params={
                    "bvid": bvid,
                    "cid": cid,
                    "qn": 64,
                    "fnval": 1,
                    "platform": "html5",
                    "high_quality": 1,
                },
            )
            if p_resp.status_code != 200:
                return None
            p_json = p_resp.json()
            durl = ((p_json.get("data") or {}).get("durl")) or []
            if durl and isinstance(durl[0], dict) and durl[0].get("url"):
                stream_url = str(durl[0]["url"])
                headers = {
                    "User-Agent": _DEFAULT_UA,
                    "Referer": f"https://www.bilibili.com/video/{bvid}",
                    "Origin": "https://www.bilibili.com",
                }
                if settings.bilibili_cookie.strip():
                    headers["Cookie"] = settings.bilibili_cookie.strip()
                return stream_url, headers
    except Exception:
        return None
    return None


def resolve_bilibili_stream(url: str) -> tuple[str, dict[str, str]]:
    html5_res = _resolve_bilibili_html5_playurl(url)
    if html5_res:
        return html5_res

    opts = _base_ydl_opts()
    opts["skip_download"] = True
    # Prefer combined progressive mp4 if present so preview <video> has both audio & video
    opts["format"] = "best[ext=mp4][acodec!=none][vcodec!=none]/best[ext=mp4]/best"
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)
    if not info:
        raise RuntimeError("Không thể trích xuất luồng phát Bilibili.")
    stream_url = info.get("url")
    if not stream_url:
        formats = info.get("formats") or []
        combined = [
            f.get("url")
            for f in formats
            if f.get("url") and f.get("vcodec") not in (None, "none") and f.get("acodec") not in (None, "none")
        ]
        if combined:
            stream_url = combined[-1]
        else:
            v_only = [f.get("url") for f in formats if f.get("url") and f.get("vcodec") not in (None, "none")]
            stream_url = v_only[-1] if v_only else None
    if not stream_url:
        raise RuntimeError("Không tìm thấy luồng MP4 xem trước trên Bilibili.")
    headers = dict(info.get("http_headers") or {})
    headers.setdefault("Referer", "https://www.bilibili.com/")
    headers.setdefault("User-Agent", _DEFAULT_UA)
    return stream_url, headers


def download_bilibili_video(url: str, dest_dir: Path) -> Path:
    dest_dir.mkdir(parents=True, exist_ok=True)
    opts = _base_ydl_opts()
    opts.update({
        "outtmpl": str(dest_dir / "raw_bili_%(id)s.%(ext)s"),
        "format": (
            "bestvideo[ext=mp4][height<=1920][width<=1920]+bestaudio[ext=m4a]/"
            "bestvideo[height<=1920][width<=1920]+bestaudio/"
            "bestvideo[ext=mp4]+bestaudio[ext=m4a]/bestvideo+bestaudio/best[ext=mp4]/best"
        ),
        "merge_output_format": "mp4",
        "retries": 3,
    })
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=True)
            if info:
                prepared = Path(ydl.prepare_filename(info))
                mp4_candidate = prepared.with_suffix(".mp4")
                if mp4_candidate.exists():
                    return mp4_candidate
                if prepared.exists():
                    return prepared
    except Exception:
        pass

    html5_res = _resolve_bilibili_html5_playurl(url)
    if html5_res:
        stream_url, hdrs = html5_res
        bvid_m = _BVID_RE.search(url)
        bvid = bvid_m.group(1) if bvid_m else "bilibili"
        out_path = dest_dir / f"raw_bili_{bvid}.mp4"
        with httpx.Client(timeout=60.0, follow_redirects=True) as client:
            with client.stream("GET", stream_url, headers=hdrs) as resp:
                resp.raise_for_status()
                with open(out_path, "wb") as f:
                    for chunk in resp.iter_bytes(chunk_size=1024 * 128):
                        if chunk:
                            f.write(chunk)
        if out_path.exists() and out_path.stat().st_size > 0:
            return out_path

    raise RuntimeError("Tải video Bilibili thất bại (không tìm thấy file hợp lệ).")
