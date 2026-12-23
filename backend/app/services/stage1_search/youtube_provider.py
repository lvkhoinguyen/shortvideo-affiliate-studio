from __future__ import annotations

import json
import re
import shutil
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Optional

import httpx
import yt_dlp

from app.config import resolve_ffmpeg_path
from app.models.search import PlatformStatus, UnifiedVideoItem
from app.services.stage1_search.filters import format_duration, format_views

_DEFAULT_YT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
_SHORTS_PATH_RE = re.compile(r'"/shorts/([A-Za-z0-9_-]{11})"')


def _base_ydl_opts() -> dict[str, Any]:
    opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "ignoreerrors": True,
        "nocheckcertificate": True,
        "socket_timeout": 20,
    }
    ffmpeg_path = resolve_ffmpeg_path()
    if ffmpeg_path:
        opts["ffmpeg_location"] = ffmpeg_path
    node_path = shutil.which("node")
    if node_path:
        opts["js_runtimes"] = {"node": {"path": node_path}}
    return opts


def _pick_progressive_mp4_url(info: dict[str, Any]) -> Optional[str]:
    formats = info.get("formats") or []
    best_url: Optional[str] = None
    best_height = -1
    for fmt in formats:
        url = fmt.get("url")
        if not url:
            continue
        vcodec = fmt.get("vcodec")
        acodec = fmt.get("acodec")
        ext = fmt.get("ext")
        if vcodec in (None, "none") or acodec in (None, "none"):
            continue
        if ext == "mp4":
            h = int(fmt.get("height") or 0)
            if h > best_height:
                best_height = h
                best_url = url
    if best_url:
        return best_url
    direct_url = info.get("url")
    return direct_url if isinstance(direct_url, str) and direct_url.startswith("http") else None


def _extract_single_youtube_info(url: str) -> Optional[dict[str, Any]]:
    opts = _base_ydl_opts()
    opts["skip_download"] = True
    opts["format"] = "b/bv*+ba/best"
    with yt_dlp.YoutubeDL(opts) as ydl:
        try:
            return ydl.extract_info(url, download=False)
        except Exception:
            return None


def _format_upload_date(raw: Optional[str]) -> str:
    if raw and len(raw) == 8 and raw.isdigit():
        return f"{raw[6:8]}/{raw[4:6]}/{raw[0:4]}"
    if raw and len(raw) >= 10 and raw[4] == "-" and raw[7] == "-":
        return f"{raw[8:10]}/{raw[5:7]}/{raw[0:4]}"
    return raw or ""


def _extract_json_object_after(text: str, marker: str) -> Optional[dict[str, Any]]:
    idx = text.find(marker)
    if idx < 0:
        return None
    brace_idx = text.find("{", idx)
    if brace_idx < 0:
        return None
    try:
        obj, _ = json.JSONDecoder().raw_decode(text[brace_idx:])
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def _discover_youtube_shorts_ids_html(query: str, max_ids: int) -> list[str]:
    headers = {
        "User-Agent": _DEFAULT_YT_UA,
        "Accept-Language": "en-US,en;q=0.9",
    }
    capped_max = min(max_ids, 120)

    def _fetch_query(q_str: str) -> list[str]:
        try:
            resp = httpx.get(
                "https://www.youtube.com/results",
                params={"search_query": q_str},
                headers=headers,
                timeout=10.0,
                follow_redirects=True,
            )
            if resp.status_code != 200:
                return []
            return _SHORTS_PATH_RE.findall(resp.text)
        except Exception:
            return []

    if capped_max <= 25:
        return list(dict.fromkeys(_fetch_query(f"{query} #shorts")))[:capped_max]

    queries = [f"{query} #shorts", f"{query} shorts", f"{query} review #shorts"]
    with ThreadPoolExecutor(max_workers=3) as pool:
        batches = list(pool.map(_fetch_query, queries))
    merged: list[str] = []
    seen: set[str] = set()
    for batch in batches:
        for vid in batch:
            if vid not in seen:
                seen.add(vid)
                merged.append(vid)
                if len(merged) >= capped_max:
                    return merged
    return merged


