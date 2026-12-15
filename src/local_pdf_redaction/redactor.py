"""PDF scanning and true redaction implementation."""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

import pymupdf

from . import __version__
from .patterns import detect_matches, mask_value


class PDFRedactorError(Exception):
    """Base error for user-facing PDF redaction failures."""


class EncryptedPDFError(PDFRedactorError):
    pass


class OCRError(PDFRedactorError):
    pass


@dataclass
class ScanResult:
    page_reports: list[dict[str, Any]] = field(default_factory=list)
    targets: dict[int, list[pymupdf.Rect]] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    page_count: int = 0
    ocr: dict[str, Any] = field(default_factory=dict)

    @property
    def total_hits(self) -> int:
        return sum(page["hit_count"] for page in self.page_reports)


def _page_text_and_word_spans(
    page: pymupdf.Page,
) -> tuple[str, list[tuple[int, int, pymupdf.Rect]]]:
    """Build page text while retaining word bounding boxes.

    PyMuPDF's get_text("words") returns coordinates for each extracted word.
    Joining words with spaces lets detectors match values split by line breaks,
    while the span map lets us locate every involved word rectangle.
    """
    parts: list[str] = []
    spans: list[tuple[int, int, pymupdf.Rect]] = []
    cursor = 0

    for word_info in page.get_text("words"):
        x0, y0, x1, y1, word = word_info[:5]
        start = cursor
        parts.append(word)
        cursor += len(word)
        end = cursor
        spans.append((start, end, pymupdf.Rect(x0, y0, x1, y1)))

        parts.append(" ")
        cursor += 1

    return "".join(parts), spans


def _ocr_text_and_word_spans(
    page: pymupdf.Page,
    language: str,
    dpi: int,
) -> tuple[str, list[tuple[int, int, pymupdf.Rect]]]:
    """Run OCR and return recognized words with PDF-point coordinates."""
    if dpi < 72 or dpi > 600:
        raise OCRError("OCR DPI must be between 72 and 600")

    try:
        textpage = page.get_textpage_ocr(
            language=language,
            dpi=dpi,
            full=True,
        )
        words = page.get_text("words", textpage=textpage)
    except OCRError:
        raise
    except Exception as exc:
        raise OCRError(
            f"Tesseract language={language!r}, dpi={dpi}: {exc}"
        ) from exc

    parts: list[str] = []
    spans: list[tuple[int, int, pymupdf.Rect]] = []
    cursor = 0

    for word_info in words:
        x0, y0, x1, y1, word = word_info[:5]
        start = cursor
        parts.append(word)
        cursor += len(word)
        end = cursor
        spans.append((start, end, pymupdf.Rect(x0, y0, x1, y1)))
        parts.append(" ")
        cursor += 1

    return "".join(parts), spans


def _rects_for_span(
    spans: list[tuple[int, int, pymupdf.Rect]], start: int, end: int
) -> list[pymupdf.Rect]:
    rects: list[pymupdf.Rect] = []
    for word_start, word_end, rect in spans:
        if word_end > start and word_start < end:
            # A small expansion prevents glyph edges from remaining visible.
            expanded = pymupdf.Rect(
                rect.x0 - 0.5,
                rect.y0 - 0.5,
                rect.x1 + 0.5,
                rect.y1 + 0.5,
            )
            rects.append(expanded)
    return rects


def _merge_rects(rects: list[pymupdf.Rect]) -> list[pymupdf.Rect]:
    if not rects:
        return []

    ordered = sorted(rects, key=lambda r: (round(r.y0, 1), round(r.x0, 1)))
    merged: list[pymupdf.Rect] = [pymupdf.Rect(ordered[0])]

    for rect in ordered[1:]:
        previous = merged[-1]
        if previous.intersects(rect):
            previous |= rect
        else:
            merged.append(pymupdf.Rect(rect))
    return merged


def analyze_document(
    doc: pymupdf.Document,
    rules: Iterable[str],
    keywords: Iterable[str] | None = None,
    ocr: bool = False,
    ocr_language: str = "eng",
    ocr_dpi: int = 300,
    ocr_all_pages: bool = False,
) -> ScanResult:
    if doc.needs_pass:
        raise EncryptedPDFError("encrypted PDF")

    result = ScanResult(
        page_count=doc.page_count,
        ocr={
            "enabled": ocr,
            "engine": "tesseract" if ocr else None,
            "language": ocr_language if ocr else None,
            "dpi": ocr_dpi if ocr else None,
            "all_pages": ocr_all_pages if ocr else False,
        },
    )

    for page_index, page in enumerate(doc):
        native_text, native_spans = _page_text_and_word_spans(page)
        is_scanned = (
            len(native_text.strip()) < 20 and bool(page.get_images(full=True))
        )
        used_ocr = False

        if ocr and (ocr_all_pages or is_scanned):
            text, spans = _ocr_text_and_word_spans(
                page, ocr_language, ocr_dpi
            )
            used_ocr = True
        else:
            text, spans = native_text, native_spans

        matches = detect_matches(text, rules, keywords)

        hits_by_rule: dict[str, int] = {}
        examples_by_rule: dict[str, list[str]] = {}
        rects: list[pymupdf.Rect] = []

        for match in matches:
            hits_by_rule[match.rule] = hits_by_rule.get(match.rule, 0) + 1
            examples = examples_by_rule.setdefault(match.rule, [])
            masked = mask_value(match.rule, match.value)
            if masked not in examples and len(examples) < 3:
                examples.append(masked)

            rects.extend(_rects_for_span(spans, match.start, match.end))

        merged_rects = _merge_rects(rects)
        if merged_rects:
            result.targets[page_index] = merged_rects

        result.page_reports.append(
            {
                "page": page_index + 1,
                "hit_count": len(matches),
                "hits": hits_by_rule,
                "masked_examples": examples_by_rule,
            }
        )

        if used_ocr:
            result.warnings.append(f"ocr_used:{page_index + 1}")
        elif is_scanned:
            result.warnings.append(
                f"scanned_or_image_page:{page_index + 1}"
            )

    if hasattr(doc, "embfile_count"):
        try:
            attachment_count = doc.embfile_count()
        except Exception:
            attachment_count = 0
        if attachment_count:
            result.warnings.append(f"embedded_attachments:{attachment_count}")

    return result


