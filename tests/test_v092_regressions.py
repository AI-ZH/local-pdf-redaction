"""Regression tests for the v0.9.2 audit fixes (B1-B6)."""

from __future__ import annotations

import json
import shutil
import subprocess
import urllib.error
import urllib.request
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path

import pymupdf
import pytest

from local_pdf_redaction import redactor
from local_pdf_redaction.cli import _collect_batch_files, main
from local_pdf_redaction.patterns import DEFAULT_RULES
from local_pdf_redaction.redactor import image_ocr_dpi, scan_pdf
from local_pdf_redaction.web import (
    _rules_from_fields,
    analyze_pdf_bytes,
    start_server,
)

from helpers import encode_multipart, make_sample_pdf

ROOT = Path(__file__).resolve().parents[1]
STUDIO = ROOT / "docs" / "studio.html"
DESKTOP_UI = ROOT / "src" / "local_pdf_redaction" / "webapp" / "index.html"


def _run_cli(args: list[str]) -> tuple[int, str, str]:
    out, err = StringIO(), StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = main(args)
    return code, out.getvalue(), err.getvalue()


def _make_text_pdf(path: Path, lines: list[str]) -> None:
    doc = pymupdf.open()
    page = doc.new_page()
    for index, line in enumerate(lines):
        page.insert_text((50, 60 + index * 24), line, fontsize=12)
    doc.save(path)
    doc.close()


# --------------------------------------------------------------------------
# B1: keyword-only runs must not fall back to the default rule set
# --------------------------------------------------------------------------


def test_rules_field_missing_uses_defaults_but_empty_means_none() -> None:
    assert _rules_from_fields({}) == list(DEFAULT_RULES)
    assert _rules_from_fields({"rules": [""]}) == []
    assert _rules_from_fields({"rules": ["", ""]}) == []
    assert _rules_from_fields({"rules": ["email,ipv4"]}) == ["email", "ipv4"]
    assert _rules_from_fields({"rules": ["all"]}) and "ipv4" in _rules_from_fields({"rules": ["all"]})


def test_desktop_ui_always_sends_rules_field() -> None:
    html = DESKTOP_UI.read_text(encoding="utf-8")
    assert "fd.append('rules',rules.join(','))" in html
    assert "rules.forEach(r=>fd.append('rules',r))" not in html


@pytest.fixture()
def server(tmp_path):
    httpd, token, _url = start_server(port=0, open_browser=False)
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    try:
        yield {"base": base, "token": token, "httpd": httpd}
    finally:
        httpd.shutdown()
        httpd.server_close()
        httpd.job_store.close()


