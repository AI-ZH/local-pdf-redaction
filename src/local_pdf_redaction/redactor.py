"""PDF scanning and true redaction implementation."""

from __future__ import annotations

import json
import math
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

import pymupdf

from . import __version__
from .patterns import detect_matches, mask_value
from .residual import ResidualReport, purge_residual_content, residual_summary


class PDFRedactorError(Exception):
    """Base error for user-facing PDF redaction failures."""


class EncryptedPDFError(PDFRedactorError):
    pass


class OCRError(PDFRedactorError):
    pass


IMAGE_INPUT_EXTENSIONS = {
    ".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff",
}
IMAGE_OUTPUT_EXTENSIONS = {".png", ".jpg", ".jpeg"}
IMAGE_MIME_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".bmp": "image/bmp",
    ".tif": "image/tiff",
    ".tiff": "image/tiff",
}


@dataclass
class OpenedInput:
    """A document ready for analysis plus image-specific output metadata."""

    doc: pymupdf.Document
    kind: str  # "pdf" or "image"
    pixel_size: tuple[int, int] | None = None
    source_extension: str | None = None

    @property
    def is_image(self) -> bool:
        return self.kind == "image"


def is_image_path(path: Path) -> bool:
    return path.suffix.lower() in IMAGE_INPUT_EXTENSIONS


def tessdata_dir() -> str | None:
    """Return the Tesseract language-data folder in use, or None if missing."""
    try:
        path = pymupdf.get_tessdata()
    except Exception:
        return None
    return path if path and Path(path).is_dir() else None


def ocr_languages() -> list[str]:
    """Languages available in the active tessdata folder (empty when unavailable)."""
    folder = tessdata_dir()
    if not folder:
        return []
    try:
        names = sorted(Path(folder).glob("*.traineddata"))
    except OSError:
        return []
    return [p.name[: -len(".traineddata")] for p in names]


@dataclass
class ScanResult:
    page_reports: list[dict[str, Any]] = field(default_factory=list)
    targets: dict[int, list[pymupdf.Rect]] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    page_count: int = 0
    ocr: dict[str, Any] = field(default_factory=dict)
    input_kind: str = "pdf"

    @property
    def total_hits(self) -> int:
        return sum(page["hit_count"] for page in self.page_reports)


def _words_to_text_and_spans(
    words: Iterable[tuple],
) -> tuple[str, list[tuple[int, int, pymupdf.Rect]]]:
    """Join extracted words into one searchable string and keep their boxes."""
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


def _extract_words(page: pymupdf.Page, textpage: Any | None = None) -> list[tuple]:
    """Extract words in reading order when the installed PyMuPDF supports it.

    Out-of-order content streams otherwise produce scrambled text, which both
    hides real hits and creates false ones across unrelated lines.
    """

    try:
        if textpage is not None:
            return page.get_text("words", textpage=textpage, sort=True)
        return page.get_text("words", sort=True)
    except Exception:
        if textpage is not None:
            return page.get_text("words", textpage=textpage)
        return page.get_text("words")


def looks_like_scanned_page(page: pymupdf.Page, native_text: str) -> bool:
    """Guess whether a page is a scan rather than real selectable text.

    Pages with almost no text and any image are classic scans. A page can also
    carry a short header/footer over a full-page scan; in that case the text
    layer is tiny while one image dominates the page, so OCR is still needed.
    """

    if not page.get_images(full=True):
        return False
    text_length = len(native_text.strip())
    if text_length < 20:
        return True
    if text_length > 200:
        return False
    try:
        page_area = page.rect.get_area()
        infos = page.get_image_info()
    except Exception:
        return False
    if page_area <= 0:
        return False
    for info in infos:
        try:
            bbox = pymupdf.Rect(info.get("bbox"))
            if (bbox & page.rect).get_area() / page_area >= 0.5:
                return True
        except Exception:
            continue
    return False


