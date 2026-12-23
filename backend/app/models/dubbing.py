from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field

from app.core.job_store import JobRecord
from app.models.media import VideoMeta

Gender = Literal["male", "female"]
AudioMode = Literal["keep_bgm", "mute_original"]


class VoiceOption(BaseModel):
    short_name: str
    friendly_name: str
    locale: str
    language_code: str
    gender: Gender
    provider: str = "edge"


class LanguageOption(BaseModel):
    code: str
    name: str
    native_name: str
    default_male_voice: str
    default_female_voice: str


class SpeakerProfile(BaseModel):
    speaker_id: str
    label: str
    gender: Gender
    median_f0_hz: Optional[float] = None
    gender_confidence: float = 0.0
    voice_id: str = ""
    rate: str = "+0%"
    pitch: str = "+0Hz"
    segment_count: int = 0


class TranscriptSegment(BaseModel):
    id: int
    start: float
    end: float
    speaker_id: str = "SPEAKER_00"
    text: str
    translated_text: str = ""


class AsrResult(BaseModel):
    job_id: str
    source_language: str
    asr_engine: str
    diarization_engine: str
    duration: float
    speakers: list[SpeakerProfile]
    segments: list[TranscriptSegment]
    asr_hash: str
    cached: bool = False


class AnalyzeRequest(BaseModel):
    force_reanalyze: bool = False
    max_speakers: int = Field(default=4, ge=1, le=8)
    prefer_youtube_transcript: bool = True


class TranslateRequest(BaseModel):
    target_language: str
    force_retranslate: bool = False


class TranslateResponse(BaseModel):
    job_id: str
    source_language: str
    target_language: str
    translator_engine: str
    speakers: list[SpeakerProfile]
    segments: list[TranscriptSegment]
    cached: bool = False


class SeparateAudioRequest(BaseModel):
    force_reseparate: bool = False
    engine: Literal["auto", "audio_separator", "demucs", "ffmpeg_fallback"] = "auto"


class SeparateAudioResponse(BaseModel):
    job_id: str
    engine_used: str
    bgm_url: str
    vocals_url: str
    cached: bool = False


class VoiceSampleRequest(BaseModel):
    voice_id: str
    text: str = "Xin chào, đây là giọng đọc thử nghiệm cho video ngắn."
    rate: str = "+0%"
    pitch: str = "+0Hz"


class DubRenderRequest(BaseModel):
    target_language: str
    audio_mode: AudioMode = "keep_bgm"
    bgm_volume: float = Field(default=0.30, ge=0.0, le=1.0)
    bgm_ducking: bool = True
    speakers: list[SpeakerProfile]
    segments: list[TranscriptSegment]


class CacheReport(BaseModel):
    asr_cached: bool
    bgm_cached: bool
    tts_segments_reused: int
    tts_segments_generated: int


class ClaimViolationModel(BaseModel):
    segment_id: int
    field: str
    matched: str
    reason: str
    severity: Literal["block", "warn"]
    suggestion: str


class ClaimValidateRequest(BaseModel):
    segments: list[TranscriptSegment]
    auto_clean: bool = False
    use_llm: bool = True


class ClaimValidateResponse(BaseModel):
    is_clean: bool
    violations: list[ClaimViolationModel] = Field(default_factory=list)
    cleaned_segments: list[TranscriptSegment] = Field(default_factory=list)
    rewrite_engine: str = "none"


class DubRenderResponse(BaseModel):
    job_id: str
    job: JobRecord
    dubbed_video_url: str
    audio_final_url: str
    bgm_url: Optional[str] = None
    probe_meta: VideoMeta
    cache_report: CacheReport


class Stage2StateResponse(BaseModel):
    job_id: str
    asr: Optional[AsrResult] = None
    target_language: str = "vi"
    audio_mode: AudioMode = "keep_bgm"
    bgm_volume: float = 0.30
    bgm_ducking: bool = True
    speakers: list[SpeakerProfile] = Field(default_factory=list)
    segments: list[TranscriptSegment] = Field(default_factory=list)
    has_bgm: bool = False
    bgm_url: Optional[str] = None
    has_dubbed: bool = False
    dubbed_video_url: Optional[str] = None
    dubbed_meta: Optional[VideoMeta] = None
