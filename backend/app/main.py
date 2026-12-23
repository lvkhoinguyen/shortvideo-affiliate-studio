from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.api.batch import router as batch_router
from app.api.dubbing import router as dubbing_router
from app.api.jobs import router as jobs_router
from app.api.masking import router as masking_router
from app.api.opencut import router as opencut_router
from app.api.search import router as search_router
from app.api.system import router as system_router
from app.api.tiktok import router as tiktok_router
from app.api.variants import router as variants_router
from app.config import (
    WORKSPACE_ROOT,
    ensure_ffmpeg_in_path,
    resolve_ffmpeg_path,
    resolve_ffprobe_path,
    settings,
)
from app.core.subprocess_utils import install_windows_no_window_patch

install_windows_no_window_patch()
ensure_ffmpeg_in_path()

app = FastAPI(
    title="ShortVideo 9:16 Automation System API",
    version="2.0.0",
    description="Local-First 9:16 short video search, dubbing, masking, and variant generation.",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:3000",
        "http://127.0.0.1:3000",
    ],
    allow_origin_regex=r"^https?://(localhost|127\.0\.0\.1)(:\d+)?$",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(search_router)
app.include_router(jobs_router)
app.include_router(dubbing_router)
app.include_router(masking_router)
app.include_router(opencut_router)
app.include_router(variants_router)
app.include_router(system_router)
app.include_router(tiktok_router)
app.include_router(batch_router)


@app.get("/api/health")
async def get_health() -> dict[str, object]:
    ffmpeg_path = resolve_ffmpeg_path()
    ffprobe_path = resolve_ffprobe_path()
    return {
        "status": "ok",
        "ffmpeg_ok": bool(ffmpeg_path),
        "ffprobe_ok": bool(ffprobe_path),
        "ffmpeg_path": ffmpeg_path,
        "ffprobe_path": ffprobe_path,
        "gemini_configured": bool(settings.gemini_api_key.strip()),
        "elevenlabs_configured": bool(settings.elevenlabs_api_key.strip()),
        "meta_token_configured": bool(settings.meta_ad_access_token.strip()),
    }


FRONTEND_DIST_DIR = WORKSPACE_ROOT / "frontend" / "dist"
FRONTEND_ASSETS_DIR = FRONTEND_DIST_DIR / "assets"

if FRONTEND_ASSETS_DIR.exists():
    app.mount("/assets", StaticFiles(directory=str(FRONTEND_ASSETS_DIR)), name="frontend-assets")


def _serve_spa_entry() -> FileResponse:
    index_file = FRONTEND_DIST_DIR / "index.html"
    if not index_file.exists():
        raise HTTPException(
            status_code=503,
            detail="Frontend chưa được build (frontend/dist/index.html không tồn tại). Hãy chạy npm run build trong frontend/.",
        )
    return FileResponse(str(index_file))


@app.get("/", include_in_schema=False)
async def serve_frontend_root() -> FileResponse:
    return _serve_spa_entry()


@app.get("/{full_path:path}", include_in_schema=False)
async def serve_frontend_spa(full_path: str) -> FileResponse:
    if full_path.startswith("api/") or full_path == "api":
        raise HTTPException(status_code=404, detail="API endpoint not found")
    candidate = (FRONTEND_DIST_DIR / full_path).resolve()
    dist_root = FRONTEND_DIST_DIR.resolve()
    if (
        candidate != dist_root
        and dist_root in candidate.parents
        and candidate.exists()
        and candidate.is_file()
    ):
        return FileResponse(str(candidate))
    return _serve_spa_entry()
