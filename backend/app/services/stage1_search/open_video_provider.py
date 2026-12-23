from __future__ import annotations

import json
import re
import shutil
import unicodedata
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlparse

import httpx
import yt_dlp

from app.config import resolve_ffmpeg_path
from app.models.search import PlatformStatus, UnifiedVideoItem
from app.services.stage1_search.filters import format_duration, format_views

_DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

_COVERR_REFERER = "https://coverr.co/"
_MIXKIT_REFERER = "https://mixkit.co/"

_JSON_LD_RE = re.compile(
    r'<script[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
    re.IGNORECASE | re.DOTALL,
)
_MIXKIT_ID_IN_URL_RE = re.compile(r"/videos/(\d+)/")
_MIXKIT_ID_IN_ATID_RE = re.compile(r"-(\d+)/?#video", re.IGNORECASE)
_MIXKIT_VERT_CLASS_RE = re.compile(r"item-grid-video-player--vertical", re.IGNORECASE)
_MIXKIT_ITEM_ID_ATTR_RE = re.compile(
    r'data-item-grid--video-player-item-id-value=["\'](\d+)["\']', re.IGNORECASE
)
_PEERTUBE_UUID_PATH_RE = re.compile(
    r"/(?:videos/watch|w)/([A-Za-z0-9-]+)", re.IGNORECASE
)


def _slugify_ascii(text: str) -> str:
    normalized = unicodedata.normalize("NFKD", text or "")
    ascii_text = normalized.encode("ascii", "ignore").decode("ascii").lower()
    tokens = re.findall(r"[a-z0-9]+", ascii_text)
    return "-".join(tokens)


def _download_http_stream(
    url: str,
    dest_path: Path,
    *,
    referer: Optional[str] = None,
    timeout: float = 60.0,
) -> Path:
    headers = {"User-Agent": _DEFAULT_UA}
    if referer:
        headers["Referer"] = referer
    with httpx.Client(timeout=timeout, follow_redirects=True, headers=headers) as client:
        with client.stream("GET", url) as resp:
            resp.raise_for_status()
            ctype = (resp.headers.get("content-type") or "").lower()
            if "text/html" in ctype or "problem+json" in ctype:
                raise RuntimeError(f"Upstream trả về {ctype} thay vì video MP4.")
            with dest_path.open("wb") as f:
                for chunk in resp.iter_bytes(chunk_size=1024 * 128):
                    f.write(chunk)
    if dest_path.exists() and dest_path.stat().st_size > 4096:
        return dest_path
    dest_path.unlink(missing_ok=True)
    raise RuntimeError("File video tải về rỗng hoặc bị lỗi.")


def _parse_coverr_duration(raw: Any) -> float:
    if raw is None:
        return 0.0
    try:
        return float(raw)
    except (TypeError, ValueError):
        return 0.0


