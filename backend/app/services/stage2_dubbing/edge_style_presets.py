from __future__ import annotations

from typing import Any

from app.models.dubbing import Gender, VoiceOption

# Instant Edge-TTS prosody presets (zero extra model download, adapted from neivnek/marketing omnivoice_tts.py)
EDGE_STYLE_PRESETS: list[dict[str, Any]] = [
    {
        "short_name": "edge-style:vi-VN-HoaiMyNeural:energetic",
        "base_voice": "vi-VN-HoaiMyNeural",
        "friendly_name": "Hoài My · Review sôi động (+12%)",
        "gender": "female",
        "locale": "vi-VN",
        "language_code": "vi",
        "rate": "+12%",
        "pitch": "+6Hz",
    },
    {
        "short_name": "edge-style:vi-VN-HoaiMyNeural:warm",
        "base_voice": "vi-VN-HoaiMyNeural",
        "friendly_name": "Hoài My · Kể chuyện trầm ấm",
        "gender": "female",
        "locale": "vi-VN",
        "language_code": "vi",
        "rate": "-4%",
        "pitch": "-6Hz",
    },
    {
        "short_name": "edge-style:vi-VN-HoaiMyNeural:cute",
        "base_voice": "vi-VN-HoaiMyNeural",
        "friendly_name": "Hoài My · Trẻ trung, giọng sáng",
        "gender": "female",
        "locale": "vi-VN",
        "language_code": "vi",
        "rate": "+8%",
        "pitch": "+14Hz",
    },
    {
        "short_name": "edge-style:vi-VN-NamMinhNeural:energetic",
        "base_voice": "vi-VN-NamMinhNeural",
        "friendly_name": "Nam Minh · Review / Bán hàng năng lượng",
        "gender": "male",
        "locale": "vi-VN",
        "language_code": "vi",
        "rate": "+12%",
        "pitch": "+6Hz",
    },
    {
        "short_name": "edge-style:vi-VN-NamMinhNeural:deep",
        "base_voice": "vi-VN-NamMinhNeural",
        "friendly_name": "Nam Minh · Trầm ấm kể chuyện",
        "gender": "male",
        "locale": "vi-VN",
        "language_code": "vi",
        "rate": "-5%",
        "pitch": "-10Hz",
    },
    {
        "short_name": "edge-style:vi-VN-NamMinhNeural:news",
        "base_voice": "vi-VN-NamMinhNeural",
        "friendly_name": "Nam Minh · Phát thanh tin tức rõ ràng",
        "gender": "male",
        "locale": "vi-VN",
        "language_code": "vi",
        "rate": "+4%",
        "pitch": "-2Hz",
    },
    {
        "short_name": "edge-style:en-US-AvaNeural:energetic",
        "base_voice": "en-US-AvaNeural",
        "friendly_name": "Ava · Energetic Review (+10%)",
        "gender": "female",
        "locale": "en-US",
        "language_code": "en",
        "rate": "+10%",
        "pitch": "+4Hz",
    },
    {
        "short_name": "edge-style:en-US-AndrewNeural:deep",
        "base_voice": "en-US-AndrewNeural",
        "friendly_name": "Andrew · Deep Storytelling",
        "gender": "male",
        "locale": "en-US",
        "language_code": "en",
        "rate": "-5%",
        "pitch": "-8Hz",
    },
]

_PRESET_MAP: dict[str, dict[str, Any]] = {p["short_name"]: p for p in EDGE_STYLE_PRESETS}


def is_edge_style_voice(voice_id: str) -> bool:
    return (voice_id or "").strip() in _PRESET_MAP


def list_edge_style_voice_options() -> list[VoiceOption]:
    options: list[VoiceOption] = []
    for p in EDGE_STYLE_PRESETS:
        gender: Gender = "male" if p["gender"] == "male" else "female"
        options.append(
            VoiceOption(
                short_name=str(p["short_name"]),
                friendly_name=str(p["friendly_name"]),
                locale=str(p["locale"]),
                language_code=str(p["language_code"]),
                gender=gender,
                provider="edge_style",
            )
        )
    return options


def resolve_edge_style_voice(
    voice_id: str,
    rate: str = "+0%",
    pitch: str = "+0Hz",
) -> tuple[str, str, str]:
    """
    Expand an expressive Edge-TTS preset into (base_voice_id, rate, pitch).
    Preserves explicit non-default rate/pitch overrides supplied by the user.
    """
    preset = _PRESET_MAP.get((voice_id or "").strip())
    if not preset:
        return voice_id, rate, pitch

    norm_rate = (rate or "").strip()
    norm_pitch = (pitch or "").strip()
    eff_rate = str(preset["rate"]) if norm_rate in ("", "+0%", "0%") else norm_rate
    eff_pitch = str(preset["pitch"]) if norm_pitch in ("", "+0Hz", "0Hz") else norm_pitch
    return str(preset["base_voice"]), eff_rate, eff_pitch
