from __future__ import annotations

import io
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

import pymupdf

from local_pdf_redaction.cli import main
from local_pdf_redaction.patterns import detect_matches
from local_pdf_redaction.redactor import OCRError, redact_pdf, scan_pdf


CN_ID_WEIGHTS = (7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2)
CN_ID_CHECKS = "10X98765432"


def make_cn_id(base17: str) -> str:
    total = sum(int(base17[i]) * CN_ID_WEIGHTS[i] for i in range(17))
    return base17 + CN_ID_CHECKS[total % 11]


def make_luhn_number(prefix: str) -> str:
    for check in "0123456789":
        number = prefix + check
        digits = [int(char) for char in number]
        parity = len(digits) % 2
        total = 0
        for index, digit in enumerate(digits):
            if index % 2 == parity:
                digit *= 2
                if digit > 9:
                    digit -= 9
            total += digit
        if total % 10 == 0:
            return number
    raise RuntimeError("No valid Luhn check digit found")


class RedactorTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.dir = Path(self.temp_dir.name)
        self.input_pdf = self.dir / "sensitive.pdf"
        self.output_pdf = self.dir / "redacted.pdf"

        self.email = "alice.example@example.com"
        self.phone = "13812345678"
        self.id_card = make_cn_id("11010119900307851")
        self.bank_card = make_luhn_number("622202123456789")
        self.keyword = "PROJECT-SECRET-ALPHA"

        doc = pymupdf.open()
        page = doc.new_page()
        lines = [
            "PUBLIC REFERENCE DOCUMENT",
            f"Email: {self.email}",
            f"Phone: {self.phone}",
            f"ID: {self.id_card}",
            f"Bank: {self.bank_card}",
            f"Codename: {self.keyword}",
        ]
        y = 72
        for line in lines:
            page.insert_text((72, y), line, fontsize=11)
            y += 24
        doc.set_metadata({"title": "Secret original title", "author": "Secret author"})
        doc.save(self.input_pdf)
        doc.close()

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def make_image_only_pdf(self) -> Path:
        scanned_path = self.dir / "scanned.pdf"
        with pymupdf.open(self.input_pdf) as source:
            image_pdf = pymupdf.open()
            for page in source:
                pixmap = page.get_pixmap(dpi=300)
                image_page = image_pdf.new_page(
                    width=page.rect.width,
                    height=page.rect.height,
                )
                image_page.insert_image(
                    image_page.rect,
                    stream=pixmap.tobytes("png"),
                )
            image_pdf.save(scanned_path)
            image_pdf.close()
        return scanned_path

    def test_scanned_pdf_warns_without_ocr(self) -> None:
        scanned_path = self.make_image_only_pdf()
        report = scan_pdf(scanned_path, ["email", "phone_cn"])
        self.assertTrue(
            any(
                warning.startswith("scanned_or_image_page:")
                for warning in report["warnings"]
            )
        )

    @unittest.skipUnless(shutil.which("tesseract"), "Tesseract is not installed")
    def test_scanned_pdf_ocr_redacts_image_pixels(self) -> None:
        scanned_path = self.make_image_only_pdf()
        output_path = self.dir / "scanned-redacted.pdf"

        try:
            report = scan_pdf(
                scanned_path,
                ["email", "phone_cn"],
                ocr=True,
                ocr_language="eng",
                ocr_dpi=300,
            )
        except OCRError as exc:
            self.skipTest(f"OCR runtime unavailable: {exc}")

        self.assertGreaterEqual(report["total_hits"], 2)
        self.assertTrue(
            any(
                warning.startswith("ocr_used:")
                for warning in report["warnings"]
            )
        )

        redact_pdf(
            scanned_path,
            output_path,
            ["email", "phone_cn"],
            ocr=True,
            ocr_language="eng",
            ocr_dpi=300,
        )

        with pymupdf.open(output_path) as doc:
            page = doc[0]
            textpage = page.get_textpage_ocr(
                language="eng",
                dpi=300,
                full=True,
            )
            ocr_text = page.get_text(textpage=textpage)

        self.assertNotIn(self.email, ocr_text)
        self.assertNotIn(self.phone, ocr_text)

    def test_true_redaction_removes_text_layer(self) -> None:
        report = redact_pdf(
            self.input_pdf,
            self.output_pdf,
            ["email", "phone_cn", "id_card_cn", "bank_card"],
            [self.keyword],
            language="en",
        )

        self.assertTrue(self.output_pdf.exists())
        self.assertGreaterEqual(report["total_hits"], 5)

        with pymupdf.open(self.output_pdf) as doc:
            text = "\n".join(page.get_text() for page in doc)
            metadata = doc.metadata

        for secret in (
            self.email,
            self.phone,
            self.id_card,
            self.bank_card,
            self.keyword,
        ):
            self.assertNotIn(secret, text)

        self.assertIn("PUBLIC REFERENCE DOCUMENT", text)
        self.assertEqual(metadata.get("title"), "")
        self.assertEqual(metadata.get("author"), "")

    def test_spaced_phone_is_detected(self) -> None:
        matches = detect_matches(
            "Call 138 1234 5678 now.",
            ["phone_cn"],
        )
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0].rule, "phone_cn")

    def test_chinese_cli_help(self) -> None:
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            exit_code = main(["--list-rules", "--lang", "zh-CN"])
        output = buffer.getvalue()
        self.assertEqual(exit_code, 0)
        self.assertIn("可用规则", output)
        self.assertIn("id_card_cn", output)


