from __future__ import annotations

import base64
import re
import time
from typing import Any, Optional

import httpx

from app.config import settings
from app.models.dubbing import Gender, VoiceOption

ELEVENLABS_PREFIX = "elevenlabs:"
ELEVENLABS_BASE_URL = "https://api.elevenlabs.io/v1"
ELEVENLABS_MODELS: tuple[str, ...] = (
    "eleven_flash_v2_5",
    "eleven_v3",
    "eleven_turbo_v2_5",
    "eleven_multilingual_v2",
)
DEFAULT_ELEVENLABS_MODEL = "eleven_flash_v2_5"

_VOICE_CACHE_TTL_S = 300.0
_VOICE_CACHE: tuple[float, list[VoiceOption]] = (0.0, [])

_CURATED_FALLBACK_VOICES: list[tuple[str, str, Gender, str]] = [
    ("21m00Tcm4TlvDq8ikWAM", "Rachel", "female", "Calm / Storytelling"),
    ("9BWtsMINqrJLrRacOk9x", "Aria", "female", "Expressive / Social"),
    ("EXAVITQu4vr4xnSDxMaL", "Sarah", "female", "Soft / Review"),
    ("pNInz6obpgDQGcFmaJgB", "Adam", "male", "Deep / Narration"),
    ("TX3LPaxmHKxFdv7VOQHJ", "Liam", "male", "Energetic / Creator"),
    ("JBFqnCBsd6RMkjVDRZzb", "George", "male", "Warm / Documentary"),
]

_MULTILINGUAL_TARGET_LANGS: tuple[str, ...] = ("vi", "en", "zh", "ja", "ko", "th", "id")
_RATE_PCT_RE = re.compile(r"([+-]?\d+)\s*%")


def is_elevenlabs_configured() -> bool:
    return bool((settings.elevenlabs_api_key or "").strip())


def is_elevenlabs_voice(voice_id: str) -> bool:
    return (voice_id or "").strip().startswith(ELEVENLABS_PREFIX)


def strip_elevenlabs_prefix(voice_id: str) -> str:
    vid = (voice_id or "").strip()
    if vid.startswith(ELEVENLABS_PREFIX):
        return vid[len(ELEVENLABS_PREFIX) :].strip()
    return vid


def resolve_elevenlabs_model(model_id: str = "") -> str:
    cand = (model_id or settings.elevenlabs_model or DEFAULT_ELEVENLABS_MODEL).strip()
    return cand or DEFAULT_ELEVENLABS_MODEL


def invalidate_elevenlabs_voice_cache() -> None:
    global _VOICE_CACHE
    _VOICE_CACHE = (0.0, [])


def parse_rate_to_elevenlabs_speed(rate: str) -> float:
    """Convert Edge-TTS style rate string (e.g. '+15%', '-10%') into ElevenLabs speed [0.7, 1.2]."""
    raw = (rate or "").strip()
    if not raw:
        return 1.0
    m = _RATE_PCT_RE.search(raw)
    if not m:
        return 1.0
    try:
        pct = float(m.group(1))
    except ValueError:
        return 1.0
    speed = 1.0 + (pct / 100.0)
    return round(max(0.7, min(1.2, speed)), 3)


def _infer_gender_from_labels(labels: dict[str, Any]) -> Gender:
    g = str(labels.get("gender") or "").strip().lower()
    if g in ("male", "man", "boy", "nam"):
        return "male"
    return "female"


def _build_voice_options_from_raw(raw_voices: list[dict[str, Any]]) -> list[VoiceOption]:
    out: list[VoiceOption] = []
    seen_ids: set[str] = set()
    for v in raw_voices:
        vid = str(v.get("voice_id") or "").strip()
        name = str(v.get("name") or vid).strip()
        if not vid or vid in seen_ids:
            continue
        seen_ids.add(vid)
        labels = v.get("labels") if isinstance(v.get("labels"), dict) else {}
        gender = _infer_gender_from_labels(labels)
        meta_tag = (
            str(labels.get("accent") or "").strip()
            or str(labels.get("description") or "").strip()
            or str(v.get("category") or "premade").strip()
        )
        friendly = f"{name} (ElevenLabs · {meta_tag})" if meta_tag else f"{name} (ElevenLabs)"
        for lang_code in _MULTILINGUAL_TARGET_LANGS:
            out.append(
                VoiceOption(
                    short_name=f"{ELEVENLABS_PREFIX}{vid}",
                    friendly_name=friendly,
                    locale=f"{lang_code}-MULTILINGUAL",
                    language_code=lang_code,
                    gender=gender,
                    provider="elevenlabs",
                )
            )
    return out


