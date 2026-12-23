from __future__ import annotations

import asyncio
import hashlib
import json
import mimetypes
import os
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator, Literal, Optional

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from app.config import resolve_ffmpeg_path, settings
from app.core.job_store import JobRecord, JobStore
from app.services.stage3_masking.video_masker import render_masked_master
from app.services.tiktok_publisher import get_published_output_map

router = APIRouter(prefix="/api/jobs", tags=["jobs"])

OutputVideoKind = Literal["variant", "master", "dubbed"]


class SkipStageRequest(BaseModel):
    stage: Literal["stage2", "stage3"]


class OutputVideoItem(BaseModel):
    output_id: str
    job_id: str
    job_title: str
    platform: str
    kind: OutputVideoKind
    label: str
    title: str
    filename: str
    relative_path: str
    video_url: str
    download_url: str
    download_zip_url: Optional[str] = None
    size_bytes: int
    duration: Optional[float] = None
    width: Optional[int] = None
    height: Optional[int] = None
    created_at: str
    strategy: str = ""
    visual_preset: str = ""
    originality_score: Optional[int] = None
    tiktok_caption: str = ""
    tiktok_hashtags: list[str] = Field(default_factory=list)
    tiktok_ready: bool = True
    published_to_tiktok: bool = False
    last_published_at: Optional[str] = None
    topic: str = "Chưa phân chủ đề"
    collection_id: Optional[str] = None
    thumbnail_url: Optional[str] = None
    source_key: str = ""
    is_final_output: bool = True


class OutputTopicSummary(BaseModel):
    topic: str
    count: int
    variant_count: int
    published_count: int


class OutputLibraryResponse(BaseModel):
    total: int
    variant_count: int
    master_count: int
    dubbed_count: int
    jobs_dir_path: str
    items: list[OutputVideoItem]
    topics: list[OutputTopicSummary] = Field(default_factory=list)


_RANGE_RE = re.compile(r"bytes=(\d*)-(\d*)")
_KIND_ORDER: dict[OutputVideoKind, int] = {"variant": 0, "master": 1, "dubbed": 2}
_DEFAULT_TOPIC = "Chưa phân chủ đề"
_LOCAL_TOPIC = "Video tải từ máy"


def _build_topic_lookup() -> tuple[dict[str, tuple[str, str]], dict[tuple[str, str], tuple[str, str]]]:
    """Scan saved Stage 1 search collections to map job_id and (platform, item_id) -> (topic, collection_id)."""
    by_job_id: dict[str, tuple[str, str]] = {}
    by_source_key: dict[tuple[str, str], tuple[str, str]] = {}
    lists_dir = settings.search_lists_path
    if not lists_dir.exists():
        return by_job_id, by_source_key

    try:
        files = sorted(
            lists_dir.glob("*.json"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
    except OSError:
        return by_job_id, by_source_key

    for path in files:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(data, dict):
            continue
        topic = str(data.get("topic") or "").strip()
        collection_id = str(data.get("collection_id") or path.stem).strip()
        if not topic:
            continue
        for entry in data.get("items") or []:
            if not isinstance(entry, dict):
                continue
            jid = str(entry.get("job_id") or "").strip()
            if jid and jid not in by_job_id:
                by_job_id[jid] = (topic, collection_id)
            item = entry.get("item")
            if isinstance(item, dict):
                plat = str(item.get("platform") or "").strip()
                item_id = str(item.get("id") or "").strip()
                if plat and item_id and (plat, item_id) not in by_source_key:
                    by_source_key[(plat, item_id)] = (topic, collection_id)

    return by_job_id, by_source_key


def _resolve_job_topic(
    job: JobRecord,
    source_item: dict,
    platform: str,
    by_job_id: dict[str, tuple[str, str]],
    by_source_key: dict[tuple[str, str], tuple[str, str]],
) -> tuple[str, Optional[str]]:
    if job.job_id in by_job_id:
        return by_job_id[job.job_id]
    src_id = str(source_item.get("id") or "").strip()
    if platform and src_id and (platform, src_id) in by_source_key:
        return by_source_key[(platform, src_id)]
    explicit_topic = str(source_item.get("topic") or "").strip()
    if explicit_topic:
        return explicit_topic, None
    if platform == "local":
        return _LOCAL_TOPIC, None
    return _DEFAULT_TOPIC, None


def _ensure_video_thumbnail(job_dir: Path, file_path: Path, rel_path: str) -> Optional[Path]:
    """Generate and cache a lightweight JPEG thumbnail for an output MP4."""
    ffmpeg = resolve_ffmpeg_path()
    if not ffmpeg:
        return None
    thumbs_dir = job_dir / "_thumbs"
    thumbs_dir.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha1(rel_path.encode("utf-8")).hexdigest()[:16]
    thumb_path = thumbs_dir / f"{digest}.jpg"
    try:
        if thumb_path.exists() and thumb_path.stat().st_size > 0 and thumb_path.stat().st_mtime >= file_path.stat().st_mtime:
            return thumb_path
    except OSError:
        pass

    tmp_path = thumbs_dir / f"{digest}.tmp.jpg"
    for seek in ("00:00:00.5", "0"):
        cmd = [
            ffmpeg,
            "-y",
            "-ss",
            seek,
            "-i",
            str(file_path),
            "-frames:v",
            "1",
            "-vf",
            "scale=360:-2",
            "-q:v",
            "4",
            str(tmp_path),
        ]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=15)
            if proc.returncode == 0 and tmp_path.exists() and tmp_path.stat().st_size > 0:
                os.replace(tmp_path, thumb_path)
                return thumb_path
        except Exception:
            continue
    if tmp_path.exists():
        tmp_path.unlink(missing_ok=True)
    return None


def _file_mtime_iso(path: Path, fallback: str) -> str:
    try:
        return datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).isoformat()
    except OSError:
        return fallback


