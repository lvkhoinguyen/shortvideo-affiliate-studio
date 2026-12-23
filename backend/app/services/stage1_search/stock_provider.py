from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

import httpx

from app.config import settings
from app.models.search import PlatformStatus, UnifiedVideoItem
from app.services.stage1_search.filters import format_duration, format_views

_DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def _pick_pexels_file(
    files: list[dict[str, Any]],
    *,
    allow_landscape: bool = False,
) -> Optional[dict[str, Any]]:
    vertical: list[dict[str, Any]] = []
    landscape: list[dict[str, Any]] = []
    for f in files:
        link = f.get("link")
        if not isinstance(link, str) or not link.startswith("http"):
            continue
        ftype = str(f.get("file_type") or "").lower()
        if ftype and "mp4" not in ftype:
            continue
        w = int(f.get("width") or 0)
        h = int(f.get("height") or 0)
        if w <= 0 or h <= 0:
            continue
        if h > w:
            vertical.append(f)
        elif allow_landscape:
            landscape.append(f)

    candidates = vertical or landscape
    if not candidates:
        return None
    under_1920 = [c for c in candidates if int(c.get("height") or 0) <= 1920]
    pool = under_1920 or candidates
    return max(pool, key=lambda c: int(c.get("height") or 0))


def _parse_pexels_items(
    raw_videos: list[Any],
    clean_query: str,
    *,
    allow_landscape: bool,
    seen_ids: set[str],
    limit: int,
    existing_count: int = 0,
) -> list[UnifiedVideoItem]:
    items: list[UnifiedVideoItem] = []
    for raw in raw_videos:
        if not isinstance(raw, dict):
            continue
        vid = str(raw.get("id") or "")
        if not vid or vid in seen_ids:
            continue
        duration = float(raw.get("duration") or 0.0)
        if duration <= 0 or duration > 60.0:
            continue
        chosen = _pick_pexels_file(raw.get("video_files") or [], allow_landscape=allow_landscape)
        if chosen is None:
            continue
        width = int(chosen.get("width") or 0)
        height = int(chosen.get("height") or 0)
        if width <= 0 or height <= 0:
            continue
        seen_ids.add(vid)
        is_vert = height > width
        user = raw.get("user") or {}
        stream_url = str(chosen["link"])
        items.append(
            UnifiedVideoItem(
                id=vid,
                platform="pexels",
                title=f"Pexels #{vid} · {clean_query}",
                url=str(raw.get("url") or stream_url),
                preview_url=stream_url,
                thumbnail=str(raw.get("image") or ""),
                channel=str(user.get("name") or "Pexels Creator"),
                channel_url=str(user.get("url") or ""),
                duration=round(duration, 2),
                duration_formatted=format_duration(duration),
                width=width,
                height=height,
                aspect_ratio=round(height / width, 3),
                is_vertical=is_vert,
                will_auto_crop_9_16=not is_vert,
                raw_meta={"extractor": "pexels_api", "clean_stock": True},
            )
        )
        if existing_count + len(items) >= limit:
            break
    return items


