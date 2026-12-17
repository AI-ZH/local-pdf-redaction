from __future__ import annotations

import json
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path

import pymupdf
import pytest

from local_pdf_redaction.cli import main

from helpers import SECRETS, make_sample_pdf


def run_cli(args: list[str]) -> tuple[int, str, str]:
    out, err = StringIO(), StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = main(args)
    return code, out.getvalue(), err.getvalue()


@pytest.fixture()
def sample(tmp_path) -> Path:
    path = tmp_path / "sample.pdf"
    make_sample_pdf(path, with_extras=True)
    return path


def test_dry_run_writes_report_without_output_pdf(sample, tmp_path) -> None:
    report_path = tmp_path / "report.json"
    code, out, _ = run_cli(
        [str(sample), "--dry-run", "--lang", "en", "--report", str(report_path)]
    )
    assert code == 0
    assert "Total:" in out
    assert not list(tmp_path.glob("*.redacted.pdf"))

    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["input_file_name"] == "sample.pdf"
    assert str(tmp_path) not in json.dumps(report)
    for secret in SECRETS.values():
        assert secret not in json.dumps(report)


def test_redaction_strips_extras_by_default(sample, tmp_path) -> None:
    output = tmp_path / "out.pdf"
    report_path = tmp_path / "report.json"
    code, out, _ = run_cli(
        [str(sample), "-o", str(output), "--lang", "en", "--report", str(report_path)]
    )
    assert code == 0
    assert output.exists()
    assert "Also cleaned outside the page text" in out

    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["residual"]["attachments_removed"] == 1
    assert report["residual"]["outline_entries_removed"] == 1

    with pymupdf.open(output) as doc:
        assert doc.embfile_names() == []
        assert doc.metadata.get("author") == ""


def test_keep_attachments_flag(sample, tmp_path) -> None:
    output = tmp_path / "out.pdf"
    code, text, _ = run_cli(
        [str(sample), "-o", str(output), "--lang", "en", "--keep-attachments"]
    )
    assert code == 0
    assert "kept as requested" in text
    with pymupdf.open(output) as doc:
        assert doc.embfile_names() == ["secret.txt"]


def test_keywords_file_with_bom_is_parsed(tmp_path) -> None:
    pdf = tmp_path / "kw.pdf"
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), "Code: NEEDLE-42 appears here", fontsize=11)
    doc.save(pdf)
    doc.close()

    keywords = tmp_path / "keywords.txt"
    keywords.write_bytes("\ufeffNEEDLE-42\n# comment\n".encode("utf-8"))

    output = tmp_path / "out.pdf"
    code, out, _ = run_cli(
        [str(pdf), "-o", str(output), "--lang", "en", "--keywords-file", str(keywords), "--rules", "email"]
    )
    assert code == 0
    assert "1 hit" in out
    with pymupdf.open(output) as result:
        assert "NEEDLE-42" not in result[0].get_text()


def test_same_input_and_output_is_rejected(sample) -> None:
    code, _, err = run_cli([str(sample), "-o", str(sample), "--lang", "en"])
    assert code == 2
    assert "differ" in err


def test_unknown_rule_is_rejected(sample, tmp_path) -> None:
    code, _, err = run_cli([str(sample), "-o", str(tmp_path / "o.pdf"), "--rules", "email,nope"])
    assert code == 2
    assert "nope" in err


def test_invalid_ocr_dpi_is_rejected(sample, tmp_path) -> None:
    with pytest.raises(SystemExit) as excinfo:
        main([str(sample), "-o", str(tmp_path / "o.pdf"), "--ocr-dpi", "20"])
    assert excinfo.value.code == 2


def test_encrypted_pdf_returns_exit_code_three(tmp_path) -> None:
    encrypted = tmp_path / "locked.pdf"
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), "secret alice@example.com", fontsize=11)
    doc.save(encrypted, encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="pw", owner_pw="pw")
    doc.close()

    code, _, err = run_cli([str(encrypted), "-o", str(tmp_path / "out.pdf"), "--lang", "en"])
    assert code == 3
    assert "password" in err.lower()

@pytest.mark.parametrize(
    ("available", "expected"),
    [
        (["eng", "chi_sim", "osd"], "eng+chi_sim"),
        (["osd", "eng"], "eng"),
        (["osd", "chi_sim"], "chi_sim"),
        ([], "eng"),
    ],
)
def test_default_ocr_language_uses_installed_data(monkeypatch, available, expected) -> None:
    from local_pdf_redaction import cli as cli_module

    monkeypatch.setattr(cli_module, "ocr_languages", lambda: available)
    assert cli_module._default_ocr_language() == expected


