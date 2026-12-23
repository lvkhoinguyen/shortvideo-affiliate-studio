from __future__ import annotations

import numpy as np

from app.models.dubbing import TranscriptSegment
from app.models.variants import SceneShot
from app.services.stage2_dubbing.asr_diarizer import (
    _refine_diarization_by_gender,
    build_speaker_profiles,
    diarize_segments_cpu,
)
from app.services.stage2_dubbing.gender_pitch import estimate_gender_from_audio
from app.services.stage5_variants.variant_builder import _resolve_voice_for_scene


def _harmonic_tone(f0: float, duration: float, sr: int = 16000, amp: float = 0.35) -> np.ndarray:
    t = np.linspace(0, duration, int(sr * duration), endpoint=False, dtype=np.float32)
    sig = (
        0.6 * np.sin(2 * np.pi * f0 * t)
        + 0.25 * np.sin(2 * np.pi * 2 * f0 * t)
        + 0.15 * np.sin(2 * np.pi * 3 * f0 * t)
    )
    return (sig * amp).astype(np.float32)


def test_estimate_gender_from_audio_pitch():
    sr = 16000
    male_audio = _harmonic_tone(115.0, 1.5, sr=sr)
    gender_m, f0_m, conf_m = estimate_gender_from_audio(male_audio, sr)
    assert gender_m == "male"
    assert f0_m is not None and 100.0 <= f0_m <= 135.0
    assert conf_m >= 0.65

    female_audio = _harmonic_tone(220.0, 1.5, sr=sr)
    gender_f, f0_f, conf_f = estimate_gender_from_audio(female_audio, sr)
    assert gender_f == "female"
    assert f0_f is not None and 200.0 <= f0_f <= 245.0
    assert conf_f >= 0.65

    # Silence safety check
    silence = np.zeros(sr, dtype=np.float32)
    g_sil, f0_sil, _ = estimate_gender_from_audio(silence, sr)
    assert g_sil in ("male", "female")
    assert f0_sil is None


def test_female_voice_with_sub_bass_bgm_remains_female():
    sr = 16000
    female = _harmonic_tone(215.0, 2.0, sr=sr, amp=0.30)
    t = np.linspace(0, 2.0, int(sr * 2.0), endpoint=False, dtype=np.float32)
    bass_bgm = (0.45 * np.sin(2 * np.pi * 55.0 * t)).astype(np.float32)
    mixed = female + bass_bgm
    gender, f0, conf = estimate_gender_from_audio(mixed, sr)
    assert gender == "female"
    assert f0 is not None and f0 >= 180.0
    assert conf >= 0.60


def test_cpu_diarizer_separates_two_distinct_voices_and_keeps_single_voice():
    sr = 16000
    # 4 segments alternating between distinct male (110Hz) and female (235Hz) voices
    s0 = _harmonic_tone(110.0, 1.0, sr=sr)
    s1 = _harmonic_tone(235.0, 1.0, sr=sr)
    s2 = _harmonic_tone(112.0, 1.0, sr=sr)
    s3 = _harmonic_tone(232.0, 1.0, sr=sr)
    combined = np.concatenate([s0, s1, s2, s3])

    segs = [
        TranscriptSegment(id=0, start=0.0, end=1.0, text="A"),
        TranscriptSegment(id=1, start=1.0, end=2.0, text="B"),
        TranscriptSegment(id=2, start=2.0, end=3.0, text="C"),
        TranscriptSegment(id=3, start=3.0, end=4.0, text="D"),
    ]
    diarized, engine = diarize_segments_cpu(combined, sr, segs, max_speakers=4)
    assert engine == "cpu_mfcc_clustering"
    assert diarized[0].speaker_id == diarized[2].speaker_id
    assert diarized[1].speaker_id == diarized[3].speaker_id
    assert diarized[0].speaker_id != diarized[1].speaker_id

    profiles = build_speaker_profiles(combined, sr, diarized, "vi")
    assert len(profiles) == 2
    genders = {p.gender for p in profiles}
    assert genders == {"male", "female"}
    assert len({p.voice_id for p in profiles}) == 2
    assert any("(Nam)" in p.label for p in profiles)
    assert any("(Nữ)" in p.label for p in profiles)

    # Single voice across all segments -> stays 1 speaker
    single = _harmonic_tone(130.0, 4.0, sr=sr)
    diarized_single, _ = diarize_segments_cpu(single, sr, segs, max_speakers=4)
    assert len({s.speaker_id for s in diarized_single}) == 1


def test_gender_refinement_splits_bimodal_and_merges_single_outlier():
    # Bimodal split when clustering collapsed to 1 speaker
    seg_infos_mixed = [
        ("male", 115.0, 0.85),
        ("female", 225.0, 0.88),
        ("male", 120.0, 0.82),
        ("female", 220.0, 0.85),
    ]
    split = _refine_diarization_by_gender(seg_infos_mixed, [0, 0, 0, 0], max_speakers=4)
    assert split[0] == split[2]
    assert split[1] == split[3]
    assert split[0] != split[1]

    # Single same-gender outlier (1 segment within 22 Hz of majority cluster) merges back
    seg_infos_outlier = [
        ("male", 112.0, 0.85),
        ("male", 115.0, 0.84),
        ("male", 114.0, 0.84),
        ("male", 126.0, 0.78),
    ]
    merged = _refine_diarization_by_gender(seg_infos_outlier, [0, 0, 0, 1], max_speakers=4)
    assert len(set(merged)) == 1

    # Single-segment minority-gender pitch glitch on a >=5-segment monologue absorbs into dominant gender
    seg_infos_monologue_glitch = [
        ("female", 212.7, 0.81),
        ("male", 150.6, 0.63),
        ("male", 155.0, 0.65),
        ("male", 148.0, 0.68),
        ("male", 152.0, 0.66),
        ("male", 145.0, 0.70),
    ]
    fixed = _refine_diarization_by_gender(seg_infos_monologue_glitch, [0, 1, 2, 2, 2, 2], max_speakers=4)
    assert len(set(fixed)) == 1


def test_stage5_resolve_voice_for_scene_matches_speaker_and_respects_override():
    spk_map = {
        "SPEAKER_00": "vieneu:Hải Đăng",
        "SPEAKER_01": "vieneu:Ngọc Huyền",
    }
    timeline = [
        (0.0, 4.0, "SPEAKER_00"),
        (4.0, 9.0, "SPEAKER_01"),
    ]
    scene_male = SceneShot(scene_id=0, start=0.2, end=3.8, duration=3.6)
    scene_female = SceneShot(scene_id=1, start=4.2, end=8.8, duration=4.6)

    assert _resolve_voice_for_scene(scene_male, "fallback", "", spk_map, timeline) == "vieneu:Hải Đăng"
    assert _resolve_voice_for_scene(scene_female, "fallback", "", spk_map, timeline) == "vieneu:Ngọc Huyền"
    # Manual override wins
    assert (
        _resolve_voice_for_scene(scene_male, "fallback", "vieneu:Custom", spk_map, timeline)
        == "vieneu:Custom"
    )