def _page_text_and_word_spans(
    page: pymupdf.Page,
) -> tuple[str, list[tuple[int, int, pymupdf.Rect]]]:
    """Build page text while retaining character-level bounding boxes.

    Character boxes let a short keyword inside a longer token redact only the
    matched characters rather than the whole word. Synthetic spaces/newlines
    carry no span box, so they never create black boxes over blank gaps.
    """
    try:
        raw = page.get_text("rawdict", sort=True)
    except Exception:
        raw = None
    if isinstance(raw, dict):
        parts: list[str] = []
        spans: list[tuple[int, int, pymupdf.Rect]] = []
        cursor = 0
        for block in raw.get("blocks", []):
            if block.get("type", 0) != 0:
                continue
            for line in block.get("lines", []):
                prev_rect: pymupdf.Rect | None = None
                for span in line.get("spans", []):
                    size = float(span.get("size") or 10)
                    for ch in span.get("chars", []):
                        c = ch.get("c") or ""
                        if not c or "bbox" not in ch:
                            continue
                        rect = pymupdf.Rect(ch["bbox"])
                        if (
                            prev_rect is not None
                            and parts
                            and not parts[-1].isspace()
                            and not c.isspace()
                            and rect.x0 - prev_rect.x1 > max(1.0, 0.2 * size)
                        ):
                            parts.append(" ")
                            cursor += 1
                        start = cursor
                        parts.append(c)
                        cursor += len(c)
                        spans.append((start, cursor, rect))
                        prev_rect = rect
                parts.append("\n")
                cursor += 1
        text = "".join(parts)
        if text.strip():
            return text, spans
    return _words_to_text_and_spans(_extract_words(page))


# Raster images are wrapped onto a PDF page whose size in points equals the
# source pixel grid (1 px = 1 pt). Rendering such a page at the requested OCR
# DPI upscales the bitmap instead of adding real detail (300 DPI is ~4.2x per
# axis, ~17x the pixels), which burns memory and time on large phone photos.
# Image inputs therefore render at most ~2x the source grid and always stay
# within a fixed pixel budget. Text PDF pages keep the requested DPI.
IMAGE_OCR_MAX_UPSCALE = 2.0
IMAGE_OCR_MAX_SIDE = 4096
IMAGE_OCR_MAX_PIXELS = 12_000_000
IMAGE_OCR_MIN_DPI = 24


def image_ocr_dpi(pixel_size: tuple[int, int] | None, requested_dpi: int) -> int:
    """Return the effective OCR DPI used to render a raster-image input."""
    if not pixel_size:
        return requested_dpi
    px_width, px_height = pixel_size
    if px_width <= 0 or px_height <= 0:
        return requested_dpi
    scale = requested_dpi / 72.0
    scale = min(scale, IMAGE_OCR_MAX_UPSCALE)
    scale = min(scale, IMAGE_OCR_MAX_SIDE / max(px_width, px_height))
    scale = min(scale, math.sqrt(IMAGE_OCR_MAX_PIXELS / (px_width * px_height)))
    dpi = int(round(scale * 72))
    return max(IMAGE_OCR_MIN_DPI, min(requested_dpi, dpi))


def _ocr_text_and_word_spans(
    page: pymupdf.Page,
    language: str,
    dpi: int,
) -> tuple[str, list[tuple[int, int, pymupdf.Rect]]]:
    """Run OCR and return recognized words with PDF-point coordinates."""
    # The public OCR DPI option is validated to 72..600 by the CLI/web entry
    # points. Image inputs may pass a lower effective DPI (see image_ocr_dpi).
    if dpi < IMAGE_OCR_MIN_DPI or dpi > 600:
        raise OCRError("OCR DPI must be between 72 and 600")

    available = ocr_languages()
    if not available:
        raise OCRError(
            "OCR language data (tessdata) not found. Install Tesseract language data, "
            "set TESSDATA_PREFIX, or use the packaged desktop build."
        )
    wanted = [part.strip() for part in language.split("+") if part.strip()]
    missing = [name for name in wanted if name not in available]
    if missing:
        raise OCRError(
            f"OCR language data missing: {', '.join(missing)}. Available: {', '.join(available)}"
        )

    try:
        textpage = page.get_textpage_ocr(
            language=language,
            dpi=dpi,
            full=True,
        )
        words = _extract_words(page, textpage)
    except OCRError:
        raise
    except Exception as exc:
        raise OCRError(
            f"Tesseract language={language!r}, dpi={dpi}: {exc}"
        ) from exc

    return _words_to_text_and_spans(words)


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


