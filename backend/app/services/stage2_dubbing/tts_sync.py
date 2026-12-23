from __future__ import annotations

import asyncio
import hashlib
import re
import subprocess
import time
from pathlib import Path
from typing import Optional

import httpx
import numpy as np
import soundfile as sf

from app.config import resolve_ffmpeg_path
from app.models.dubbing import AudioMode, SpeakerProfile, TranscriptSegment
from app.services.stage2_dubbing.edge_style_presets import resolve_edge_style_voice
from app.services.stage2_dubbing.language_resolver import (
    CURATED_LANGUAGES,
    normalize_lang_code,
    pick_default_voice,
)
from app.services.stage2_dubbing.elevenlabs_tts import (
    is_elevenlabs_voice,
    synthesize_elevenlabs_mp3,
)
from app.services.stage2_dubbing.vieneu_tts import (
    is_vieneu_voice,
    synthesize_vieneu_mp3,
)

TARGET_SR = 44100
_LAST_EDGE_TTS_TS = 0.0
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f\u200b-\u200f\ufeff]")


def _sanitize_tts_text(text: str) -> str:
    """Strip control/zero-width chars and return empty string if no speakable alphanumeric chars remain."""
    cleaned = _CONTROL_CHARS_RE.sub(" ", text or "")
    cleaned = " ".join(cleaned.split()).strip()
    if not cleaned or not any(ch.isalnum() for ch in cleaned):
        return ""
    return cleaned


def _pick_alternate_voice(voice_id: str) -> Optional[str]:
    lang_code = normalize_lang_code((voice_id or "").split("-", 1)[0])
    for lang in CURATED_LANGUAGES:
        if lang.code == lang_code:
            if voice_id == lang.default_female_voice:
                return lang.default_male_voice
            if voice_id == lang.default_male_voice:
                return lang.default_female_voice
            return lang.default_female_voice
    return None


async def _synthesize_edge_once(
    voice_id: str,
    text: str,
    rate: str,
    pitch: str,
    timeout_s: float = 12.0,
) -> bytes:
    import inspect
    import socket

    import aiohttp
    import edge_tts

    async def _collect() -> bytes:
        sig = inspect.signature(edge_tts.Communicate.__init__)
        extra_kwargs: dict[str, object] = {}
        connector: Optional[aiohttp.TCPConnector] = None
        if "connector" in sig.parameters:
            connector = aiohttp.TCPConnector(family=socket.AF_INET)
            extra_kwargs["connector"] = connector
        if "connect_timeout" in sig.parameters:
            extra_kwargs["connect_timeout"] = 5
        if "max_retries" in sig.parameters:
            extra_kwargs["max_retries"] = 1
        try:
            comm = edge_tts.Communicate(
                text=text,
                voice=voice_id,
                rate=rate,
                pitch=pitch,
                **extra_kwargs,  # type: ignore[arg-type]
            )
            chunks: list[bytes] = []
            async for chunk in comm.stream():
                if chunk.get("type") == "audio":
                    chunks.append(chunk["data"])
            return b"".join(chunks)
        finally:
            if connector is not None:
                await connector.close()

    audio_bytes = await asyncio.wait_for(_collect(), timeout=timeout_s)
    if not audio_bytes:
        raise RuntimeError("Edge-TTS không trả về dữ liệu âm thanh.")
    return audio_bytes


