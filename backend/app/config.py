from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Optional

from pydantic_settings import BaseSettings, SettingsConfigDict

WORKSPACE_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(WORKSPACE_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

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
    opencut_editor_path: str = "/editor"
    opencut_start_cmd: str = ""
    ffmpeg_path: str = ""
    ffprobe_path: str = ""
    data_dir: str = "data"
    whisper_model: str = "small"
    hf_token: str = ""
    ollama_base_url: str = "http://127.0.0.1:11434"
    ollama_model: str = "qwen2.5:1.5b"
    ollama_vision_model: str = "qwen3-vl:2b-instruct"

    @property
    def workspace_root(self) -> Path:
        return WORKSPACE_ROOT

    @property
    def data_path(self) -> Path:
        p = Path(self.data_dir)
        if not p.is_absolute():
            p = WORKSPACE_ROOT / p
        return p

    @property
    def jobs_path(self) -> Path:
        path = self.data_path / "jobs"
        path.mkdir(parents=True, exist_ok=True)
        return path

    @property
    def search_lists_path(self) -> Path:
        path = self.data_path / "search_lists"
        path.mkdir(parents=True, exist_ok=True)
        return path

    @property
    def tiktok_profile_path(self) -> Path:
        path = self.data_path / "tiktok_profile"
        path.mkdir(parents=True, exist_ok=True)
        return path

    @property
    def tiktok_state_path(self) -> Path:
        self.data_path.mkdir(parents=True, exist_ok=True)
        return self.data_path / "tiktok_publish_state.json"


settings = Settings()


def _resolve_binary(explicit: str, bin_name: str) -> Optional[str]:
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit))
    exe_name = f"{bin_name}.exe" if os.name == "nt" else bin_name
    candidates.append(WORKSPACE_ROOT / "bin" / exe_name)
    candidates.append(WORKSPACE_ROOT / "bin" / bin_name)

    for cand in candidates:
        if cand.exists() and cand.is_file():
            return str(cand)

    found = shutil.which(bin_name)
    return found


def resolve_ffmpeg_path() -> Optional[str]:
    return _resolve_binary(settings.ffmpeg_path, "ffmpeg")


def resolve_ffprobe_path() -> Optional[str]:
    return _resolve_binary(settings.ffprobe_path, "ffprobe")


def ensure_ffmpeg_in_path() -> Optional[str]:
    """Ensure the directory containing the resolved ffmpeg/ffprobe binaries is prepended to PATH."""
    ffmpeg = resolve_ffmpeg_path()
    ffprobe = resolve_ffprobe_path()

    dirs_to_prepend: list[str] = []
    seen_norms: set[str] = set()
    for exe in (ffmpeg, ffprobe):
        if not exe:
            continue
        exe_path = Path(exe)
        if not exe_path.is_file():
            continue
        parent = exe_path.resolve().parent
        if parent.is_dir():
            dir_str = str(parent)
            norm = os.path.normcase(os.path.normpath(dir_str))
            if norm not in seen_norms:
                seen_norms.add(norm)
                dirs_to_prepend.append(dir_str)

    if dirs_to_prepend:
        current_path = os.environ.get("PATH", "")
        existing = [p for p in current_path.split(os.pathsep) if p]
        target_norms = [os.path.normcase(os.path.normpath(d)) for d in dirs_to_prepend]
        front_norms = [os.path.normcase(os.path.normpath(p)) for p in existing[: len(dirs_to_prepend)]]
        if front_norms != target_norms:
            prepend_set = set(target_norms)
            remaining = [
                p for p in existing if os.path.normcase(os.path.normpath(p)) not in prepend_set
            ]
            os.environ["PATH"] = os.pathsep.join(dirs_to_prepend + remaining)

    return ffmpeg
