from __future__ import annotations

import os
import subprocess
import sys
import webbrowser
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.config import WORKSPACE_ROOT, resolve_ffmpeg_path, resolve_ffprobe_path, settings

router = APIRouter(prefix="/api/system", tags=["system"])

_ENV_KEY_MAP: list[tuple[str, str]] = [
    ("gemini_api_key", "GEMINI_API_KEY"),
    ("gemini_base_url", "GEMINI_BASE_URL"),
    ("gemini_model", "GEMINI_MODEL"),
    ("groq_api_key", "GROQ_API_KEY"),
    ("elevenlabs_api_key", "ELEVENLABS_API_KEY"),
    ("elevenlabs_model", "ELEVENLABS_MODEL"),
    ("meta_ad_access_token", "META_AD_ACCESS_TOKEN"),
    ("meta_ad_country", "META_AD_COUNTRY"),
    ("pexels_api_key", "PEXELS_API_KEY"),
    ("pixabay_api_key", "PIXABAY_API_KEY"),
    ("douyin_cookie", "DOUYIN_COOKIE"),
    ("bilibili_cookie", "BILIBILI_COOKIE"),
    ("instagram_cookie", "INSTAGRAM_COOKIE"),
    ("pinterest_cookie", "PINTEREST_COOKIE"),
    ("tiktok_cookie", "TIKTOK_COOKIE"),
    ("xiaohongshu_cookie", "XIAOHONGSHU_COOKIE"),
    ("opencut_url", "OPENCUT_URL"),
    ("opencut_dir", "OPENCUT_DIR"),
    ("whisper_model", "WHISPER_MODEL"),
    ("ollama_base_url", "OLLAMA_BASE_URL"),
    ("ollama_model", "OLLAMA_MODEL"),
    ("ollama_vision_model", "OLLAMA_VISION_MODEL"),
    ("data_dir", "DATA_DIR"),
]


class SystemSettingsPayload(BaseModel):
    gemini_api_key: str = ""
    gemini_base_url: str = ""
    gemini_model: str = ""
    groq_api_key: str = ""
    elevenlabs_api_key: str = ""
    elevenlabs_model: str = "eleven_flash_v2_5"
    meta_ad_access_token: str = ""
    meta_ad_country: str = "VN"
    pexels_api_key: str = ""
    pixabay_api_key: str = ""
    douyin_cookie: str = ""
    bilibili_cookie: str = ""
    instagram_cookie: str = ""
    pinterest_cookie: str = ""
    tiktok_cookie: str = ""
    xiaohongshu_cookie: str = ""
    opencut_url: str = "http://localhost:3000"
    opencut_dir: str = ""
    whisper_model: str = "small"
    ollama_base_url: str = "http://127.0.0.1:11434"
    ollama_model: str = "qwen2.5:1.5b"
    ollama_vision_model: str = "qwen3-vl:2b-instruct"
    data_dir: str = "data"


class SystemSettingsResponse(SystemSettingsPayload):
    env_file_path: str
    jobs_dir_path: str
    ffmpeg_ok: bool
    ffprobe_ok: bool


class OpenFolderRequest(BaseModel):
    job_id: Optional[str] = Field(default=None, max_length=128)


class OpenFolderResponse(BaseModel):
    opened: bool
    path: str


class OpenUrlRequest(BaseModel):
    url: str = Field(..., min_length=1, max_length=2048)


class OpenUrlResponse(BaseModel):
    opened: bool
    url: str


def _env_path() -> Path:
    return WORKSPACE_ROOT / ".env"


def _format_env_value(value: str) -> str:
    clean = value.replace("\r", "").replace("\n", "")
    if any(ch in clean for ch in (" ", "#", '"', "'", ";", "=")):
        escaped = clean.replace('"', '\\"')
        return f'"{escaped}"'
    return clean


def _upsert_env_file(env_path: Path, updates: dict[str, str]) -> None:
    existing_lines: list[str] = []
    if env_path.exists():
        existing_lines = env_path.read_text(encoding="utf-8").splitlines()

    remaining = dict(updates)
    new_lines: list[str] = []

    for line in existing_lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in line:
            new_lines.append(line)
            continue
        key = line.split("=", 1)[0].strip()
        if key in remaining:
            val = remaining.pop(key)
            new_lines.append(f"{key}={_format_env_value(val)}")
        else:
            new_lines.append(line)

    if remaining:
        if new_lines and new_lines[-1].strip():
            new_lines.append("")
        for key, val in remaining.items():
            new_lines.append(f"{key}={_format_env_value(val)}")

    env_path.write_text("\n".join(new_lines).rstrip() + "\n", encoding="utf-8")


