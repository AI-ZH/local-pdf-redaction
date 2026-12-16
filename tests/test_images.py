"""Raster-image input: OCR positioning, pixel redaction and re-encoding."""

from __future__ import annotations

from pathlib import Path

import pymupdf
import pytest

from local_pdf_redaction import redactor
from local_pdf_redaction.redactor import (
    PDFRedactorError,
    image_output_extension,
    open_input,
    redact_pdf,
    save_image_output,
    scan_pdf,
)

pytestmark = pytest.mark.skipif(
    not redactor.ocr_languages(), reason="no OCR language data installed"
)

PHONE = "13812345678"
EMAIL = "alice@example.com"


def make_text_image(path: Path, *, jpeg: bool = False) -> tuple[int, int]:
    doc = pymupdf.open()
    page = doc.new_page(width=1400, height=520)
    y = 150
    for line in (f"Phone: {PHONE}", f"Email: {EMAIL}"):
        page.insert_text((90, y), line, fontsize=48, fontname="helv")
        y += 110
    pixmap = page.get_pixmap(dpi=200)
    if jpeg:
        pixmap.save(path, jpg_quality=95)
    else:
        pixmap.save(path)
    size = (pixmap.width, pixmap.height)
    doc.close()
    return size


def ocr_image_text(path: Path) -> str:
    opened = open_input(path)
    try:
        page = opened.doc[0]
        textpage = page.get_textpage_ocr(language="eng", dpi=200, full=True)
        return page.get_text("text", textpage=textpage)
    finally:
        opened.doc.close()


def test_open_input_wraps_image_with_pixel_size(tmp_path) -> None:
    image = tmp_path / "shot.png"
    width, height = make_text_image(image)

    opened = open_input(image)
    try:
        assert opened.is_image is True
        assert opened.kind == "image"
        assert opened.pixel_size == (width, height)
        assert opened.doc.page_count == 1
        # The wrapped page must support redaction annotations.
        opened.doc[0].add_redact_annot(pymupdf.Rect(0, 0, 10, 10))
    finally:
        opened.doc.close()


def test_output_extension_mapping() -> None:
    assert image_output_extension(".jpg") == ".jpg"
    assert image_output_extension(".jpeg") == ".jpg"
    assert image_output_extension(".png") == ".png"
    assert image_output_extension(".webp") == ".png"
    assert image_output_extension(None) == ".png"


def test_unsupported_image_output_extension_raises(tmp_path) -> None:
    image = tmp_path / "shot.png"
    make_text_image(image)
    opened = open_input(image)
    try:
        with pytest.raises(PDFRedactorError):
            save_image_output(
                opened.doc, tmp_path / "out.webp", opened.pixel_size or (0, 0)
            )
    finally:
        opened.doc.close()


def test_scan_image_reports_image_kind_and_hits(tmp_path) -> None:
    image = tmp_path / "shot.png"
    make_text_image(image)

    report = scan_pdf(
        image,
        ["phone_cn", "email"],
        ocr_language="eng",
        ocr_dpi=200,
    )
    assert report["input_kind"] == "image"
    assert report["ocr"]["enabled"] is True
    assert report["ocr"]["forced_by_image"] is True
    assert report["pages"] == 1
    assert report["total_hits"] >= 1


@pytest.mark.parametrize("jpeg", [False, True])
def test_redact_image_removes_values_and_keeps_dimensions(tmp_path, jpeg) -> None:
    suffix = ".jpg" if jpeg else ".png"
    source = tmp_path / f"shot{suffix}"
    width, height = make_text_image(source, jpeg=jpeg)
    output = tmp_path / f"redacted{suffix}"

    report = redact_pdf(
        source,
        output,
        ["phone_cn", "email"],
        ocr_language="eng",
        ocr_dpi=200,
    )

    assert report["input_kind"] == "image"
    assert report["total_hits"] >= 1
    assert output.exists() and output.stat().st_size > 0

    header = output.read_bytes()[:4]
    if jpeg:
        assert header.startswith(b"\xff\xd8")
    else:
        assert header.startswith(b"\x89PNG")

    reopened = pymupdf.Pixmap(str(output))
    assert (reopened.width, reopened.height) == (width, height)

    residual_text = ocr_image_text(output).replace(" ", "")
    assert PHONE not in residual_text
    assert EMAIL.split("@")[0] not in residual_text


def test_redact_image_strips_source_metadata(tmp_path) -> None:
    image = tmp_path / "shot.png"
    make_text_image(image)
    output = tmp_path / "redacted.png"

    redact_pdf(
        image,
        output,
        ["phone_cn"],
        ocr_language="eng",
        ocr_dpi=200,
    )

    doc = pymupdf.open(output)
    try:
        metadata = doc.metadata or {}
        # "format" describes the decoder, not source metadata; all Dublin
        # Core fields and XMP must be empty after re-encoding.
        for key in (
            "title", "author", "subject", "keywords", "creator",
            "producer", "creationDate", "modDate",
        ):
            assert not metadata.get(key), key
        assert not (doc.get_xml_metadata() or "").strip()
    finally:
        doc.close()
