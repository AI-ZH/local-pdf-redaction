"""Purge sensitive text that lives outside the page content stream.

A PDF can carry the same sensitive value in several places besides the visible
text layer: embedded files, bookmarks, annotation notes, link targets and form
field values. Redaction annotations only touch page content, so those surfaces
must be handled explicitly or the document keeps leaking the original value.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

import pymupdf

from .patterns import detect_matches

_BLANK_VALUE = " "


@dataclass
class ResidualReport:
    attachments_removed: int = 0
    outline_entries_removed: int = 0
    annotations_removed: int = 0
    links_removed: int = 0
    form_fields_cleared: int = 0

    @property
    def total(self) -> int:
        return (
            self.attachments_removed
            + self.outline_entries_removed
            + self.annotations_removed
            + self.links_removed
            + self.form_fields_cleared
        )

    def as_dict(self) -> dict[str, int]:
        return {
            "attachments_removed": self.attachments_removed,
            "outline_entries_removed": self.outline_entries_removed,
            "annotations_removed": self.annotations_removed,
            "links_removed": self.links_removed,
            "form_fields_cleared": self.form_fields_cleared,
        }


def _is_sensitive(text: str | None, rules: Iterable[str], keywords: Iterable[str] | None) -> bool:
    if not text or not text.strip():
        return False
    return bool(detect_matches(text, rules, keywords))


def _purge_attachments(doc: pymupdf.Document, report: ResidualReport) -> None:
    try:
        names = list(doc.embfile_names())
    except Exception:
        return

    for name in names:
        try:
            doc.embfile_del(name)
            report.attachments_removed += 1
        except Exception:
            # A malformed attachment should not abort the whole redaction.
            continue


def _normalize_toc_levels(entries: list[list[Any]]) -> list[list[Any]]:
    """Keep the bookmark tree valid after parent entries were removed."""

    normalized: list[list[Any]] = []
    previous = 0
    for level, title, page in entries:
        if previous == 0:
            level = 1
        else:
            level = max(1, min(level, previous + 1))
        normalized.append([level, title, page])
        previous = level
    return normalized


def _purge_outline(
    doc: pymupdf.Document, rules: Iterable[str], keywords: Iterable[str] | None, report: ResidualReport
) -> None:
    try:
        toc = doc.get_toc(simple=True)
    except Exception:
        return
    if not toc:
        return

    kept: list[list[Any]] = []
    removed = 0
    skip_children_of: int | None = None
    for level, title, page in toc:
        if skip_children_of is not None:
            if level > skip_children_of:
                # Descendants of a removed bookmark cannot stay parentless.
                removed += 1
                continue
            skip_children_of = None
        if _is_sensitive(str(title), rules, keywords):
            removed += 1
            skip_children_of = level
            continue
        kept.append([level, title, page])
    if not removed:
        return

    try:
        doc.set_toc(_normalize_toc_levels(kept))
        report.outline_entries_removed = removed
    except Exception:
        # Never leave a sensitive bookmark behind if reshaping the tree fails.
        try:
            doc.set_toc([])
            report.outline_entries_removed = len(toc)
        except Exception:
            pass


def _purge_annotations(
    page: pymupdf.Page, rules: Iterable[str], keywords: Iterable[str] | None, report: ResidualReport
) -> None:
    try:
        annots = list(page.annots())
    except Exception:
        return

    widget_type = getattr(pymupdf, "PDF_ANNOT_WIDGET", 20)
    for annot in annots:
        try:
            if annot.type[0] == widget_type:
                continue
            info = annot.info or {}
            text = " ".join(
                str(info.get(key) or "") for key in ("content", "title", "subject")
            )
            if _is_sensitive(text, rules, keywords):
                page.delete_annot(annot)
                report.annotations_removed += 1
        except Exception:
            continue


def _purge_links(
    page: pymupdf.Page, rules: Iterable[str], keywords: Iterable[str] | None, report: ResidualReport
) -> None:
    try:
        links = list(page.get_links())
    except Exception:
        return

    for link in links:
        uri = link.get("uri")
        if not _is_sensitive(uri, rules, keywords):
            continue
        try:
            page.delete_link(link)
            report.links_removed += 1
        except Exception:
            continue


def _purge_form_fields(
    page: pymupdf.Page, rules: Iterable[str], keywords: Iterable[str] | None, report: ResidualReport
) -> None:
    try:
        widgets = list(page.widgets())
    except Exception:
        return

    for widget in widgets:
        try:
            value = widget.field_value
            if not isinstance(value, str) or not _is_sensitive(value, rules, keywords):
                continue
            # PyMuPDF ignores an empty string here, so a single space is used to
            # regenerate the appearance stream without the original glyphs.
            widget.field_value = _BLANK_VALUE
            widget.update()
            report.form_fields_cleared += 1
        except Exception:
            continue


def purge_residual_content(
    doc: pymupdf.Document,
    rules: Iterable[str],
    keywords: Iterable[str] | None = None,
    *,
    strip_attachments: bool = True,
) -> ResidualReport:
    """Remove sensitive values stored outside the page text layer.

    ``strip_attachments`` is intentionally aggressive: an attachment is a full
    copy of another file, so redacting the page while leaving it in place would
    defeat the purpose of the tool.
    """

    report = ResidualReport()

    if strip_attachments:
        _purge_attachments(doc, report)

    _purge_outline(doc, rules, keywords, report)

    for page in doc:
        _purge_annotations(page, rules, keywords, report)
        _purge_links(page, rules, keywords, report)
        _purge_form_fields(page, rules, keywords, report)

    return report


def residual_summary(report: ResidualReport) -> dict[str, Any]:
    payload: dict[str, Any] = report.as_dict()
    payload["total"] = report.total
    return payload