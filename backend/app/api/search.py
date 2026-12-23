from __future__ import annotations

import asyncio
import tempfile
import time
from pathlib import Path
from typing import Literal, Optional

import httpx
from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import Response, StreamingResponse

from app.core.job_store import JobStore
from app.core.search_store import SearchCollectionStore
from app.models.search import (
    BulkReviewRequest,
    ImageAnalysisResponse,
    Platform,
    SearchCollectionItem,
    SearchCollectionRecord,
    SearchCollectionSummary,
    SearchRequest,
    SearchResponse,
    SelectVideoRequest,
    SelectVideoResponse,
    UpdateCollectionItemRequest,
    UpdateCollectionRequest,
)
from app.services.stage1_search.aggregator import (
    download_and_prepare_job,
    import_local_video_job,
    unified_search,
)
from app.services.stage1_search.bilibili_provider import resolve_bilibili_stream
from app.services.stage1_search.douyin_provider import resolve_douyin_stream
from app.services.stage1_search.open_video_provider import (
    resolve_coverr_stream,
    resolve_peertube_stream,
)
from app.services.stage1_search.product_vision import analyze_product_image
from app.services.stage1_search.social_ydl_provider import resolve_social_stream
from app.services.stage1_search.youtube_provider import resolve_youtube_stream

router = APIRouter(prefix="/api/search", tags=["search"])

_PREVIEW_STREAM_TTL_S = 300.0
_PREVIEW_STREAM_CACHE: dict[tuple[str, str], tuple[float, str, dict[str, str]]] = {}


def _resolve_stream_sync(platform: Platform, url: str) -> tuple[str, dict[str, str]]:
    if platform == "youtube":
        return resolve_youtube_stream(url)
    if platform == "douyin":
        return resolve_douyin_stream(url)
    if platform == "bilibili":
        return resolve_bilibili_stream(url)
    if platform == "facebook_ads":
        return url, {}
    if platform in (
        "instagram",
        "pinterest",
        "tiktok",
        "xiaohongshu",
        "facebook_reels",
        "vimeo",
        "x_twitter",
    ):
        return resolve_social_stream(platform, url)
    if platform in ("pexels", "pixabay"):
        return url, {}
    if platform == "coverr":
        return resolve_coverr_stream(url)
    if platform == "mixkit":
        return url, {"Referer": "https://mixkit.co/"}
    if platform == "peertube":
        return resolve_peertube_stream(url)
    raise HTTPException(status_code=400, detail=f"Nền tảng không hỗ trợ: {platform}")


def _build_stream_headers(upstream_headers: dict[str, str], range_header: Optional[str]) -> dict[str, str]:
    req_headers: dict[str, str] = {
        "User-Agent": upstream_headers.get(
            "User-Agent",
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
        ),
    }
    for key in ("Referer", "Origin", "Cookie"):
        if upstream_headers.get(key):
            req_headers[key] = upstream_headers[key]
    if range_header:
        req_headers["Range"] = range_header
    return req_headers


@router.post("", response_model=SearchResponse)
async def post_search(req: SearchRequest) -> SearchResponse:
    allow_empty_fb_top = "facebook_ads" in req.platforms and req.fb_ad_type == "political_and_issue_ads"
    if not req.query.strip() and not allow_empty_fb_top:
        raise HTTPException(status_code=400, detail="Vui lòng nhập từ khóa hoặc chủ đề tìm kiếm.")
    res = await unified_search(req)
    if req.save_collection:
        saved = SearchCollectionStore().create_or_append_from_search(req, res)
        res.collection_id = saved.collection_id
        res.collection = saved
    return res