def _load_probe_dims(job: JobRecord, job_dir: Path) -> tuple[Optional[float], Optional[int], Optional[int]]:
    if job.probe_meta:
        return (
            float(job.probe_meta.duration) if job.probe_meta.duration else None,
            int(job.probe_meta.width) if job.probe_meta.width else None,
            int(job.probe_meta.height) if job.probe_meta.height else None,
        )
    probe_path = job_dir / "source_probe.json"
    if probe_path.exists():
        try:
            data = json.loads(probe_path.read_text(encoding="utf-8"))
            return (
                float(data["duration"]) if data.get("duration") else None,
                int(data["width"]) if data.get("width") else None,
                int(data["height"]) if data.get("height") else None,
            )
        except Exception:
            pass
    return None, None, None


def _collect_job_outputs(store: JobStore, limit_jobs: int = 200) -> OutputLibraryResponse:
    jobs = store.list_jobs(limit=limit_jobs)
    items: list[OutputVideoItem] = []
    variant_count = 0
    master_count = 0
    dubbed_count = 0
    published_map = get_published_output_map()
    by_job_id, by_source_key = _build_topic_lookup()

    for job in jobs:
        job_dir = store.get_job_dir(job.job_id)
        if not job_dir.exists():
            continue

        source_item = job.source_item or {}
        job_title = str(source_item.get("title") or job.job_id)
        platform = str(source_item.get("platform") or "local")
        src_id = str(source_item.get("id") or "").strip()
        source_key = f"{platform}:{src_id}" if (platform and src_id) else job.job_id
        topic, collection_id = _resolve_job_topic(job, source_item, platform, by_job_id, by_source_key)
        fallback_ts = job.updated_at or job.created_at
        job_dur, job_w, job_h = _load_probe_dims(job, job_dir)

        job_outputs: list[OutputVideoItem] = []
        seen_variant_files: set[str] = set()
        variants_dir = job_dir / "variants"
        manifest_entries: list[dict] = []

        manifest_path = variants_dir / "manifest.json"
        if manifest_path.exists():
            try:
                raw_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                if isinstance(raw_manifest, dict) and isinstance(raw_manifest.get("variants"), list):
                    manifest_entries = [e for e in raw_manifest["variants"] if isinstance(e, dict)]
                elif isinstance(raw_manifest, list):
                    manifest_entries = [e for e in raw_manifest if isinstance(e, dict)]
            except Exception:
                manifest_entries = []

        job_has_variant = False
        for entry in manifest_entries:
            fname = Path(str(entry.get("filename") or "")).name
            if not fname:
                continue
            vpath = variants_dir / fname
            if not vpath.exists() or not vpath.is_file():
                continue
            seen_variant_files.add(fname)
            job_has_variant = True
            rel_path = f"variants/{fname}"
            probe = entry.get("probe_meta") if isinstance(entry.get("probe_meta"), dict) else {}
            dur = float(probe["duration"]) if probe.get("duration") else job_dur
            w = int(probe["width"]) if probe.get("width") else job_w
            h = int(probe["height"]) if probe.get("height") else job_h
            raw_score = entry.get("originality_score")
            try:
                orig_score = int(raw_score) if raw_score is not None else None
            except (TypeError, ValueError):
                orig_score = None
            raw_tags = entry.get("tiktok_hashtags")
            hashtags = [str(t) for t in raw_tags] if isinstance(raw_tags, list) else []
            v_title = str(entry.get("title") or Path(fname).stem)
            v_id = str(entry.get("variant_id") or Path(fname).stem)
            pub_at = published_map.get(f"{job.job_id}:{rel_path}")
            job_outputs.append(
                OutputVideoItem(
                    output_id=f"{job.job_id}:variant:{fname}",
                    job_id=job.job_id,
                    job_title=job_title,
                    platform=platform,
                    kind="variant",
                    label=f"Biến thể {v_id}",
                    title=v_title,
                    filename=fname,
                    relative_path=rel_path,
                    video_url=f"/api/jobs/{job.job_id}/media/{rel_path}",
                    download_url=f"/api/jobs/{job.job_id}/media/{rel_path}?download=1",
                    download_zip_url=f"/api/variants/{job.job_id}/download-all.zip",
                    size_bytes=vpath.stat().st_size,
                    duration=dur,
                    width=w,
                    height=h,
                    created_at=str(entry.get("created_at") or _file_mtime_iso(vpath, fallback_ts)),
                    strategy=str(entry.get("strategy") or ""),
                    visual_preset=str(entry.get("visual_preset") or ""),
                    originality_score=orig_score,
                    tiktok_caption=str(entry.get("tiktok_caption") or ""),
                    tiktok_hashtags=hashtags,
                    tiktok_ready=True,
                    published_to_tiktok=bool(pub_at),
                    last_published_at=pub_at,
                    topic=topic,
                    collection_id=collection_id,
                    thumbnail_url=f"/api/jobs/{job.job_id}/thumb/{rel_path}",
                    source_key=source_key,
                    is_final_output=True,
                )
            )
            variant_count += 1

        if variants_dir.exists() and variants_dir.is_dir():
            for vpath in sorted(variants_dir.glob("*.mp4")):
                if vpath.name in seen_variant_files or not vpath.is_file():
                    continue
                job_has_variant = True
                rel_path = f"variants/{vpath.name}"
                pub_at = published_map.get(f"{job.job_id}:{rel_path}")
                job_outputs.append(
                    OutputVideoItem(
                        output_id=f"{job.job_id}:variant:{vpath.name}",
                        job_id=job.job_id,
                        job_title=job_title,
                        platform=platform,
                        kind="variant",
                        label=f"Biến thể {vpath.stem}",
                        title=f"{job_title} ({vpath.stem})",
                        filename=vpath.name,
                        relative_path=rel_path,
                        video_url=f"/api/jobs/{job.job_id}/media/{rel_path}",
                        download_url=f"/api/jobs/{job.job_id}/media/{rel_path}?download=1",
                        download_zip_url=f"/api/variants/{job.job_id}/download-all.zip",
                        size_bytes=vpath.stat().st_size,
                        duration=job_dur,
                        width=job_w,
                        height=job_h,
                        created_at=_file_mtime_iso(vpath, fallback_ts),
                        tiktok_caption=f"{job_title}\n#xuhuong #tiktokvietnam",
                        tiktok_hashtags=["#xuhuong", "#tiktokvietnam"],
                        tiktok_ready=True,
                        published_to_tiktok=bool(pub_at),
                        last_published_at=pub_at,
                        topic=topic,
                        collection_id=collection_id,
                        thumbnail_url=f"/api/jobs/{job.job_id}/thumb/{rel_path}",
                        source_key=source_key,
                        is_final_output=True,
                    )
                )
                variant_count += 1

        zip_url = f"/api/variants/{job.job_id}/download-all.zip" if job_has_variant else None

        master_path = job_dir / "master.mp4"
        job_has_master = master_path.exists() and master_path.is_file()
        if job_has_master:
            pub_at = published_map.get(f"{job.job_id}:master.mp4")
            job_outputs.append(
                OutputVideoItem(
                    output_id=f"{job.job_id}:master:master.mp4",
                    job_id=job.job_id,
                    job_title=job_title,
                    platform=platform,
                    kind="master",
                    label="Master 9:16",
                    title=f"{job_title} · Master",
                    filename="master.mp4",
                    relative_path="master.mp4",
                    video_url=f"/api/jobs/{job.job_id}/media/master.mp4",
                    download_url=f"/api/jobs/{job.job_id}/media/master.mp4?download=1",
                    download_zip_url=zip_url,
                    size_bytes=master_path.stat().st_size,
                    duration=job_dur,
                    width=job_w,
                    height=job_h,
                    created_at=_file_mtime_iso(master_path, fallback_ts),
                    tiktok_caption=f"{job_title}\n#xuhuong #tiktokvietnam",
                    tiktok_hashtags=["#xuhuong", "#tiktokvietnam"],
                    tiktok_ready=True,
                    published_to_tiktok=bool(pub_at),
                    last_published_at=pub_at,
                    topic=topic,
                    collection_id=collection_id,
                    thumbnail_url=f"/api/jobs/{job.job_id}/thumb/master.mp4",
                    source_key=source_key,
                    is_final_output=not job_has_variant,
                )
            )
            master_count += 1

        dubbed_path = job_dir / "dubbed.mp4"
        if dubbed_path.exists() and dubbed_path.is_file():
            pub_at = published_map.get(f"{job.job_id}:dubbed.mp4")
            job_outputs.append(
                OutputVideoItem(
                    output_id=f"{job.job_id}:dubbed:dubbed.mp4",
                    job_id=job.job_id,
                    job_title=job_title,
                    platform=platform,
                    kind="dubbed",
                    label="Lồng tiếng",
                    title=f"{job_title} · Lồng tiếng",
                    filename="dubbed.mp4",
                    relative_path="dubbed.mp4",
                    video_url=f"/api/jobs/{job.job_id}/media/dubbed.mp4",
                    download_url=f"/api/jobs/{job.job_id}/media/dubbed.mp4?download=1",
                    download_zip_url=zip_url,
                    size_bytes=dubbed_path.stat().st_size,
                    duration=job_dur,
                    width=job_w,
                    height=job_h,
                    created_at=_file_mtime_iso(dubbed_path, fallback_ts),
                    tiktok_caption=f"{job_title}\n#xuhuong #tiktokvietnam",
                    tiktok_hashtags=["#xuhuong", "#tiktokvietnam"],
                    tiktok_ready=True,
                    published_to_tiktok=bool(pub_at),
                    last_published_at=pub_at,
                    topic=topic,
                    collection_id=collection_id,
                    thumbnail_url=f"/api/jobs/{job.job_id}/thumb/dubbed.mp4",
                    source_key=source_key,
                    is_final_output=(not job_has_variant and not job_has_master),
                )
            )
            dubbed_count += 1

        job_outputs.sort(key=lambda it: (_KIND_ORDER[it.kind], it.filename))
        items.extend(job_outputs)

    topic_buckets: dict[str, dict[str, int]] = {}
    for it in items:
        bucket = topic_buckets.setdefault(
            it.topic,
            {"count": 0, "variant_count": 0, "published_count": 0},
        )
        bucket["count"] += 1
        if it.kind == "variant":
            bucket["variant_count"] += 1
        if it.published_to_tiktok:
            bucket["published_count"] += 1

    topics = [
        OutputTopicSummary(
            topic=t_name,
            count=counts["count"],
            variant_count=counts["variant_count"],
            published_count=counts["published_count"],
        )
        for t_name, counts in topic_buckets.items()
    ]
    topics.sort(key=lambda t: (t.topic == _DEFAULT_TOPIC, -t.count, t.topic.lower()))

    return OutputLibraryResponse(
        total=len(items),
        variant_count=variant_count,
        master_count=master_count,
        dubbed_count=dubbed_count,
        jobs_dir_path=str(settings.jobs_path.resolve()),
        items=items,
        topics=topics,
    )