def _probe_youtube_short_html(vid: str) -> Optional[UnifiedVideoItem]:
    headers = {
        "User-Agent": _DEFAULT_YT_UA,
        "Accept-Language": "en-US,en;q=0.9",
    }
    short_url = f"https://www.youtube.com/shorts/{vid}"
    try:
        resp = httpx.get(
            short_url,
            headers=headers,
            timeout=8.0,
            follow_redirects=True,
        )
        if resp.status_code != 200:
            return None
        pr = _extract_json_object_after(resp.text, "ytInitialPlayerResponse")
        if not pr:
            return None
    except Exception:
        return None

    vd = pr.get("videoDetails") or {}
    duration = float(vd.get("lengthSeconds") or 0)
    if duration <= 0 or duration > 60:
        return None

    streaming = pr.get("streamingData") or {}
    fmts = (streaming.get("adaptiveFormats") or []) + (streaming.get("formats") or [])
    best_vert: tuple[int, int, int] = (-1, 0, 0)
    best_any: tuple[int, int, int] = (-1, 0, 0)
    for fmt in fmts:
        w = int(fmt.get("width") or 0)
        h = int(fmt.get("height") or 0)
        if w <= 0 or h <= 0:
            continue
        area = w * h
        if h > w and area > best_vert[0]:
            best_vert = (area, w, h)
        if area > best_any[0]:
            best_any = (area, w, h)

    chosen = best_vert if best_vert[0] > 0 else best_any
    width, height = chosen[1], chosen[2]
    if width <= 0 or height <= 0 or height <= width:
        return None

    micro = (pr.get("microformat") or {}).get("playerMicroformatRenderer") or {}
    raw_views = vd.get("viewCount") or micro.get("viewCount")
    try:
        views: Optional[int] = int(raw_views) if raw_views is not None else None
    except (TypeError, ValueError):
        views = None

    thumbs = ((vd.get("thumbnail") or {}).get("thumbnails")) or []
    thumb = str(thumbs[-1].get("url")) if thumbs else f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"
    channel_id = str(vd.get("channelId") or "")

    return UnifiedVideoItem(
        id=vid,
        platform="youtube",
        title=str(vd.get("title") or "YouTube Short"),
        url=short_url,
        preview_url=None,
        thumbnail=thumb,
        channel=str(vd.get("author") or "YouTube Channel"),
        channel_url=f"https://www.youtube.com/channel/{channel_id}" if channel_id else "",
        duration=duration,
        duration_formatted=format_duration(duration),
        width=width,
        height=height,
        aspect_ratio=round(height / width, 3),
        is_vertical=True,
        views=views,
        views_formatted=format_views(views) if views is not None else "",
        upload_date=_format_upload_date(str(micro.get("publishDate") or "")),
        raw_meta={"extractor": "youtube_shorts_html"},
    )


