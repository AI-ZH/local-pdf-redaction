"""Regression tests for v0.9.1 precision, grouping and rule parity."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pymupdf
import pytest

from local_pdf_redaction.patterns import is_valid_cn_id, is_valid_ipv4, mask_value
from local_pdf_redaction.redactor import analyze_document, redact_pdf
from local_pdf_redaction.web import _split_keywords, analyze_pdf_bytes
from tests.helpers import make_cn_id

ROOT = Path(__file__).resolve().parents[1]


def test_substring_keyword_redacts_only_matched_characters(tmp_path: Path) -> None:
    src = tmp_path / "inline.pdf"
    out = tmp_path / "inline.redacted.pdf"
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((50, 100), "PREFIXABC SUFFIX", fontsize=12)
    doc.save(src)
    doc.close()

    redact_pdf(src, out, rules=[], keywords=["ABC"])

    check = pymupdf.open(out)
    text = check[0].get_text()
    check.close()
    assert "PREFIX" in text
    assert "SUFFIX" in text
    assert "ABC" not in text


def test_native_char_spans_do_not_widen_short_match_to_full_word() -> None:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((50, 100), "PREFIXABC", fontsize=12)
    result = analyze_document(doc, rules=[], keywords=["ABC"])
    full = page.get_text("words")[0][:4]
    rects = result.targets[0]
    doc.close()
    assert rects
    full_width = full[2] - full[0]
    assert max(r.width for r in rects) < full_width * 0.6


def test_web_group_keys_distinguish_same_mask_values(tmp_path: Path) -> None:
    pdf = tmp_path / "emails.pdf"
    doc = pymupdf.open()
    page = doc.new_page()
    for idx, line in enumerate(
        [
            "zhangsan@qq.com",
            "zhaosi@qq.com",
            "zhangsan@qq.com",
            "192.168.1.10",
            "192.168.2.20",
        ]
    ):
        page.insert_text((50, 50 + idx * 24), line, fontsize=12)
    doc.save(pdf)
    doc.close()

    analysis = analyze_pdf_bytes(
        pdf,
        rules=["email", "ipv4"],
        keywords=[],
        ocr=False,
        ocr_language="eng",
        ocr_dpi=200,
        ocr_all_pages=False,
    )
    hits = analysis["hits"]
    assert len(hits) == 5
    assert all("value" not in hit for hit in hits)
    groups: dict[str, list[dict]] = {}
    for hit in hits:
        groups.setdefault(hit["groupKey"], []).append(hit)
    assert len(groups) == 4  # 2 distinct emails (one x2) + 2 distinct IPv4s
    sizes = sorted(len(items) for items in groups.values())
    assert sizes == [1, 1, 1, 2]
    ip_masks = sorted(h["masked"] for h in hits if h["rule"] == "ipv4")
    assert ip_masks == ["192.168.*.*", "192.168.*.*"]
    # The two different IPv4 addresses sharing a mask must still have distinct groupKeys.
    ip_keys = {h["groupKey"] for h in hits if h["rule"] == "ipv4"}
    assert len(ip_keys) == 2


def test_split_keywords_accepts_chinese_separators_and_dedupes() -> None:
    assert _split_keywords("alpha，beta; gamma\nalpha,  beta") == [
        "alpha",
        "beta",
        "gamma",
    ]


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_browser_js_validators_and_masks_match_python() -> None:
    html = (ROOT / "docs" / "studio.html").read_text(encoding="utf-8")
    const_start = html.index("const CN_ID_WEIGHTS =")
    func_start = html.index("function digits(value)")
    end = html.index("function displayValue(match)")
    js_funcs = html[const_start:html.index("const $ =")] + "\n" + html[func_start:end]
    script = js_funcs + """
const cases = JSON.parse(require('fs').readFileSync(0, 'utf8'));
const out = cases.map(c => {
  if (c.kind === 'id') return validCnId(c.value);
  if (c.kind === 'ip') return validIpv4(c.value);
  return maskValue(c.rule, c.value);
});
process.stdout.write(JSON.stringify(out));
"""
    spaced_id = make_cn_id("11010519900307851")
    spaced_with_sep = spaced_id[:6] + " " + spaced_id[6:14] + "-" + spaced_id[14:]
    leap_valid = make_cn_id("20240229000123456")
    feb_30 = make_cn_id("20230230000123456")
    invalid_ids = [
        spaced_id,
        spaced_with_sep,
        spaced_id.lower().replace("x", "x"),
        leap_valid,
        feb_30,
        "110105199003078510",
        spaced_id.lower(),
    ]
    ip_values = ["192.168.1.1", "192.168.001.1", "10.0.0.01", "0.0.0.0", "255.255.255.255", "256.1.1.1"]
    cases = [{"kind": "id", "value": v} for v in invalid_ids] + [
        {"kind": "ip", "value": v} for v in ip_values
    ] + [
        {"kind": "mask", "rule": "ipv4", "value": "192.168.1.1"},
        {"kind": "mask", "rule": "ipv4", "value": "10.20.30.40"},
    ]
    proc = subprocess.run(
        ["node", "-e", script],
        input=json.dumps(cases),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    js_results = json.loads(proc.stdout)
    py_results = []
    for c in cases:
        if c["kind"] == "id":
            py_results.append(is_valid_cn_id(c["value"]))
        elif c["kind"] == "ip":
            py_results.append(is_valid_ipv4(c["value"]))
        else:
            py_results.append(mask_value(c["rule"], c["value"]))
    assert js_results == py_results
    # Explicitly assert the previously broken hyphen/space case passes in JS.
    assert js_results[1] is True
    assert js_results[4] is False  # Feb 30 calendar date rejected