def test_auto_ocr_language_and_zero_hit_hint_are_reported(sample, monkeypatch) -> None:
    from local_pdf_redaction import cli as cli_module, redactor

    monkeypatch.setattr(cli_module, "ocr_languages", lambda: ["osd", "eng"])
    monkeypatch.setattr(redactor, "_ocr_text_and_word_spans", lambda page, language, dpi: ("", []))

    code, out, _ = run_cli(
        [str(sample), "--dry-run", "--lang", "en", "--ocr-all-pages", "--rules", "email"]
    )
    assert code == 0
    assert "OCR language: eng" in out
    assert "--ocr-lang" in out


def _make_batch_dir(tmp_path: Path) -> Path:
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    make_sample_pdf(inbox / "a.pdf")
    make_sample_pdf(inbox / "b.pdf")
    (inbox / "notes.txt").write_text("ignored", encoding="utf-8")
    nested = inbox / "sub"
    nested.mkdir()
    make_sample_pdf(nested / "c.pdf")
    return inbox


def test_batch_directory_processes_pdfs(tmp_path) -> None:
    inbox = _make_batch_dir(tmp_path)
    outdir = tmp_path / "out"
    report_dir = tmp_path / "reports"
    code, out, _ = run_cli(
        [str(inbox), "-o", str(outdir), "--lang", "en", "--report", str(report_dir)]
    )
    assert code == 0
    assert (outdir / "a.redacted.pdf").exists()
    assert (outdir / "b.redacted.pdf").exists()
    assert not (outdir / "c.redacted.pdf").exists()  # not recursive
    assert "Batch finished: 2 succeeded, 0 skipped, 0 failed." in out
    assert (report_dir / "a.redaction-report.json").exists()

    code, _, _ = run_cli([str(inbox), "-o", str(outdir), "--lang", "en", "--recursive"])
    assert code == 0
    assert (outdir / "sub" / "c.redacted.pdf").exists()


def test_batch_dry_run_needs_no_output(tmp_path) -> None:
    inbox = _make_batch_dir(tmp_path)
    code, out, _ = run_cli([str(inbox), "--dry-run", "--lang", "en"])
    assert code == 0
    assert "Batch processing 2 file(s)" in out
    assert "2 succeeded" in out


def test_batch_skips_existing_without_force(tmp_path) -> None:
    inbox = _make_batch_dir(tmp_path)
    outdir = tmp_path / "out"
    run_cli([str(inbox), "-o", str(outdir), "--lang", "en"])
    code, out, _ = run_cli([str(inbox), "-o", str(outdir), "--lang", "en"])
    assert code == 0
    assert "2 skipped" in out
    assert "[skipped] a.pdf" in out


def test_batch_empty_directory_returns_two(tmp_path) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    (empty / "readme.txt").write_text("x", encoding="utf-8")
    code, _, err = run_cli([str(empty), "--dry-run", "--lang", "en"])
    assert code == 2
    assert "No supported PDF" in err


def test_batch_continues_after_failure_and_reports_exit_code(tmp_path) -> None:
    inbox = tmp_path / "mixed"
    inbox.mkdir()
    make_sample_pdf(inbox / "good.pdf")
    locked = inbox / "locked.pdf"
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), "alice@example.com", fontsize=11)
    doc.save(locked, encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="pw", owner_pw="pw")
    doc.close()

    outdir = tmp_path / "out"
    code, out, err = run_cli([str(inbox), "-o", str(outdir), "--lang", "en"])
    assert code == 1
    assert (outdir / "good.redacted.pdf").exists()
    assert not (outdir / "locked.redacted.pdf").exists()
    assert "[failed] locked.pdf" in err
    assert "1 succeeded, 0 skipped, 1 failed" in out


def test_batch_rejects_file_as_output_dir(tmp_path) -> None:
    inbox = _make_batch_dir(tmp_path)
    target = tmp_path / "existing.pdf"
    target.write_bytes(b"%PDF-1.4")
    code, _, err = run_cli([str(inbox), "-o", str(target), "--lang", "en"])
    assert code == 2
    assert "output directory" in err
