from __future__ import annotations

from typing import Optional

from app.models.dubbing import Gender, LanguageOption, VoiceOption
from app.services.stage2_dubbing.edge_style_presets import list_edge_style_voice_options
from app.services.stage2_dubbing.elevenlabs_tts import list_elevenlabs_voice_options
from app.services.stage2_dubbing.vieneu_tts import (
    get_default_vieneu_voices,
    is_vieneu_available,
    list_vieneu_voice_options,
)

# Curated catalog of 25+ target languages with reliable Edge-TTS Male & Female neural voices
CURATED_LANGUAGES: list[LanguageOption] = [
    LanguageOption(code="vi", name="Vietnamese", native_name="Tiếng Việt", default_male_voice="vi-VN-NamMinhNeural", default_female_voice="vi-VN-HoaiMyNeural"),
    LanguageOption(code="en", name="English", native_name="English", default_male_voice="en-US-AndrewNeural", default_female_voice="en-US-AvaNeural"),
    LanguageOption(code="zh", name="Chinese (Mandarin)", native_name="中文 (普通话)", default_male_voice="zh-CN-YunxiNeural", default_female_voice="zh-CN-XiaoxiaoNeural"),
    LanguageOption(code="ja", name="Japanese", native_name="日本語", default_male_voice="ja-JP-KeitaNeural", default_female_voice="ja-JP-NanamiNeural"),
    LanguageOption(code="ko", name="Korean", native_name="한국어", default_male_voice="ko-KR-InJoonNeural", default_female_voice="ko-KR-SunHiNeural"),
    LanguageOption(code="th", name="Thai", native_name="ภาษาไทย", default_male_voice="th-TH-NiwatNeural", default_female_voice="th-TH-PremwadeeNeural"),
    LanguageOption(code="km", name="Khmer", native_name="ភាសាខ្មែរ", default_male_voice="km-KH-PisethNeural", default_female_voice="km-KH-SreymomNeural"),
    LanguageOption(code="id", name="Indonesian", native_name="Bahasa Indonesia", default_male_voice="id-ID-ArdiNeural", default_female_voice="id-ID-GadisNeural"),
    LanguageOption(code="ms", name="Malay", native_name="Bahasa Melayu", default_male_voice="ms-MY-OsmanNeural", default_female_voice="ms-MY-YasminNeural"),
    LanguageOption(code="tl", name="Filipino / Tagalog", native_name="Filipino", default_male_voice="fil-PH-AngeloNeural", default_female_voice="fil-PH-BlessicaNeural"),
    LanguageOption(code="hi", name="Hindi", native_name="हिन्दी", default_male_voice="hi-IN-MadhurNeural", default_female_voice="hi-IN-SwaraNeural"),
    LanguageOption(code="fr", name="French", native_name="Français", default_male_voice="fr-FR-HenriNeural", default_female_voice="fr-FR-DeniseNeural"),
    LanguageOption(code="de", name="German", native_name="Deutsch", default_male_voice="de-DE-ConradNeural", default_female_voice="de-DE-KatjaNeural"),
    LanguageOption(code="es", name="Spanish", native_name="Español", default_male_voice="es-ES-AlvaroNeural", default_female_voice="es-ES-ElviraNeural"),
    LanguageOption(code="pt", name="Portuguese", native_name="Português", default_male_voice="pt-BR-AntonioNeural", default_female_voice="pt-BR-FranciscaNeural"),
    LanguageOption(code="it", name="Italian", native_name="Italiano", default_male_voice="it-IT-DiegoNeural", default_female_voice="it-IT-ElsaNeural"),
    LanguageOption(code="ru", name="Russian", native_name="Русский", default_male_voice="ru-RU-DmitryNeural", default_female_voice="ru-RU-SvetlanaNeural"),
    LanguageOption(code="ar", name="Arabic", native_name="العربية", default_male_voice="ar-SA-HamedNeural", default_female_voice="ar-SA-ZariyahNeural"),
    LanguageOption(code="tr", name="Turkish", native_name="Türkçe", default_male_voice="tr-TR-AhmetNeural", default_female_voice="tr-TR-EmelNeural"),
    LanguageOption(code="nl", name="Dutch", native_name="Nederlands", default_male_voice="nl-NL-MaartenNeural", default_female_voice="nl-NL-ColetteNeural"),
    LanguageOption(code="pl", name="Polish", native_name="Polski", default_male_voice="pl-PL-MarekNeural", default_female_voice="pl-PL-ZofiaNeural"),
    LanguageOption(code="uk", name="Ukrainian", native_name="Українська", default_male_voice="uk-UA-OstapNeural", default_female_voice="uk-UA-PolinaNeural"),
    LanguageOption(code="my", name="Burmese", native_name="မြန်မာဘာသာ", default_male_voice="my-MM-ThihaNeural", default_female_voice="my-MM-NilarNeural"),
    LanguageOption(code="lo", name="Lao", native_name="ລາວ", default_male_voice="lo-LA-ChanthavongNeural", default_female_voice="lo-LA-KeomanyNeural"),
    LanguageOption(code="sv", name="Swedish", native_name="Svenska", default_male_voice="sv-SE-MattiasNeural", default_female_voice="sv-SE-SofieNeural"),
]

