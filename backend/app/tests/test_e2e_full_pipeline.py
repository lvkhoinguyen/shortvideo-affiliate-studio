from __future__ import annotations

import io
import subprocess
import zipfile
from pathlib import Path

import numpy as np
import soundfile as sf
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw, ImageFont

from app.config import resolve_ffmpeg_path, settings
from app.core.media_export import probe_video
from app.main import app
from app.models.dubbing import TranscriptSegment
from app.services.stage1_search import aggregator
from app.services.stage2_dubbing import asr_diarizer, language_resolver, translator, tts_sync


def _build_e2e_source_video(out_path: Path) -> Path:
    """
    Build a 4.5s 720x1280 3-scene MP4 with:
    - Scene 0 (0-1.5s): red bg + burned-in '@DEMO_SHOP' & 'SALE 50% TODAY' + 115Hz male tone
    - Scene 1 (1.5-3.0s): green bg + burned-in '@DEMO_SHOP' & 'SALE 50% TODAY' + 225Hz female tone
    - Scene 2 (3.0-4.5s): blue bg + burned-in '@DEMO_SHOP' & 'SALE 50% TODAY' + 115Hz male tone
    """
    ffmpeg = resolve_ffmpeg_path()
    assert ffmpeg

    font = ImageFont.load_default(size=42)
    scene_paths: list[Path] = []
    colors = [(160, 35, 35), (35, 140, 55), (35, 65, 170)]
    for idx, rgb in enumerate(colors):
        img = Image.new("RGB", (720, 1280), color=rgb)
        draw = ImageDraw.Draw(img)
        draw.rectangle([24, 36, 360, 110], fill=(15, 15, 15))
        draw.text((38, 50), "@DEMO_SHOP", fill=(255, 255, 255), font=font)
        draw.rectangle([70, 1020, 650, 1110], fill=(10, 10, 10))
        draw.text((110, 1040), "SALE 50% TODAY", fill=(255, 240, 80), font=font)
        png = out_path.with_name(f"e2e_scene_{idx}.png")
        img.save(png)

        clip = out_path.with_name(f"e2e_scene_{idx}.mp4")
        proc = subprocess.run(
            [
                ffmpeg,
                "-y",
                "-loop",
                "1",
                "-i",
                str(png),
                "-t",
                "1.5",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                str(clip),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        png.unlink(missing_ok=True)
        assert proc.returncode == 0, proc.stderr
        scene_paths.append(clip)

    # 4.5s harmonic audio alternating male (115Hz) and female (225Hz)
    sr = 16000
    t = np.linspace(0, 1.5, int(sr * 1.5), endpoint=False, dtype=np.float32)

    def _tone(f0: float) -> np.ndarray:
        return (
            0.35 * (0.6 * np.sin(2 * np.pi * f0 * t) + 0.3 * np.sin(2 * np.pi * 2 * f0 * t))
        ).astype(np.float32)

    audio = np.concatenate([_tone(115.0), _tone(225.0), _tone(115.0)])
    wav_path = out_path.with_name("e2e_audio.wav")
    sf.write(str(wav_path), audio, sr)

    list_txt = out_path.with_name("e2e_concat.txt")
    list_txt.write_text("\n".join(f"file '{p.resolve().as_posix()}'" for p in scene_paths), encoding="utf-8")

    proc_final = subprocess.run(
        [
            ffmpeg,
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(list_txt),
            "-i",
            str(wav_path),
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-shortest",
            str(out_path),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    list_txt.unlink(missing_ok=True)
    wav_path.unlink(missing_ok=True)
    for p in scene_paths:
        p.unlink(missing_ok=True)
    assert proc_final.returncode == 0, proc_final.stderr
    return out_path


def _fake_mp3_bytes(duration: float = 0.85) -> bytes:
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


def _assert_standard_vertical_mp4(path: Path) -> None:
    assert path.exists(), f"Missing output file: {path}"
    meta = probe_video(path)
    assert meta.video_codec == "h264"
    assert meta.audio_codec == "aac"
    assert meta.pix_fmt == "yuv420p"
    assert meta.has_faststart is True
    assert meta.width == 720
    assert meta.height == 1280
    assert meta.is_vertical_9_16 is True
    assert 0 < meta.duration <= 60.5


def test_e2e_full_5_stage_pipeline_with_caching_and_ffprobe(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", str(tmp_path / "data"))
    monkeypatch.setattr(settings, "gemini_api_key", "")
    monkeypatch.setattr(settings, "groq_api_key", "")
    monkeypatch.setattr(settings, "ollama_model", "")
    monkeypatch.setattr(settings, "ollama_vision_model", "")

    raw_src = _build_e2e_source_video(tmp_path / "raw_e2e_input.mp4")

    # Mock only external network calls (download, whisper model, free translator, edge-tts)
    async def fake_download(item, dest_dir: Path) -> Path:
        dst = dest_dir / "downloaded.mp4"
        dst.write_bytes(raw_src.read_bytes())
        return dst

    monkeypatch.setattr(aggregator, "_download_raw_for_item", fake_download)
    monkeypatch.setattr(
        asr_diarizer,
        "_run_faster_whisper",
        lambda wav: (
            "en",
            [
                TranscriptSegment(id=0, start=0.0, end=1.4, text="Look at this offer"),
                TranscriptSegment(id=1, start=1.5, end=2.9, text="Quality is amazing"),
                TranscriptSegment(id=2, start=3.0, end=4.4, text="Order today"),
            ],
        ),
    )
    monkeypatch.setattr(
        translator,
        "_translate_with_google_free",
        lambda segs, tgt: [s.model_copy(update={"translated_text": f"[{tgt}] {s.text}"}) for s in segs],
    )

    async def fake_voices():
        return list(language_resolver._FALLBACK_VOICES)

    monkeypatch.setattr("app.api.dubbing.get_all_voices", fake_voices)
    monkeypatch.setattr(language_resolver, "get_all_voices", fake_voices)

    async def fake_synth(voice_id: str, text: str, rate: str = "+0%", pitch: str = "+0Hz") -> bytes:
        return _fake_mp3_bytes(0.85)

    monkeypatch.setattr(tts_sync, "synthesize_voice_sample", fake_synth)

    client = TestClient(app)

    # === STAGE 1: Select & Download into job_id ===
    sel = client.post(
        "/api/search/select",
        json={
            "item": {
                "id": "e2e_demo",
                "platform": "douyin",
                "title": "Bình giữ nhiệt E2E",
                "url": "https://www.douyin.com/video/7123456789",
                "duration": 4.5,
                "width": 720,
                "height": 1280,
            }
        },
    )
    assert sel.status_code == 200, sel.text
    job_id = sel.json()["job_id"]
    job_dir = tmp_path / "data" / "jobs" / job_id
    _assert_standard_vertical_mp4(job_dir / "source.mp4")

    # === STAGE 2: ASR, Diarization, Translate, Vocal Sep, Manual Override & Cache Check ===
    a1 = client.post(f"/api/dubbing/{job_id}/analyze", json={})
    assert a1.status_code == 200, a1.text
    assert len(a1.json()["speakers"]) == 2
    assert (job_dir / "asr.json").exists()

    t_vi = client.post(f"/api/dubbing/{job_id}/translate", json={"target_language": "vi"})
    assert t_vi.status_code == 200, t_vi.text

    sep = client.post(f"/api/dubbing/{job_id}/separate-audio", json={"engine": "ffmpeg_fallback"})
    assert sep.status_code == 200, sep.text
    assert (job_dir / "bgm.wav").exists()

    # Manual override: set speaker 0 to female and render in Vietnamese
    custom_speakers = [{**s, "gender": "female", "voice_id": "vi-VN-HoaiMyNeural"} for s in t_vi.json()["speakers"]]
    r_vi = client.post(
        f"/api/dubbing/{job_id}/render",
        json={
            "target_language": "vi",
            "audio_mode": "keep_bgm",
            "bgm_volume": 0.3,
            "bgm_ducking": True,
            "speakers": custom_speakers,
            "segments": t_vi.json()["segments"],
        },
    )
    assert r_vi.status_code == 200, r_vi.text
    _assert_standard_vertical_mp4(job_dir / "dubbed.mp4")

    # Switch target language to "fr" -> manual gender override must be preserved & ASR/BGM cached!
    t_fr = client.post(f"/api/dubbing/{job_id}/translate", json={"target_language": "fr"})
    assert t_fr.status_code == 200, t_fr.text
    assert all(s["gender"] == "female" for s in t_fr.json()["speakers"])
    r_fr = client.post(
        f"/api/dubbing/{job_id}/render",
        json={
            "target_language": "fr",
            "audio_mode": "keep_bgm",
            "bgm_volume": 0.3,
            "bgm_ducking": True,
            "speakers": t_fr.json()["speakers"],
            "segments": t_fr.json()["segments"],
        },
    )
    assert r_fr.status_code == 200, r_fr.text
    assert r_fr.json()["cache_report"]["asr_cached"] is True
    assert r_fr.json()["cache_report"]["bgm_cached"] is True

    # === STAGE 3: Real RapidOCR Detect + FFmpeg Masking + Dubbed Audio -> master.mp4 ===
    det1 = client.post(f"/api/masking/{job_id}/detect", json={"sample_fps": 1.0, "min_confidence": 0.4})
    assert det1.status_code == 200, det1.text
    assert len(det1.json()["regions"]) >= 1
    assert (job_dir / "mask_regions.json").exists()

    det2 = client.post(f"/api/masking/{job_id}/detect", json={})
    assert det2.json()["cached"] is True

    ren3 = client.post(
        f"/api/masking/{job_id}/render",
        json={"regions": det1.json()["regions"], "use_stage2_audio": True},
    )
    assert ren3.status_code == 200, ren3.text
    assert ren3.json()["audio_source"] == "stage2_audio_final"
    _assert_standard_vertical_mp4(job_dir / "master.mp4")

    # === STAGE 4: Finalize Master into Stage 5 ===
    fin4 = client.post(f"/api/opencut/{job_id}/finalize", json={"source": "master"})
    assert fin4.status_code == 200, fin4.text
    assert fin4.json()["stage5_input"] == "master.mp4"

    # === STAGE 5: Generate 3 Variants + Delete variant_02 + Append variant_04 + Batch ZIP ===
    gen3 = client.post(
        f"/api/variants/{job_id}/generate",
        json={
            "count": 3,
            "target_language": "vi",
            "voice_id": "vi-VN-HoaiMyNeural",
            "keep_bgm": True,
            "bgm_volume": 0.25,
            "enable_visual_variations": True,
            "append": False,
        },
    )
    assert gen3.status_code == 200, gen3.text
    assert gen3.json()["generated_count"] == 3
    assert (job_dir / "scenes.json").exists()
    for fname in ("variant_01.mp4", "variant_02.mp4", "variant_03.mp4"):
        _assert_standard_vertical_mp4(job_dir / "variants" / fname)

    # Delete variant_02 then append 1 more -> must create variant_04 (not overwrite variant_03)
    del_resp = client.delete(f"/api/variants/{job_id}/variant_02")
    assert del_resp.status_code == 200

    gen_append = client.post(
        f"/api/variants/{job_id}/generate",
        json={
            "count": 1,
            "target_language": "vi",
            "voice_id": "vi-VN-HoaiMyNeural",
            "keep_bgm": True,
            "enable_visual_variations": True,
            "append": True,
        },
    )
    assert gen_append.status_code == 200, gen_append.text
    assert gen_append.json()["scenes_cached"] is True
    var_ids = [v["variant_id"] for v in gen_append.json()["variants"]]
    assert var_ids == ["variant_01", "variant_03", "variant_04"]
    _assert_standard_vertical_mp4(job_dir / "variants" / "variant_04.mp4")

    # Batch ZIP download
    zip_resp = client.post(
        f"/api/variants/{job_id}/download-batch",
        json={"variant_ids": ["variant_01", "variant_03", "variant_04"], "as_zip": True},
    )
    assert zip_resp.status_code == 200
    with zipfile.ZipFile(io.BytesIO(zip_resp.content), "r") as zf:
        names = set(zf.namelist())
        assert f"{job_id}_variant_01.mp4" in names
        assert f"{job_id}_variant_03.mp4" in names
        assert f"{job_id}_variant_04.mp4" in names
        assert "scripts_summary.json" in names