def _coverr_hit_to_item(
    hit: dict[str, Any],
    *,
    allow_landscape: bool,
) -> Optional[UnifiedVideoItem]:
    vid = str(hit.get("id") or hit.get("video_id") or "").strip()
    if not vid:
        return None
    if hit.get("is_premium") is True:
        return None

    duration = _parse_coverr_duration(hit.get("duration"))
    if duration <= 0 or duration > 60.0:
        return None

    is_vert = bool(hit.get("is_vertical"))
    if not is_vert and not allow_landscape:
        return None

    raw_w = int(hit.get("max_width") or 0)
    raw_h = int(hit.get("max_height") or 0)
    if raw_w > 0 and raw_h > 0:
        width, height = raw_w, raw_h
        is_vert = height > width
    elif is_vert:
        width, height = 1080, 1920
    else:
        width, height = 1920, 1080

    if not is_vert and not allow_landscape:
        return None

    urls_obj = hit.get("urls") if isinstance(hit.get("urls"), dict) else {}
    mp4_url = str(urls_obj.get("mp4") or urls_obj.get("mp4_download") or "").strip()
    if not mp4_url:
        base_filename = str(hit.get("base_filename") or "").strip()
        if not base_filename:
            poster = str(hit.get("poster") or hit.get("thumbnail") or "")
            m = re.match(r"(https://cdn\.coverr\.co/videos/[^/?#]+)", poster)
            if m:
                mp4_url = f"{m.group(1)}/1080p.mp4"
        else:
            mp4_url = f"https://cdn.coverr.co/videos/{base_filename}/1080p.mp4"
    if not mp4_url.startswith("http"):
        return None

    slug = str(hit.get("slug") or "").strip()
    page_url = f"https://coverr.co/videos/{slug}" if slug else "https://coverr.co/"
    title = str(hit.get("title") or hit.get("description") or f"Coverr #{vid}").strip()[:240]
    thumb = str(hit.get("thumbnail") or hit.get("poster") or "").strip()
    contributor = hit.get("contributor") if isinstance(hit.get("contributor"), dict) else {}
    channel = str(contributor.get("name") or "Coverr").strip()
    views = hit.get("views")
    try:
        views_int = int(views) if views is not None else None
    except (TypeError, ValueError):
        views_int = None

    return UnifiedVideoItem(
        id=vid,
        platform="coverr",
        title=title,
        url=page_url,
        preview_url=mp4_url,
        thumbnail=thumb,
        channel=channel,
        channel_url="https://coverr.co/",
        duration=round(duration, 2),
        duration_formatted=format_duration(duration),
        width=width,
        height=height,
        aspect_ratio=round(height / width, 3) if width > 0 else None,
        is_vertical=is_vert,
        will_auto_crop_9_16=not is_vert,
        views=views_int,
        views_formatted=format_views(views_int) if views_int is not None else "",
        raw_meta={"extractor": "coverr_public_api", "clean_stock": True, "referer": _COVERR_REFERER},
    )


async def search_coverr_videos(
    query: str,
    limit: int = 8,
    allow_landscape: bool = True,
) -> tuple[list[UnifiedVideoItem], PlatformStatus]:
    """Search clean free stock videos from Coverr's public catalog (no API key required)."""
    clean_query = (query or "").strip()
    if not clean_query:
        return [], PlatformStatus(ok=True, count=0, mode="coverr_public_api")

    page_size = min(max(limit * 2, 16), 40)
    items: list[UnifiedVideoItem] = []
    seen_ids: set[str] = set()

    try:
        async with httpx.AsyncClient(
            timeout=18.0,
            follow_redirects=True,
            headers={"User-Agent": _DEFAULT_UA, "Referer": _COVERR_REFERER},
        ) as client:
            # 1) Prefer native vertical 9:16 videos first
            resp_vert = await client.get(
                "https://coverr.co/api/videos",
                params={"query": clean_query, "page_size": page_size, "filter": "is_vertical:true"},
            )
            if resp_vert.status_code == 200:
                data_vert = resp_vert.json()
                for hit in data_vert.get("hits") or []:
                    if not isinstance(hit, dict):
                        continue
                    item = _coverr_hit_to_item(hit, allow_landscape=False)
                    if item and item.id not in seen_ids:
                        seen_ids.add(item.id)
                        items.append(item)
            elif resp_vert.status_code == 429:
                return [], PlatformStatus(
                    ok=False,
                    count=0,
                    mode="coverr_public_api",
                    warning="Coverr tạm giới hạn tốc độ (429), vui lòng thử lại sau.",
                )

            # 2) Supplement with clean <=60s landscape clips if enabled and needed
            if allow_landscape and len(items) < limit:
                resp_all = await client.get(
                    "https://coverr.co/api/videos",
                    params={"query": clean_query, "page_size": page_size},
                )
                if resp_all.status_code == 200:
                    data_all = resp_all.json()
                    for hit in data_all.get("hits") or []:
                        if not isinstance(hit, dict):
                            continue
                        item = _coverr_hit_to_item(hit, allow_landscape=True)
                        if item and item.id not in seen_ids:
                            seen_ids.add(item.id)
                            items.append(item)
                            if len(items) >= limit:
                                break
                elif not items and resp_all.status_code >= 400:
                    resp_all.raise_for_status()
            elif not items and resp_vert.status_code >= 400:
                resp_vert.raise_for_status()
    except Exception as exc:
        return [], PlatformStatus(
            ok=False,
            count=0,
            mode="coverr_public_api",
            warning=f"Coverr lỗi: {exc}",
        )

    items.sort(key=lambda x: (0 if x.is_vertical else 1, -(x.views or 0)))
    selected = items[:limit]
    return selected, PlatformStatus(ok=True, count=len(selected), mode="coverr_public_api")