async def _synthesize_google_tts_fallback(text: str, lang_code: str) -> bytes:
    tl = "zh-CN" if lang_code == "zh" else (lang_code or "en")
    words = text.split()
    chunks: list[str] = []
    cur = ""
    for word in words:
        if len(word) > 180:
            if cur:
                chunks.append(cur)
                cur = ""
            for i in range(0, len(word), 180):
                chunks.append(word[i : i + 180])
            continue
        candidate = f"{cur} {word}".strip() if cur else word
        if len(candidate) > 180:
            if cur:
                chunks.append(cur)
            cur = word
        else:
            cur = candidate
    if cur:
        chunks.append(cur)

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        )
    }
    audio_parts: list[bytes] = []
    transport = httpx.AsyncHTTPTransport(local_address="0.0.0.0")
    async with httpx.AsyncClient(
        timeout=12.0,
        follow_redirects=True,
        headers=headers,
        transport=transport,
    ) as client:
        for chunk in chunks:
            resp = await client.get(
                "https://translate.google.com/translate_tts",
                params={"ie": "UTF-8", "client": "tw-ob", "tl": tl, "q": chunk},
            )
            if resp.status_code != 200 or not resp.content:
                raise RuntimeError(f"Google TTS fallback failed with HTTP {resp.status_code}")
            audio_parts.append(resp.content)

    combined = b"".join(audio_parts)
    if not combined:
        raise RuntimeError("Google TTS fallback trả về rỗng.")
    return combined


async def synthesize_voice_sample(
    voice_id: str,
    text: str,
    rate: str = "+0%",
    pitch: str = "+0Hz",
) -> bytes:
    global _LAST_EDGE_TTS_TS
    clean_text = _sanitize_tts_text(text)
    if not clean_text:
        raise RuntimeError("Nội dung lời thoại rỗng hoặc không có ký tự đọc được.")

    if is_vieneu_voice(voice_id):
        return await synthesize_vieneu_mp3(
            voice_id=voice_id,
            text=clean_text,
            rate=rate,
            pitch=pitch,
        )

    if is_elevenlabs_voice(voice_id):
        return await synthesize_elevenlabs_mp3(
            voice_id=voice_id,
            text=clean_text,
            rate=rate,
        )

    voice_id, rate, pitch = resolve_edge_style_voice(voice_id, rate, pitch)
    alt_voice = _pick_alternate_voice(voice_id)
    candidates = [
        voice_id,
        voice_id,
        alt_voice or voice_id,
        alt_voice or voice_id,
    ]
    delays = [0.0, 0.4, 0.8, 1.5]

    last_exc: Exception | None = None
    for candidate_voice, delay in zip(candidates, delays):
        if delay > 0:
            await asyncio.sleep(delay)
        elapsed = time.monotonic() - _LAST_EDGE_TTS_TS
        if elapsed < 0.25:
            await asyncio.sleep(0.25 - elapsed)
        try:
            _LAST_EDGE_TTS_TS = time.monotonic()
            return await _synthesize_edge_once(
                voice_id=candidate_voice,
                text=clean_text,
                rate=rate,
                pitch=pitch,
            )
        except Exception as exc:
            last_exc = exc

    lang_code = normalize_lang_code((voice_id or "en").split("-", 1)[0])
    try:
        return await _synthesize_google_tts_fallback(clean_text, lang_code)
    except Exception:
        if last_exc is not None:
            raise last_exc
        raise


async def _synthesize_segment_cached(
    seg_cache_dir: Path,
    text: str,
    voice_id: str,
    rate: str,
    pitch: str,
) -> tuple[Path, bool]:
    seg_cache_dir.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha256(f"{voice_id}|{rate}|{pitch}|{text}".encode("utf-8")).hexdigest()[:16]
    mp3_path = seg_cache_dir / f"seg_{key}.mp3"
    if mp3_path.exists() and mp3_path.stat().st_size > 128:
        return mp3_path, True

    audio_bytes = await synthesize_voice_sample(voice_id=voice_id, text=text, rate=rate, pitch=pitch)
    mp3_path.write_bytes(audio_bytes)
    return mp3_path, False


def _build_atempo_chain(speed: float) -> str:
    """FFmpeg atempo accepts [0.5, 2.0]; chain filters if speed exceeds bounds."""
    factors: list[float] = []
    remaining = speed
    while remaining > 2.0:
        factors.append(2.0)
        remaining /= 2.0
    while remaining < 0.5:
        factors.append(0.5)
        remaining /= 0.5
    factors.append(remaining)
    return ",".join(f"atempo={f:.4f}" for f in factors)


