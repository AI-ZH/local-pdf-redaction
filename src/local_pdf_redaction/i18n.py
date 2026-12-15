"""Lightweight internationalization for the Local PDF Redaction CLI."""

from __future__ import annotations

import json
import locale
import os
import sys
import warnings
from importlib.resources import files
from typing import Any

DEFAULT_LANGUAGE = "en"

SUPPORTED_LANGUAGES: dict[str, str] = {
    "en": "English",
    "zh-CN": "简体中文",
    "es": "Español",
    "fr": "Français",
    "ar": "العربية",
    "ru": "Русский",
    "pt": "Português",
}

_ALIASES = {
    "zh": "zh-CN",
    "zh_cn": "zh-CN",
    "zh-hans": "zh-CN",
    "zh-hans-cn": "zh-CN",
    "en_us": "en",
    "en-gb": "en",
    "es_es": "es",
    "pt_br": "pt",
    "pt-pt": "pt",
}

# Windows reports display names such as "Chinese (Simplified)_China", which no
# language-code parser can normalize. Map the leading words instead.
_NATIVE_NAMES = (
    ("chinese (simplified)", "zh-CN"),
    ("chinese (traditional)", "zh-CN"),
    ("chinese", "zh-CN"),
    ("spanish", "es"),
    ("french", "fr"),
    ("arabic", "ar"),
    ("russian", "ru"),
    ("portuguese", "pt"),
    ("english", "en"),
)


def _system_language() -> str | None:
    """Best-effort detection of the user's language without deprecated APIs."""

    for variable in ("LC_ALL", "LC_CTYPE", "LANG", "LANGUAGE"):
        raw = os.environ.get(variable)
        if raw:
            candidate = raw.split(":")[0].split(".")[0].strip()
            if candidate and candidate not in {"C", "POSIX"}:
                return candidate

    try:
        with warnings.catch_warnings():
            # getdefaultlocale() is deprecated on newer Pythons but is still the
            # only way to read the OS display language on Windows.
            warnings.simplefilter("ignore", DeprecationWarning)
            detected = locale.getdefaultlocale()[0]
    except (AttributeError, ValueError, TypeError):
        detected = None
    if not detected:
        try:
            detected = locale.getlocale()[0]
        except (ValueError, TypeError):
            detected = None
    return detected


def normalize_language(value: str | None) -> str:
    """Normalize a language code and fall back to English when unsupported."""
    if not value or value.lower() == "auto":
        value = os.environ.get("PDF_REDACT_LANG")
    if not value or value.lower() == "auto":
        value = _system_language()
    if not value:
        return DEFAULT_LANGUAGE

    code = value.strip().replace("_", "-")
    lower = code.lower()

    for prefix, mapped in _NATIVE_NAMES:
        if lower.startswith(prefix):
            return mapped

    if lower in _ALIASES:
        return _ALIASES[lower]

    for supported in SUPPORTED_LANGUAGES:
        if lower == supported.lower() or lower.startswith(supported.lower().split("-")[0] + "-"):
            return supported
    return DEFAULT_LANGUAGE


def detect_language_from_argv(argv: list[str] | None = None) -> str:
    """Read --lang before argparse builds localized help."""
    args = sys.argv[1:] if argv is None else argv
    for index, arg in enumerate(args):
        if arg == "--lang" and index + 1 < len(args):
            return normalize_language(args[index + 1])
        if arg.startswith("--lang="):
            return normalize_language(arg.split("=", 1)[1])
    return normalize_language(None)


class Translator:
    """Load JSON language packs and translate CLI messages."""

    def __init__(self, language: str = DEFAULT_LANGUAGE) -> None:
        self.language = normalize_language(language)
        self._messages = self._load(self.language)
        if self.language != DEFAULT_LANGUAGE:
            self._fallback = self._load(DEFAULT_LANGUAGE)
        else:
            self._fallback = self._messages

    @staticmethod
    def _load(language: str) -> dict[str, str]:
        path = files("local_pdf_redaction.locales").joinpath(f"{language}.json")
        try:
            with path.open("r", encoding="utf-8") as handle:
                data = json.load(handle)
            return {str(k): str(v) for k, v in data.items()}
        except (FileNotFoundError, OSError, json.JSONDecodeError):
            return {}

    def set_language(self, language: str) -> None:
        self.language = normalize_language(language)
        self._messages = self._load(self.language)

    def get(self, key: str, **values: Any) -> str:
        template = self._messages.get(key) or self._fallback.get(key) or key
        try:
            return template.format(**values)
        except (KeyError, IndexError, ValueError):
            return template