def _rects_close(first: pymupdf.Rect, second: pymupdf.Rect, tolerance: float) -> bool:
    """True when two boxes sit on the same line and nearly touch."""

    vertical_overlap = min(first.y1, second.y1) - max(first.y0, second.y0)
    horizontal_overlap = min(first.x1, second.x1) - max(first.x0, second.x0)
    if vertical_overlap > 0 and horizontal_overlap > -tolerance:
        return True
    if horizontal_overlap > 0 and vertical_overlap > -tolerance:
        return True
    return False


def _merge_rects(rects: list[pymupdf.Rect], tolerance: float = 0.8) -> list[pymupdf.Rect]:
    """Union overlapping and adjacent boxes so we emit few redaction rectangles."""

    if not rects:
        return []

    pending = [pymupdf.Rect(rect) for rect in rects]
    merged: list[pymupdf.Rect] = []

    # Chained merging keeps working until no remaining box touches the cluster,
    # which handles line fragments spread over several words.
    while pending:
        current = pending.pop(0)
        changed = True
        while changed:
            changed = False
            rest: list[pymupdf.Rect] = []
            for candidate in pending:
                if _rects_close(current, candidate, tolerance):
                    current |= candidate
                    changed = True
                else:
                    rest.append(candidate)
            pending = rest
        merged.append(current)

    merged.sort(key=lambda rect: (round(rect.y0, 1), round(rect.x0, 1)))
    return merged


def _attachment_count(doc: pymupdf.Document) -> int:
    if not hasattr(doc, "embfile_count"):
        return 0
    try:
        return int(doc.embfile_count())
    except Exception:
        return 0


