from __future__ import annotations

import asyncio
import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import resolve_ffmpeg_path, settings
from app.main import app
from app.services.stage2_dubbing import language_resolver, tts_sync, vieneu_tts


def _make_wav_bytes(duration_sec: float = 2.0) -> bytes:
    ffmpeg = resolve_ffmpeg_path()
    assert ffmpeg
    proc = subprocess.run(
        [
            ffmpeg,
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=260:duration={duration_sec}",
            "-ac",
            "1",
            "-ar",
            "24000",
            "-f",
            "wav",
            "pipe:1",
        ],
        capture_output=True,
        check=False,
    )
    assert proc.returncode == 0 and len(proc.stdout) > 1000
    return proc.stdout


def test_vieneu_preset_catalog_and_languages_endpoint(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", str(tmp_path / "data"))

    assert vieneu_tts.is_vieneu_available() is True
    assert vieneu_tts.is_vieneu_voice("vieneu:Ngọc Huyền") is True
    assert vieneu_tts.is_vieneu_voice("vieneu_clone:my_voice_123") is True
    assert vieneu_tts.is_vieneu_voice("vi-VN-HoaiMyNeural") is False

    opts = vieneu_tts.list_vieneu_voice_options()
    assert len(opts) == 25
    assert all(o.provider == "vieneu" and o.language_code == "vi" for o in opts)
    assert any(o.gender == "female" for o in opts)
    assert any(o.gender == "male" for o in opts)

    async def fake_edge_voices():
        return list(language_resolver._FALLBACK_VOICES)

    monkeypatch.setattr(language_resolver, "_get_edge_voices", fake_edge_voices)

    client = TestClient(app)
    resp = client.get("/api/dubbing/languages")
    assert resp.status_code == 200, resp.text
    data = resp.json()
    vi_lang = next(l for l in data["languages"] if l["code"] == "vi")
    assert vi_lang["default_female_voice"].startswith("vieneu:")
    assert vi_lang["default_male_voice"].startswith("vieneu:")
    assert sum(1 for v in data["voices"] if v["provider"] == "vieneu") == 25


def test_synthesize_voice_sample_routes_vieneu_without_edge(monkeypatch):
    called: list[tuple[str, str, str]] = []

    async def fake_vieneu_mp3(voice_id: str, text: str, rate: str = "+0%", pitch: str = "+0Hz") -> bytes:
        called.append((voice_id, text, rate))
        return b"ID3_FAKE_VIENEU_MP3"

    async def fail_edge(*args, **kwargs):
        raise AssertionError("Edge-TTS must not be called for VieNeu voices")

    monkeypatch.setattr(tts_sync, "synthesize_vieneu_mp3", fake_vieneu_mp3)
    monkeypatch.setattr(tts_sync, "_synthesize_edge_once", fail_edge)

    out = asyncio.run(
        tts_sync.synthesize_voice_sample(
            voice_id="vieneu:Ngọc Huyền",
            text="Xin chào mọi người",
            rate="+10%",
        )
    )
    assert out == b"ID3_FAKE_VIENEU_MP3"
    assert called == [("vieneu:Ngọc Huyền", "Xin chào mọi người", "+10%")]


def test_custom_cloned_voice_upload_list_and_delete(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", str(tmp_path / "data"))

    async def fake_edge_voices():
        return list(language_resolver._FALLBACK_VOICES)

    monkeypatch.setattr(language_resolver, "_get_edge_voices", fake_edge_voices)

    client = TestClient(app)
    wav_bytes = _make_wav_bytes(2.0)

    up = client.post(
        "/api/dubbing/voices/clone",
        data={"name": "Giọng Test Mẫu", "gender": "female", "ref_text": ""},
        files={"file": ("sample.wav", wav_bytes, "audio/wav")},
    )
    assert up.status_code == 200, up.text
    created = up.json()
    vid = created["short_name"]
    assert vid.startswith("vieneu_clone:")
    assert created["provider"] == "vieneu_clone"
    assert created["gender"] == "female"

    # Confirm it appears immediately in GET /api/dubbing/languages
    langs_resp = client.get("/api/dubbing/languages")
    assert langs_resp.status_code == 200
    assert any(v["short_name"] == vid and v["provider"] == "vieneu_clone" for v in langs_resp.json()["voices"])

    # Delete cloned voice
    del_resp = client.delete(f"/api/dubbing/voices/clone/{vid}")
    assert del_resp.status_code == 200
    assert del_resp.json()["deleted"] is True

    # Confirm removed from list
    langs_resp2 = client.get("/api/dubbing/languages")
    assert not any(v["short_name"] == vid for v in langs_resp2.json()["voices"])