def _file_chunk_iterator(path: Path, start: int, end: int, chunk_size: int = 1024 * 128) -> Iterator[bytes]:
    with path.open("rb") as f:
        f.seek(start)
        remaining = end - start + 1
        while remaining > 0:
            data = f.read(min(chunk_size, remaining))
            if not data:
                break
            remaining -= len(data)
            yield data


@router.get("", response_model=list[JobRecord])
async def get_jobs(limit: int = 50) -> list[JobRecord]:
    return JobStore().list_jobs(limit=limit)


@router.get("/outputs", response_model=OutputLibraryResponse)
async def get_output_library(limit_jobs: int = 200) -> OutputLibraryResponse:
    return await asyncio.to_thread(_collect_job_outputs, JobStore(), limit_jobs)


@router.get("/{job_id}", response_model=JobRecord)
async def get_job_detail(job_id: str) -> JobRecord:
    record = JobStore().get_job(job_id)
    if not record:
        raise HTTPException(status_code=404, detail=f"Không tìm thấy job {job_id}.")
    return record


@router.post("/{job_id}/skip-stage", response_model=JobRecord)
async def skip_stage(job_id: str, req: SkipStageRequest) -> JobRecord:
    store = JobStore()
    job = store.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"Không tìm thấy job {job_id}.")
    job_dir = store.get_job_dir(job_id)
    source_mp4 = job_dir / "source.mp4"
    if not source_mp4.exists():
        raise HTTPException(status_code=404, detail="Không tìm thấy source.mp4.")

    if req.stage == "stage2":
        job.current_stage = "stage2_done"
        job.status = "dubbed_skipped"
        store.save_job(job)
        return job

    # stage3 skip: produce a clean master.mp4 (fast stream-copy when no video filters needed)
    use_stage2 = (job_dir / "audio_final.wav").exists()
    try:
        await asyncio.to_thread(
            render_masked_master,
            job_dir,
            [],
            use_stage2_audio=use_stage2,
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Bỏ qua Stage 3 thất bại: {exc}") from exc

    job.artifacts["master"] = "master.mp4"
    job.current_stage = "stage3_done"
    job.status = "master_ready"
    store.save_job(job)
    return job


@router.delete("/{job_id}")
async def delete_job(job_id: str) -> dict[str, bool]:
    deleted = JobStore().delete_job(job_id)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Không tìm thấy job {job_id}.")
    return {"deleted": True}


@router.get("/{job_id}/thumb/{filename:path}")
async def get_job_media_thumbnail(job_id: str, filename: str) -> FileResponse:
    store = JobStore()
    try:
        file_path = store.get_artifact_path(job_id, filename)
        job_dir = store.get_job_dir(job_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if not file_path.exists() or not file_path.is_file():
        raise HTTPException(status_code=404, detail="Không tìm thấy file media.")

    thumb_path = await asyncio.to_thread(_ensure_video_thumbnail, job_dir, file_path, filename)
    if thumb_path is None or not thumb_path.exists():
        raise HTTPException(status_code=404, detail="Không tạo được ảnh thumbnail.")

    return FileResponse(
        str(thumb_path),
        media_type="image/jpeg",
        headers={"Cache-Control": "public, max-age=3600"},
    )


@router.api_route("/{job_id}/media/{filename:path}", methods=["GET", "HEAD"])
async def stream_job_media(
    job_id: str,
    filename: str,
    request: Request,
    download: bool = False,
) -> Response:
    store = JobStore()
    try:
        file_path = store.get_artifact_path(job_id, filename)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if not file_path.exists() or not file_path.is_file():
        raise HTTPException(status_code=404, detail="Không tìm thấy file media.")

    file_size = file_path.stat().st_size
    content_type, _ = mimetypes.guess_type(str(file_path))
    if not content_type:
        content_type = "video/mp4" if file_path.suffix.lower() == ".mp4" else "application/octet-stream"

    download_header = f'attachment; filename="{file_path.name}"' if download else None

    if request.method == "HEAD":
        headers = {
            "Accept-Ranges": "bytes",
            "Content-Length": str(file_size),
            "Cache-Control": "no-cache",
        }
        if download_header:
            headers["Content-Disposition"] = download_header
        return Response(status_code=200, headers=headers, media_type=content_type)

    range_header = request.headers.get("range")
    if range_header:
        match = _RANGE_RE.match(range_header.strip())
        if not match:
            raise HTTPException(status_code=416, detail="Invalid Range header.")
        start_s, end_s = match.groups()
        start = int(start_s) if start_s else 0
        end = int(end_s) if end_s else file_size - 1
        if start >= file_size or end < start:
            raise HTTPException(status_code=416, detail="Requested Range Not Satisfiable.")
        end = min(end, file_size - 1)
        length = end - start + 1
        headers = {
            "Content-Range": f"bytes {start}-{end}/{file_size}",
            "Accept-Ranges": "bytes",
            "Content-Length": str(length),
            "Cache-Control": "no-cache",
        }
        if download_header:
            headers["Content-Disposition"] = download_header
        return StreamingResponse(
            _file_chunk_iterator(file_path, start, end),
            status_code=206,
            headers=headers,
            media_type=content_type,
        )

    headers = {
        "Accept-Ranges": "bytes",
        "Content-Length": str(file_size),
        "Cache-Control": "no-cache",
    }
    if download_header:
        headers["Content-Disposition"] = download_header
    return StreamingResponse(
        _file_chunk_iterator(file_path, 0, file_size - 1),
        status_code=200,
        headers=headers,
        media_type=content_type,
    )