def _decode_and_fit_to_slot(
    media_path: Path,
    out_wav: Path,
    slot_sec: float,
) -> np.ndarray:
    """Decode TTS clip to 44.1kHz stereo WAV and apply atempo if needed to fit inside slot_sec."""
    ffmpeg = resolve_ffmpeg_path()
    if not ffmpeg:
        raise RuntimeError("ffmpeg executable not found.")

    raw_wav = out_wav.with_name(out_wav.stem + "_raw.wav")
    cmd_decode = [
        ffmpeg,
        "-y",
        "-i",
        str(media_path),
        "-ac",
        "2",
        "-ar",
        str(TARGET_SR),
        "-c:a",
        "pcm_f32le",
        str(raw_wav),
    ]
    p1 = subprocess.run(cmd_decode, capture_output=True, text=True, check=False, timeout=60)
    if p1.returncode != 0 or not raw_wav.exists():
        raise RuntimeError(f"FFmpeg decode TTS failed: {p1.stderr[-400:]}")

    data, sr = sf.read(str(raw_wav), dtype="float32")
    if data.ndim == 1:
        data = np.stack([data, data], axis=1)

    tts_dur = len(data) / float(sr)
    if slot_sec > 0.2 and tts_dur > slot_sec * 1.03:
        speed = min(tts_dur / slot_sec, 1.65)
        atempo_filter = _build_atempo_chain(speed)
        cmd_tempo = [
            ffmpeg,
            "-y",
            "-i",
            str(raw_wav),
            "-af",
            atempo_filter,
            "-ac",
            "2",
            "-ar",
            str(TARGET_SR),
            "-c:a",
            "pcm_f32le",
            str(out_wav),
        ]
        p2 = subprocess.run(cmd_tempo, capture_output=True, text=True, check=False, timeout=60)
        if p2.returncode == 0 and out_wav.exists():
            data, _ = sf.read(str(out_wav), dtype="float32")
            if data.ndim == 1:
                data = np.stack([data, data], axis=1)

    raw_wav.unlink(missing_ok=True)
    out_wav.unlink(missing_ok=True)

    # Hard cap to slot length with gentle 20ms fade-out if still slightly over
    max_samples = max(int(round(slot_sec * TARGET_SR)), 1)
    if len(data) > max_samples:
        data = data[:max_samples].copy()
        fade_len = min(int(0.02 * TARGET_SR), len(data))
        if fade_len > 1:
            fade = np.linspace(1.0, 0.0, fade_len, dtype=np.float32)[:, None]
            data[-fade_len:] *= fade
    return data.astype(np.float32)