def analyze_document(
    doc: pymupdf.Document,
    rules: Iterable[str],
    keywords: Iterable[str] | None = None,
    ocr: bool = False,
    ocr_language: str = "eng",
    ocr_dpi: int = 300,
    ocr_all_pages: bool = False,
    image_input: bool = False,
    image_pixel_size: tuple[int, int] | None = None,
) -> ScanResult:
    if doc.needs_pass:
        raise EncryptedPDFError("encrypted PDF")

    # Raster images have no text layer at all, so OCR is the only way to find
    # their contents. Callers force the flag; record the effective state.
    ocr_enabled = ocr or image_input

    result = ScanResult(
        page_count=doc.page_count,
        input_kind="image" if image_input else "pdf",
        ocr={
            "enabled": ocr_enabled,
            "engine": "tesseract" if ocr_enabled else None,
            "language": ocr_language if ocr_enabled else None,
            "dpi": ocr_dpi if ocr_enabled else None,
            "all_pages": ocr_all_pages if ocr_enabled else False,
            "forced_by_image": image_input,
        },
    )

    for page_index, page in enumerate(doc):
        native_text, native_spans = _page_text_and_word_spans(page)
        is_scanned = looks_like_scanned_page(page, native_text)
        used_ocr = False

        if ocr_enabled and (ocr_all_pages or is_scanned or image_input):
            page_dpi = (
                image_ocr_dpi(image_pixel_size, ocr_dpi)
                if image_input
                else ocr_dpi
            )
            text, spans = _ocr_text_and_word_spans(
                page, ocr_language, page_dpi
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

            # Merge only the character boxes of this single match. Merging across
            # distinct hits can union adjacent lines into one large rectangle
            # whose left edge covers another line's label text.
            match_rects = _merge_rects(
                _rects_for_span(spans, match.start, match.end)
            )
            rects.extend(match_rects)

        if rects:
            result.targets[page_index] = rects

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

    if image_input:
        result.warnings.append("image_input")

    attachments = _attachment_count(doc)
    if attachments:
        result.warnings.append(f"embedded_attachments:{attachments}")

    return result


def _apply_true_redactions(
    doc: pymupdf.Document, targets: dict[int, list[pymupdf.Rect]]
) -> None:
    for page_index, rects in targets.items():
        if not rects:
            continue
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


def open_pdf(path: Path) -> pymupdf.Document:
    try:
        doc = pymupdf.open(path)
    except Exception as exc:
        raise PDFRedactorError(str(exc)) from exc
    if doc.needs_pass:
        doc.close()
        raise EncryptedPDFError("encrypted PDF")
    return doc


def open_image_as_pdf(path: Path) -> tuple[pymupdf.Document, tuple[int, int]]:
    """Wrap a raster image in a one-page PDF so redaction annotations work.

    Documents opened directly from an image do not support redaction
    annotations ("is no PDF"). Placing the image on a same-sized PDF page keeps
    OCR coordinates, pixel redaction and rendering in one coordinate system.
    Returns the new document and the source pixel dimensions.
    """

    try:
        raw_map = pymupdf.Pixmap(str(path))
        raw_width, raw_height = raw_map.width, raw_map.height
        raw_map = None  # release the decoded bitmap before building the page

        with pymupdf.open(str(path)) as source:
            source_page = source[0]
            rect = pymupdf.Rect(source_page.rect)
            if rect.width <= 1 or rect.height <= 1:
                rect = pymupdf.Rect(0, 0, raw_width, raw_height)

            # MuPDF applies EXIF orientation when it opens an image as a
            # document, but insert_image() takes the raw pixel grid. Rendering
            # the source page at native resolution bakes the rotation into the
            # pixels and gives the real upright pixel size (phone photos).
            if (rect.width > rect.height) != (raw_width > raw_height):
                target_width, target_height = raw_height, raw_width
            else:
                target_width, target_height = raw_width, raw_height
            pixmap = source_page.get_pixmap(
                matrix=pymupdf.Matrix(
                    target_width / rect.width,
                    target_height / rect.height,
                ),
                alpha=False,
            )

            doc = pymupdf.open()
            page = doc.new_page(width=rect.width, height=rect.height)
            page.insert_image(rect, pixmap=pixmap)
            width, height = pixmap.width, pixmap.height
    except PDFRedactorError:
        raise
    except Exception as exc:
        raise PDFRedactorError(f"无法打开图片 {path.name}: {exc}") from exc

    return doc, (width, height)


def open_input(path: Path) -> OpenedInput:
    """Open a PDF or a supported raster image as a redaction-ready document."""

    if is_image_path(path):
        doc, pixel_size = open_image_as_pdf(path)
        return OpenedInput(
            doc=doc,
            kind="image",
            pixel_size=pixel_size,
            source_extension=path.suffix.lower(),
        )
    return OpenedInput(doc=open_pdf(path), kind="pdf")


def save_document(doc: pymupdf.Document, output_path: Path) -> None:
    """Write through a temporary file so a failed save never truncates output."""

    try:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary_name = tempfile.mkstemp(
            prefix=".pdf-redactor-",
            suffix=".pdf",
            dir=str(output_path.parent),
        )
    except OSError as exc:
        raise PDFRedactorError(f"cannot write to {output_path.parent}: {exc}") from exc

    os.close(fd)
    try:
        try:
            doc.save(
                temporary_name,
                garbage=4,
                deflate=True,
                clean=True,
            )
        except Exception as exc:
            raise PDFRedactorError(f"cannot save the redacted PDF: {exc}") from exc
        doc.close()
        try:
            os.replace(temporary_name, output_path)
        except OSError as exc:
            # Happens on Windows when the target is open in a PDF viewer.
            raise PDFRedactorError(
                f"cannot replace {output_path.name}; close it in other applications and retry: {exc}"
            ) from exc
        temporary_name = ""
    finally:
        if temporary_name and os.path.exists(temporary_name):
            try:
                os.unlink(temporary_name)
            except OSError:
                pass


def image_output_extension(source_extension: str | None) -> str:
    """Pick a writable encoder for a redacted image.

    MuPDF encodes PNG and JPEG; lossless sources stay PNG while JPEG sources
    stay JPEG. WebP/BMP/TIFF inputs are re-encoded as PNG.
    """

    if source_extension in {".jpg", ".jpeg"}:
        return ".jpg"
    return ".png"


def save_image_output(
    doc: pymupdf.Document,
    output_path: Path,
    pixel_size: tuple[int, int],
    *,
    jpeg_quality: int = 95,
) -> None:
    """Render the redacted page back to a raster image at original pixels.

    Re-rendering drops every source metadata field (EXIF, GPS, XMP), and the
    redacted pixels are already burned into the page by apply_redactions.
    """

    suffix = output_path.suffix.lower()
    if suffix not in IMAGE_OUTPUT_EXTENSIONS:
        raise PDFRedactorError(
            "图片输出仅支持 .png 或 .jpg/.jpeg；如需保留其他格式，请输出为 .pdf"
        )

    width, height = pixel_size
    page = doc[0]
    zoom_x = width / page.rect.width
    zoom_y = height / page.rect.height
    try:
        pixel_map = page.get_pixmap(
            matrix=pymupdf.Matrix(zoom_x, zoom_y), alpha=False
        )
        if suffix in {".jpg", ".jpeg"}:
            encoded = pixel_map.tobytes("jpg", jpg_quality=jpeg_quality)
        else:
            encoded = pixel_map.tobytes("png")
    except Exception as exc:
        raise PDFRedactorError(f"无法编码输出图片: {exc}") from exc

    try:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary_name = tempfile.mkstemp(
            prefix=".image-redactor-",
            suffix=suffix,
            dir=str(output_path.parent),
        )
    except OSError as exc:
        raise PDFRedactorError(f"cannot write to {output_path.parent}: {exc}") from exc

    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(encoded)
        try:
            os.replace(temporary_name, output_path)
        except OSError as exc:
            raise PDFRedactorError(
                f"cannot replace {output_path.name}; close it in other applications and retry: {exc}"
            ) from exc
        temporary_name = ""
    finally:
        if temporary_name and os.path.exists(temporary_name):
            try:
                os.unlink(temporary_name)
            except OSError:
                pass


def apply_redactions_and_cleanup(
    doc: pymupdf.Document,
    targets: dict[int, list[pymupdf.Rect]],
    rules: Iterable[str],
    keywords: Iterable[str] | None = None,
    *,
    strip_attachments: bool = True,
) -> ResidualReport:
    """Run the full cleanup pipeline on an already opened document."""

    residual = purge_residual_content(
        doc,
        rules,
        keywords,
        strip_attachments=strip_attachments,
    )
    _apply_true_redactions(doc, targets)
    _scrub_metadata(doc)
    return residual


def build_report(
    input_path: Path,
    result: ScanResult,
    rules: list[str],
    output_path: Path | None = None,
    language: str | None = None,
    residual: ResidualReport | None = None,
) -> dict[str, Any]:
    # Reports are meant to be shareable, so they only ever carry file names.
    payload: dict[str, Any] = {
        "tool": "local-pdf-redaction",
        "version": __version__,
        "language": language,
        "input_file_name": input_path.name,
        "output_file_name": output_path.name if output_path else None,
        "pages": result.page_count,
        "input_kind": result.input_kind,
        "total_hits": result.total_hits,
        "rules": rules,
        "ocr": result.ocr,
        "warnings": result.warnings,
        "pages_detail": result.page_reports,
    }
    if residual is not None:
        payload["residual"] = residual_summary(residual)
    if result.input_kind == "image":
        payload["image_output"] = {
            "re_encoded": True,
            "source_metadata_preserved": False,
        }
    return payload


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
    opened: OpenedInput | None = None
    try:
        opened = open_input(input_path)
        result = analyze_document(
            opened.doc,
            rules,
            keywords,
            ocr=ocr,
            ocr_language=ocr_language,
            ocr_dpi=ocr_dpi,
            ocr_all_pages=ocr_all_pages,
            image_input=opened.is_image,
            image_pixel_size=opened.pixel_size,
        )
        return build_report(input_path, result, rules, language=language)
    except (EncryptedPDFError, OCRError):
        raise
    except Exception as exc:
        if isinstance(exc, PDFRedactorError):
            raise
        raise PDFRedactorError(str(exc)) from exc
    finally:
        if opened is not None and not opened.doc.is_closed:
            opened.doc.close()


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
    strip_attachments: bool = True,
) -> dict[str, Any]:
    opened = open_input(input_path)
    doc = opened.doc

    try:
        result = analyze_document(
            doc,
            rules,
            keywords,
            ocr=ocr,
            ocr_language=ocr_language,
            ocr_dpi=ocr_dpi,
            ocr_all_pages=ocr_all_pages,
            image_input=opened.is_image,
            image_pixel_size=opened.pixel_size,
        )
        residual = apply_redactions_and_cleanup(
            doc,
            result.targets,
            rules,
            keywords,
            strip_attachments=strip_attachments,
        )
        if opened.is_image and output_path.suffix.lower() != ".pdf":
            save_image_output(doc, output_path, opened.pixel_size or (0, 0))
        else:
            save_document(doc, output_path)

        return build_report(
            input_path,
            result,
            rules,
            output_path,
            language,
            residual=residual,
        )
    finally:
        if not doc.is_closed:
            doc.close()