def _curated_fallback_options() -> list[VoiceOption]:
    out: list[VoiceOption] = []
    for vid, name, gender, desc in _CURATED_FALLBACK_VOICES:
        friendly = f"{name} (ElevenLabs · {desc})"
        for lang_code in _MULTILINGUAL_TARGET_LANGS:
            out.append(
                VoiceOption(
                    short_name=f"{ELEVENLABS_PREFIX}{vid}",
                    friendly_name=friendly,
                    locale=f"{lang_code}-MULTILINGUAL",
                    language_code=lang_code,
                    gender=gender,
                    provider="elevenlabs",
                )
            )
    return out


def list_elevenlabs_voice_options() -> list[VoiceOption]:
    """List ElevenLabs voices when ELEVENLABS_API_KEY is configured (cached 300s)."""
    global _VOICE_CACHE
    if not is_elevenlabs_configured():
        return []

    now = time.monotonic()
    cached_ts, cached_list = _VOICE_CACHE
    if cached_list and (now - cached_ts) < _VOICE_CACHE_TTL_S:
        return list(cached_list)

    api_key = settings.elevenlabs_api_key.strip()
    try:
        resp = httpx.get(
            f"{ELEVENLABS_BASE_URL}/voices",
            headers={"xi-api-key": api_key, "Accept": "application/json"},
            timeout=6.0,
        )
        if resp.status_code == 200:
            payload = resp.json()
            raw_voices = payload.get("voices") if isinstance(payload, dict) else []
            if isinstance(raw_voices, list) and raw_voices:
                opts = _build_voice_options_from_raw(raw_voices[:25])
                if opts:
                    _VOICE_CACHE = (now, opts)
                    return list(opts)
    except Exception:
        pass

    fallback = _curated_fallback_options()
    _VOICE_CACHE = (now, fallback)
    return list(fallback)


def _raise_for_elevenlabs_status(resp: httpx.Response) -> None:
    if resp.status_code < 400:
        return
    if resp.status_code == 401:
        raise RuntimeError("ElevenLabs API key không hợp lệ hoặc đã hết hạn (HTTP 401).")
    if resp.status_code in (402, 429):
        raise RuntimeError(
            f"ElevenLabs vượt giới hạn quota/tốc độ (HTTP {resp.status_code}). "
            "Hãy kiểm tra credit hoặc chuyển sang VieNeu-TTS offline."
        )
    detail = ""
    try:
        j = resp.json()
        if isinstance(j, dict):
            d = j.get("detail")
            if isinstance(d, dict):
                detail = str(d.get("message") or d.get("status") or "")
            elif d:
                detail = str(d)
    except Exception:
        detail = resp.text[:200]
    raise RuntimeError(f"ElevenLabs TTS lỗi HTTP {resp.status_code}: {detail}")


