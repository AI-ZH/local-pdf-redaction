"""Sensitive-data detectors and masking helpers."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import Callable, Iterable

EMAIL = "email"
PHONE_CN = "phone_cn"
ID_CARD_CN = "id_card_cn"
BANK_CARD = "bank_card"
IPV4 = "ipv4"
URL_CREDENTIALS = "url_credentials"
KEYWORD = "keyword"

DEFAULT_RULES = (EMAIL, PHONE_CN, ID_CARD_CN, BANK_CARD)
ALL_RULES = (
    EMAIL,
    PHONE_CN,
    ID_CARD_CN,
    BANK_CARD,
    IPV4,
    URL_CREDENTIALS,
)

_CN_ID_WEIGHTS = (7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2)
_CN_ID_CHECK_CHARS = "10X98765432"


@dataclass(frozen=True)
class Rule:
    name: str
    pattern: str
    priority: int
    validator: Callable[[str], bool] | None = None
    flags: int = 0


@dataclass(frozen=True)
class Match:
    rule: str
    start: int
    end: int
    value: str
    priority: int
    keyword: str | None = None


def _digits(value: str) -> str:
    return re.sub(r"\D", "", value)


def is_valid_cn_id(value: str) -> bool:
    # The detector tolerates spaces and hyphens between digits, so normalize
    # before validating; otherwise spaced IDs are silently dropped.
    code = re.sub(r"[\s-]", "", value).upper()
    if not re.fullmatch(r"\d{17}[0-9X]", code):
        return False

    try:
        year = int(code[6:10])
        month = int(code[10:12])
        day = int(code[12:14])
        date(year, month, day)
    except ValueError:
        return False
    if not 1900 <= year <= 2100:
        return False

    total = sum(int(code[i]) * _CN_ID_WEIGHTS[i] for i in range(17))
    return _CN_ID_CHECK_CHARS[total % 11] == code[17]


def is_luhn_valid(value: str) -> bool:
    digits = _digits(value)
    if not 13 <= len(digits) <= 19:
        return False

    checksum = 0
    parity = len(digits) % 2
    for index, char in enumerate(digits):
        digit = int(char)
        if index % 2 == parity:
            digit *= 2
            if digit > 9:
                digit -= 9
        checksum += digit
    return checksum % 10 == 0


def is_valid_ipv4(value: str) -> bool:
    parts = value.split(".")
    if len(parts) != 4:
        return False
    try:
        return all(0 <= int(part) <= 255 and part == str(int(part)) for part in parts)
    except ValueError:
        return False


RULES: dict[str, Rule] = {
    EMAIL: Rule(
        EMAIL,
        r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}(?![A-Za-z0-9.-])",
        priority=80,
    ),
    PHONE_CN: Rule(
        PHONE_CN,
        r"(?<!\d)(?:\+?86[-\s]?)?1[3-9](?:\d[-\s]?){9}(?![\d])",
        priority=70,
        validator=lambda v: len(_digits(v)) in (11, 13),
    ),
    ID_CARD_CN: Rule(
        ID_CARD_CN,
        r"(?<![0-9A-Za-z])(?:\d[ \t-]?){17}[0-9Xx](?![0-9A-Za-z])",
        priority=100,
        validator=is_valid_cn_id,
    ),
    BANK_CARD: Rule(
        BANK_CARD,
        r"(?<!\d)(?:\d[ -]?){15,18}\d(?![\d])",
        priority=90,
        validator=is_luhn_valid,
    ),
    IPV4: Rule(
        IPV4,
        r"(?<!\d)(?:\d{1,3}\.){3}\d{1,3}(?!\d)",
        priority=60,
        validator=is_valid_ipv4,
    ),
    URL_CREDENTIALS: Rule(
        URL_CREDENTIALS,
        r"[A-Za-z][A-Za-z0-9+.-]*://[^\s/@:]+:[^\s/@]+@[^\s/]+",
        priority=95,
    ),
}


def parse_rules(value: str | None) -> list[str]:
    if not value:
        return list(DEFAULT_RULES)
    requested = [item.strip() for item in value.split(",") if item.strip()]
    if "all" in requested:
        return list(ALL_RULES)
    return list(dict.fromkeys(requested))


def detect_matches(
    text: str,
    enabled_rules: Iterable[str],
    keywords: Iterable[str] | None = None,
) -> list[Match]:
    """Return non-overlapping validated matches.

    Higher-priority and longer matches win when two detectors overlap.
    """
    candidates: list[Match] = []

    for rule_name in enabled_rules:
        rule = RULES.get(rule_name)
        if rule is None:
            continue
        for found in re.finditer(rule.pattern, text, flags=rule.flags):
            value = found.group(0)
            if rule.validator and not rule.validator(value):
                continue
            candidates.append(
                Match(rule_name, found.start(), found.end(), value, rule.priority)
            )

    for keyword in keywords or []:
        keyword = keyword.strip()
        if not keyword:
            continue
        pattern = re.escape(keyword)
        for found in re.finditer(pattern, text, flags=re.IGNORECASE):
            candidates.append(
                Match(
                    KEYWORD,
                    found.start(),
                    found.end(),
                    found.group(0),
                    100,
                    keyword=keyword,
                )
            )

    candidates.sort(key=lambda m: (m.start, -(m.end - m.start), -m.priority, m.rule))
    selected: list[Match] = []
    for candidate in candidates:
        overlaps = any(
            candidate.start < existing.end and candidate.end > existing.start
            for existing in selected
        )
        if not overlaps:
            selected.append(candidate)

    selected.sort(key=lambda m: m.start)
    return selected


def mask_value(rule: str, value: str) -> str:
    """Return a report-safe masked representation."""
    if rule == EMAIL and "@" in value:
        local, domain = value.split("@", 1)
        visible = local[0] if local else "*"
        return f"{visible}***@{domain}"

    digits = _digits(value)
    if rule in {PHONE_CN, ID_CARD_CN, BANK_CARD}:
        if len(digits) >= 8:
            return f"{digits[:3]}{'*' * (len(digits) - 5)}{digits[-2:]}"
        return "***"

    if rule == URL_CREDENTIALS:
        return "***://***:***@***/***"

    if rule == IPV4:
        parts = value.split(".")
        if len(parts) == 4:
            return f"{parts[0]}.{parts[1]}.*.*"
        return "***"

    return "***"