def _load_bgm_stereo_44k(
    bgm_path: Path,
    total_samples: int,
    *,
    loop_if_shorter: bool = False,
) -> np.ndarray:
    ffmpeg = resolve_ffmpeg_path()
    if not ffmpeg:
        raise RuntimeError("ffmpeg executable not found.")
    tmp_wav = bgm_path.with_name("_bgm_44k.wav")
    cmd = [
        ffmpeg,
        "-y",
        "-i",
        str(bgm_path),
        "-ac",
        "2",
        "-ar",
        str(TARGET_SR),
        "-c:a",
        "pcm_f32le",
        str(tmp_wav),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=60)
    if proc.returncode != 0 or not tmp_wav.exists():
        raise RuntimeError(f"FFmpeg convert BGM failed: {proc.stderr[-400:]}")
    data, _ = sf.read(str(tmp_wav), dtype="float32")
    tmp_wav.unlink(missing_ok=True)
    if data.ndim == 1:
        data = np.stack([data, data], axis=1)

    if loop_if_shorter and len(data) > 0 and len(data) < total_samples:
        repeats = (total_samples // len(data)) + 1
        tiled = np.tile(data, (repeats, 1))
        return tiled[:total_samples].astype(np.float32)

    out = np.zeros((total_samples, 2), dtype=np.float32)
    n = min(len(data), total_samples)
    out[:n] = data[:n]
    return out


async def build_synced_dub_audio(
    job_dir: Path,
    source_duration: float,
    target_language: str,
    segments: list[TranscriptSegment],
    speakers: list[SpeakerProfile],
    audio_mode: AudioMode,
    bgm_volume: float = 0.30,
    bgm_ducking: bool = True,
    bgm_path: Optional[Path] = None,
) -> tuple[Path, Path, int, int]:
    """
    Synthesize & time-align TTS clips to the exact source video timeline,
    cache per-segment MP3s, and mix with BGM or mute original audio completely.
    """
    total_samples = max(int(round(source_duration * TARGET_SR)), TARGET_SR)
    dub_canvas = np.zeros((total_samples, 2), dtype=np.float32)
    voice_activity = np.zeros(total_samples, dtype=np.float32)

    speaker_map = {s.speaker_id: s for s in speakers}
    sorted_segs = sorted(segments, key=lambda s: s.start)

    seg_cache_dir = job_dir / "tts_cache"
    tmp_work_dir = job_dir / "_tts_tmp"
    tmp_work_dir.mkdir(parents=True, exist_ok=True)

    reused_count = 0
    generated_count = 0

    for idx, seg in enumerate(sorted_segs):
        text = _sanitize_tts_text(seg.translated_text or seg.text or "")
        if not text:
            continue

        spk = speaker_map.get(seg.speaker_id)
        gender = spk.gender if spk else "female"
        voice_id = (spk.voice_id if spk and spk.voice_id else pick_default_voice(target_language, gender))
        rate = spk.rate if spk else "+0%"
        pitch = spk.pitch if spk else "+0Hz"

        next_start = sorted_segs[idx + 1].start if idx + 1 < len(sorted_segs) else source_duration
        slot_sec = max(0.35, min(next_start, source_duration) - seg.start)

        mp3_path, was_cached = await _synthesize_segment_cached(seg_cache_dir, text, voice_id, rate, pitch)
        if was_cached:
            reused_count += 1
        else:
            generated_count += 1

        seg_wav = tmp_work_dir / f"fit_{idx}.wav"
        clip = _decode_and_fit_to_slot(mp3_path, seg_wav, slot_sec)

        start_sample = max(0, min(total_samples - 1, int(round(seg.start * TARGET_SR))))
        usable = min(len(clip), total_samples - start_sample)
        if usable > 0:
            dub_canvas[start_sample : start_sample + usable] += clip[:usable]
            voice_activity[start_sample : start_sample + usable] = 1.0

    # Normalize dub voice gently if quiet, without clipping
    dub_peak = float(np.max(np.abs(dub_canvas)))
    if dub_peak > 0.95:
        dub_canvas = dub_canvas * (0.92 / dub_peak)

    dub_voice_path = job_dir / "dub_voice.wav"
    sf.write(str(dub_voice_path), dub_canvas, TARGET_SR)

    if audio_mode == "keep_bgm" and bgm_path and bgm_path.exists():
        bgm_arr = _load_bgm_stereo_44k(bgm_path, total_samples)
        gain = np.full(total_samples, bgm_volume, dtype=np.float32)
        if bgm_ducking and np.any(voice_activity > 0):
            # Smooth ducking envelope (~150ms window)
            win = max(int(0.15 * TARGET_SR), 1)
            kernel = np.ones(win, dtype=np.float32) / float(win)
            smooth_active = np.convolve(voice_activity, kernel, mode="same")
            smooth_active = np.clip(smooth_active * 1.5, 0.0, 1.0)
            gain = bgm_volume * (1.0 - 0.50 * smooth_active)
        mixed = dub_canvas + bgm_arr * gain[:, None]
    else:
        mixed = dub_canvas

    # Soft limiter to prevent digital clipping
    mixed = np.tanh(mixed * 0.95) / np.tanh(0.95)
    mixed = np.clip(mixed, -0.98, 0.98).astype(np.float32)

    audio_final_path = job_dir / "audio_final.wav"
    sf.write(str(audio_final_path), mixed, TARGET_SR)

    for f in tmp_work_dir.glob("*"):
        f.unlink(missing_ok=True)
    tmp_work_dir.rmdir()

    return dub_voice_path, audio_final_path, reused_count, generated_count