_CURATED_MAP: dict[str, LanguageOption] = {lang.code: lang for lang in CURATED_LANGUAGES}

_FALLBACK_VOICES: list[VoiceOption] = [
    VoiceOption(short_name=lang.default_female_voice, friendly_name=f"{lang.name} Female", locale=lang.default_female_voice.rsplit("-", 1)[0], language_code=lang.code, gender="female")
    for lang in CURATED_LANGUAGES
] + [
    VoiceOption(short_name=lang.default_male_voice, friendly_name=f"{lang.name} Male", locale=lang.default_male_voice.rsplit("-", 1)[0], language_code=lang.code, gender="male")
    for lang in CURATED_LANGUAGES
]

_CACHED_VOICES: Optional[list[VoiceOption]] = None


def normalize_lang_code(code: str) -> str:
    clean = (code or "en").strip().lower().replace("_", "-")
    base = clean.split("-", 1)[0]
    if base == "fil":
        return "tl"
    return base


async def _get_edge_voices() -> list[VoiceOption]:
    """Fetch and cache Edge-TTS voices in memory, falling back to curated catalog if offline."""
    global _CACHED_VOICES
    if _CACHED_VOICES is not None:
        return _CACHED_VOICES

    try:
        import asyncio
        import edge_tts

        raw_voices = await asyncio.wait_for(edge_tts.list_voices(), timeout=5.0)
        parsed: list[VoiceOption] = []
        for v in raw_voices:
            short_name = str(v.get("ShortName") or "")
            locale = str(v.get("Locale") or "")
            raw_gender = str(v.get("Gender") or "Female").lower()
            gender: Gender = "male" if raw_gender == "male" else "female"
            lang_code = normalize_lang_code(locale)
            if not short_name or not locale:
                continue
            parsed.append(
                VoiceOption(
                    short_name=short_name,
                    friendly_name=str(v.get("FriendlyName") or short_name),
                    locale=locale,
                    language_code=lang_code,
                    gender=gender,
                    provider="edge",
                )
            )
        if parsed:
            _CACHED_VOICES = parsed
            return parsed
    except Exception:
        pass

    return list(_FALLBACK_VOICES)


async def get_all_voices() -> list[VoiceOption]:
    """Return offline VieNeu voices, optional ElevenLabs voices, expressive Edge-TTS presets, and standard Edge-TTS voices."""
    edge_voices = await _get_edge_voices()
    edge_style_voices = list_edge_style_voice_options()
    elevenlabs_voices = list_elevenlabs_voice_options()
    vieneu_voices = list_vieneu_voice_options()
    return vieneu_voices + elevenlabs_voices + edge_style_voices + edge_voices


async def get_languages_catalog() -> list[LanguageOption]:
    """Return curated languages merged with any extra languages discovered from Edge-TTS."""
    voices = await get_all_voices()
    catalog: dict[str, LanguageOption] = {lang.code: lang for lang in CURATED_LANGUAGES}
    if "vi" in catalog and is_vieneu_available():
        vi_male, vi_female = get_default_vieneu_voices()
        catalog["vi"] = catalog["vi"].model_copy(
            update={
                "default_male_voice": vi_male,
                "default_female_voice": vi_female,
            }
        )

    by_lang: dict[str, list[VoiceOption]] = {}
    for v in voices:
        by_lang.setdefault(v.language_code, []).append(v)

    for code, lang_voices in by_lang.items():
        if code in catalog:
            continue
        male = next((v.short_name for v in lang_voices if v.gender == "male"), lang_voices[0].short_name)
        female = next((v.short_name for v in lang_voices if v.gender == "female"), lang_voices[0].short_name)
        catalog[code] = LanguageOption(
            code=code,
            name=code.upper(),
            native_name=lang_voices[0].locale,
            default_male_voice=male,
            default_female_voice=female,
        )

    curated_codes = [l.code for l in CURATED_LANGUAGES]
    extra_codes = sorted(c for c in catalog if c not in curated_codes)
    return [catalog[c] for c in curated_codes] + [catalog[c] for c in extra_codes]


def pick_default_voice(
    target_language: str,
    gender: Gender,
    voices: Optional[list[VoiceOption]] = None,
) -> str:
    code = normalize_lang_code(target_language)
    if code == "vi" and is_vieneu_available():
        vi_male, vi_female = get_default_vieneu_voices()
        return vi_male if gender == "male" else vi_female
    curated = _CURATED_MAP.get(code)
    if curated:
        return curated.default_male_voice if gender == "male" else curated.default_female_voice

    if voices:
        matching = [v for v in voices if v.language_code == code and v.gender == gender]
        if matching:
            return matching[0].short_name
        any_lang = [v for v in voices if v.language_code == code]
        if any_lang:
            return any_lang[0].short_name

    return "en-US-AndrewNeural" if gender == "male" else "en-US-AvaNeural"
