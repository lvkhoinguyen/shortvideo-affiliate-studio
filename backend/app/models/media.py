from __future__ import annotations

from typing import Optional

from pydantic import BaseModel


class VideoMeta(BaseModel):
    width: int
    height: int
    duration: float
    fps: float
    video_codec: str
    audio_codec: Optional[str] = None
    pix_fmt: Optional[str] = None
    size_bytes: int
    aspect_ratio: float
    is_vertical_9_16: bool
    is_short: bool
    has_faststart: Optional[bool] = None
