from __future__ import annotations

import os
import re
import threading
from pathlib import Path
from typing import Optional

from app.config import settings

_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_VI_DIACRITIC_RE = re.compile(
    r"[ăâđêôơưĂÂĐÊÔƠƯàáảãạằắẳẵặầấẩẫậèéẻẽẹềếểễệìíỉĩịòóỏõọồốổỗộờớởỡợùúủũụừứửữựỳýỷỹỵ]"
)

_LOCK = threading.Lock()
_LOADED = False
_ARGOS_AVAILABLE = False
_TRANSLATION_CACHE: dict[tuple[str, str], object] = {}


def _normalize_argos_code(lang: Optional[str]) -> str:
    raw = str(lang or "").strip().lower().replace("_", "-")
    if not raw or raw == "auto":
        return "auto"
    if raw.startswith("zh"):
        return "zh"
    if raw.startswith("vi"):
        return "vi"
    if raw.startswith("en"):
        return "en"
    return raw.split("-", 1)[0]


def detect_simple_lang(text: str) -> str:
    """Fast heuristic language detector for Vietnamese, Chinese, and English."""
    clean = (text or "").strip()
    if not clean:
        return "en"
    if _CJK_RE.search(clean):
        return "zh"
    if _VI_DIACRITIC_RE.search(clean):
        return "vi"
    return "en"


def _argos_packages_dir() -> Path:
    target = settings.data_path / "models" / "argos"
    target.mkdir(parents=True, exist_ok=True)
    return target


def _ensure_argos_loaded() -> bool:
    global _LOADED, _ARGOS_AVAILABLE
    if _LOADED:
        return _ARGOS_AVAILABLE
    with _LOCK:
        if _LOADED:
            return _ARGOS_AVAILABLE
        try:
            pkg_dir = _argos_packages_dir()
            os.environ.setdefault("ARGOS_PACKAGES_DIR", str(pkg_dir))
            import argostranslate.settings as argos_settings
            import argostranslate.translate as argos_translate

            # Ensure package_data_dir honors workspace data/models/argos even if env var was read earlier
            if hasattr(argos_settings, "package_data_dir"):
                argos_settings.package_data_dir = pkg_dir
            if hasattr(argos_settings, "package_dirs") and pkg_dir not in argos_settings.package_dirs:
                argos_settings.package_dirs.insert(0, pkg_dir)

            langs = argos_translate.get_installed_languages()
            for src in langs:
                for dst in langs:
                    if src.code == dst.code:
                        continue
                    try:
                        tr = src.get_translation(dst)
                        if tr is not None:
                            _TRANSLATION_CACHE[(src.code, dst.code)] = tr
                    except Exception:
                        continue

            _ARGOS_AVAILABLE = bool(_TRANSLATION_CACHE)
        except Exception:
            _ARGOS_AVAILABLE = False
        _LOADED = True
        return _ARGOS_AVAILABLE


def invalidate_offline_translator_cache() -> None:
    """Reset cached Argos translation objects (e.g. after installing new models)."""
    global _LOADED, _ARGOS_AVAILABLE
    with _LOCK:
        _TRANSLATION_CACHE.clear()
        _LOADED = False
        _ARGOS_AVAILABLE = False


def is_offline_translator_ready() -> bool:
    """Return True if Argos Translate is installed with at least vi<->en offline packs."""
    if not _ensure_argos_loaded():
        return False
    return ("vi", "en") in _TRANSLATION_CACHE and ("en", "vi") in _TRANSLATION_CACHE


def _run_direct(text: str, src: str, dst: str) -> Optional[str]:
    tr = _TRANSLATION_CACHE.get((src, dst))
    if tr is None:
        return None
    try:
        out = str(tr.translate(text) or "").strip()  # type: ignore[attr-defined]
        return out or None
    except Exception:
        return None


def translate_text_offline(
    text: str,
    target_lang: str,
    source_lang: Optional[str] = None,
) -> Optional[str]:
    """Translate text 100% offline using Argos Translate (CTranslate2) with automatic English pivot."""
    clean = (text or "").strip()
    if not clean:
        return None

    dst = _normalize_argos_code(target_lang)
    src = _normalize_argos_code(source_lang)
    if src == "auto":
        src = detect_simple_lang(clean)
    if dst == "auto" or src == dst:
        return None

    if not _ensure_argos_loaded():
        return None

    # 1) Direct translation pack (e.g. vi->en, en->vi, en->zh, zh->en)
    direct = _run_direct(clean, src, dst)
    if direct:
        return direct

    # 2) Explicit 2-hop pivot via English (e.g. vi->en->zh, zh->en->vi)
    if src != "en" and dst != "en":
        mid = _run_direct(clean, src, "en")
        if mid:
            pivoted = _run_direct(mid, "en", dst)
            if pivoted:
                return pivoted

    return None
