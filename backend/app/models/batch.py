from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field

from app.models.dubbing import AudioMode
from app.models.masking import MaskMethod, SubtitleStyle
from app.models.search import Platform, UnifiedVideoItem

BatchItemStatus = Literal["queued", "running", "completed", "failed", "cancelled"]
BatchRunStatus = Literal["running", "completed", "completed_with_errors", "cancelled"]


class BatchStartRequest(BaseModel):
    collection_id: Optional[str] = None
    items: list[UnifiedVideoItem] = Field(min_length=1)
    approve_in_collection: bool = True
    max_stage: int = Field(default=5, ge=1, le=5)
    target_language: str = "vi"
    audio_mode: AudioMode = "keep_bgm"
    bgm_volume: float = Field(default=0.30, ge=0.0, le=1.0)
    bgm_ducking: bool = True
    auto_detect_masks: bool = True
    mask_method: MaskMethod = "inpaint"
    smart_crop_edge_watermarks: bool = True
    variant_count: int = Field(default=1, ge=1, le=10)
    enable_visual_variations: bool = True
    affiliate_mode: bool = False
    product_name: str = ""
    product_usp: str = ""
    product_price: str = ""
    product_cta_hint: str = ""
    burn_subtitles: bool = False
    subtitle_style: SubtitleStyle = "tiktok_pop"
    enable_affiliate_overlay: bool = False


class BatchItemProgress(BaseModel):
    key: str
    platform: Platform
    item_id: str
    title: str
    status: BatchItemStatus = "queued"
    current_stage: str = "queued"
    detail: Optional[str] = None
    job_id: Optional[str] = None
    variants_count: int = 0
    error: Optional[str] = None


class BatchRunRecord(BaseModel):
    batch_id: str
    collection_id: Optional[str] = None
    created_at: str
    updated_at: str
    status: BatchRunStatus = "running"
    max_stage: int = 5
    cancel_requested: bool = False
    total_count: int = 0
    completed_count: int = 0
    failed_count: int = 0
    current_index: int = 0
    items: list[BatchItemProgress] = Field(default_factory=list)