def _post_analyze(server, pdf: Path, fields: dict[str, object]) -> tuple[int, dict]:
    body, content_type = encode_multipart(fields, {"file": ("sample.pdf", pdf.read_bytes(), "application/pdf")})
    request = urllib.request.Request(
        server["base"] + "/api/analyze",
        data=body,
        headers={"Content-Type": content_type, "X-LPR-Token": server["token"]},
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


def test_web_keyword_only_analysis_does_not_add_default_rules(server, tmp_path) -> None:
    pdf = tmp_path / "kw.pdf"
    _make_text_pdf(pdf, ["codename BLUEFALCON", "contact alice@example.com", "phone 13800138000"])

    status, payload = _post_analyze(server, pdf, {"rules": "", "keywords": "BLUEFALCON"})
    assert status == 200
    assert {hit["rule"] for hit in payload["hits"]} == {"keyword"}
    assert len(payload["hits"]) == 1

    # Clients that omit the field entirely keep the historic default rules.
    status, payload = _post_analyze(server, pdf, {"keywords": "BLUEFALCON"})
    assert status == 200
    assert {hit["rule"] for hit in payload["hits"]} == {"keyword", "email", "phone_cn"}

    # Neither rules nor keywords is a client error, not a silent empty run.
    status, payload = _post_analyze(server, pdf, {"rules": "", "keywords": "  "})
    assert status == 400
    assert "规则" in payload["error"] or "关键词" in payload["error"]


# --------------------------------------------------------------------------
# B2: case variants of one keyword collapse into a single group
# --------------------------------------------------------------------------


def test_web_keyword_case_variants_share_one_group(tmp_path) -> None:
    pdf = tmp_path / "case.pdf"
    _make_text_pdf(pdf, ["alpha Alpha ALPHA alpha", "beta BETA"])

    analysis = analyze_pdf_bytes(
        pdf,
        rules=[],
        keywords=["alpha", "Beta"],
        ocr=False,
        ocr_language="eng",
        ocr_dpi=200,
        ocr_all_pages=False,
    )
    hits = analysis["hits"]
    assert len(hits) == 6
    by_keyword = {}
    for hit in hits:
        by_keyword.setdefault(hit["keyword"], set()).add(hit["groupKey"])
    assert by_keyword["alpha"] and len(by_keyword["alpha"]) == 1
    assert by_keyword["Beta"] and len(by_keyword["Beta"]) == 1
    assert by_keyword["alpha"] != by_keyword["Beta"]
    # The keyword field keeps the typed form, used for display.
    assert len([h for h in hits if h["keyword"] == "Beta"]) == 2


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_browser_group_key_normalizes_keyword_case() -> None:
    html = STUDIO.read_text(encoding="utf-8")
    start = html.index("function groupKeyFor(rule, value) {")
    end = html.index("function maskValue(rule, value)")
    funcs = html[start:end]
    assert "function groupValueFor(match)" in funcs
    script = "const state = { groupMap: new Map() };\n" + funcs + """
const key = (m) => groupKeyFor(m.rule, groupValueFor(m));
const out = {
  kw: [key({rule: 'keyword', keyword: 'alpha', value: 'alpha'}), key({rule: 'keyword', keyword: 'alpha', value: 'Alpha'}), key({rule: 'keyword', keyword: 'alpha', value: 'ALPHA'})],
  other: [key({rule: 'keyword', keyword: 'Beta', value: 'BETA'}), key({rule: 'email', value: 'a@x.com'}), key({rule: 'email', value: 'A@x.com'})]
};
process.stdout.write(JSON.stringify(out));
"""
    proc = subprocess.run(["node", "-e", script], capture_output=True, text=True, encoding="utf-8", check=True)
    result = json.loads(proc.stdout)
    assert len(set(result["kw"])) == 1
    assert result["kw"][0] != result["other"][0]
    # Non-keyword rules keep exact-value grouping (case-sensitive).
    assert result["other"][1] != result["other"][2]


# --------------------------------------------------------------------------
# B3 / B6: browser workbench contract checks
# --------------------------------------------------------------------------


def test_studio_tracks_output_selection_signature() -> None:
    html = STUDIO.read_text(encoding="utf-8")
    assert "function selectionSignature()" in html
    assert "function isSelectionStale()" in html
    assert html.count("state.outputSelectionSignature = signature;") == 2
    assert "const selectionChanged = requestedManual && isSelectionStale();" in html
    assert html.count("const selectionChanged = requestedManual && isSelectionStale();") == 2
    # Download is blocked while the output no longer matches the checked hits.
    assert "if (state.previewBusy || state.manualDirty || isSelectionStale()) {" in html
    # A fresh analysis invalidates the previous output signature.
    assert html.count("state.outputSelectionSignature = null;") >= 3


def test_studio_drawing_is_opt_in_on_touch_devices() -> None:
    html = STUDIO.read_text(encoding="utf-8")
    assert 'id="drawModeBtn"' in html
    assert "const COARSE_POINTER" in html
    assert "drawMode: !COARSE_POINTER," in html
    assert "touch-action: pan-y;" in html
    assert ".preview-stage.drawing .preview-page canvas { cursor: crosshair; touch-action: none; }" in html
    assert "if (!state.drawMode) return;" in html


# --------------------------------------------------------------------------
# B4: CLI batch never re-processes its own output
# --------------------------------------------------------------------------


def test_collect_batch_files_skips_outputs_and_excluded_dirs(tmp_path) -> None:
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    make_sample_pdf(inbox / "a.pdf")
    out = inbox / "out"
    out.mkdir()
    make_sample_pdf(out / "a.redacted.pdf")
    make_sample_pdf(inbox / "already.redacted.pdf")

    files = _collect_batch_files(inbox, True, [out])
    names = [path.relative_to(inbox).as_posix() for path in files]
    assert names == ["a.pdf"]


def test_batch_output_inside_input_is_not_reprocessed(tmp_path) -> None:
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    make_sample_pdf(inbox / "a.pdf")
    sub = inbox / "sub"
    sub.mkdir()
    make_sample_pdf(sub / "b.pdf")
    outdir = inbox / "out"

    code, out, _ = _run_cli([str(inbox), "-o", str(outdir), "--recursive", "--lang", "en"])
    assert code == 0
    assert (outdir / "a.redacted.pdf").exists()
    assert (outdir / "sub" / "b.redacted.pdf").exists()
    assert "2 succeeded" in out

    code, out, _ = _run_cli([str(inbox), "-o", str(outdir), "--recursive", "--lang", "en"])
    assert code == 0
    assert "0 succeeded, 2 skipped, 0 failed." in out
    assert not (outdir / "out").exists()
    assert not (outdir / "a.redacted.redacted.pdf").exists()
    assert not (outdir / "sub" / "b.redacted.redacted.pdf").exists()


# --------------------------------------------------------------------------
# B5: image OCR resolution is capped instead of always upscaling to the DPI
# --------------------------------------------------------------------------


def test_image_ocr_dpi_caps_upscale_and_memory() -> None:
    assert image_ocr_dpi(None, 300) == 300
    assert image_ocr_dpi((900, 300), 72) == 72
    assert image_ocr_dpi((900, 300), 100) == 100
    # Small screenshots: at most 2x the source grid.
    assert image_ocr_dpi((900, 300), 300) == 144
    assert image_ocr_dpi((2000, 1500), 300) == 144
    # Large photos: side / pixel budget wins.
    assert image_ocr_dpi((4000, 3000), 300) == 72
    dpi = image_ocr_dpi((8000, 6000), 300)
    assert dpi == 36
    # Rendered pixels stay within the budget for every shape.
    for width, height in [(900, 300), (2000, 1500), (4000, 3000), (8000, 6000), (12000, 9000), (600, 9000)]:
        effective = image_ocr_dpi((width, height), 300)
        rendered_w = width * effective / 72
        rendered_h = height * effective / 72
        assert max(rendered_w, rendered_h) <= max(4096, max(width, height) * 2)
        assert rendered_w * rendered_h <= 12_000_000 * 1.02


def _make_png(path: Path, width: int, height: int) -> None:
    pixmap = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, width, height), False)
    pixmap.clear_with(255)
    pixmap.save(path)