if __name__ == "__main__":
    unittest.main()


def test_adjacent_line_hits_are_not_merged_into_one_box():
    """Distinct hits on tightly spaced lines must not union across lines."""
    from local_pdf_redaction.redactor import analyze_document

    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 100), "Phone: 13812345678", fontsize=11)
    page.insert_text((72, 113), "Email: alice@example.com", fontsize=11)

    result = analyze_document(doc, ["phone_cn", "email"])
    rects = result.targets[0]
    doc.close()

    assert len(rects) >= 2
    # A single text line at 11pt is ~11pt tall; a union of both lines is >20pt.
    assert all(rect.height < 20 for rect in rects), [tuple(r) for r in rects]


def test_exif_rotated_jpeg_keeps_upright_pixel_size(tmp_path) -> None:
    import pytest

    pytest.importorskip("PIL")
    from PIL import Image

    from local_pdf_redaction.redactor import open_input, save_image_output

    # Raw 300x150 pixels tagged orientation=6 (phone portrait photo).
    image = Image.new("RGB", (300, 150), "white")
    exif = image.getexif()
    exif[274] = 6
    source = tmp_path / "phone.jpg"
    image.save(source, exif=exif)

    opened = open_input(source)
    try:
        assert opened.pixel_size == (150, 300)
        assert opened.doc[0].rect.height > opened.doc[0].rect.width
        # No OCR here so the test also runs on machines without tessdata.
        output = tmp_path / "phone-out.jpg"
        save_image_output(opened.doc, output, opened.pixel_size)
    finally:
        opened.doc.close()

    with Image.open(output) as result:
        assert result.size == (150, 300)


def test_header_text_over_full_page_scan_is_treated_as_scanned() -> None:
    from local_pdf_redaction.redactor import looks_like_scanned_page

    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    pixmap = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 32, 32), False)
    pixmap.clear_with(220)
    page.insert_image(page.rect, pixmap=pixmap)
    page.insert_text((72, 40), "Confidential header over a scanned page", fontsize=10)
    text = page.get_text()
    assert len(text.strip()) >= 20
    assert looks_like_scanned_page(page, text) is True

    # A small logo plus normal text stays a regular text page.
    other = doc.new_page(width=595, height=842)
    other.insert_image(pymupdf.Rect(40, 40, 100, 100), pixmap=pixmap)
    other.insert_text((72, 200), "Normal text page with a small logo image", fontsize=11)
    other_text = other.get_text()
    assert looks_like_scanned_page(other, other_text) is False
    doc.close()