async def search_pexels_videos(
    query: str,
    limit: int = 8,
    allow_landscape: bool = False,
) -> tuple[list[UnifiedVideoItem], PlatformStatus]:
    """Search clean vertical (<=60s) stock videos from Pexels official API."""
    api_key = settings.pexels_api_key.strip()
    if not api_key:
        return [], PlatformStatus(
            ok=False,
            count=0,
            mode="api_key_required",
            warning="Chưa cấu hình PEXELS_API_KEY trong Cài đặt API (đăng ký miễn phí tại pexels.com/api).",
        )

    clean_query = query.strip()
    if not clean_query:
        return [], PlatformStatus(ok=True, count=0, mode="pexels_api")

    per_page = min(max(limit * 2, 15), 80)
    seen_ids: set[str] = set()
    items: list[UnifiedVideoItem] = []
    try:
        async with httpx.AsyncClient(timeout=18.0, follow_redirects=True) as client:
            resp = await client.get(
                "https://api.pexels.com/videos/search",
                params={"query": clean_query, "orientation": "portrait", "per_page": per_page, "size": "medium"},
                headers={"Authorization": api_key, "User-Agent": _DEFAULT_UA},
            )
            if resp.status_code in (401, 403):
                return [], PlatformStatus(
                    ok=False,
                    count=0,
                    mode="pexels_api",
                    warning="PEXELS_API_KEY không hợp lệ hoặc hết quyền truy cập.",
                )
            if resp.status_code == 429:
                return [], PlatformStatus(
                    ok=False,
                    count=0,
                    mode="pexels_api",
                    warning="Pexels API tạm chạm giới hạn request (429), vui lòng thử lại sau.",
                )
            resp.raise_for_status()
            data = resp.json()
            items.extend(
                _parse_pexels_items(
                    data.get("videos") or [],
                    clean_query,
                    allow_landscape=False,
                    seen_ids=seen_ids,
                    limit=limit,
                )
            )

            if allow_landscape and len(items) < limit:
                resp_all = await client.get(
                    "https://api.pexels.com/videos/search",
                    params={"query": clean_query, "per_page": per_page, "size": "medium"},
                    headers={"Authorization": api_key, "User-Agent": _DEFAULT_UA},
                )
                if resp_all.status_code == 200:
                    data_all = resp_all.json()
                    items.extend(
                        _parse_pexels_items(
                            data_all.get("videos") or [],
                            clean_query,
                            allow_landscape=True,
                            seen_ids=seen_ids,
                            limit=limit,
                            existing_count=len(items),
                        )
                    )
    except Exception as exc:
        return [], PlatformStatus(ok=False, count=0, mode="pexels_api", warning=f"Pexels API lỗi: {exc}")

    items.sort(key=lambda x: (0 if x.is_vertical else 1))
    return items[:limit], PlatformStatus(ok=True, count=len(items[:limit]), mode="pexels_api")


def _pick_pixabay_file(
    videos_obj: dict[str, Any],
    *,
    allow_landscape: bool = False,
) -> Optional[dict[str, Any]]:
    vertical: list[dict[str, Any]] = []
    landscape: list[dict[str, Any]] = []
    for key in ("large", "medium", "small", "tiny"):
        entry = videos_obj.get(key)
        if not isinstance(entry, dict):
            continue
        url = entry.get("url")
        if not isinstance(url, str) or not url.startswith("http"):
            continue
        w = int(entry.get("width") or 0)
        h = int(entry.get("height") or 0)
        if w <= 0 or h <= 0:
            continue
        if h > w:
            vertical.append(entry)
        elif allow_landscape:
            landscape.append(entry)

    candidates = vertical or landscape
    if not candidates:
        return None
    under_1920 = [c for c in candidates if int(c.get("height") or 0) <= 1920]
    pool = under_1920 or candidates
    return max(pool, key=lambda c: int(c.get("height") or 0))