def resolve_coverr_stream(url: str, preview_url: Optional[str] = None) -> tuple[str, dict[str, str]]:
    """Resolve direct Coverr MP4 stream URL with required Referer header."""
    headers = {"Referer": _COVERR_REFERER, "User-Agent": _DEFAULT_UA}
    candidate = (preview_url or "").strip()
    if candidate.startswith("http") and ".mp4" in candidate.lower():
        return candidate, headers
    clean_url = (url or "").strip()
    if clean_url.startswith("http") and ".mp4" in clean_url.lower():
        return clean_url, headers

    # Try fetching Coverr detail API / page to locate MP4 URL
    try:
        with httpx.Client(timeout=15.0, follow_redirects=True, headers=headers) as client:
            resp = client.get(clean_url)
            if resp.status_code == 200:
                m = re.search(r"https://cdn\.coverr\.co/videos/[^\s\"'<>]+?\.mp4", resp.text)
                if m:
                    return m.group(0), headers
    except Exception:
        pass
    raise RuntimeError("Không tìm thấy luồng MP4 Coverr.")


def download_coverr_video(
    url: str,
    dest_dir: Path,
    preview_url: Optional[str] = None,
) -> Path:
    """Download a Coverr stock MP4 using the required Referer header."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    stream_url, headers = resolve_coverr_stream(url, preview_url=preview_url)
    out_path = dest_dir / "raw_coverr.mp4"
    try:
        return _download_http_stream(stream_url, out_path, referer=headers.get("Referer"))
    except Exception as exc:
        out_path.unlink(missing_ok=True)
        raise RuntimeError(f"Không tải được video Coverr: {exc}") from exc


def _extract_mixkit_vertical_ids(html: str) -> set[str]:
    vertical_ids: set[str] = set()
    for m in _MIXKIT_VERT_CLASS_RE.finditer(html):
        start = max(0, m.start() - 300)
        end = min(len(html), m.end() + 500)
        window = html[start:end]
        id_match = _MIXKIT_ITEM_ID_ATTR_RE.search(window)
        if id_match:
            vertical_ids.add(id_match.group(1))
    return vertical_ids


def _collect_video_objects(node: Any, out: list[dict[str, Any]]) -> None:
    if isinstance(node, dict):
        ntype = node.get("@type")
        if ntype == "VideoObject" or (isinstance(ntype, list) and "VideoObject" in ntype):
            out.append(node)
        for val in node.values():
            if isinstance(val, (dict, list)):
                _collect_video_objects(val, out)
    elif isinstance(node, list):
        for entry in node:
            if isinstance(entry, (dict, list)):
                _collect_video_objects(entry, out)


def _parse_mixkit_html(
    html: str,
    *,
    allow_landscape: bool,
) -> list[UnifiedVideoItem]:
    vertical_ids = _extract_mixkit_vertical_ids(html)
    video_objs: list[dict[str, Any]] = []
    for m in _JSON_LD_RE.finditer(html):
        raw_json = m.group(1).strip()
        if not raw_json:
            continue
        try:
            parsed = json.loads(raw_json)
        except Exception:
            continue
        _collect_video_objects(parsed, video_objs)

    items: list[UnifiedVideoItem] = []
    seen_ids: set[str] = set()
    for obj in video_objs:
        if obj.get("isAccessibleForFree") is False:
            continue
        content_url = str(obj.get("contentUrl") or "").strip()
        if not content_url.startswith("http") or ".mp4" not in content_url.lower():
            continue

        at_id = str(obj.get("@id") or "").strip()
        vid = ""
        m_url = _MIXKIT_ID_IN_URL_RE.search(content_url)
        if m_url:
            vid = m_url.group(1)
        elif at_id:
            m_at = _MIXKIT_ID_IN_ATID_RE.search(at_id)
            if m_at:
                vid = m_at.group(1)
        if not vid or vid in seen_ids:
            continue

        is_vert = vid in vertical_ids
        if not is_vert and not allow_landscape:
            continue

        seen_ids.add(vid)
        width, height = (720, 1280) if is_vert else (1280, 720)
        page_url = at_id.split("#", 1)[0] if at_id.startswith("http") else content_url
        title = str(obj.get("name") or f"Mixkit #{vid}").strip()[:240]
        thumb = str(obj.get("thumbnailUrl") or "").strip()
        upload_raw = str(obj.get("uploadDate") or "").strip()
        upload_date = upload_raw[:10] if len(upload_raw) >= 10 else upload_raw
        # Mixkit JSON-LD omits exact duration; default conservatively to 15.0s and verify with ffprobe on download.
        duration = 15.0

        items.append(
            UnifiedVideoItem(
                id=vid,
                platform="mixkit",
                title=title,
                url=page_url,
                preview_url=content_url,
                thumbnail=thumb,
                channel="Mixkit Free Stock",
                channel_url="https://mixkit.co/free-stock-video/",
                duration=duration,
                duration_formatted=format_duration(duration),
                width=width,
                height=height,
                aspect_ratio=round(height / width, 3),
                is_vertical=is_vert,
                will_auto_crop_9_16=not is_vert,
                upload_date=upload_date,
                raw_meta={"extractor": "mixkit_jsonld", "clean_stock": True, "referer": _MIXKIT_REFERER},
            )
        )

    items.sort(key=lambda x: (0 if x.is_vertical else 1))
    return items


async def search_mixkit_videos(
    query: str,
    limit: int = 8,
    allow_landscape: bool = True,
) -> tuple[list[UnifiedVideoItem], PlatformStatus]:
    """Search free watermark-free stock videos from Mixkit via JSON-LD catalog pages."""
    clean_query = (query or "").strip()
    if not clean_query:
        return [], PlatformStatus(ok=True, count=0, mode="mixkit_jsonld")

    slug = _slugify_ascii(clean_query)
    if not slug:
        return [], PlatformStatus(
            ok=False,
            count=0,
            mode="mixkit_jsonld",
            warning="Mixkit chỉ hỗ trợ từ khóa tiếng Anh không dấu (hãy bật tự dịch đa ngôn ngữ hoặc nhập từ khóa tiếng Anh).",
        )

    tokens = slug.split("-")
    candidate_slugs = [slug]
    if len(tokens) > 1:
        # Retry with last noun token first if multi-word (e.g. "fresh-vegetables" -> "vegetables"), then first token
        for tok in (tokens[-1], tokens[0]):
            if len(tok) >= 3 and tok not in candidate_slugs:
                candidate_slugs.append(tok)

    items: list[UnifiedVideoItem] = []
    last_status: Optional[int] = None
    try:
        async with httpx.AsyncClient(
            timeout=18.0,
            follow_redirects=True,
            headers={"User-Agent": _DEFAULT_UA, "Referer": _MIXKIT_REFERER},
        ) as client:
            for cand in candidate_slugs:
                url = f"https://mixkit.co/free-stock-video/discover/{cand}/"
                resp = await client.get(url)
                last_status = resp.status_code
                if resp.status_code == 200:
                    parsed = _parse_mixkit_html(resp.text, allow_landscape=allow_landscape)
                    if parsed:
                        items = parsed
                        break
    except Exception as exc:
        return [], PlatformStatus(
            ok=False,
            count=0,
            mode="mixkit_jsonld",
            warning=f"Mixkit lỗi: {exc}",
        )

    if not items and last_status and last_status >= 400 and last_status != 404:
        return [], PlatformStatus(
            ok=False,
            count=0,
            mode="mixkit_jsonld",
            warning=f"Mixkit trả lỗi HTTP {last_status}.",
        )

    selected = items[:limit]
    return selected, PlatformStatus(ok=True, count=len(selected), mode="mixkit_jsonld")


def download_mixkit_video(
    url: str,
    dest_dir: Path,
    preview_url: Optional[str] = None,
) -> Path:
    """Download a Mixkit direct MP4 stock video."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    target = (preview_url or url or "").strip()
    if not target.startswith("http"):
        raise RuntimeError("Thiếu link MP4 trực tiếp cho Mixkit.")
    out_path = dest_dir / "raw_mixkit.mp4"
    try:
        return _download_http_stream(target, out_path, referer=_MIXKIT_REFERER)
    except Exception as exc:
        out_path.unlink(missing_ok=True)
        raise RuntimeError(f"Không tải được video Mixkit: {exc}") from exc


