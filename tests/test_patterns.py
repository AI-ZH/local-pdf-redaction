from __future__ import annotations

import pytest

from local_pdf_redaction.patterns import (
    ALL_RULES,
    DEFAULT_RULES,
    detect_matches,
    is_luhn_valid,
    is_valid_cn_id,
    is_valid_ipv4,
    mask_value,
    parse_rules,
)

from helpers import SECRETS, make_cn_id


def test_default_and_all_rules_lists() -> None:
    assert parse_rules(None) == list(DEFAULT_RULES)
    assert parse_rules("all") == list(ALL_RULES)
    assert parse_rules("email, email , phone_cn") == ["email", "phone_cn"]


def test_cn_id_checksum_and_calendar_validation() -> None:
    valid = make_cn_id("11010119900307851")
    assert is_valid_cn_id(valid)

    # Same checksum, impossible date: 1990-02-30.
    broken_date = make_cn_id("11010119900230851")
    assert not is_valid_cn_id(broken_date)

    assert not is_valid_cn_id(valid[:-1] + ("0" if valid[-1] != "0" else "1"))
    assert not is_valid_cn_id("12345")


def test_spaced_id_card_is_detected() -> None:
    compact = make_cn_id("11010119900307851")
    spaced = " ".join([compact[:4], compact[4:8], compact[8:12], compact[12:]])

    matches = detect_matches(f"证件号 {spaced} 结束", ["id_card_cn"])
    assert len(matches) == 1
    assert matches[0].rule == "id_card_cn"


def test_luhn_and_ipv4_validation() -> None:
    assert is_luhn_valid(SECRETS["bank_card"])
    assert not is_luhn_valid("6222021234567890")
    assert is_valid_ipv4("192.168.1.10")
    assert not is_valid_ipv4("192.168.1.256")
    assert not is_valid_ipv4("192.168.01.1")


def test_id_card_wins_over_bank_card_overlap() -> None:
    matches = detect_matches(f"ID {SECRETS['id_card']}", ["bank_card", "id_card_cn"])
    assert [m.rule for m in matches] == ["id_card_cn"]


def test_phone_variants_are_matched_once() -> None:
    for text in ("13812345678", "138 1234 5678", "138-1234-5678", "+86 13812345678"):
        matches = detect_matches(f"电话 {text}。", ["phone_cn"])
        assert len(matches) == 1, text


def test_keyword_matching_is_case_insensitive() -> None:
    matches = detect_matches("项目代号 project-secret-alpha 已记录", [], ["PROJECT-SECRET-ALPHA"])
    assert len(matches) == 1
    assert matches[0].rule == "keyword"
    assert matches[0].keyword == "PROJECT-SECRET-ALPHA"


def test_each_keyword_hit_keeps_its_configured_keyword() -> None:
    matches = detect_matches("Alpha 姓名：吴子豪 结束", [], ["alpha", "吴子豪"])
    assert [(m.value, m.keyword) for m in matches] == [
        ("Alpha", "alpha"),
        ("吴子豪", "吴子豪"),
    ]


@pytest.mark.parametrize("rule", [*ALL_RULES])
def test_mask_never_leaks_full_value(rule: str) -> None:
    samples = {
        "email": SECRETS["email"],
        "phone_cn": SECRETS["phone"],
        "id_card_cn": SECRETS["id_card"],
        "bank_card": SECRETS["bank_card"],
        "ipv4": "10.20.30.40",
        "url_credentials": "https://bob:hunter2@example.com/x",
        "keyword": SECRETS["keyword"],
    }
    value = samples[rule]
    masked = mask_value(rule, value)
    assert masked != value
    if rule == "email":
        assert masked.endswith("@example.com")
        assert "alice.example" not in masked
    else:
        assert value not in masked


def test_email_mask_keeps_domain_but_hides_local_part() -> None:
    masked = mask_value("email", "alice@example.com")
    assert masked == "a***@example.com"