async def search_pixabay_videos(
    query: str,
    limit: int = 8,
    allow_landscape: bool = False,
) -> tuple[list[UnifiedVideoItem], PlatformStatus]:
    """Search clean vertical (<=60s) stock videos from Pixabay official API."""
    api_key = settings.pixabay_api_key.strip()
    if not api_key:
        return [], PlatformStatus(
            ok=False,
            count=0,
            mode="api_key_required",
            warning="Chưa cấu hình PIXABAY_API_KEY trong Cài đặt API (đăng ký miễn phí tại pixabay.com/api/docs/).",
        )

    clean_query = query.strip()
    if not clean_query:
        return [], PlatformStatus(ok=True, count=0, mode="pixabay_api")

    per_page = min(max(limit * 4, 30), 200)
    try:
        async with httpx.AsyncClient(timeout=18.0, follow_redirects=True) as client:
            resp = await client.get(
                "https://pixabay.com/api/videos/",
                params={"key": api_key, "q": clean_query, "per_page": per_page, "safesearch": "true"},
                headers={"User-Agent": _DEFAULT_UA},
            )
            if resp.status_code in (400, 401, 403) and "invalid" in resp.text.lower():
                return [], PlatformStatus(
                    ok=False,
                    count=0,
                    mode="pixabay_api",
                    warning="PIXABAY_API_KEY không hợp lệ hoặc bị từ chối.",
                )
            if resp.status_code == 429:
                return [], PlatformStatus(
                    ok=False,
                    count=0,
                    mode="pixabay_api",
                    warning="Pixabay API tạm chạm giới hạn request (429), vui lòng thử lại sau.",
                )
            resp.raise_for_status()
            data = resp.json()
    except Exception as exc:
        return [], PlatformStatus(ok=False, count=0, mode="pixabay_api", warning=f"Pixabay API lỗi: {exc}")

    items: list[UnifiedVideoItem] = []
    for raw in data.get("hits") or []:
        if not isinstance(raw, dict):
            continue
        duration = float(raw.get("duration") or 0.0)
        if duration <= 0 or duration > 60.0:
            continue
        chosen = _pick_pixabay_file(raw.get("videos") or {}, allow_landscape=allow_landscape)
        if chosen is None:
            continue
        width = int(chosen.get("width") or 0)
        height = int(chosen.get("height") or 0)
        vid = str(raw.get("id") or "")
        if not vid or width <= 0 or height <= 0:
            continue
        is_vert = height > width
        stream_url = str(chosen["url"])
        views = raw.get("views")
        tags = str(raw.get("tags") or clean_query).strip()
        items.append(
            UnifiedVideoItem(
                id=vid,
                platform="pixabay",
                title=f"{tags[:120]} · Pixabay #{vid}",
                url=str(raw.get("pageURL") or stream_url),
                preview_url=stream_url,
                thumbnail=str(chosen.get("thumbnail") or ""),
                channel=str(raw.get("user") or "Pixabay Creator"),
                channel_url="",
                duration=round(duration, 2),
                duration_formatted=format_duration(duration),
                width=width,
                height=height,
                aspect_ratio=round(height / width, 3),
                is_vertical=is_vert,
                will_auto_crop_9_16=not is_vert,
                views=int(views) if views is not None else None,
                views_formatted=format_views(int(views)) if views is not None else "",
                raw_meta={"extractor": "pixabay_api", "clean_stock": True},
            )
        )

    items.sort(key=lambda x: (0 if x.is_vertical else 1))
    selected = items[:limit]
    return selected, PlatformStatus(ok=True, count=len(selected), mode="pixabay_api")


def download_stock_video(url: str, dest_dir: Path, prefix: str = "stock") -> Path:
    """Download a direct MP4 stream from Pexels or Pixabay."""
    clean_url = (url or "").strip()
    if not clean_url.startswith("http"):
        raise RuntimeError(f"Thiếu link MP4 trực tiếp cho {prefix}.")

    dest_dir.mkdir(parents=True, exist_ok=True)
    out_path = dest_dir / f"raw_{prefix}.mp4"
    try:
        with httpx.Client(timeout=60.0, follow_redirects=True, headers={"User-Agent": _DEFAULT_UA}) as client:
            with client.stream("GET", clean_url) as resp:
                resp.raise_for_status()
                ctype = (resp.headers.get("content-type") or "").lower()
                if "text/html" in ctype:
                    raise RuntimeError("Upstream trả về HTML thay vì video MP4.")
                with out_path.open("wb") as f:
                    for chunk in resp.iter_bytes(chunk_size=1024 * 128):
                        f.write(chunk)
        if out_path.exists() and out_path.stat().st_size > 4096:
            return out_path
    except Exception as exc:
        out_path.unlink(missing_ok=True)
        raise RuntimeError(f"Không tải được video {prefix}: {exc}") from exc

    out_path.unlink(missing_ok=True)
    raise RuntimeError(f"File video {prefix} tải về rỗng hoặc bị lỗi.")