@router.post("/analyze-image", response_model=ImageAnalysisResponse)
async def post_analyze_image(file: UploadFile = File(...)) -> ImageAnalysisResponse:
    content = await file.read()
    try:
        return await asyncio.to_thread(
            analyze_product_image,
            content,
            file.content_type or "image/jpeg",
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Phân tích ảnh thất bại: {exc}") from exc


@router.get("/preview-stream")
async def get_preview_stream(
    request: Request,
    url: str = Query(..., description="Page URL or direct video URL"),
    platform: Platform = Query(...),
    preview_url: Optional[str] = Query(default=None),
) -> StreamingResponse:
    cache_key = (platform, url)
    now = time.monotonic()
    target_url: Optional[str] = None
    upstream_headers: dict[str, str] = {}
    used_cache = False

    if preview_url and preview_url.startswith("http"):
        target_url = preview_url
        if platform == "coverr":
            upstream_headers.setdefault("Referer", "https://coverr.co/")
        elif platform == "mixkit":
            upstream_headers.setdefault("Referer", "https://mixkit.co/")
    elif cache_key in _PREVIEW_STREAM_CACHE:
        ts, cached_url, cached_headers = _PREVIEW_STREAM_CACHE[cache_key]
        if now - ts < _PREVIEW_STREAM_TTL_S and cached_url:
            target_url = cached_url
            upstream_headers = dict(cached_headers)
            used_cache = True
        else:
            _PREVIEW_STREAM_CACHE.pop(cache_key, None)

    if not target_url:
        try:
            target_url, upstream_headers = await asyncio.to_thread(_resolve_stream_sync, platform, url)
            if target_url:
                _PREVIEW_STREAM_CACHE[cache_key] = (now, target_url, dict(upstream_headers))
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"Không thể lấy luồng xem trước: {exc}") from exc

    if not target_url:
        raise HTTPException(status_code=404, detail="Không tìm thấy URL luồng xem trước.")

    range_header = request.headers.get("range")
    req_headers = _build_stream_headers(upstream_headers, range_header)

    client = httpx.AsyncClient(timeout=30.0, follow_redirects=True)
    req = client.build_request("GET", target_url, headers=req_headers)
    resp = await client.send(req, stream=True)

    # Evict stale cached URL once and re-resolve transparently
    if resp.status_code >= 400 and (used_cache or (preview_url and preview_url.startswith("http"))):
        await resp.aclose()
        _PREVIEW_STREAM_CACHE.pop(cache_key, None)
        try:
            target_url, upstream_headers = await asyncio.to_thread(_resolve_stream_sync, platform, url)
            _PREVIEW_STREAM_CACHE[cache_key] = (time.monotonic(), target_url, dict(upstream_headers))
            req_headers = _build_stream_headers(upstream_headers, range_header)
            req = client.build_request("GET", target_url, headers=req_headers)
            resp = await client.send(req, stream=True)
        except Exception:
            await client.aclose()
            raise HTTPException(status_code=502, detail=f"Nguồn video trả lỗi HTTP {resp.status_code}.")

    if resp.status_code >= 400:
        status_code = resp.status_code
        await resp.aclose()
        await client.aclose()
        raise HTTPException(status_code=502, detail=f"Nguồn video trả lỗi HTTP {status_code}.")

    passthrough_headers = {}
    for h in ("content-length", "content-range", "accept-ranges"):
        if h in resp.headers:
            passthrough_headers[h] = resp.headers[h]
    passthrough_headers.setdefault("accept-ranges", "bytes")
    media_type = resp.headers.get("content-type", "video/mp4")
    if "octet-stream" in media_type:
        media_type = "video/mp4"

    async def iter_stream():
        try:
            async for chunk in resp.aiter_bytes(chunk_size=1024 * 64):
                yield chunk
        finally:
            await resp.aclose()
            await client.aclose()

    return StreamingResponse(
        iter_stream(),
        status_code=resp.status_code,
        headers=passthrough_headers,
        media_type=media_type,
    )


