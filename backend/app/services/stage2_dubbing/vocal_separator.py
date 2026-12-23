from __future__ import annotations

import logging
import shutil
import subprocess
from pathlib import Path

from app.config import ensure_ffmpeg_in_path, resolve_ffmpeg_path, settings

logger = logging.getLogger(__name__)


def extract_stereo_audio(source_mp4: Path, out_wav: Path, sr: int = 44100) -> Path:
    ffmpeg = resolve_ffmpeg_path()
    if not ffmpeg:
        raise RuntimeError("ffmpeg executable not found.")
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        ffmpeg,
        "-y",
        "-i",
        str(source_mp4),
        "-vn",
        "-ac",
        "2",
        "-ar",
        str(sr),
        "-c:a",
        "pcm_s16le",
        str(out_wav),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=60)
    if proc.returncode != 0 or not out_wav.exists():
        raise RuntimeError(f"Không thể tách audio từ video: {proc.stderr[-500:]}")
    return out_wav


def _has_audio_stream(source_mp4: Path) -> bool:
    from app.core.media_export import probe_video

    try:
        meta = probe_video(source_mp4)
        return meta.audio_codec is not None
    except Exception:
        return True


def _write_silent_wav(out_wav: Path, duration: float, sr: int = 44100) -> Path:
    import numpy as np
    import soundfile as sf

    n = max(int(round(duration * sr)), sr)
    sf.write(str(out_wav), np.zeros((n, 2), dtype=np.float32), sr)
    return out_wav


def _run_audio_separator(audio_wav: Path, out_dir: Path) -> tuple[Path, Path]:
    ensure_ffmpeg_in_path()
    from audio_separator.separator import Separator

    sep_tmp = out_dir / "_sep_tmp"
    sep_tmp.mkdir(parents=True, exist_ok=True)
    try:
        model_dir = settings.data_path / "models" / "audio_separator"
        model_dir.mkdir(parents=True, exist_ok=True)

        separator = Separator(
            output_dir=str(sep_tmp),
            model_file_dir=str(model_dir),
            output_format="WAV",
        )
        separator.load_model(model_filename="UVR-MDX-NET-Inst_HQ_3.onnx")
        output_files = separator.separate(str(audio_wav))

        vocals_src = None
        bgm_src = None
        for f in output_files:
            p = Path(f)
            if not p.is_absolute():
                p = sep_tmp / p
            low = p.name.lower()
            if "vocal" in low:
                vocals_src = p
            elif "instrumental" in low or "no_vocals" in low or "bgm" in low:
                bgm_src = p

        if not vocals_src or not bgm_src:
            raise RuntimeError(f"audio-separator did not return expected stems: {output_files}")

        bgm_dst = out_dir / "bgm.wav"
        vocals_dst = out_dir / "vocals.wav"
        shutil.move(str(bgm_src), str(bgm_dst))
        shutil.move(str(vocals_src), str(vocals_dst))
        return bgm_dst, vocals_dst
    finally:
        shutil.rmtree(sep_tmp, ignore_errors=True)


def _run_demucs(audio_wav: Path, out_dir: Path) -> tuple[Path, Path]:
    ensure_ffmpeg_in_path()
    sep_tmp = out_dir / "_demucs_tmp"
    sep_tmp.mkdir(parents=True, exist_ok=True)
    try:
        cmd = [
            "demucs",
            "--two-stems=vocals",
            "-n",
            "htdemucs",
            "-o",
            str(sep_tmp),
            str(audio_wav),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=120)
        if proc.returncode != 0:
            raise RuntimeError(f"demucs failed: {proc.stderr[-500:]}")

        stem_dir = sep_tmp / "htdemucs" / audio_wav.stem
        vocals_src = stem_dir / "vocals.wav"
        bgm_src = stem_dir / "no_vocals.wav"
        if not vocals_src.exists() or not bgm_src.exists():
            raise RuntimeError("demucs output stems missing.")

        bgm_dst = out_dir / "bgm.wav"
        vocals_dst = out_dir / "vocals.wav"
        shutil.move(str(bgm_src), str(bgm_dst))
        shutil.move(str(vocals_src), str(vocals_dst))
        return bgm_dst, vocals_dst
    finally:
        shutil.rmtree(sep_tmp, ignore_errors=True)


