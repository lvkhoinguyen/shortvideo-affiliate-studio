from __future__ import annotations

import asyncio
import subprocess
from pathlib import Path

import numpy as np
import soundfile as sf

from app.config import resolve_ffmpeg_path
from app.core.media_export import export_standard_mp4, probe_video
from app.models.dubbing import SpeakerProfile, TranscriptSegment
from app.services.stage2_dubbing import tts_sync


def _make_vertical_source(path: Path, duration: float = 4.0) -> Path:
    ffmpeg = resolve_ffmpeg_path()
    assert ffmpeg
    cmd = [
        ffmpeg,
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"color=c=navy:s=720x1280:d={duration}",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=440:duration={duration}",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        str(path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stderr
    return path


def _make_fake_tts_bytes(duration_sec: float = 1.2, freq: float = 320.0) -> bytes:
    """Create a valid MP3/WAV payload via ffmpeg for deterministic offline TTS sync testing."""
    ffmpeg = resolve_ffmpeg_path()
    assert ffmpeg
    proc = subprocess.run(
        [
            ffmpeg,
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency={freq}:duration={duration_sec}",
            "-c:a",
            "libmp3lame",
            "-b:a",
            "96k",
            "-f",
            "mp3",
            "pipe:1",
        ],
        capture_output=True,
        check=False,
    )
    assert proc.returncode == 0 and len(proc.stdout) > 200
    return proc.stdout


def test_tts_timeline_sync_atempo_and_bgm_mix(tmp_path: Path, monkeypatch):
    job_dir = tmp_path / "job_sync"
    job_dir.mkdir(parents=True)
    source_mp4 = _make_vertical_source(job_dir / "source.mp4", duration=4.0)

    # Create a synthetic 4s stereo BGM
    sr = 44100
    t = np.linspace(0, 4.0, sr * 4, endpoint=False, dtype=np.float32)
    bgm = np.stack([0.2 * np.sin(2 * np.pi * 150 * t), 0.2 * np.sin(2 * np.pi * 150 * t)], axis=1)
    bgm_wav = job_dir / "bgm.wav"
    sf.write(str(bgm_wav), bgm, sr)

    # First segment is intentionally 3.0s long to test atempo squeezing into a 1.6s slot!
    async def fake_synth(voice_id: str, text: str, rate: str = "+0%", pitch: str = "+0Hz") -> bytes:
        dur = 3.0 if "dài" in text else 1.0
        return _make_fake_tts_bytes(duration_sec=dur, freq=300.0 if "Nam" in voice_id else 480.0)

    monkeypatch.setattr(tts_sync, "synthesize_voice_sample", fake_synth)

    speakers = [
        SpeakerProfile(speaker_id="SPEAKER_00", label="Người nói 1", gender="male", voice_id="vi-VN-NamMinhNeural"),
        SpeakerProfile(speaker_id="SPEAKER_01", label="Người nói 2", gender="female", voice_id="vi-VN-HoaiMyNeural"),
    ]
    segments = [
        TranscriptSegment(id=0, start=0.2, end=1.8, speaker_id="SPEAKER_00", text="orig 1", translated_text="Câu rất dài cần nén thời lượng"),
        TranscriptSegment(id=1, start=2.0, end=3.6, speaker_id="SPEAKER_01", text="orig 2", translated_text="Câu ngắn thứ hai"),
    ]

    # Run 1: keep_bgm
    dub_voice, audio_final, reused1, gen1 = asyncio.run(
        tts_sync.build_synced_dub_audio(
            job_dir=job_dir,
            source_duration=4.0,
            target_language="vi",
            segments=segments,
            speakers=speakers,
            audio_mode="keep_bgm",
            bgm_volume=0.35,
            bgm_ducking=True,
            bgm_path=bgm_wav,
        )
    )
    assert dub_voice.exists()
    assert audio_final.exists()
    assert reused1 == 0 and gen1 == 2

    dubbed_mp4 = job_dir / "dubbed.mp4"
    meta = export_standard_mp4(source_mp4, dubbed_mp4, input_audio=audio_final)
    assert meta.video_codec == "h264"
    assert meta.audio_codec == "aac"
    assert meta.pix_fmt == "yuv420p"
    assert meta.has_faststart is True
    assert abs(meta.duration - 4.0) < 0.25

    # Run 2: switch to mute_original with identical text/voices -> 100% TTS cache hit!
    _, audio_muted, reused2, gen2 = asyncio.run(
        tts_sync.build_synced_dub_audio(
            job_dir=job_dir,
            source_duration=4.0,
            target_language="vi",
            segments=segments,
            speakers=speakers,
            audio_mode="mute_original",
        )
    )
    assert audio_muted.exists()
    assert reused2 == 2 and gen2 == 0


def test_tts_retries_on_1006_and_switches_voice(monkeypatch):
    import edge_tts

    attempted_voices: list[str] = []
    fake_mp3 = _make_fake_tts_bytes(duration_sec=0.5, freq=360.0)

    class FlakyCommunicate:
        def __init__(self, text: str, voice: str, rate: str = "+0%", pitch: str = "+0Hz"):
            self.voice = voice
            attempted_voices.append(voice)

        async def stream(self):
            if len(attempted_voices) <= 2:
                raise RuntimeError(
                    "The service closed the connection before sending any audio "
                    "(close code 1006, received: turn.start, response)."
                )
            yield {"type": "audio", "data": fake_mp3}

    async def no_sleep(_: float) -> None:
        return None

    monkeypatch.setattr(edge_tts, "Communicate", FlakyCommunicate)
    monkeypatch.setattr(tts_sync.asyncio, "sleep", no_sleep)
    monkeypatch.setattr(tts_sync, "_LAST_EDGE_TTS_TS", 0.0)

    result = asyncio.run(
        tts_sync.synthesize_voice_sample(
            voice_id="vi-VN-HoaiMyNeural",
            text="Xin chào mọi người",
        )
    )
    assert result == fake_mp3
    assert attempted_voices == [
        "vi-VN-HoaiMyNeural",
        "vi-VN-HoaiMyNeural",
        "vi-VN-NamMinhNeural",
    ]


def test_tts_falls_back_to_google_tts_when_edge_blocked(monkeypatch):
    import edge_tts

    fake_mp3 = _make_fake_tts_bytes(duration_sec=0.4, freq=420.0)

    class AlwaysFailingCommunicate:
        def __init__(self, text: str, voice: str, rate: str = "+0%", pitch: str = "+0Hz"):
            pass

        async def stream(self):
            if False:
                yield {}
            raise RuntimeError(
                "The service closed the connection before sending any audio "
                "(close code 1006, received: turn.start, response)."
            )

    async def no_sleep(_: float) -> None:
        return None

    async def fake_google_fallback(text: str, lang_code: str) -> bytes:
        assert lang_code == "vi"
        assert text == "Sản phẩm mới"
        return fake_mp3

    monkeypatch.setattr(edge_tts, "Communicate", AlwaysFailingCommunicate)
    monkeypatch.setattr(tts_sync.asyncio, "sleep", no_sleep)
    monkeypatch.setattr(tts_sync, "_LAST_EDGE_TTS_TS", 0.0)
    monkeypatch.setattr(tts_sync, "_synthesize_google_tts_fallback", fake_google_fallback)

    result = asyncio.run(
        tts_sync.synthesize_voice_sample(
            voice_id="vi-VN-HoaiMyNeural",
            text="Sản phẩm mới",
        )
    )
    assert result == fake_mp3


def test_sanitize_tts_text_skips_punctuation_only():
    assert tts_sync._sanitize_tts_text("... ♪ 🔥") == ""
    assert tts_sync._sanitize_tts_text("Xin chào! 100%") == "Xin chào! 100%"