async def search_peertube_videos(
    query: str,
    limit: int = 8,
    allow_landscape: bool = True,
) -> tuple[list[UnifiedVideoItem], PlatformStatus]:
    """Search decentralized open-video clips (<=60s) via SepiaSearch (PeerTube index, no key required)."""
    clean_query = (query or "").strip()
    if not clean_query:
        return [], PlatformStatus(ok=True, count=0, mode="peertube_sepiasearch")

    count = min(max(limit * 3, 24), 60)
    try:
        async with httpx.AsyncClient(
            timeout=18.0,
            follow_redirects=True,
            headers={"User-Agent": _DEFAULT_UA},
        ) as client:
            resp = await client.get(
                "https://sepiasearch.org/api/v1/search/videos",
                params={
                    "search": clean_query,
                    "durationMax": 60,
                    "nsfw": "false",
                    "isLive": "false",
                    "count": count,
                    "sort": "-match",
                },
            )
            if resp.status_code == 429:
                return [], PlatformStatus(
                    ok=False,
                    count=0,
                    mode="peertube_sepiasearch",
                    warning="PeerTube SepiaSearch tạm giới hạn tốc độ (429), vui lòng thử lại sau.",
                )
            resp.raise_for_status()
            payload = resp.json()
    except Exception as exc:
        return [], PlatformStatus(
            ok=False,
            count=0,
            mode="peertube_sepiasearch",
            warning=f"PeerTube SepiaSearch lỗi: {exc}",
        )

    items: list[UnifiedVideoItem] = []
    seen_ids: set[str] = set()
    for raw in payload.get("data") or []:
        if not isinstance(raw, dict):
            continue
        if raw.get("isLive") is True or raw.get("nsfw") is True:
            continue
        vid = str(raw.get("uuid") or "").strip()
        page_url = str(raw.get("url") or "").strip()
        if not vid or not page_url.startswith("http") or vid in seen_ids:
            continue

        try:
            duration = float(raw.get("duration") or 0.0)
        except (TypeError, ValueError):
            duration = 0.0
        if duration <= 0 or duration > 60.0:
            continue

        raw_ar = raw.get("aspectRatio")
        ar_val: Optional[float] = None
        if raw_ar is not None:
            try:
                cand_ar = float(raw_ar)
                if cand_ar > 0:
                    ar_val = cand_ar
            except (TypeError, ValueError):
                ar_val = None

        if ar_val is not None and 0 < ar_val < 1.0:
            width = max(2, int(round(1280 * ar_val)) // 2 * 2)
            height = 1280
            is_vert = True
        else:
            if not allow_landscape:
                continue
            width = 1280
            height = 720
            is_vert = False

        seen_ids.add(vid)
        account = raw.get("account") if isinstance(raw.get("account"), dict) else {}
        channel_obj = raw.get("channel") if isinstance(raw.get("channel"), dict) else {}
        host = str(account.get("host") or urlparse(page_url).netloc or "").strip()
        channel_name = str(
            channel_obj.get("displayName")
            or account.get("displayName")
            or host
            or "PeerTube"
        ).strip()
        channel_url = str(channel_obj.get("url") or account.get("url") or "").strip()
        thumb = str(raw.get("thumbnailUrl") or "").strip()
        views = raw.get("views")
        try:
            views_int = int(views) if views is not None else None
        except (TypeError, ValueError):
            views_int = None
        published_raw = str(raw.get("publishedAt") or "").strip()
        upload_date = published_raw[:10] if len(published_raw) >= 10 else published_raw

        items.append(
            UnifiedVideoItem(
                id=vid,
                platform="peertube",
                title=str(raw.get("name") or f"PeerTube #{vid[:8]}").strip()[:240],
                url=page_url,
                preview_url=None,
                thumbnail=thumb,
                channel=channel_name,
                channel_url=channel_url,
                duration=round(duration, 2),
                duration_formatted=format_duration(duration),
                width=width,
                height=height,
                aspect_ratio=round(height / width, 3) if width > 0 else None,
                is_vertical=is_vert,
                will_auto_crop_9_16=not is_vert,
                views=views_int,
                views_formatted=format_views(views_int) if views_int is not None else "",
                upload_date=upload_date,
                raw_meta={
                    "extractor": "peertube_sepiasearch",
                    "host": host,
                    "uuid": vid,
                },
            )
        )

    items.sort(key=lambda x: (0 if x.is_vertical else 1, -(x.views or 0)))
    selected = items[:limit]
    return selected, PlatformStatus(ok=True, count=len(selected), mode="peertube_sepiasearch")


def _extract_peertube_host_and_id(url: str) -> tuple[Optional[str], Optional[str]]:
    parsed = urlparse((url or "").strip())
    host = parsed.netloc.strip()
    if not host:
        return None, None
    m = _PEERTUBE_UUID_PATH_RE.search(parsed.path or "")
    if not m:
        return host, None
    return host, m.group(1)


def _pick_peertube_mp4_from_api(video_json: dict[str, Any]) -> Optional[str]:
    candidates: list[tuple[int, str]] = []
    sources: list[dict[str, Any]] = []
    raw_files = video_json.get("files")
    if isinstance(raw_files, list):
        sources.extend(f for f in raw_files if isinstance(f, dict))
    for pl in video_json.get("streamingPlaylists") or []:
        if isinstance(pl, dict) and isinstance(pl.get("files"), list):
            sources.extend(f for f in pl["files"] if isinstance(f, dict))

    for f in sources:
        dl = str(f.get("fileDownloadUrl") or f.get("fileUrl") or "").strip()
        if not dl.startswith("http"):
            continue
        res_obj = f.get("resolution") if isinstance(f.get("resolution"), dict) else {}
        try:
            res_id = int(res_obj.get("id") or 0)
        except (TypeError, ValueError):
            res_id = 0
        if res_id <= 1080:
            candidates.append((res_id, dl))
        else:
            candidates.append((res_id - 10000, dl))

    if not candidates:
        return None
    candidates.sort(key=lambda pair: pair[0], reverse=True)
    return candidates[0][1]


def _resolve_peertube_via_ydl(url: str) -> tuple[str, dict[str, str]]:
    opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "nocheckcertificate": True,
        "socket_timeout": 20,
        "http_headers": {"User-Agent": _DEFAULT_UA},
    }
    ffmpeg_path = resolve_ffmpeg_path()
    if ffmpeg_path:
        opts["ffmpeg_location"] = ffmpeg_path
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)
    if not info:
        raise RuntimeError("Không trích xuất được video PeerTube qua yt-dlp.")
    stream_url = info.get("url")
    if not isinstance(stream_url, str) or not stream_url.startswith("http"):
        for fmt in reversed(info.get("formats") or []):
            f_url = fmt.get("url")
            if isinstance(f_url, str) and f_url.startswith("http"):
                stream_url = f_url
                break
    if not stream_url:
        raise RuntimeError("Không tìm thấy luồng phát PeerTube.")
    headers = {str(k): str(v) for k, v in (info.get("http_headers") or {}).items()}
    return stream_url, headers


