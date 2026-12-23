from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import re
import subprocess
import tempfile
import threading
import uuid
from pathlib import Path
from typing import Any, Optional

import soundfile as sf

from app.config import resolve_ffmpeg_path, settings
from app.models.dubbing import Gender, VoiceOption

VIENEU_PREFIX = "vieneu:"
VIENEU_CLONE_PREFIX = "vieneu_clone:"
DEFAULT_VIENEU_MALE = "vieneu:Hải Đăng"
DEFAULT_VIENEU_FEMALE = "vieneu:Ngọc Huyền"

_ENGINE_LOCK = threading.Lock()
_SYNTH_LOCK = threading.Lock()
_ENGINE: Any = None
_PRESET_CACHE: Optional[list[VoiceOption]] = None


def is_vieneu_available() -> bool:
    return importlib.util.find_spec("vieneu") is not None


def is_vieneu_voice(voice_id: str) -> bool:
    vid = (voice_id or "").strip()
    return vid.startswith(VIENEU_PREFIX) or vid.startswith(VIENEU_CLONE_PREFIX)


def _voices_dir() -> Path:
    d = settings.data_path / "voices"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _custom_voices_index() -> Path:
    return _voices_dir() / "voices.json"


def _load_custom_voices_raw() -> list[dict[str, Any]]:
    idx_path = _custom_voices_index()
    if not idx_path.exists():
        return []
    try:
        data = json.loads(idx_path.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return [row for row in data if isinstance(row, dict)]
    except Exception:
        pass
    return []


def _save_custom_voices_raw(rows: list[dict[str, Any]]) -> None:
    idx_path = _custom_voices_index()
    idx_path.parent.mkdir(parents=True, exist_ok=True)
    idx_path.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")


def _infer_gender(raw_gender: Any, desc: str) -> Gender:
    g = str(raw_gender or "").strip().lower()
    if g in ("male", "nam"):
        return "male"
    if g in ("female", "nữ", "nu"):
        return "female"
    low_desc = (desc or "").lower()
    if "nữ" in low_desc or "female" in low_desc:
        return "female"
    return "male"


def _load_preset_catalog() -> list[VoiceOption]:
    global _PRESET_CACHE
    if _PRESET_CACHE is not None:
        return list(_PRESET_CACHE)

    spec = importlib.util.find_spec("vieneu")
    if spec is None or not spec.origin:
        return []

    assets_json = Path(spec.origin).parent / "assets" / "voices_v3_turbo.json"
    if not assets_json.exists():
        return []

    try:
        data = json.loads(assets_json.read_text(encoding="utf-8"))
        presets = data.get("presets", {})
        options: list[VoiceOption] = []
        for name, meta in presets.items():
            if not isinstance(meta, dict):
                continue
            desc = str(meta.get("description") or "").strip()
            gender = _infer_gender(meta.get("gender"), desc)
            friendly = f"{name} — {desc}" if desc else name
            options.append(
                VoiceOption(
                    short_name=f"{VIENEU_PREFIX}{name}",
                    friendly_name=friendly,
                    locale="vi-VN",
                    language_code="vi",
                    gender=gender,
                    provider="vieneu",
                )
            )
        _PRESET_CACHE = options
        return list(options)
    except Exception:
        return []


def list_vieneu_voice_options() -> list[VoiceOption]:
    """Return built-in 48kHz VieNeu presets plus user-cloned voices without loading the model."""
    if not is_vieneu_available():
        return []

    presets = _load_preset_catalog()
    custom_opts: list[VoiceOption] = []
    vdir = _voices_dir()
    for row in _load_custom_voices_raw():
        vid = str(row.get("voice_id") or "").strip()
        filename = str(row.get("filename") or "").strip()
        if not vid or not filename or not (vdir / filename).exists():
            continue
        name = str(row.get("name") or vid)
        gender: Gender = "male" if str(row.get("gender") or "").lower() == "male" else "female"
        custom_opts.append(
            VoiceOption(
                short_name=vid,
                friendly_name=f"{name} — Giọng Clone",
                locale="vi-VN",
                language_code="vi",
                gender=gender,
                provider="vieneu_clone",
            )
        )
    return custom_opts + presets


def get_default_vieneu_voices() -> tuple[str, str]:
    presets = _load_preset_catalog()
    if not presets:
        return DEFAULT_VIENEU_MALE, DEFAULT_VIENEU_FEMALE
    ids = {v.short_name for v in presets}
    male = DEFAULT_VIENEU_MALE if DEFAULT_VIENEU_MALE in ids else next(
        (v.short_name for v in presets if v.gender == "male"),
        presets[0].short_name,
    )
    female = DEFAULT_VIENEU_FEMALE if DEFAULT_VIENEU_FEMALE in ids else next(
        (v.short_name for v in presets if v.gender == "female"),
        presets[0].short_name,
    )
    return male, female


def _has_local_v3turbo_cache() -> bool:
    hub = Path.home() / ".cache" / "huggingface" / "hub"
    turbo_snaps = hub / "models--pnnbao-ump--VieNeu-TTS-v3-Turbo" / "snapshots"
    codec_snaps = hub / "models--OpenMOSS-Team--MOSS-Audio-Tokenizer-Nano-ONNX" / "snapshots"
    if not turbo_snaps.exists() or not codec_snaps.exists():
        return False
    has_turbo = any((p / "onnx_int8" / "vieneu_backbone_shared.data").exists() for p in turbo_snaps.iterdir() if p.is_dir())
    has_codec = any((p / "moss_audio_tokenizer_decode_shared.data").exists() for p in codec_snaps.iterdir() if p.is_dir())
    return has_turbo and has_codec


def _get_engine() -> Any:
    global _ENGINE
    if _ENGINE is not None:
        return _ENGINE

    with _ENGINE_LOCK:
        if _ENGINE is not None:
            return _ENGINE

        os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
        prev_offline = os.environ.get("HF_HUB_OFFLINE")
        used_offline = False
        if _has_local_v3turbo_cache() and prev_offline is None:
            os.environ["HF_HUB_OFFLINE"] = "1"
            used_offline = True

        try:
            from vieneu import Vieneu

            _ENGINE = Vieneu(mode="v3turbo", precision="int8")
            return _ENGINE
        finally:
            if used_offline:
                os.environ.pop("HF_HUB_OFFLINE", None)


def _parse_rate_multiplier(rate: str) -> float:
    m = re.match(r"^\s*([+-]?\d+(?:\.\d+)?)\s*%\s*$", str(rate or "+0%"))
    if not m:
        return 1.0
    pct = float(m.group(1))
    mult = 1.0 + pct / 100.0
    return max(0.65, min(1.5, mult))


def _synthesize_vieneu_sync(
    voice_id: str,
    text: str,
    rate: str = "+0%",
) -> bytes:
    ffmpeg = resolve_ffmpeg_path()
    if not ffmpeg:
        raise RuntimeError("ffmpeg executable not found.")

    tts = _get_engine()
    sr = int(getattr(tts, "sample_rate", 48000))

    with _SYNTH_LOCK:
        if voice_id.startswith(VIENEU_CLONE_PREFIX):
            vdir = _voices_dir()
            match = next(
                (r for r in _load_custom_voices_raw() if str(r.get("voice_id") or "") == voice_id),
                None,
            )
            if not match:
                raise RuntimeError(f"Không tìm thấy giọng clone '{voice_id}'.")
            ref_path = vdir / str(match.get("filename") or "")
            if not ref_path.exists():
                raise RuntimeError(f"Thiếu file âm thanh mẫu của giọng '{voice_id}'.")
            audio = tts.infer(text=text, ref_audio=str(ref_path))
        else:
            preset_name = voice_id[len(VIENEU_PREFIX) :] if voice_id.startswith(VIENEU_PREFIX) else voice_id
            voice_data = tts.get_preset_voice(preset_name)
            audio = tts.infer(text=text, voice=voice_data)

    with tempfile.TemporaryDirectory(prefix="vieneu_") as tmp_dir_str:
        tmp_dir = Path(tmp_dir_str)
        wav_path = tmp_dir / "out.wav"
        mp3_path = tmp_dir / "out.mp3"
        sf.write(str(wav_path), audio, sr)

        cmd = [ffmpeg, "-y", "-i", str(wav_path)]
        speed = _parse_rate_multiplier(rate)
        if abs(speed - 1.0) >= 0.02:
            cmd.extend(["-af", f"atempo={speed:.4f}"])
        cmd.extend(["-c:a", "libmp3lame", "-b:a", "128k", str(mp3_path)])

        proc = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=60)
        if proc.returncode != 0 or not mp3_path.exists():
            raise RuntimeError(f"FFmpeg encode VieNeu MP3 failed: {proc.stderr[-300:]}")
        return mp3_path.read_bytes()


