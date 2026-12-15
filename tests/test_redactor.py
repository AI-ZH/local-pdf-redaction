from __future__ import annotations

import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

import pymupdf

from local_pdf_redaction.cli import main
from local_pdf_redaction.patterns import detect_matches
from local_pdf_redaction.redactor import redact_pdf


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
