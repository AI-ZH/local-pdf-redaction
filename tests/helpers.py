"""Shared helpers for the test-suite."""

from __future__ import annotations

import uuid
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
    raise RuntimeError("No valid Luhn check digit found")


SECRETS = {
    "email": "alice.example@example.com",
    "phone": "13812345678",
    "id_card": make_cn_id("11010119900307851"),
    "bank_card": make_luhn_number("622202123456789"),
    "keyword": "PROJECT-SECRET-ALPHA",
}


def make_sample_pdf(path: Path, with_extras: bool = False, metadata: bool = True) -> dict[str, str]:
    """Create a text PDF, optionally with attachment/bookmark/annotation/field."""

    doc = pymupdf.open()
    page = doc.new_page()
    lines = [
        "PUBLIC REFERENCE DOCUMENT",
        f"Email: {SECRETS['email']}",
        f"Phone: {SECRETS['phone']}",
        f"ID: {SECRETS['id_card']}",
        f"Bank: {SECRETS['bank_card']}",
        f"Codename: {SECRETS['keyword']}",
    ]
    y = 72
    for line in lines:
        page.insert_text((72, y), line, fontsize=11)
        y += 24

    if metadata:
        doc.set_metadata({"title": "Secret original title", "author": "Secret author"})
        doc.set_xml_metadata(
            "<x:xmpmeta xmlns:x='adobe:ns:meta/'><rdf:RDF "
            "xmlns:rdf='http://www.w3.org/1999/02/22-rdf-syntax-ns#'><rdf:Description "
            "xmlns:dc='http://purl.org/dc/elements/1.1/' dc:title='SECRET XMP'/>"
            "</rdf:RDF></x:xmpmeta>"
        )

    if with_extras:
        page.add_text_annot((120, 300), f"note for {SECRETS['email']}")
        doc.set_toc([[1, f"起诉状 {SECRETS['id_card']}", 1], [1, "公开目录", 1]])
        doc.embfile_add(
            "secret.txt",
            SECRETS["email"].encode(),
            filename="secret.txt",
            ufilename="secret.txt",
        )
        page.insert_link({"kind": pymupdf.LINK_URI, "from": pymupdf.Rect(72, 320, 300, 340), "uri": "https://bob:hunter2@example.com/x"})
        widget = pymupdf.Widget()
        widget.field_type = pymupdf.PDF_WIDGET_TYPE_TEXT
        widget.field_name = "client_email"
        widget.field_value = SECRETS["email"]
        widget.rect = pymupdf.Rect(72, 360, 320, 380)
        page.add_widget(widget)

    doc.save(path)
    doc.close()
    return dict(SECRETS)


def encode_multipart(fields: dict[str, str | list[str]], files: dict[str, tuple[str, bytes, str]]) -> tuple[bytes, str]:
    boundary = "----lprtest" + uuid.uuid4().hex
    body = bytearray()

    for name, value in fields.items():
        values = value if isinstance(value, list) else [value]
        for item in values:
            body += f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n".encode()
            body += str(item).encode() + b"\r\n"

    for name, (filename, content, content_type) in files.items():
        body += (
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"; "
            f"filename=\"{filename}\"\r\nContent-Type: {content_type}\r\n\r\n"
        ).encode()
        body += content + b"\r\n"

    body += f"--{boundary}--\r\n".encode()
    return bytes(body), f"multipart/form-data; boundary={boundary}"