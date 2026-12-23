from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel

from app.core.job_store import JobRecord
from app.models.media import VideoMeta


class OpenCutHealthResponse(BaseModel):
    running: bool
    url: str
    health_endpoint: Optional[str] = None
    opencut_dir_configured: bool
    opencut_dir_exists: bool
    message: str


class OpenCutLaunchRequest(BaseModel):
    auto_start: bool = True
    source_artifact: Literal["auto", "master", "dubbed", "source"] = "auto"


class OpenCutLaunchResponse(BaseModel):
    ok: bool
    running: bool
    started_new_process: bool
    editor_url: Optional[str] = None
    import_path: str
    sidecar_created: bool
    probe_meta: VideoMeta
    message: str


class Stage4FinalizeRequest(BaseModel):
    source: Literal["master", "opencut_export"] = "master"


class Stage4ImportPathRequest(BaseModel):
    file_path: str


class Stage4FinalizeResponse(BaseModel):
    job_id: str
    job: JobRecord
    stage5_input: str
    stage5_video_url: str
    probe_meta: VideoMeta


class Stage4StateResponse(BaseModel):
    job_id: str
    has_master: bool
    master_video_url: Optional[str] = None
    master_meta: Optional[VideoMeta] = None
    has_opencut_export: bool
    opencut_export_url: Optional[str] = None
    opencut_export_meta: Optional[VideoMeta] = None
    active_stage5_input: Optional[str] = None
    active_stage5_url: Optional[str] = None
    opencut_health: OpenCutHealthResponse
