from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

from app.core.job_store import JobRecord
from app.models.media import VideoMeta

Platform = Literal[
    "youtube",
    "douyin",
    "bilibili",
    "facebook_ads",
    "instagram",
    "pinterest",
    "pexels",
    "pixabay",
    "coverr",
    "mixkit",
    "peertube",
    "tiktok",
    "xiaohongshu",
    "facebook_reels",
    "vimeo",
    "x_twitter",
]
ReviewStatus = Literal["pending", "approved", "rejected"]
FbAdType = Literal["all", "political_and_issue_ads"]
FbSortBy = Literal["relevance", "total_impressions"]


class UnifiedVideoItem(BaseModel):
    id: str
    platform: Platform
    title: str
    url: str
    preview_url: Optional[str] = None
    thumbnail: str = ""
    channel: str = "Unknown"
    channel_url: str = ""
    duration: float
    duration_formatted: str = "00:00"
    width: Optional[int] = None
    height: Optional[int] = None
    aspect_ratio: Optional[float] = None
    is_vertical: bool = True
    will_auto_crop_9_16: bool = False
    views: Optional[int] = None
    views_formatted: str = ""
    upload_date: str = ""
    raw_meta: dict[str, Any] = Field(default_factory=dict)


class SearchRequest(BaseModel):
    query: str = ""
    platforms: list[Platform] = Field(
        default_factory=lambda: ["youtube", "douyin", "bilibili", "facebook_ads"]
    )
    limit_per_platform: int = Field(default=8, ge=1, le=100)
    country: str = "VN"
    auto_translate_cn: bool = True
    allow_bilibili_landscape: bool = False
    allow_fb_ads_landscape: bool = False
    allow_open_landscape: bool = True
    fb_ad_type: FbAdType = "all"
    fb_sort_by: FbSortBy = "relevance"
    save_collection: bool = False
    collection_id: Optional[str] = None
    collection_topic: Optional[str] = None
    affiliate_mode: bool = False


class PlatformStatus(BaseModel):
    ok: bool
    count: int
    mode: str
    warning: Optional[str] = None


class SearchCollectionItem(BaseModel):
    item: UnifiedVideoItem
    review_status: ReviewStatus = "pending"
    note: str = ""
    added_at: str
    job_id: Optional[str] = None


class SearchCollectionRecord(BaseModel):
    collection_id: str
    topic: str
    query: str
    cn_query_used: Optional[str] = None
    platforms: list[Platform] = Field(default_factory=list)
    country: str = "VN"
    fb_ad_type: FbAdType = "all"
    fb_sort_by: FbSortBy = "relevance"
    created_at: str
    updated_at: str
    platform_status: dict[Platform, PlatformStatus] = Field(default_factory=dict)
    items: list[SearchCollectionItem] = Field(default_factory=list)


class SearchCollectionSummary(BaseModel):
    collection_id: str
    topic: str
    query: str
    created_at: str
    updated_at: str
    platforms: list[Platform] = Field(default_factory=list)
    total_count: int = 0
    pending_count: int = 0
    approved_count: int = 0
    rejected_count: int = 0
    downloaded_count: int = 0


class UpdateCollectionRequest(BaseModel):
    topic: Optional[str] = None
    remove_rejected: bool = False


class UpdateCollectionItemRequest(BaseModel):
    review_status: Optional[ReviewStatus] = None
    note: Optional[str] = None
    job_id: Optional[str] = None


class CollectionItemKey(BaseModel):
    platform: Platform
    id: str


class BulkReviewRequest(BaseModel):
    review_status: ReviewStatus
    items: Optional[list[CollectionItemKey]] = None


class SearchResponse(BaseModel):
    query: str
    effective_search_query: Optional[str] = None
    cn_query_used: Optional[str] = None
    total: int
    items: list[UnifiedVideoItem]
    platform_status: dict[Platform, PlatformStatus]
    collection_id: Optional[str] = None
    collection: Optional[SearchCollectionRecord] = None


class ImageAnalysisResponse(BaseModel):
    product_name: str
    category: str
    visual_features: list[str] = Field(default_factory=list)
    search_keywords: list[str] = Field(default_factory=list)
    suggested_hashtags: list[str] = Field(default_factory=list)
    recommended_query: str


class SelectVideoRequest(BaseModel):
    item: UnifiedVideoItem
    auto_crop_to_9_16: bool = False
    collection_id: Optional[str] = None


class SelectVideoResponse(BaseModel):
    job_id: str
    job: JobRecord
    probe_meta: VideoMeta
    video_url: str