def search_youtube_shorts(query: str, limit: int = 8) -> tuple[list[UnifiedVideoItem], PlatformStatus]:
    """Search YouTube Shorts via fast HTML /shorts/ discovery + playerResponse probe, with yt-dlp fallback."""
    clean_query = query.strip()
    if not clean_query:
        return [], PlatformStatus(ok=True, count=0, mode="shorts_html")

    # 1. Primary: Fast YouTube HTML /shorts/ discovery + parallel playerResponse metadata probe
    candidate_ids = _discover_youtube_shorts_ids_html(clean_query, max_ids=max(limit * 3, 20))
    if candidate_ids:
        worker_count = 12 if len(candidate_ids) > 25 else 8
        with ThreadPoolExecutor(max_workers=worker_count) as pool:
            probed = list(pool.map(_probe_youtube_short_html, candidate_ids))
        html_items = [it for it in probed if it is not None][:limit]
        if html_items:
            return html_items, PlatformStatus(ok=True, count=len(html_items), mode="shorts_html")

    # 2. Fallback: yt-dlp ytsearch
    fetch_limit = max(limit * 3, 15)
    search_expr = f"ytsearch{fetch_limit}:{clean_query} #shorts"

    flat_opts = _base_ydl_opts()
    flat_opts["extract_flat"] = True
    flat_opts["skip_download"] = True

    try:
        with yt_dlp.YoutubeDL(flat_opts) as ydl:
            search_data = ydl.extract_info(search_expr, download=False)
    except Exception as exc:
        return [], PlatformStatus(ok=False, count=0, mode="yt-dlp", warning=f"YouTube search error: {exc}")

    entries = (search_data or {}).get("entries") or []
    candidate_urls: list[str] = []
    for entry in entries:
        if not entry:
            continue
        vid = entry.get("id")
        if not vid:
            continue
        url = entry.get("url") or f"https://www.youtube.com/shorts/{vid}"
        if not url.startswith("http"):
            url = f"https://www.youtube.com/watch?v={vid}"
        dur = entry.get("duration")
        if dur is not None and (dur <= 0 or dur > 60):
            continue
        candidate_urls.append(url)
        if len(candidate_urls) >= limit * 2:
            break

    if not candidate_urls:
        return [], PlatformStatus(ok=True, count=0, mode="yt-dlp")

    detailed: list[Optional[dict[str, Any]]]
    with ThreadPoolExecutor(max_workers=4) as pool:
        detailed = list(pool.map(_extract_single_youtube_info, candidate_urls))

    items: list[UnifiedVideoItem] = []
    for info in detailed:
        if not info:
            continue
        vid = str(info.get("id") or "")
        if not vid:
            continue
        width = info.get("width")
        height = info.get("height")
        duration = float(info.get("duration") or 0)
        if not width or not height or height <= width or duration <= 0 or duration > 60:
            continue

        views = info.get("view_count")
        thumbnails = info.get("thumbnails") or []
        thumb = info.get("thumbnail") or (thumbnails[-1].get("url") if thumbnails else "")
        if not thumb:
            thumb = f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"

        items.append(
            UnifiedVideoItem(
                id=vid,
                platform="youtube",
                title=info.get("title") or "YouTube Short",
                url=info.get("webpage_url") or f"https://www.youtube.com/shorts/{vid}",
                preview_url=_pick_progressive_mp4_url(info),
                thumbnail=thumb,
                channel=info.get("uploader") or info.get("channel") or "YouTube Channel",
                channel_url=info.get("uploader_url") or info.get("channel_url") or "",
                duration=duration,
                duration_formatted=format_duration(duration),
                width=int(width),
                height=int(height),
                aspect_ratio=round(int(height) / int(width), 3),
                is_vertical=True,
                views=int(views) if views is not None else None,
                views_formatted=format_views(int(views)) if views is not None else "",
                upload_date=_format_upload_date(info.get("upload_date")),
                raw_meta={"extractor": "youtube_yt_dlp"},
            )
        )
        if len(items) >= limit:
            break

    return items, PlatformStatus(ok=True, count=len(items), mode="yt-dlp")


def resolve_youtube_stream(url: str) -> tuple[str, dict[str, str]]:
    opts = _base_ydl_opts()
    opts["skip_download"] = True
    opts["format"] = "18/best[ext=mp4][acodec!=none][vcodec!=none]/best"
    opts["extractor_args"] = {"youtube": {"player_client": ["android_vr", "web"]}}
    info: Optional[dict[str, Any]] = None
    with yt_dlp.YoutubeDL(opts) as ydl:
        try:
            info = ydl.extract_info(url, download=False)
        except Exception:
            info = None
    if not info:
        info = _extract_single_youtube_info(url)
    if not info:
        raise RuntimeError("Không thể lấy luồng phát YouTube.")
    stream_url = _pick_progressive_mp4_url(info)
    if not stream_url:
        raise RuntimeError("Không tìm thấy luồng MP4 phát trực tiếp trên YouTube.")
    headers = dict(info.get("http_headers") or {})
    headers.setdefault("User-Agent", _DEFAULT_YT_UA)
    return stream_url, headers


def download_youtube_video(url: str, dest_dir: Path) -> Path:
    dest_dir.mkdir(parents=True, exist_ok=True)
    opts = _base_ydl_opts()
    opts.update({
        "outtmpl": str(dest_dir / "raw_yt_%(id)s.%(ext)s"),
        "format": (
            "bestvideo[ext=mp4][vcodec^=avc1][height<=1920][width<=1920]+bestaudio[ext=m4a]/"
            "bestvideo[ext=mp4][height<=1920][width<=1920]+bestaudio[ext=m4a]/"
            "bestvideo[height<=1920][width<=1920]+bestaudio/"
            "bestvideo[ext=mp4]+bestaudio[ext=m4a]/bestvideo+bestaudio/best"
        ),
        "merge_output_format": "mp4",
        "concurrent_fragment_downloads": 8,
        "retries": 3,
        "fragment_retries": 3,
    })
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=True)
        if not info:
            raise RuntimeError("Tải video YouTube thất bại.")
        prepared = Path(ydl.prepare_filename(info))
        mp4_candidate = prepared.with_suffix(".mp4")
        if mp4_candidate.exists():
            return mp4_candidate
        if prepared.exists():
            return prepared
    raise RuntimeError("Không tìm thấy file sau khi tải từ YouTube.")
