from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any, Optional
from urllib.parse import quote

import httpx
import yt_dlp

from app.config import resolve_ffmpeg_path, settings
from app.models.search import PlatformStatus, UnifiedVideoItem
from app.services.stage1_search.filters import format_duration

_FB_ADS_URL_RE = re.compile(
    r"https?://(?:www\.|m\.)?facebook\.com/ads/library/?[^\s]*",
    re.IGNORECASE,
)


def extract_fb_ads_url(text: str) -> Optional[str]:
    """Extract a direct Facebook Ads Library URL from user input."""
    if not text:
        return None
    m = _FB_ADS_URL_RE.search(text.strip())
    return m.group(0) if m else None


def build_fb_ads_library_url(
    query: str,
    country: str = "VN",
    ad_type: str = "all",
    sort_by: str = "relevance",
) -> str:
    """Build a Facebook Ads Library search URL or preserve a pasted direct Ads Library URL."""
    direct = extract_fb_ads_url(query)
    if direct:
        return direct

    clean_query = query.strip()
    clean_country = (country or "VN").strip().upper()
    clean_ad_type = ad_type if ad_type in ("all", "political_and_issue_ads") else "all"
    url = (
        "https://www.facebook.com/ads/library/"
        f"?active_status=active&ad_type={clean_ad_type}&country={quote(clean_country)}"
        "&media_type=video"
    )
    if clean_query:
        url += f"&q={quote(clean_query)}"
    if sort_by == "total_impressions":
        url += "&sort_data[mode]=total_impressions&sort_data[direction]=desc"
    return url


class MetaAdLibraryClient:
    """Official Meta Ad Library Graph API client."""

    GRAPH_URL = "https://graph.facebook.com/v21.0/ads_archive"

    def __init__(self, access_token: str) -> None:
        self.access_token = access_token

    async def search_ads(
        self,
        query: str,
        country: str = "VN",
        limit: int = 8,
        ad_type: str = "all",
    ) -> list[dict[str, Any]]:
        api_ad_type = "POLITICAL_AND_ISSUE_ADS" if ad_type == "political_and_issue_ads" else "ALL"
        page_limit = min(max(limit, 1), 50)
        params: dict[str, str] = {
            "access_token": self.access_token,
            "ad_reached_countries": f'["{country.upper()}"]',
            "ad_active_status": "ACTIVE",
            "ad_type": api_ad_type,
            "media_type": "VIDEO",
            "fields": "id,page_name,ad_snapshot_url,ad_creative_bodies,ad_delivery_start_time",
            "limit": str(page_limit),
        }
        if query.strip():
            params["search_terms"] = query.strip()

        results: list[dict[str, Any]] = []
        next_url: Optional[str] = self.GRAPH_URL
        next_params: Optional[dict[str, str]] = params

        async with httpx.AsyncClient(timeout=20.0) as client:
            for _ in range(4):
                if not next_url:
                    break
                resp = await client.get(next_url, params=next_params)
                resp.raise_for_status()
                payload = resp.json()
                batch = list(payload.get("data") or [])
                results.extend(batch)
                if len(results) >= limit:
                    break
                next_url = ((payload.get("paging") or {}).get("next")) or None
                next_params = None

        return results[:limit]


def _extract_fb_video_nodes(
    payload: Any,
    context: Optional[dict[str, Any]] = None,
) -> list[dict[str, Any]]:
    """Walk GraphQL JSON payloads while carrying ancestor ad metadata down to video nodes."""
    nodes: list[dict[str, Any]] = []
    ctx = dict(context or {})

    if isinstance(payload, dict):
        if payload.get("page_name") or payload.get("pageName"):
            ctx["page_name"] = str(payload.get("page_name") or payload.get("pageName"))
        if payload.get("ad_archive_id") or payload.get("adArchiveID"):
            ctx["ad_archive_id"] = str(payload.get("ad_archive_id") or payload.get("adArchiveID"))
        if payload.get("title"):
            ctx["title"] = str(payload.get("title"))
        body = payload.get("body")
        if isinstance(body, dict) and body.get("text"):
            ctx["body_text"] = str(body["text"])
        elif isinstance(payload.get("ad_creative_body"), str):
            ctx["body_text"] = str(payload["ad_creative_body"])
        if payload.get("start_date"):
            ctx["start_date"] = str(payload["start_date"])

        if any(k in payload for k in ("video_hd_url", "video_sd_url")) and (
            payload.get("video_hd_url") or payload.get("video_sd_url")
        ):
            merged = dict(ctx)
            merged.update(payload)
            nodes.append(merged)

        for val in payload.values():
            if isinstance(val, (dict, list)):
                nodes.extend(_extract_fb_video_nodes(val, ctx))
    elif isinstance(payload, list):
        for entry in payload:
            if isinstance(entry, (dict, list)):
                nodes.extend(_extract_fb_video_nodes(entry, ctx))
    return nodes


