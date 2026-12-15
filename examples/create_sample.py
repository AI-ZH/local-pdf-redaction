"""Generate a fake sensitive PDF for trying local-pdf-redaction.

All identities, phone numbers, ID numbers and card numbers are synthetic.
"""

from pathlib import Path

import pymupdf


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
    raise RuntimeError("No valid check digit")


def main() -> None:
    output = Path(__file__).with_name("sample-sensitive.pdf")
    doc = pymupdf.open()
    page = doc.new_page()

    lines = [
        "Local PDF Redaction - Synthetic Sample",
        "",
        "Email: zhang.san@example.com",
        "Phone: +86 138 1234 5678",
        f"ID Card: {make_cn_id('11010119900307851')}",
        f"Bank Card: {make_luhn_number('622202123456789')}",
        "Internal Keyword: PROJECT-ALPHA-2026",
        "",
        "This public line should remain readable after redaction.",
    ]

    y = 72
    for line in lines:
        page.insert_text((72, y), line, fontsize=11)
        y += 24

    doc.set_metadata({"title": "Synthetic sensitive sample", "author": "Example"})
    doc.save(output)
    doc.close()
    print(output)


if __name__ == "__main__":
    main()
