from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field

TikTokPrivacy = Literal["public", "friends", "private"]
TikTokPublishMode = Literal["auto_post", "prefill_review"]
TikTokPublishStatus = Literal[
    "queued",
    "validating",
    "launching_browser",
    "login_required",
    "uploading",
    "filling_caption",
    "awaiting_user_post",
    "posting",
    "published",
    "failed",
]


class TikTokVideoPreflight(BaseModel):
    ready: bool
    warnings: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    width: Optional[int] = None
    height: Optional[int] = None
    duration: Optional[float] = None
    size_bytes: int = 0
    video_codec: str = ""
    audio_codec: Optional[str] = None
    has_faststart: bool = False


class TikTokPublishRequest(BaseModel):
    job_id: str = Field(..., min_length=1, max_length=128)
    relative_path: str = Field(..., min_length=1, max_length=512)
    caption: str = Field(default="", max_length=2200)
    privacy: TikTokPrivacy = "public"
    mode: TikTokPublishMode = "prefill_review"


class TikTokPublishTaskRecord(BaseModel):
    publish_id: str
    job_id: str
    relative_path: str
    filename: str
    caption: str
    privacy: TikTokPrivacy
    mode: TikTokPublishMode
    status: TikTokPublishStatus
    detail: str
    error: Optional[str] = None
    created_at: str
    updated_at: str
    published_at: Optional[str] = None


class TikTokAccountStatusResponse(BaseModel):
    connected: bool
    account_name: str = ""
    last_login_at: Optional[str] = None
    playwright_available: bool
    chromium_installed: bool
    profile_path: str
    login_in_progress: bool
    login_message: str = ""
    active_publish: Optional[TikTokPublishTaskRecord] = None
    recent_publishes: list[TikTokPublishTaskRecord] = Field(default_factory=list)


class TikTokOpenStudioRequest(BaseModel):
    job_id: str = Field(..., min_length=1, max_length=128)
    relative_path: str = Field(..., min_length=1, max_length=512)


class TikTokOpenStudioResponse(BaseModel):
    opened_browser: bool
    opened_folder: bool
    file_path: str
    studio_url: str