@router.post("/select", response_model=SelectVideoResponse)
async def post_select_video(req: SelectVideoRequest) -> SelectVideoResponse:
    try:
        resp = await download_and_prepare_job(
            req.item,
            job_store=JobStore(),
            auto_crop_to_9_16=req.auto_crop_to_9_16,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Lỗi tải và chuẩn hóa video: {exc}") from exc

    if req.collection_id:
        try:
            SearchCollectionStore().update_item(
                req.collection_id,
                req.item.platform,
                req.item.id,
                review_status="approved",
                job_id=resp.job_id,
            )
        except Exception:
            pass
    return resp


_ALLOWED_VIDEO_EXTS = {".mp4", ".mov", ".webm", ".mkv", ".m4v", ".avi"}
_MAX_UPLOAD_VIDEO_BYTES = 200 * 1024 * 1024  # 200 MB


@router.post("/upload-video", response_model=SelectVideoResponse)
async def post_upload_local_video(
    file: UploadFile = File(...),
    auto_crop_to_9_16: bool = Form(True),
) -> SelectVideoResponse:
    safe_name = Path(file.filename or "upload.mp4").name
    ext = Path(safe_name).suffix.lower() or ".mp4"
    content_type = (file.content_type or "").lower()
    if ext not in _ALLOWED_VIDEO_EXTS and not content_type.startswith("video/"):
        raise HTTPException(
            status_code=400,
            detail="Định dạng file không hỗ trợ. Hãy chọn video MP4, MOV, WebM hoặc MKV.",
        )

    with tempfile.TemporaryDirectory(prefix="sv_upload_") as tmp_dir:
        tmp_path = Path(tmp_dir) / f"upload{ext}"
        total_bytes = 0
        try:
            with tmp_path.open("wb") as out_f:
                while True:
                    chunk = await file.read(1024 * 1024)
                    if not chunk:
                        break
                    total_bytes += len(chunk)
                    if total_bytes > _MAX_UPLOAD_VIDEO_BYTES:
                        raise HTTPException(
                            status_code=413,
                            detail="File video vượt quá giới hạn 200MB.",
                        )
                    out_f.write(chunk)
        finally:
            await file.close()

        if total_bytes == 0:
            raise HTTPException(status_code=400, detail="File video trống.")

        try:
            return await import_local_video_job(
                tmp_path,
                safe_name,
                job_store=JobStore(),
                auto_crop_to_9_16=auto_crop_to_9_16,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"Lỗi xử lý video tải lên: {exc}") from exc


@router.get("/collections", response_model=list[SearchCollectionSummary])
async def list_collections() -> list[SearchCollectionSummary]:
    return SearchCollectionStore().list_collections()


@router.get("/collections/{collection_id}", response_model=SearchCollectionRecord)
async def get_collection(collection_id: str) -> SearchCollectionRecord:
    record = SearchCollectionStore().get_collection(collection_id)
    if not record:
        raise HTTPException(status_code=404, detail="Không tìm thấy danh sách tìm kiếm.")
    return record


@router.patch("/collections/{collection_id}", response_model=SearchCollectionRecord)
async def patch_collection(collection_id: str, req: UpdateCollectionRequest) -> SearchCollectionRecord:
    updated = SearchCollectionStore().update_collection(
        collection_id,
        topic=req.topic,
        remove_rejected=req.remove_rejected,
    )
    if not updated:
        raise HTTPException(status_code=404, detail="Không tìm thấy danh sách tìm kiếm.")
    return updated


@router.delete("/collections/{collection_id}")
async def delete_collection(collection_id: str) -> dict[str, object]:
    deleted = SearchCollectionStore().delete_collection(collection_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Không tìm thấy danh sách tìm kiếm.")
    return {"deleted": True, "collection_id": collection_id}


@router.patch("/collections/{collection_id}/items/{platform}/{item_id}", response_model=SearchCollectionItem)
async def patch_collection_item(
    collection_id: str,
    platform: Platform,
    item_id: str,
    req: UpdateCollectionItemRequest,
) -> SearchCollectionItem:
    updated = SearchCollectionStore().update_item(
        collection_id,
        platform,
        item_id,
        review_status=req.review_status,
        note=req.note,
        job_id=req.job_id,
    )
    if not updated:
        raise HTTPException(status_code=404, detail="Không tìm thấy video trong danh sách.")
    return updated


@router.post("/collections/{collection_id}/bulk-review", response_model=SearchCollectionRecord)
async def post_bulk_review_collection(
    collection_id: str,
    req: BulkReviewRequest,
) -> SearchCollectionRecord:
    keys = {(k.platform, k.id) for k in req.items} if req.items is not None else None
    updated = SearchCollectionStore().bulk_update_review(
        collection_id,
        req.review_status,
        keys=keys,
    )
    if not updated:
        raise HTTPException(status_code=404, detail="Không tìm thấy danh sách tìm kiếm.")
    return updated


@router.get("/collections/{collection_id}/export")
async def export_collection(
    collection_id: str,
    format: Literal["csv", "json"] = Query(default="csv"),
    status: Literal["all", "pending", "approved", "rejected"] = Query(default="all"),
) -> Response:
    store = SearchCollectionStore()
    record = store.get_collection(collection_id)
    if not record:
        raise HTTPException(status_code=404, detail="Không tìm thấy danh sách tìm kiếm.")

    if format == "json":
        filtered_record = record.model_copy(
            update={
                "items": [
                    entry
                    for entry in record.items
                    if status == "all" or entry.review_status == status
                ]
            }
        )
        return Response(
            content=filtered_record.model_dump_json(indent=2),
            media_type="application/json; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="{collection_id}_{status}.json"'
            },
        )

    csv_text = store.export_csv(record, status_filter=status)
    return Response(
        content=csv_text.encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{collection_id}_{status}.csv"'
        },
    )
