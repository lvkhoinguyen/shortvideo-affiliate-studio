from __future__ import annotations

import asyncio
import os
import shlex
import shutil
import subprocess
from pathlib import Path
from typing import Optional
from urllib.parse import quote

import httpx

from app.config import settings
from app.core.media_export import export_standard_mp4, probe_video
from app.models.media import VideoMeta
from app.models.opencut import OpenCutHealthResponse, OpenCutLaunchResponse


async def check_opencut_health(
    base_url: Optional[str] = None,
    timeout: float = 2.0,
) -> OpenCutHealthResponse:
    url = (base_url or settings.opencut_url or "http://localhost:3000").rstrip("/")
    oc_dir_str = (settings.opencut_dir or "").strip()
    oc_dir_configured = bool(oc_dir_str)
    oc_dir_exists = bool(oc_dir_configured and Path(oc_dir_str).exists())

    running = False
    hit_endpoint: Optional[str] = None

    async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
        for ep in ("/api/health", ""):
            target = f"{url}{ep}"
            try:
                resp = await client.get(target)
                if resp.status_code < 400:
                    running = True
                    hit_endpoint = target
                    break
            except Exception:
                continue

    if running:
        msg = f"OpenCut đang chạy tại {url}"
    elif oc_dir_exists:
        msg = f"OpenCut chưa chạy tại {url}; có thể tự khởi động từ {oc_dir_str}."
    elif oc_dir_configured:
        msg = f"OpenCut chưa chạy tại {url} và thư mục OPENCUT_DIR không tồn tại ({oc_dir_str})."
    else:
        msg = (
            f"OpenCut chưa chạy tại {url}. Hãy bật OpenCut local tại cổng 3000 "
            "hoặc cấu hình OPENCUT_DIR trong file .env để tự khởi động."
        )

    return OpenCutHealthResponse(
        running=running,
        url=url,
        health_endpoint=hit_endpoint,
        opencut_dir_configured=oc_dir_configured,
        opencut_dir_exists=oc_dir_exists,
        message=msg,
    )


def resolve_stage4_source(job_dir: Path, source_artifact: str = "auto") -> Path:
    candidates: list[str]
    if source_artifact == "master":
        candidates = ["master.mp4"]
    elif source_artifact == "dubbed":
        candidates = ["dubbed.mp4"]
    elif source_artifact == "source":
        candidates = ["source.mp4"]
    else:
        candidates = ["master.mp4", "dubbed.mp4", "source.mp4"]

    for name in candidates:
        p = job_dir / name
        if p.exists() and p.is_file():
            return p
    raise FileNotFoundError(f"Không tìm thấy video đầu vào ({', '.join(candidates)}) trong job.")


def prepare_sidecar_for_opencut(
    job_dir: Path,
    source_artifact: str = "auto",
) -> tuple[Path, VideoMeta, bool]:
    """Ensure clip is H.264/AAC/yuv420p/faststart sidecar before importing into OpenCut."""
    src_path = resolve_stage4_source(job_dir, source_artifact=source_artifact)
    meta = probe_video(src_path)

    is_standard = (
        meta.video_codec == "h264"
        and meta.pix_fmt == "yuv420p"
        and meta.audio_codec in ("aac", None)
        and bool(meta.has_faststart)
    )
    if is_standard:
        return src_path, meta, False

    sidecar_path = job_dir / "opencut_sidecar.mp4"
    sidecar_meta = export_standard_mp4(src_path, sidecar_path, verify=True)
    return sidecar_path, sidecar_meta, True


def start_opencut_local(
    opencut_dir: Path,
    start_cmd: Optional[str] = None,
) -> subprocess.Popen:
    work_dir = opencut_dir / "apps" / "web"
    if not work_dir.exists():
        work_dir = opencut_dir

    cmd_str = (start_cmd or settings.opencut_start_cmd or "").strip()
    if cmd_str:
        args = shlex.split(cmd_str, posix=(os.name != "nt"))
    elif shutil.which("pnpm") and ((opencut_dir / "pnpm-lock.yaml").exists() or (work_dir / "pnpm-lock.yaml").exists()):
        args = ["pnpm", "dev"]
    else:
        npm_bin = shutil.which("npm") or "npm"
        args = [npm_bin, "run", "dev"]

    creationflags = 0
    if os.name == "nt":
        creationflags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)

    return subprocess.Popen(
        args,
        cwd=str(work_dir),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        stdin=subprocess.DEVNULL,
        creationflags=creationflags,
        shell=(os.name == "nt" and not cmd_str),
    )


def _build_editor_url(import_path: Path) -> str:
    base_url = (settings.opencut_url or "http://localhost:3000").rstrip("/")
    editor_path = settings.opencut_editor_path or "/editor"
    if not editor_path.startswith("/"):
        editor_path = "/" + editor_path
    return f"{base_url}{editor_path}?importPath={quote(str(import_path.resolve()), safe='')}"


async def launch_in_opencut(
    job_dir: Path,
    *,
    auto_start: bool = True,
    source_artifact: str = "auto",
    wait_seconds: float = 20.0,
) -> OpenCutLaunchResponse:
    sidecar_path, meta, sidecar_created = await asyncio.to_thread(
        prepare_sidecar_for_opencut,
        job_dir,
        source_artifact,
    )
    editor_url = _build_editor_url(sidecar_path)

    health = await check_opencut_health()
    if health.running:
        return OpenCutLaunchResponse(
            ok=True,
            running=True,
            started_new_process=False,
            editor_url=editor_url,
            import_path=str(sidecar_path.resolve()),
            sidecar_created=sidecar_created,
            probe_meta=meta,
            message="OpenCut đã sẵn sàng. Đã tạo liên kết nạp clip lên Timeline.",
        )

    if auto_start and health.opencut_dir_exists:
        try:
            start_opencut_local(Path(settings.opencut_dir.strip()))
            elapsed = 0.0
            while elapsed < wait_seconds:
                await asyncio.sleep(1.0)
                elapsed += 1.0
                health = await check_opencut_health(timeout=1.5)
                if health.running:
                    return OpenCutLaunchResponse(
                        ok=True,
                        running=True,
                        started_new_process=True,
                        editor_url=editor_url,
                        import_path=str(sidecar_path.resolve()),
                        sidecar_created=sidecar_created,
                        probe_meta=meta,
                        message="Đã tự khởi động OpenCut local và sẵn sàng nạp clip lên Timeline.",
                    )
        except Exception as exc:
            return OpenCutLaunchResponse(
                ok=False,
                running=False,
                started_new_process=False,
                editor_url=editor_url,
                import_path=str(sidecar_path.resolve()),
                sidecar_created=sidecar_created,
                probe_meta=meta,
                message=f"Không thể tự khởi động OpenCut: {exc}",
            )

    return OpenCutLaunchResponse(
        ok=False,
        running=False,
        started_new_process=False,
        editor_url=editor_url,
        import_path=str(sidecar_path.resolve()),
        sidecar_created=sidecar_created,
        probe_meta=meta,
        message=health.message,
    )


def import_opencut_export(job_dir: Path, raw_file: Path) -> tuple[Path, VideoMeta]:
    """Validate and standardize an OpenCut-exported video file into opencut_export.mp4."""
    if not raw_file.exists() or not raw_file.is_file():
        raise FileNotFoundError(f"Không tìm thấy file export: {raw_file}")

    # Verify it contains a valid video stream first
    probe_video(raw_file)

    dst_path = job_dir / "opencut_export.mp4"
    meta = export_standard_mp4(raw_file, dst_path, verify=True)
    return dst_path, meta