def _accept_fb_dimensions(w: int, h: int, d: float, *, allow_landscape: bool) -> bool:
    if d <= 0 or d > 60 or w <= 0 or h <= 0:
        return False
    if h > w:
        return True
    return allow_landscape


def _make_fb_video_item(
    *,
    ad_id: str,
    title: str,
    url: str,
    preview_url: str,
    thumbnail: str,
    channel: str,
    duration: float,
    width: int,
    height: int,
    extractor: str,
    upload_date: str = "",
) -> UnifiedVideoItem:
    is_vertical = height > width
    return UnifiedVideoItem(
        id=f"fbad_{ad_id}",
        platform="facebook_ads",
        title=title,
        url=url,
        preview_url=preview_url,
        thumbnail=thumbnail,
        channel=channel,
        duration=round(duration, 2),
        duration_formatted=format_duration(duration),
        width=width,
        height=height,
        aspect_ratio=round(height / width, 3),
        is_vertical=is_vertical,
        will_auto_crop_9_16=not is_vertical,
        upload_date=upload_date,
        raw_meta={"extractor": extractor},
    )


async def _probe_video_metadata_in_page(page: Any, urls: list[str]) -> dict[str, dict[str, float]]:
    """Probe width, height, duration for direct MP4 URLs inside Chromium via detached <video preload='metadata'>."""
    if not urls:
        return {}
    try:
        result = await page.evaluate(
            """async (videoUrls) => {
                const probeOne = (u) => new Promise((resolve) => {
                    const v = document.createElement('video');
                    v.preload = 'metadata';
                    v.muted = true;
                    let settled = false;
                    const finish = (data) => {
                        if (settled) return;
                        settled = true;
                        v.removeAttribute('src');
                        v.load();
                        resolve(data);
                    };
                    const timer = setTimeout(() => finish(null), 3500);
                    v.onloadedmetadata = () => {
                        clearTimeout(timer);
                        finish({
                            w: v.videoWidth || 0,
                            h: v.videoHeight || 0,
                            d: Number.isFinite(v.duration) ? v.duration : 0
                        });
                    };
                    v.onerror = () => {
                        clearTimeout(timer);
                        finish(null);
                    };
                    v.src = u;
                });
                const out = {};
                const batchSize = 6;
                for (let i = 0; i < videoUrls.length; i += batchSize) {
                    const slice = videoUrls.slice(i, i + batchSize);
                    const res = await Promise.all(slice.map(probeOne));
                    slice.forEach((u, idx) => {
                        if (res[idx]) out[u] = res[idx];
                    });
                }
                return out;
            }""",
            urls[:24],
        )
        return dict(result or {})
    except Exception:
        return {}