def _run_ffmpeg_fallback(audio_wav: Path, out_dir: Path) -> tuple[Path, Path]:
    """
    Fast CPU-only fallback: attenuates center vocal band via mid-side cancellation / notch EQ
    for bgm.wav and isolates speech band (150Hz-4500Hz) for vocals.wav.
    """
    ffmpeg = resolve_ffmpeg_path()
    if not ffmpeg:
        raise RuntimeError("ffmpeg executable not found.")

    bgm_dst = out_dir / "bgm.wav"
    vocals_dst = out_dir / "vocals.wav"

    # Center-channel vocal suppression + vocal frequency attenuation
    bgm_cmd = [
        ffmpeg,
        "-y",
        "-i",
        str(audio_wav),
        "-af",
        "stereotools=mlev=0.35:slev=1.15,equalizer=f=1200:t=q:w=1.2:g=-8,equalizer=f=2800:t=q:w=1.2:g=-6",
        "-ac",
        "2",
        "-ar",
        "44100",
        "-c:a",
        "pcm_s16le",
        str(bgm_dst),
    ]
    p1 = subprocess.run(bgm_cmd, capture_output=True, text=True, check=False, timeout=60)
    if p1.returncode != 0:
        raise RuntimeError(f"FFmpeg BGM separation failed: {p1.stderr[-400:]}")

    vocals_cmd = [
        ffmpeg,
        "-y",
        "-i",
        str(audio_wav),
        "-af",
        "highpass=f=140,lowpass=f=4500",
        "-ac",
        "2",
        "-ar",
        "44100",
        "-c:a",
        "pcm_s16le",
        str(vocals_dst),
    ]
    p2 = subprocess.run(vocals_cmd, capture_output=True, text=True, check=False, timeout=60)
    if p2.returncode != 0:
        raise RuntimeError(f"FFmpeg vocals isolation failed: {p2.stderr[-400:]}")

    return bgm_dst, vocals_dst


def separate_vocals_and_bgm(
    source_mp4: Path,
    job_dir: Path,
    *,
    force: bool = False,
    engine: str = "auto",
) -> tuple[Path, Path, str, bool]:
    """Separate vocals and background music; caches bgm.wav and vocals.wav per job_id."""
    bgm_path = job_dir / "bgm.wav"
    vocals_path = job_dir / "vocals.wav"
    if not force and bgm_path.exists() and vocals_path.exists():
        return bgm_path, vocals_path, "cached", True

    if not _has_audio_stream(source_mp4):
        from app.core.media_export import probe_video

        dur = probe_video(source_mp4).duration
        _write_silent_wav(bgm_path, dur)
        _write_silent_wav(vocals_path, dur)
        return bgm_path, vocals_path, "silent_source", False

    audio_stereo = job_dir / "audio_stereo.wav"
    extract_stereo_audio(source_mp4, audio_stereo, sr=44100)
    ensure_ffmpeg_in_path()

    if engine in ("auto", "audio_separator"):
        try:
            import audio_separator  # noqa: F401

            b, v = _run_audio_separator(audio_stereo, job_dir)
            return b, v, "audio_separator", False
        except Exception as exc:
            logger.warning("audio_separator failed, falling back: %s", exc)
            if engine == "audio_separator":
                raise

    if engine in ("auto", "demucs"):
        if shutil.which("demucs"):
            try:
                b, v = _run_demucs(audio_stereo, job_dir)
                return b, v, "demucs", False
            except Exception as exc:
                logger.warning("demucs failed, falling back: %s", exc)
                if engine == "demucs":
                    raise
        elif engine == "demucs":
            raise RuntimeError("demucs CLI chưa được cài đặt trong môi trường.")

    b, v = _run_ffmpeg_fallback(audio_stereo, job_dir)
    return b, v, "ffmpeg_fallback", False