@router.get("/settings", response_model=SystemSettingsResponse)
async def get_system_settings() -> SystemSettingsResponse:
    return SystemSettingsResponse(
        gemini_api_key=settings.gemini_api_key,
        gemini_base_url=settings.gemini_base_url,
        gemini_model=settings.gemini_model,
        groq_api_key=settings.groq_api_key,
        elevenlabs_api_key=settings.elevenlabs_api_key,
        elevenlabs_model=settings.elevenlabs_model or "eleven_flash_v2_5",
        meta_ad_access_token=settings.meta_ad_access_token,
        meta_ad_country=settings.meta_ad_country,
        pexels_api_key=settings.pexels_api_key,
        pixabay_api_key=settings.pixabay_api_key,
        douyin_cookie=settings.douyin_cookie,
        bilibili_cookie=settings.bilibili_cookie,
        instagram_cookie=settings.instagram_cookie,
        pinterest_cookie=settings.pinterest_cookie,
        tiktok_cookie=settings.tiktok_cookie,
        xiaohongshu_cookie=settings.xiaohongshu_cookie,
        opencut_url=settings.opencut_url,
        opencut_dir=settings.opencut_dir,
        whisper_model=settings.whisper_model,
        ollama_base_url=settings.ollama_base_url,
        ollama_model=settings.ollama_model,
        ollama_vision_model=settings.ollama_vision_model,
        data_dir=settings.data_dir,
        env_file_path=str(_env_path()),
        jobs_dir_path=str(settings.jobs_path),
        ffmpeg_ok=bool(resolve_ffmpeg_path()),
        ffprobe_ok=bool(resolve_ffprobe_path()),
    )


@router.put("/settings", response_model=SystemSettingsResponse)
async def update_system_settings(payload: SystemSettingsPayload) -> SystemSettingsResponse:
    env_updates: dict[str, str] = {}
    for attr_name, env_key in _ENV_KEY_MAP:
        raw_val = getattr(payload, attr_name)
        cleaned = raw_val.strip() if attr_name != "data_dir" else (raw_val.strip() or "data")
        if attr_name == "meta_ad_country":
            cleaned = (cleaned or "VN").upper()
        if attr_name == "whisper_model":
            cleaned = cleaned or "small"
        if attr_name == "ollama_base_url":
            cleaned = cleaned or "http://127.0.0.1:11434"
        if attr_name == "ollama_model":
            cleaned = cleaned or "qwen2.5:1.5b"
        if attr_name == "elevenlabs_model":
            cleaned = cleaned or "eleven_flash_v2_5"
        if attr_name == "opencut_url":
            cleaned = cleaned or "http://localhost:3000"

        setattr(settings, attr_name, cleaned)
        os.environ[env_key] = cleaned
        env_updates[env_key] = cleaned

    from app.services.stage2_dubbing.elevenlabs_tts import invalidate_elevenlabs_voice_cache

    invalidate_elevenlabs_voice_cache()
    _upsert_env_file(_env_path(), env_updates)
    return await get_system_settings()


def _open_directory_native(target: Path) -> None:
    if os.name == "nt":
        os.startfile(str(target))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(target)])
    else:
        subprocess.Popen(["xdg-open", str(target)])


@router.post("/open-folder", response_model=OpenFolderResponse)
async def open_output_folder(payload: OpenFolderRequest | None = None) -> OpenFolderResponse:
    jobs_root = settings.jobs_path.resolve()
    target = jobs_root
    if payload and payload.job_id:
        candidate = (jobs_root / payload.job_id).resolve()
        if candidate != jobs_root and jobs_root not in candidate.parents:
            raise HTTPException(status_code=400, detail="Invalid job_id path")
        if candidate.exists():
            target = candidate

    target.mkdir(parents=True, exist_ok=True)
    try:
        _open_directory_native(target)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Không thể mở thư mục: {exc}") from exc

    return OpenFolderResponse(opened=True, path=str(target))


@router.post("/open-url", response_model=OpenUrlResponse)
async def open_external_url(payload: OpenUrlRequest) -> OpenUrlResponse:
    url = payload.url.strip()
    if not (url.startswith("http://") or url.startswith("https://")):
        raise HTTPException(status_code=400, detail="URL phải bắt đầu bằng http:// hoặc https://")
    try:
        webbrowser.open(url)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Không thể mở trình duyệt ngoài: {exc}") from exc
    return OpenUrlResponse(opened=True, url=url)
