from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field

from app.core.job_store import JobRecord
from app.models.media import VideoMeta

RegionKind = Literal["hardsub", "watermark", "manual"]
MaskMethod = Literal["boxblur", "delogo", "drawbox", "inpaint"]
SubtitleStyle = Literal[
    "classic_box",
    "outline_bold",
    "karaoke_highlight",
    "tiktok_pop",
    "minimal_clean",
    "science_yellow",
]
SubtitlePosition = Literal["bottom", "middle", "top"]
CornerPosition = Literal["top_left", "top_right", "bottom_left", "bottom_right"]
CenterPosition = Literal["top_center", "bottom_center"]


class SubtitleBurnConfig(BaseModel):
    enabled: bool = False
    style: SubtitleStyle = "classic_box"
    position: SubtitlePosition = "bottom"
    target_language: str = ""
    font_scale: float = Field(default=1.0, ge=0.6, le=1.6)


class MarketingOverlayConfig(BaseModel):
    watermark_text: str = ""
    watermark_position: CornerPosition = "top_right"
    price_badge_text: str = ""
    price_badge_position: CornerPosition = "top_left"
    social_proof_text: str = ""
    social_proof_position: CenterPosition = "top_center"


class MaskRegion(BaseModel):
    id: str
    kind: RegionKind = "hardsub"
    label: str
    x: int
    y: int
    w: int
    h: int
    norm_x: float = 0.0
    norm_y: float = 0.0
    norm_w: float = 0.0
    norm_h: float = 0.0
    always_on: bool = True
    start_time: float = 0.0
    end_time: float = 0.0
    active_intervals: list[tuple[float, float]] = Field(default_factory=list)
    method: MaskMethod = "inpaint"
    blur_strength: int = Field(default=22, ge=4, le=60)
    fill_color: str = "black@0.85"
    enabled: bool = True
    sample_texts: list[str] = Field(default_factory=list)
    hit_count: int = 0
    confidence: float = 0.0


class MaskDetectRequest(BaseModel):
    force_redetect: bool = False
    sample_fps: float = Field(default=2.0, ge=0.25, le=4.0)
    padding_px: int = Field(default=10, ge=0, le=60)
    min_confidence: float = Field(default=0.45, ge=0.1, le=0.95)


class MaskDetectResponse(BaseModel):
    job_id: str
    video_width: int
    video_height: int
    duration: float
    frames_scanned: int
    ocr_engine: str
    preview_frame_url: str
    regions: list[MaskRegion]
    cached: bool = False


class MaskRegionsUpdateRequest(BaseModel):
    regions: list[MaskRegion]


class MaskRenderRequest(BaseModel):
    regions: list[MaskRegion]
    use_stage2_audio: bool = True
    default_method: Optional[MaskMethod] = None
    subtitle: Optional[SubtitleBurnConfig] = None
    overlay: Optional[MarketingOverlayConfig] = None
    smart_crop_edge_watermarks: bool = True


class MaskRenderResponse(BaseModel):
    job_id: str
    job: JobRecord
    master_video_url: str
    probe_meta: VideoMeta
    regions_applied: int
    audio_source: str
    subtitle_burned: bool = False
    overlays_applied: int = 0


class Stage3StateResponse(BaseModel):
    job_id: str
    video_width: int
    video_height: int
    duration: float
    has_mask_regions: bool
    preview_frame_url: Optional[str] = None
    regions: list[MaskRegion] = Field(default_factory=list)
    has_stage2_audio: bool = False
    has_master: bool = False
    master_video_url: Optional[str] = None
    master_meta: Optional[VideoMeta] = None
    available_subtitle_languages: list[str] = Field(default_factory=list)
    has_subtitles: bool = False
