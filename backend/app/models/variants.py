from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field

from app.models.media import VideoMeta

TikTokGoal = Literal["growth_follow", "affiliate_review", "balanced"]


class OriginalityCheckItem(BaseModel):
    key: str
    label: str
    passed: bool
    points: int
    max_points: int
    detail: str = ""


class TikTokPublishKitResponse(BaseModel):
    job_id: str
    tiktok_goal: TikTokGoal = "growth_follow"
    topic: str
    originality_score: int = 0
    originality_level: str = "Cần tối ưu"
    checklist: list[OriginalityCheckItem] = Field(default_factory=list)
    hook_titles: list[str] = Field(default_factory=list)
    caption: str = ""
    hashtags: list[str] = Field(default_factory=list)
    pinned_comment: str = ""
    growth_tips: list[str] = Field(default_factory=list)
    variant_captions: dict[str, str] = Field(default_factory=dict)


class SceneShot(BaseModel):
    scene_id: int
    start: float
    end: float
    duration: float
    role_hint: Literal["hook", "body", "cta"] = "body"
    transcript_snippet: str = ""
    thumbnail_url: Optional[str] = None


class SceneDetectionResponse(BaseModel):
    job_id: str
    source_video: str
    duration: float
    detection_method: str
    scenes: list[SceneShot]
    cached: bool = False


class VariantScriptSegment(BaseModel):
    scene_id: int
    role: str
    text: str


class VariantPlan(BaseModel):
    variant_index: int
    strategy: str
    title: str
    scene_order: list[int]
    script_segments: list[VariantScriptSegment]
    planner_engine: str


class VariantItem(BaseModel):
    variant_id: str
    filename: str
    video_url: str
    strategy: str
    title: str
    scene_order: list[int]
    script_segments: list[VariantScriptSegment]
    visual_preset: str
    planner_engine: str
    probe_meta: VideoMeta
    created_at: str
    originality_score: int = 0
    tiktok_caption: str = ""
    tiktok_hashtags: list[str] = Field(default_factory=list)


class SceneDetectRequest(BaseModel):
    force_redetect: bool = False
    threshold: float = Field(default=27.0, ge=5.0, le=60.0)


class VariantGenerateRequest(BaseModel):
    count: int = Field(default=1, ge=1, le=10)
    target_language: str = "vi"
    voice_id: str = ""
    rate: str = "+0%"
    keep_bgm: bool = True
    bgm_volume: float = Field(default=0.25, ge=0.0, le=1.0)
    enable_visual_variations: bool = True
    enable_anti_fingerprint: bool = True
    tiktok_goal: TikTokGoal = "growth_follow"
    product_cta_hint: str = ""
    append: bool = False
    force_redetect_scenes: bool = False


class VariantGenerateResponse(BaseModel):
    job_id: str
    scenes_cached: bool
    planner_engine: str
    generated_count: int
    variants: list[VariantItem]


class BatchDownloadRequest(BaseModel):
    variant_ids: list[str]
    as_zip: bool = False


class Stage5StateResponse(BaseModel):
    job_id: str
    master_input_name: Optional[str] = None
    master_video_url: Optional[str] = None
    master_meta: Optional[VideoMeta] = None
    has_bgm: bool = False
    default_target_language: str = "vi"
    default_voice_id: str = ""
    scenes: list[SceneShot] = Field(default_factory=list)
    variants: list[VariantItem] = Field(default_factory=list)