def _apply_true_redactions(
    doc: pymupdf.Document, targets: dict[int, list[pymupdf.Rect]]
) -> None:
    for page_index, rects in targets.items():
        page = doc[page_index]
        for rect in rects:
            page.add_redact_annot(
                rect,
                fill=(0, 0, 0),
                cross_out=False,
            )
        # PDF_REDACT_IMAGE_PIXELS also blacks out overlapping image pixels.
        page.apply_redactions(
            images=pymupdf.PDF_REDACT_IMAGE_PIXELS,
            graphics=pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_TOUCHED
            if hasattr(pymupdf, "PDF_REDACT_LINE_ART_REMOVE_IF_TOUCHED")
            else 1,
            text=pymupdf.PDF_REDACT_TEXT_REMOVE,
        )


def _scrub_metadata(doc: pymupdf.Document) -> None:
    doc.set_metadata({})
    if hasattr(doc, "del_xml_metadata"):
        try:
            doc.del_xml_metadata()
        except Exception:
            # Metadata cleanup should not block redaction if a PDF has no XMP.
            pass


def build_report(
    input_path: Path,
    result: ScanResult,
    rules: list[str],
    output_path: Path | None = None,
    language: str | None = None,
) -> dict[str, Any]:
    return {
        "tool": "local-pdf-redaction",
        "version": __version__,
        "language": language,
        "input": str(input_path),
        "output": str(output_path) if output_path else None,
        "pages": result.page_count,
        "total_hits": result.total_hits,
        "rules": rules,
        "ocr": result.ocr,
        "warnings": result.warnings,
        "pages_detail": result.page_reports,
    }


def write_report(report: dict[str, Any], report_path: Path) -> None:
    report_path.parent.mkdir(parents=True, exist_ok=True)
    with report_path.open("w", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


def scan_pdf(
    input_path: Path,
    rules: list[str],
    keywords: list[str] | None = None,
    language: str | None = None,
    ocr: bool = False,
    ocr_language: str = "eng",
    ocr_dpi: int = 300,
    ocr_all_pages: bool = False,
) -> dict[str, Any]:
    try:
        with pymupdf.open(input_path) as doc:
            result = analyze_document(
                doc,
                rules,
                keywords,
                ocr=ocr,
                ocr_language=ocr_language,
                ocr_dpi=ocr_dpi,
                ocr_all_pages=ocr_all_pages,
            )
            return build_report(input_path, result, rules, language=language)
    except (EncryptedPDFError, OCRError):
        raise
    except Exception as exc:
        raise PDFRedactorError(str(exc)) from exc


def redact_pdf(
    input_path: Path,
    output_path: Path,
    rules: list[str],
    keywords: list[str] | None = None,
    language: str | None = None,
    ocr: bool = False,
    ocr_language: str = "eng",
    ocr_dpi: int = 300,
    ocr_all_pages: bool = False,
) -> dict[str, Any]:
    output_path.parent.mkdir(parents=True, exist_ok=True)

    try:
        doc = pymupdf.open(input_path)
    except Exception as exc:
        raise PDFRedactorError(str(exc)) from exc

    temporary_name: str | None = None
    try:
        if doc.needs_pass:
            raise EncryptedPDFError("encrypted PDF")

        result = analyze_document(
            doc,
            rules,
            keywords,
            ocr=ocr,
            ocr_language=ocr_language,
            ocr_dpi=ocr_dpi,
            ocr_all_pages=ocr_all_pages,
        )
        _apply_true_redactions(doc, result.targets)
        _scrub_metadata(doc)

        fd, temporary_name = tempfile.mkstemp(
            prefix=".pdf-redactor-",
            suffix=".pdf",
            dir=str(output_path.parent),
        )
        os.close(fd)
        doc.save(
            temporary_name,
            garbage=4,
            deflate=True,
            clean=True,
        )
        doc.close()
        os.replace(temporary_name, output_path)
        temporary_name = None

        return build_report(input_path, result, rules, output_path, language)
    finally:
        if not doc.is_closed:
            doc.close()
        if temporary_name and os.path.exists(temporary_name):
            try:
                os.unlink(temporary_name)
            except OSError:
                pass