async def synthesize_vieneu_mp3(
    voice_id: str,
    text: str,
    rate: str = "+0%",
    pitch: str = "+0Hz",
) -> bytes:
    del pitch  # VieNeu v3 Turbo derives natural prosody & pitch from speaker reference
    return await asyncio.to_thread(_synthesize_vieneu_sync, voice_id, text, rate)


def save_custom_cloned_voice(
    *,
    name: str,
    gender: Gender,
    audio_bytes: bytes,
    filename: str,
    ref_text: str = "",
) -> VoiceOption:
    clean_name = " ".join((name or "").split()).strip()
    if not clean_name:
        raise ValueError("Vui lòng nhập tên giọng nói.")
    if not audio_bytes or len(audio_bytes) < 256:
        raise ValueError("File âm thanh mẫu quá nhỏ hoặc rỗng.")

    ffmpeg = resolve_ffmpeg_path()
    if not ffmpeg:
        raise RuntimeError("Không tìm thấy ffmpeg.exe để chuẩn hóa file mẫu.")

    slug_base = re.sub(r"[^a-zA-Z0-9_-]+", "_", clean_name.lower()).strip("_") or "voice"
    slug = f"{slug_base[:24]}_{uuid.uuid4().hex[:6]}"
    voice_id = f"{VIENEU_CLONE_PREFIX}{slug}"
    out_filename = f"{slug}.wav"
    vdir = _voices_dir()
    out_wav = vdir / out_filename

    suffix = Path(filename or "sample.wav").suffix or ".wav"
    with tempfile.TemporaryDirectory(prefix="vieneu_ref_") as tmp_dir_str:
        src_path = Path(tmp_dir_str) / f"input{suffix}"
        src_path.write_bytes(audio_bytes)
        cmd = [
            ffmpeg,
            "-y",
            "-i",
            str(src_path),
            "-t",
            "12",
            "-ac",
            "1",
            "-ar",
            "48000",
            "-c:a",
            "pcm_s16le",
            str(out_wav),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=60)
        if proc.returncode != 0 or not out_wav.exists() or out_wav.stat().st_size < 1024:
            out_wav.unlink(missing_ok=True)
            raise RuntimeError("Không đọc được file âm thanh mẫu (hãy dùng .wav / .mp3 / .m4a dài 3–12s).")

    rows = _load_custom_voices_raw()
    rows.append(
        {
            "voice_id": voice_id,
            "name": clean_name,
            "gender": gender,
            "filename": out_filename,
            "ref_text": ref_text.strip(),
        }
    )
    _save_custom_voices_raw(rows)

    return VoiceOption(
        short_name=voice_id,
        friendly_name=f"{clean_name} — Giọng Clone",
        locale="vi-VN",
        language_code="vi",
        gender=gender,
        provider="vieneu_clone",
    )


def delete_custom_cloned_voice(voice_id: str) -> bool:
    vdir = _voices_dir()
    rows = _load_custom_voices_raw()
    remaining: list[dict[str, Any]] = []
    removed = False
    for row in rows:
        if str(row.get("voice_id") or "") == voice_id:
            fn = str(row.get("filename") or "")
            if fn:
                (vdir / fn).unlink(missing_ok=True)
            removed = True
        else:
            remaining.append(row)
    if removed:
        _save_custom_voices_raw(remaining)
    return removed
