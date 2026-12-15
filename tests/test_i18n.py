from __future__ import annotations

import json
from pathlib import Path

import pytest

from local_pdf_redaction import i18n
from local_pdf_redaction.i18n import (
    SUPPORTED_LANGUAGES,
    Translator,
    normalize_language,
)

LOCALES = Path(__file__).resolve().parents[1] / "src" / "local_pdf_redaction" / "locales"


@pytest.fixture(autouse=True)
def isolated_locale_environment(monkeypatch):
    for variable in ("PDF_REDACT_LANG", "LC_ALL", "LC_CTYPE", "LANG", "LANGUAGE"):
        monkeypatch.delenv(variable, raising=False)
    monkeypatch.setattr(i18n, "_system_language", lambda: None)


def test_every_locale_has_the_same_keys() -> None:
    keys = {
        path.stem: set(json.loads(path.read_text(encoding="utf-8")))
        for path in LOCALES.glob("*.json")
    }
    reference = keys["en"]
    assert set(keys) == set(SUPPORTED_LANGUAGES)
    for language, value in keys.items():
        assert value == reference, f"{language} locale is out of sync"


@pytest.mark.parametrize("language", list(SUPPORTED_LANGUAGES))
def test_translator_resolves_messages(language: str) -> None:
    translator = Translator(language)
    assert translator.language == language
    assert translator.get("msg_saved", path="x.pdf").endswith("x.pdf")
    assert translator.get("rule_email")


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("zh_CN", "zh-CN"),
        ("zh", "zh-CN"),
        ("Chinese (Simplified)_China", "zh-CN"),
        ("Portuguese (Brazil)", "pt"),
        ("fr_FR.UTF-8", "fr"),
        ("en_US", "en"),
        ("de_DE", "en"),
        ("", "en"),
        (None, "en"),
    ],
)
def test_normalize_language(raw, expected) -> None:
    assert normalize_language(raw) == expected


def test_environment_variable_wins_over_detection(monkeypatch) -> None:
    monkeypatch.setenv("PDF_REDACT_LANG", "ru")
    assert normalize_language(None) == "ru"


def test_system_language_is_used_when_available(monkeypatch) -> None:
    monkeypatch.setattr(i18n, "_system_language", lambda: "Chinese (Traditional)_Taiwan")
    assert normalize_language(None) == "zh-CN"


def test_missing_translation_falls_back_to_english() -> None:
    translator = Translator("fr")
    translator._messages.pop("msg_dry_run")
    assert translator.get("msg_dry_run") == translator._fallback["msg_dry_run"]


def test_unknown_key_returns_the_key_itself() -> None:
    assert Translator("en").get("no_such_key") == "no_such_key"