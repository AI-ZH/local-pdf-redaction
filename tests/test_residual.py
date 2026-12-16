from __future__ import annotations

import pymupdf
import pytest

from local_pdf_redaction.patterns import DEFAULT_RULES
from local_pdf_redaction.residual import purge_residual_content

from helpers import SECRETS, make_sample_pdf


@pytest.fixture()
def document(tmp_path):
    path = tmp_path / "with-extras.pdf"
    make_sample_pdf(path, with_extras=True)
    doc = pymupdf.open(path)
    yield doc, path
    if not doc.is_closed:
        doc.close()


def test_purge_removes_attachment_bookmark_annotation_link_and_field(document, tmp_path) -> None:
    doc, _ = document
    assert doc.embfile_names() == ["secret.txt"]
    assert len(doc.get_toc()) == 2

    report = purge_residual_content(doc, DEFAULT_RULES, [SECRETS["keyword"]])

    assert report.attachments_removed == 1
    assert report.outline_entries_removed == 1
    assert report.annotations_removed == 1
    assert report.links_removed == 1
    assert report.form_fields_cleared == 1
    assert report.total == 5

    output = tmp_path / "cleaned.pdf"
    doc.save(output, garbage=4, deflate=True, clean=True)
    doc.close()

    with pymupdf.open(output) as check:
        assert check.embfile_names() == []
        assert [entry[1] for entry in check.get_toc()] == ["公开目录"]
        assert list(check[0].annots()) == []
        assert all(not (link.get("uri") or "").startswith("https://bob:") for link in check[0].get_links())
        values = [widget.field_value for widget in check[0].widgets()]
        assert SECRETS["email"] not in values
        # The page body still holds the original text: purging extras is not a
        # substitute for redacting the content stream.
        assert SECRETS["email"] in check[0].get_text()


def test_purge_keeps_unrelated_content(document) -> None:
    doc, _ = document
    report = purge_residual_content(doc, ["ipv4"], ["不存在的关键词"])
    assert report.total == 1  # attachments are always stripped by default
    assert doc.get_toc()  # bookmarks without sensitive titles survive


def test_purge_can_keep_attachments(document) -> None:
    doc, _ = document
    report = purge_residual_content(doc, DEFAULT_RULES, None, strip_attachments=False)
    assert report.attachments_removed == 0
    assert doc.embfile_names() == ["secret.txt"]

def test_purge_outline_removes_nested_sensitive_parent(tmp_path) -> None:
    doc = pymupdf.open()
    for _ in range(3):
        doc.new_page()
    doc.set_toc([[1, "Secret 13800138056", 1], [2, "Child", 2], [1, "Public", 3]])
    path = tmp_path / "nested-toc.pdf"
    doc.save(path)
    doc.close()

    doc = pymupdf.open(path)
    report = purge_residual_content(doc, DEFAULT_RULES, None)
    assert report.outline_entries_removed == 2
    assert [entry[1] for entry in doc.get_toc()] == ["Public"]
    doc.save(tmp_path / "nested-toc-out.pdf", garbage=4, deflate=True, clean=True)
    doc.close()
    assert b"13800138056" not in (tmp_path / "nested-toc-out.pdf").read_bytes()