def test_scan_image_uses_bounded_ocr_dpi(tmp_path, monkeypatch) -> None:
    calls: list[int] = []

    def fake_ocr(page, language, dpi):
        calls.append(dpi)
        return "", []

    monkeypatch.setattr(redactor, "_ocr_text_and_word_spans", fake_ocr)
    for size in [(900, 300), (4000, 3000), (8000, 6000)]:
        image = tmp_path / f"img_{size[0]}x{size[1]}.png"
        _make_png(image, *size)
        calls.clear()
        scan_pdf(image, ["phone_cn"])
        assert calls == [image_ocr_dpi(size, 300)]
        assert calls[0] <= 144

    # Text PDF pages keep the requested DPI (no image cap applied).
    pdf = tmp_path / "doc.pdf"
    _make_text_pdf(pdf, ["hello"])
    monkeypatch.setattr(redactor, "looks_like_scanned_page", lambda *a, **k: True)
    calls.clear()
    scan_pdf(pdf, ["phone_cn"], ocr=True, ocr_dpi=300)
    assert calls == [300]


def test_web_analyze_image_uses_bounded_ocr_dpi(tmp_path, monkeypatch) -> None:
    import local_pdf_redaction.web as web_module

    calls: list[int] = []

    def fake_ocr(page, language, dpi):
        calls.append(dpi)
        return "call 13800138000", []

    monkeypatch.setattr(web_module, "_ocr_text_and_word_spans", fake_ocr)
    image = tmp_path / "shot.png"
    _make_png(image, 2000, 1500)
    analysis = analyze_pdf_bytes(
        image,
        rules=["phone_cn"],
        keywords=[],
        ocr=False,
        ocr_language="eng",
        ocr_dpi=300,
        ocr_all_pages=False,
        image_input=True,
    )
    assert calls == [144]
    assert analysis["kind"] == "image"