def resolve_peertube_stream(url: str) -> tuple[str, dict[str, str]]:
    """Resolve a PeerTube video stream via instance REST API with yt-dlp fallback."""
    host, vid = _extract_peertube_host_and_id(url)
    if host and vid:
        api_url = f"https://{host}/api/v1/videos/{vid}"
        try:
            with httpx.Client(timeout=15.0, follow_redirects=True, headers={"User-Agent": _DEFAULT_UA}) as client:
                resp = client.get(api_url)
                if resp.status_code == 200:
                    mp4_url = _pick_peertube_mp4_from_api(resp.json())
                    if mp4_url:
                        return mp4_url, {"User-Agent": _DEFAULT_UA, "Referer": f"https://{host}/"}
        except Exception:
            pass
    return _resolve_peertube_via_ydl(url)


def download_peertube_video(
    url: str,
    dest_dir: Path,
    preview_url: Optional[str] = None,
) -> Path:
    """Download a PeerTube video via instance REST API MP4 first, falling back to yt-dlp."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    out_path = dest_dir / "raw_peertube.mp4"

    # 1) Try explicit preview_url or instance REST API direct MP4
    candidates: list[tuple[str, Optional[str]]] = []
    if preview_url and preview_url.strip().startswith("http"):
        candidates.append((preview_url.strip(), None))

    host, vid = _extract_peertube_host_and_id(url)
    if host and vid:
        try:
            with httpx.Client(timeout=15.0, follow_redirects=True, headers={"User-Agent": _DEFAULT_UA}) as client:
                resp = client.get(f"https://{host}/api/v1/videos/{vid}")
                if resp.status_code == 200:
                    mp4_url = _pick_peertube_mp4_from_api(resp.json())
                    if mp4_url:
                        candidates.append((mp4_url, f"https://{host}/"))
        except Exception:
            pass

    for cand_url, ref in candidates:
        try:
            return _download_http_stream(cand_url, out_path, referer=ref)
        except Exception:
            out_path.unlink(missing_ok=True)
            continue

    # 2) Fallback: yt-dlp native PeerTube extractor
    opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "nocheckcertificate": True,
        "socket_timeout": 25,
        "outtmpl": str(dest_dir / "raw_peertube_%(id)s.%(ext)s"),
        "format": "bestvideo[ext=mp4][height<=1920]+bestaudio[ext=m4a]/best[ext=mp4]/best",
        "merge_output_format": "mp4",
        "retries": 2,
        "http_headers": {"User-Agent": _DEFAULT_UA},
    }
    ffmpeg_path = resolve_ffmpeg_path()
    if ffmpeg_path:
        opts["ffmpeg_location"] = ffmpeg_path
    node_path = shutil.which("node")
    if node_path:
        opts["js_runtimes"] = {"node": {"path": node_path}}

    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=True)
            if info:
                prepared = Path(ydl.prepare_filename(info))
                mp4_cand = prepared.with_suffix(".mp4")
                if mp4_cand.exists():
                    return mp4_cand
                if prepared.exists():
                    return prepared
    except Exception as exc:
        raise RuntimeError(f"Không tải được video PeerTube: {exc}") from exc

    raise RuntimeError("Không tải được video PeerTube từ instance API lẫn yt-dlp.")
