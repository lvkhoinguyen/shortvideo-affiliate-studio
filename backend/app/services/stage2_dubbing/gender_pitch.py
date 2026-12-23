from __future__ import annotations

from typing import Optional

import librosa
import numpy as np

from app.models.dubbing import Gender

# Typical vocal fundamental frequency (F0) threshold separating adult male (~85-165 Hz) & female (~165-255 Hz)
PITCH_GENDER_THRESHOLD_HZ = 165.0


def _highpass_vocal(audio: np.ndarray, sr: int, cutoff_hz: float = 80.0) -> np.ndarray:
    """Attenuate sub-bass BGM rumble so it does not skew vocal F0 estimation downward."""
    if len(audio) < 64 or sr <= int(cutoff_hz * 2.5):
        return audio
    try:
        from scipy.signal import butter, sosfiltfilt

        nyq = 0.5 * float(sr)
        norm_cutoff = max(0.001, min(0.95, cutoff_hz / nyq))
        sos = butter(4, norm_cutoff, btype="highpass", output="sos")
        filtered = sosfiltfilt(sos, audio)
        return np.asarray(filtered, dtype=np.float32)
    except Exception:
        return audio


def estimate_gender_from_audio(
    samples: np.ndarray,
    sr: int,
) -> tuple[Gender, Optional[float], float]:
    """
    Estimate speaker gender (male/female) on CPU using median F0 via librosa.yin.
    Filters silent frames by RMS energy and applies a gentle high-pass filter so
    sub-bass BGM rumble does not skew pitch downward.
    """
    if samples is None or len(samples) < max(int(sr * 0.15), 512):
        return "female", None, 0.50

    audio = np.asarray(samples, dtype=np.float32)
    if audio.ndim > 1:
        audio = np.mean(audio, axis=1)

    peak = float(np.max(np.abs(audio)))
    if peak < 1e-4:
        return "female", None, 0.50

    audio = _highpass_vocal(audio, sr, cutoff_hz=80.0)

    frame_length = 2048
    hop_length = 512
    try:
        rms = librosa.feature.rms(y=audio, frame_length=frame_length, hop_length=hop_length)[0]
        f0 = librosa.yin(
            audio,
            fmin=75.0,
            fmax=340.0,
            sr=sr,
            frame_length=frame_length,
            hop_length=hop_length,
        )
    except Exception:
        return "female", None, 0.50

    n = min(len(rms), len(f0))
    if n == 0:
        return "female", None, 0.50

    rms = rms[:n]
    f0 = f0[:n]
    energy_thresh = max(float(np.percentile(rms, 35)) * 0.6, 0.005)
    voiced_mask = (rms >= energy_thresh) & (f0 >= 70.0) & (f0 <= 330.0)

    voiced_f0 = f0[voiced_mask]
    if len(voiced_f0) < 3:
        # Relax RMS filter slightly for quiet tracks
        voiced_f0 = f0[(f0 >= 70.0) & (f0 <= 330.0)]

    if len(voiced_f0) == 0:
        return "female", None, 0.50

    median_f0 = float(np.median(voiced_f0))
    gender: Gender = "male" if median_f0 < PITCH_GENDER_THRESHOLD_HZ else "female"
    distance = abs(median_f0 - PITCH_GENDER_THRESHOLD_HZ)
    confidence = min(0.98, max(0.55, 0.55 + (distance / 80.0) * 0.43))
    return gender, round(median_f0, 1), round(confidence, 2)
