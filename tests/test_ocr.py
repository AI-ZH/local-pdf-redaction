"""OCR availability checks: clear errors instead of cryptic failures."""

from __future__ import annotations

import pymupdf
import pytest

from local_pdf_redaction import redactor
from local_pdf_redaction.redactor import OCRError, _ocr_text_and_word_spans


def _image_page() -> pymupdf.Document:
    source = pymupdf.open()
    page = source.new_page(width=300, height=100)
    page.insert_text((20, 60), "Email: alice@example.com", fontsize=16)
    pixmap = page.get_pixmap(dpi=160)
    scanned = pymupdf.open()
    target = scanned.new_page(width=300, height=100)
    target.insert_image(target.rect, pixmap=pixmap)
    source.close()
    return scanned


def test_ocr_languages_lists_traineddata(tmp_path, monkeypatch) -> None:
    (tmp_path / "eng.traineddata").write_bytes(b"")
    (tmp_path / "chi_sim.traineddata").write_bytes(b"")
    (tmp_path / "configs").mkdir()
    monkeypatch.setattr(redactor.pymupdf, "get_tessdata", lambda tessdata=None: str(tmp_path))
    assert redactor.ocr_languages() == ["chi_sim", "eng"]


def test_missing_tessdata_raises_clear_error(monkeypatch) -> None:
    monkeypatch.setattr(redactor, "ocr_languages", lambda: [])
    doc = _image_page()
    try:
        with pytest.raises(OCRError) as excinfo:
            _ocr_text_and_word_spans(doc[0], "eng", 200)
    finally:
        doc.close()
    assert "tessdata" in str(excinfo.value)


def test_missing_language_is_named(monkeypatch) -> None:
    monkeypatch.setattr(redactor, "ocr_languages", lambda: ["eng"])
    doc = _image_page()
    try:
        with pytest.raises(OCRError) as excinfo:
            _ocr_text_and_word_spans(doc[0], "eng+chi_sim", 200)
    finally:
        doc.close()
    message = str(excinfo.value)
    assert "chi_sim" in message and "eng" in message


@pytest.mark.skipif(not redactor.ocr_languages(), reason="no OCR language data installed")
def test_ocr_recognizes_generated_page() -> None:
    doc = _image_page()
    try:
        text, spans = _ocr_text_and_word_spans(doc[0], "eng", 200)
    finally:
        doc.close()
    assert "alice@example.com" in text.replace(" ", "")
    assert spans