async def synthesize_elevenlabs_mp3(
    voice_id: str,
    text: str,
    *,
    rate: str = "+0%",
    model_id: str = "",
    stability: float = 0.5,
    similarity_boost: float = 0.75,
    style: float = 0.25,
) -> bytes:
    """Synthesize MP3 audio via ElevenLabs REST API."""
    api_key = (settings.elevenlabs_api_key or "").strip()
    if not api_key:
        raise RuntimeError("Chưa cấu hình ELEVENLABS_API_KEY trong Cài đặt API (.env).")
    raw_id = strip_elevenlabs_prefix(voice_id)
    if not raw_id:
        raise RuntimeError("Thiếu ElevenLabs voice_id.")

    chosen_model = resolve_elevenlabs_model(model_id)
    speed = parse_rate_to_elevenlabs_speed(rate)
    payload: dict[str, Any] = {
        "text": text,
        "model_id": chosen_model,
        "voice_settings": {
            "stability": stability,
            "similarity_boost": similarity_boost,
            "style": style,
            "use_speaker_boost": True,
            "speed": speed,
        },
    }
    headers = {
        "xi-api-key": api_key,
        "Content-Type": "application/json",
        "Accept": "audio/mpeg",
    }
    url = f"{ELEVENLABS_BASE_URL}/text-to-speech/{raw_id}"
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(
            url,
            params={"output_format": "mp3_44100_128"},
            headers=headers,
            json=payload,
        )
    _raise_for_elevenlabs_status(resp)
    audio_bytes = resp.content
    if not audio_bytes:
        raise RuntimeError("ElevenLabs trả về dữ liệu âm thanh rỗng.")
    return audio_bytes


def alignment_to_word_timestamps(alignment: Optional[dict[str, Any]]) -> list[dict[str, Any]]:
    """Convert ElevenLabs character alignment arrays into word-level [{word, start, end}] timestamps."""
    if not isinstance(alignment, dict):
        return []
    chars = alignment.get("characters") or []
    starts = alignment.get("character_start_times_seconds") or []
    ends = alignment.get("character_end_times_seconds") or []
    n = min(len(chars), len(starts), len(ends))
    if n <= 0:
        return []

    words: list[dict[str, Any]] = []
    cur_chars: list[str] = []
    cur_start: Optional[float] = None
    cur_end: float = 0.0

    for i in range(n):
        ch = str(chars[i])
        st = float(starts[i])
        en = float(ends[i])
        if ch.isspace():
            if cur_chars and cur_start is not None:
                words.append(
                    {
                        "word": "".join(cur_chars),
                        "start": round(cur_start, 3),
                        "end": round(max(cur_start, cur_end), 3),
                    }
                )
                cur_chars = []
                cur_start = None
        else:
            if cur_start is None:
                cur_start = st
            cur_chars.append(ch)
            cur_end = en

    if cur_chars and cur_start is not None:
        words.append(
            {
                "word": "".join(cur_chars),
                "start": round(cur_start, 3),
                "end": round(max(cur_start, cur_end), 3),
            }
        )
    return words


async def synthesize_elevenlabs_with_timestamps(
    voice_id: str,
    text: str,
    *,
    rate: str = "+0%",
    model_id: str = "",
    stability: float = 0.5,
    similarity_boost: float = 0.75,
    style: float = 0.25,
) -> tuple[bytes, list[dict[str, Any]]]:
    """Synthesize MP3 + word-level timestamps using ElevenLabs /with-timestamps endpoint."""
    api_key = (settings.elevenlabs_api_key or "").strip()
    if not api_key:
        raise RuntimeError("Chưa cấu hình ELEVENLABS_API_KEY trong Cài đặt API (.env).")
    raw_id = strip_elevenlabs_prefix(voice_id)
    if not raw_id:
        raise RuntimeError("Thiếu ElevenLabs voice_id.")

    chosen_model = resolve_elevenlabs_model(model_id)
    speed = parse_rate_to_elevenlabs_speed(rate)
    payload: dict[str, Any] = {
        "text": text,
        "model_id": chosen_model,
        "voice_settings": {
            "stability": stability,
            "similarity_boost": similarity_boost,
            "style": style,
            "use_speaker_boost": True,
            "speed": speed,
        },
    }
    headers = {
        "xi-api-key": api_key,
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    url = f"{ELEVENLABS_BASE_URL}/text-to-speech/{raw_id}/with-timestamps"
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(
            url,
            params={"output_format": "mp3_44100_128"},
            headers=headers,
            json=payload,
        )
    _raise_for_elevenlabs_status(resp)
    data = resp.json()
    b64 = str(data.get("audio_base64") or "")
    if not b64:
        raise RuntimeError("ElevenLabs /with-timestamps không trả về audio_base64.")
    audio_bytes = base64.b64decode(b64)
    alignment = data.get("normalized_alignment") or data.get("alignment")
    return audio_bytes, alignment_to_word_timestamps(alignment)
