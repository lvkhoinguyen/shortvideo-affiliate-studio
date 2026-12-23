from __future__ import annotations

import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import resolve_ffmpeg_path, settings
from app.core.job_store import JobStore
from app.core.media_export import probe_video
from app.main import app
from app.models.dubbing import TranscriptSegment
from app.services.stage2_dubbing import asr_diarizer, language_resolver, translator, tts_sync


def _make_mp4(path: Path, duration: float = 3.0) -> Path:
    ffmpeg = resolve_ffmpeg_path()
    assert ffmpeg
    cmd = [
        ffmpeg,
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"color=c=purple:s=720x1280:d={duration}",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=180:duration={duration}",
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


def _make_mp3_bytes(duration: float = 0.8) -> bytes:
    ffmpeg = resolve_ffmpeg_path()
    assert ffmpeg
    proc = subprocess.run(
        [
            ffmpeg,
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=340:duration={duration}",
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
    assert proc.returncode == 0
    return proc.stdout


def test_stage2_full_api_and_job_caching(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", str(tmp_path / "data"))

    store = JobStore()
    job = store.create_job(job_id="job_stage2_test", source_item={"platform": "douyin", "title": "Demo"})
    job_dir = store.get_job_dir(job.job_id)
    source_mp4 = _make_mp4(job_dir / "source.mp4", duration=3.0)
    job.probe_meta = probe_video(source_mp4)
    job.artifacts["source"] = "source.mp4"
    store.save_job(job)

    # Mock Whisper ASR + Google translator + Edge-TTS
    monkeypatch.setattr(
        asr_diarizer,
        "_run_faster_whisper",
        lambda wav: (
            "en",
            [
                TranscriptSegment(id=0, start=0.1, end=1.3, text="Hello world"),
                TranscriptSegment(id=1, start=1.5, end=2.7, text="Buy this now"),
            ],
        ),
    )
    monkeypatch.setattr(
        translator,
        "_translate_with_google_free",
        lambda segs, tgt: [s.model_copy(update={"translated_text": f"[{tgt}] {s.text}"}) for s in segs],
    )
    monkeypatch.setattr(settings, "gemini_api_key", "")
    monkeypatch.setattr(settings, "groq_api_key", "")
    monkeypatch.setattr(settings, "ollama_model", "")

    async def fake_voices():
        return list(language_resolver._FALLBACK_VOICES)

    monkeypatch.setattr("app.api.dubbing.get_all_voices", fake_voices)
    monkeypatch.setattr(language_resolver, "get_all_voices", fake_voices)

    async def fake_synth(voice_id: str, text: str, rate: str = "+0%", pitch: str = "+0Hz") -> bytes:
        return _make_mp3_bytes(0.8)

    monkeypatch.setattr(tts_sync, "synthesize_voice_sample", fake_synth)

    client = TestClient(app)

    # 1. Languages catalog
    lang_resp = client.get("/api/dubbing/languages")
    assert lang_resp.status_code == 200
    langs = lang_resp.json()["languages"]
    assert any(l["code"] == "vi" for l in langs)

    # 2. Analyze ASR + speakers (first run -> not cached, second run -> cached=True)
    a1 = client.post(f"/api/dubbing/{job.job_id}/analyze", json={})
    assert a1.status_code == 200, a1.text
    assert a1.json()["cached"] is False
    assert a1.json()["source_language"] == "en"
    assert len(a1.json()["speakers"]) >= 1

    a2 = client.post(f"/api/dubbing/{job.job_id}/analyze", json={})
    assert a2.status_code == 200
    assert a2.json()["cached"] is True

    # 3. Translate to Vietnamese (first run -> not cached, second run -> cached=True)
    t1 = client.post(f"/api/dubbing/{job.job_id}/translate", json={"target_language": "vi"})
    assert t1.status_code == 200, t1.text
    assert t1.json()["cached"] is False
    assert t1.json()["segments"][0]["translated_text"] == "[vi] Hello world"

    t2 = client.post(f"/api/dubbing/{job.job_id}/translate", json={"target_language": "vi"})
    assert t2.status_code == 200
    assert t2.json()["cached"] is True

    # 4. Separate audio via ffmpeg_fallback (first run -> not cached, second run -> cached=True)
    s1 = client.post(
        f"/api/dubbing/{job.job_id}/separate-audio",
        json={"engine": "ffmpeg_fallback"},
    )
    assert s1.status_code == 200, s1.text
    assert s1.json()["cached"] is False
    assert (job_dir / "bgm.wav").exists()

    s2 = client.post(f"/api/dubbing/{job.job_id}/separate-audio", json={})
    assert s2.status_code == 200
    assert s2.json()["cached"] is True

    # 5. Render dubbing Run 1 (keep_bgm)
    speakers = t1.json()["speakers"]
    segments = t1.json()["segments"]
    r1 = client.post(
        f"/api/dubbing/{job.job_id}/render",
        json={
            "target_language": "vi",
            "audio_mode": "keep_bgm",
            "bgm_volume": 0.3,
            "bgm_ducking": True,
            "speakers": speakers,
            "segments": segments,
        },
    )
    assert r1.status_code == 200, r1.text
    b1 = r1.json()
    assert b1["probe_meta"]["video_codec"] == "h264"
    assert b1["probe_meta"]["audio_codec"] == "aac"
    assert b1["probe_meta"]["has_faststart"] is True
    assert b1["cache_report"]["asr_cached"] is True
    assert b1["cache_report"]["bgm_cached"] is True
    assert b1["cache_report"]["tts_segments_generated"] == 2

    # 6. Render Run 2: manual voice override on speaker + switch to mute_original
    # Reuses ASR cache & segments where voice didn't change
    speakers_override = [
        {**speakers[0], "gender": "male", "voice_id": "vi-VN-NamMinhNeural"}
    ]
    r2 = client.post(
        f"/api/dubbing/{job.job_id}/render",
        json={
            "target_language": "vi",
            "audio_mode": "mute_original",
            "bgm_volume": 0.0,
            "bgm_ducking": False,
            "speakers": speakers_override,
            "segments": segments,
        },
    )
    assert r2.status_code == 200, r2.text
    assert r2.json()["cache_report"]["asr_cached"] is True

    # Run 3: re-render with exact same override -> 100% TTS cache reuse
    r3 = client.post(
        f"/api/dubbing/{job.job_id}/render",
        json={
            "target_language": "vi",
            "audio_mode": "keep_bgm",
            "bgm_volume": 0.25,
            "bgm_ducking": True,
            "speakers": speakers_override,
            "segments": segments,
        },
    )
    assert r3.status_code == 200
    assert r3.json()["cache_report"]["tts_segments_reused"] == 2
    assert r3.json()["cache_report"]["tts_segments_generated"] == 0

    # 7. State restoration endpoint
    st = client.get(f"/api/dubbing/{job.job_id}/state")
    assert st.status_code == 200
    assert st.json()["has_bgm"] is True
    assert st.json()["has_dubbed"] is True