async def _playwright_scrape_fb_ads(
    query: str,
    country: str,
    limit: int,
    *,
    allow_landscape: bool = False,
    ad_type: str = "all",
    sort_by: str = "relevance",
) -> tuple[list[UnifiedVideoItem], Optional[str]]:
    """Headless Playwright fallback & direct Ads Library URL scraper with multi-scroll collection."""
    from playwright.async_api import async_playwright

    items: list[UnifiedVideoItem] = []
    seen_srcs: set[str] = set()
    graphql_nodes: list[dict[str, Any]] = []
    dom_candidates: list[dict[str, Any]] = []
    warning: Optional[str] = None

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        context = await browser.new_context(
            viewport={"width": 1366, "height": 900},
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            ),
        )
        page = await context.new_page()

        async def on_response(resp: Any) -> None:
            try:
                if "graphql" in resp.url and resp.status == 200:
                    text = await resp.text()
                    for line in text.splitlines():
                        line = line.strip()
                        if not line.startswith("{"):
                            continue
                        try:
                            data = json.loads(line)
                            graphql_nodes.extend(_extract_fb_video_nodes(data))
                        except Exception:
                            continue
            except Exception:
                return

        page.on("response", on_response)
        target_url = build_fb_ads_library_url(
            query,
            country=country,
            ad_type=ad_type,
            sort_by=sort_by,
        )
        await page.goto(target_url, wait_until="domcontentloaded", timeout=30000)
        await page.wait_for_timeout(4000)

        html_lower = (await page.content()).lower()
        if any(k in html_lower for k in ("captcha", "security check", "you must log in")):
            warning = (
                "Facebook Ads Library yêu cầu đăng nhập hoặc xác minh bảo mật. "
                "Vui lòng cấu hình META_AD_ACCESS_TOKEN trong .env hoặc thử lại sau."
            )
        else:
            max_scrolls = min(18, max(4, limit // 2 + 2))
            seen_dom_srcs: set[str] = set()
            stagnant_scrolls = 0

            for _ in range(max_scrolls):
                prev_total = len(seen_dom_srcs) + len(graphql_nodes)
                batch_dom: list[dict[str, Any]] = await page.evaluate(
                    """() => {
                        const out = [];
                        const vids = document.querySelectorAll('video');
                        vids.forEach((v, idx) => {
                            if (v.preload !== 'metadata' && v.preload !== 'auto') {
                                v.preload = 'metadata';
                            }
                            const src = v.currentSrc || v.src || (v.querySelector('source')?.src) || '';
                            const w = v.videoWidth || 0;
                            const h = v.videoHeight || 0;
                            const d = Number.isFinite(v.duration) ? v.duration : 0;
                            const poster = v.poster || '';
                            const card = v.closest('[role="article"]') || v.parentElement?.parentElement?.parentElement;
                            const text = card ? (card.innerText || '').slice(0, 260) : '';
                            out.push({ idx, src, w, h, d, poster, text });
                        });
                        return out;
                    }"""
                )
                for v in batch_dom:
                    src = str(v.get("src") or "")
                    if src.startswith("http") and src not in seen_dom_srcs:
                        seen_dom_srcs.add(src)
                        dom_candidates.append(v)

                new_total = len(seen_dom_srcs) + len(graphql_nodes)
                if new_total >= limit * 2:
                    break
                if new_total == prev_total:
                    stagnant_scrolls += 1
                    if stagnant_scrolls >= 3:
                        break
                else:
                    stagnant_scrolls = 0

                await page.evaluate("window.scrollBy(0, 1400)")
                await page.wait_for_timeout(1500)

            for v in dom_candidates:
                src = str(v.get("src") or "")
                if not src or not src.startswith("http") or src in seen_srcs:
                    continue
                w = int(v.get("w") or 0)
                h = int(v.get("h") or 0)
                d = float(v.get("d") or 0)
                if not _accept_fb_dimensions(w, h, d, allow_landscape=allow_landscape):
                    continue
                seen_srcs.add(src)
                ad_id = hashlib.md5(src.encode("utf-8")).hexdigest()[:12]
                raw_text = [line.strip() for line in str(v.get("text") or "").splitlines() if line.strip()]
                channel = raw_text[0][:50] if raw_text else "Facebook Advertiser"
                title = (raw_text[1] if len(raw_text) > 1 else (raw_text[0] if raw_text else f"FB Ad Video {ad_id}"))[:100]
                items.append(
                    _make_fb_video_item(
                        ad_id=ad_id,
                        title=title,
                        url=src,
                        preview_url=src,
                        thumbnail=str(v.get("poster") or ""),
                        channel=channel,
                        duration=d,
                        width=w,
                        height=h,
                        extractor="fb_ads_playwright_dom",
                    )
                )

            # Augment from intercepted GraphQL nodes
            if len(items) < limit and graphql_nodes:
                urls_needing_probe: list[str] = []
                for node in graphql_nodes:
                    src = node.get("video_hd_url") or node.get("video_sd_url") or ""
                    if not src or src in seen_srcs:
                        continue
                    w = int(node.get("original_width") or node.get("width") or 0)
                    h = int(node.get("original_height") or node.get("height") or 0)
                    d = float(node.get("video_duration") or node.get("duration") or 0)
                    if d > 1000:
                        d = d / 1000.0
                    if w <= 0 or h <= 0 or d <= 0:
                        urls_needing_probe.append(src)

                probed_meta = await _probe_video_metadata_in_page(page, list(dict.fromkeys(urls_needing_probe)))

                for node in graphql_nodes:
                    src = node.get("video_hd_url") or node.get("video_sd_url") or ""
                    if not src or src in seen_srcs:
                        continue
                    w = int(node.get("original_width") or node.get("width") or 0)
                    h = int(node.get("original_height") or node.get("height") or 0)
                    d = float(node.get("video_duration") or node.get("duration") or 0)
                    if d > 1000:
                        d = d / 1000.0
                    if (w <= 0 or h <= 0 or d <= 0) and src in probed_meta:
                        pm = probed_meta[src]
                        w = int(pm.get("w") or w)
                        h = int(pm.get("h") or h)
                        d = float(pm.get("d") or d)
                    if not _accept_fb_dimensions(w, h, d, allow_landscape=allow_landscape):
                        continue
                    seen_srcs.add(src)
                    ad_id = str(
                        node.get("ad_archive_id")
                        or node.get("video_id")
                        or hashlib.md5(src.encode("utf-8")).hexdigest()[:12]
                    )
                    raw_title = node.get("title") or node.get("body_text") or f"FB Ad {ad_id}"
                    items.append(
                        _make_fb_video_item(
                            ad_id=ad_id,
                            title=str(raw_title).strip()[:100],
                            url=src,
                            preview_url=src,
                            thumbnail=str(node.get("video_preview_image_url") or ""),
                            channel=str(node.get("page_name") or "Facebook Advertiser")[:60],
                            duration=d,
                            width=w,
                            height=h,
                            extractor="fb_ads_playwright_graphql",
                            upload_date=str(node.get("start_date") or "")[:10],
                        )
                    )

        await browser.close()

    items.sort(key=lambda it: (0 if it.is_vertical else 1))
    return items[:limit], warning


async def search_facebook_ads(
    query: str,
    limit: int = 8,
    country: Optional[str] = None,
    *,
    allow_landscape: bool = False,
    ad_type: str = "all",
    sort_by: str = "relevance",
) -> tuple[list[UnifiedVideoItem], PlatformStatus]:
    """Search Facebook Ads Library using official API when token exists, else Playwright fallback."""
    clean_query = query.strip()
    target_country = (country or settings.meta_ad_country or "VN").upper()
    direct_fb_url = extract_fb_ads_url(clean_query)

    if not clean_query and ad_type != "political_and_issue_ads":
        return [], PlatformStatus(ok=True, count=0, mode="api" if settings.meta_ad_access_token else "playwright_fallback")

    if direct_fb_url:
        try:
            items, warn = await _playwright_scrape_fb_ads(
                direct_fb_url,
                target_country,
                limit,
                allow_landscape=allow_landscape,
                ad_type=ad_type,
                sort_by=sort_by,
            )
            return items, PlatformStatus(
                ok=warn is None,
                count=len(items),
                mode="playwright_url",
                warning=warn,
            )
        except Exception as exc:
            return [], PlatformStatus(
                ok=False,
                count=0,
                mode="playwright_url",
                warning=f"Lỗi đọc link FB Ads Library: {exc}",
            )

    if settings.meta_ad_access_token:
        try:
            client = MetaAdLibraryClient(settings.meta_ad_access_token)
            ads = await client.search_ads(
                clean_query,
                country=target_country,
                limit=max(limit * 2, 16),
                ad_type=ad_type,
            )
            if ads:
                from playwright.async_api import async_playwright

                items: list[UnifiedVideoItem] = []
                async with async_playwright() as p:
                    browser = await p.chromium.launch(headless=True)
                    page = await browser.new_page()
                    for ad in ads:
                        snap_url = ad.get("ad_snapshot_url")
                        if not snap_url:
                            continue
                        try:
                            await page.goto(snap_url, wait_until="domcontentloaded", timeout=15000)
                            await page.wait_for_timeout(1500)
                            vinfo = await page.evaluate(
                                """() => {
                                    const v = document.querySelector('video');
                                    if (!v) return null;
                                    return {
                                        src: v.currentSrc || v.src || '',
                                        w: v.videoWidth || 0,
                                        h: v.videoHeight || 0,
                                        d: Number.isFinite(v.duration) ? v.duration : 0,
                                        poster: v.poster || ''
                                    };
                                }"""
                            )
                            if not vinfo or not vinfo.get("src"):
                                continue
                            w, h, d = int(vinfo["w"]), int(vinfo["h"]), float(vinfo["d"])
                            if not _accept_fb_dimensions(w, h, d, allow_landscape=allow_landscape):
                                continue
                            bodies = ad.get("ad_creative_bodies") or []
                            title = (bodies[0][:100] if bodies else None) or f"FB Ad {ad.get('id')}"
                            items.append(
                                _make_fb_video_item(
                                    ad_id=str(ad.get("id")),
                                    title=title,
                                    url=snap_url,
                                    preview_url=vinfo["src"],
                                    thumbnail=vinfo.get("poster") or "",
                                    channel=ad.get("page_name") or "Facebook Advertiser",
                                    duration=d,
                                    width=w,
                                    height=h,
                                    extractor="meta_ad_library_api",
                                    upload_date=str(ad.get("ad_delivery_start_time") or "")[:10],
                                )
                            )
                            if len(items) >= limit:
                                break
                        except Exception:
                            continue
                    await browser.close()
                items.sort(key=lambda it: (0 if it.is_vertical else 1))
                return items[:limit], PlatformStatus(ok=True, count=len(items[:limit]), mode="meta_api")
        except Exception as exc:
            fallback_items, warn = await _playwright_scrape_fb_ads(
                clean_query,
                target_country,
                limit,
                allow_landscape=allow_landscape,
                ad_type=ad_type,
                sort_by=sort_by,
            )
            return fallback_items, PlatformStatus(
                ok=bool(fallback_items) or warn is None,
                count=len(fallback_items),
                mode="playwright_fallback",
                warning=warn or f"Meta API lỗi ({exc}); đã chuyển sang Playwright fallback.",
            )

    try:
        items, warn = await _playwright_scrape_fb_ads(
            clean_query,
            target_country,
            limit,
            allow_landscape=allow_landscape,
            ad_type=ad_type,
            sort_by=sort_by,
        )
        return items, PlatformStatus(
            ok=warn is None,
            count=len(items),
            mode="playwright_fallback",
            warning=warn,
        )
    except Exception as exc:
        return [], PlatformStatus(
            ok=False,
            count=0,
            mode="playwright_fallback",
            warning=f"FB Ads Library Playwright fallback lỗi: {exc}",
        )


async def download_facebook_ad_video(item_url: str, preview_url: Optional[str], dest_dir: Path) -> Path:
    dest_dir.mkdir(parents=True, exist_ok=True)
    direct_url = preview_url if (preview_url and preview_url.startswith("http")) else None
    if direct_url:
        out_path = dest_dir / "raw_fb_ad.mp4"
        try:
            async with httpx.AsyncClient(timeout=60.0, follow_redirects=True) as client:
                async with client.stream("GET", direct_url) as resp:
                    resp.raise_for_status()
                    with out_path.open("wb") as f:
                        async for chunk in resp.aiter_bytes(chunk_size=1024 * 128):
                            f.write(chunk)
            if out_path.exists() and out_path.stat().st_size > 1024:
                return out_path
        except Exception:
            if out_path.exists():
                out_path.unlink(missing_ok=True)

    # Fallback via yt-dlp
    opts: dict[str, Any] = {
        "outtmpl": str(dest_dir / "raw_fb_%(id)s.%(ext)s"),
        "quiet": True,
        "no_warnings": True,
        "socket_timeout": 20,
        "retries": 3,
        "merge_output_format": "mp4",
    }
    ffmpeg_path = resolve_ffmpeg_path()
    if ffmpeg_path:
        opts["ffmpeg_location"] = ffmpeg_path
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(item_url, download=True)
        if not info:
            raise RuntimeError("Tải video Facebook Ads thất bại.")
        prepared = Path(ydl.prepare_filename(info))
        mp4_candidate = prepared.with_suffix(".mp4")
        return mp4_candidate if mp4_candidate.exists() else prepared
