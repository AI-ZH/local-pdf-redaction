"""Local-only Sidecar web service for browser-based PDF redaction.

The server binds to loopback by default and reuses the Python redaction core.
It is intentionally dependency-free beyond PyMuPDF so it can be packaged with
PyInstaller and launched as a desktop application.
"""

from __future__ import annotations

import argparse
import atexit
import json
import mimetypes
import os
import re
import secrets
import shutil
import tempfile
import threading
import time
import uuid
import webbrowser
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, unquote, urlencode, urlparse

import pymupdf

from . import __version__
from .patterns import ALL_RULES, DEFAULT_RULES, KEYWORD, detect_matches, mask_value
from .redactor import (
    IMAGE_INPUT_EXTENSIONS,
    IMAGE_MIME_TYPES,
    EncryptedPDFError,
    OCRError,
    PDFRedactorError,
    _merge_rects,
    _ocr_text_and_word_spans,
    _page_text_and_word_spans,
    image_ocr_dpi,
    _rects_for_span,
    apply_redactions_and_cleanup,
    looks_like_scanned_page,
    image_output_extension,
    ocr_languages,
    open_input,
    save_document,
    save_image_output,
)
from .residual import ResidualReport, residual_summary

MAX_UPLOAD_BYTES = 300 * 1024 * 1024
JOB_TTL_SECONDS = 60 * 60
_STEM_LIMIT = 80
_RESERVED_STEMS = {
    "con", "prn", "aux", "nul",
    *(f"com{i}" for i in range(1, 10)),
    *(f"lpt{i}" for i in range(1, 10)),
}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _safe_stem(filename: str) -> str:
    stem = Path(filename or "document").stem
    stem = re.sub(r"[^\w\-. ()\[\]]+", "_", stem, flags=re.UNICODE).strip(" ._")
    stem = stem[:_STEM_LIMIT].strip(" ._")
    if not stem or stem.lower() in _RESERVED_STEMS:
        return "document"
    return stem


def _parse_content_disposition(value: str) -> tuple[str | None, str | None]:
    """Read the name and (possibly RFC 5987 encoded) filename of a part."""

    name: str | None = None
    filename: str | None = None

    extended = re.search(r"filename\*\s*=\s*([^;]+)", value, re.I)
    if extended:
        raw = extended.group(1).strip().strip('"')
        if "''" in raw:
            raw = raw.split("''", 1)[1]
        filename = unquote(raw)

    plain = re.search(r'(?<![\w*])filename\s*=\s*("([^"]*)"|[^;]+)', value, re.I)
    if plain and filename is None:
        candidate = plain.group(2) if plain.group(2) is not None else plain.group(1)
        filename = unquote(candidate.strip().strip('"'))

    name_match = re.search(r'(?<![\w*])name\s*=\s*("([^"]*)"|[^;]+)', value, re.I)
    if name_match:
        candidate = (
            name_match.group(2) if name_match.group(2) is not None else name_match.group(1)
        )
        name = candidate.strip().strip('"')

    return name, filename


def parse_multipart(body: bytes, content_type: str) -> tuple[dict[str, list[str]], dict[str, Any]]:
    """Parse a small-to-medium multipart/form-data request without cgi module."""
    boundary_match = re.search(r"boundary=(?:\"([^\"]+)\"|([^;]+))", content_type)
    if not boundary_match:
        raise ValueError("缺少 multipart boundary")

    boundary = (boundary_match.group(1) or boundary_match.group(2)).strip().encode()
    if not boundary:
        raise ValueError("缺少 multipart boundary")

    marker = b"--" + boundary
    # Boundary lines are always preceded by CRLF (the opening one may sit at
    # offset 0). Splitting on CRLF + marker avoids cutting binary content that
    # merely contains the marker bytes without a line break.
    if body.startswith(marker):
        body = b"\r\n" + body
    delimiter = b"\r\n" + marker
    fields: dict[str, list[str]] = {}
    files: dict[str, Any] = {}

    for raw_part in body.split(delimiter)[1:]:
        if raw_part.startswith(b"--"):
            break  # closing boundary
        if raw_part.startswith(b"\r\n"):
            raw_part = raw_part[2:]
        elif raw_part.startswith(b"\n"):
            raw_part = raw_part[1:]
        if not raw_part or b"\r\n\r\n" not in raw_part:
            continue

        header_blob, content = raw_part.split(b"\r\n\r\n", 1)
        headers: dict[str, str] = {}
        for line in header_blob.decode("utf-8", errors="replace").split("\r\n"):
            if ":" in line:
                key, value = line.split(":", 1)
                headers[key.lower().strip()] = value.strip()

        disposition = headers.get("content-disposition", "")
        name, filename = _parse_content_disposition(disposition)
        if not name:
            continue

        if filename is not None:
            files[name] = {
                "filename": Path(filename).name,
                "content": content,
                "content_type": headers.get("content-type", "application/octet-stream"),
            }
        else:
            fields.setdefault(name, []).append(
                content.decode("utf-8", errors="replace").strip()
            )

    return fields, files


def _rules_from_fields(fields: dict[str, list[str]]) -> list[str]:
    # A missing "rules" field keeps the historic default (clients that only
    # send a file). A present-but-empty field means the caller explicitly
    # deselected every rule (for example when only custom keywords are used),
    # so it must stay empty instead of silently falling back to defaults.
    if "rules" not in fields:
        return list(DEFAULT_RULES)
    requested = fields.get("rules", [])

    rules: list[str] = []
    for item in requested:
        for rule in item.split(","):
            rule = rule.strip()
            if rule == "all":
                rules.extend(ALL_RULES)
            elif rule:
                rules.append(rule)

    unknown = sorted(set(rules) - set(ALL_RULES))
    if unknown:
        raise ValueError(f"不支持的规则: {', '.join(unknown)}")
    return list(dict.fromkeys(rules))


def _group_key_for_match(match: Any) -> tuple[str, str]:
    """Key used to collapse identical hits in the confirmation list.

    Keyword matching is case-insensitive, so one typed keyword can match
    "alpha", "Alpha" and "ALPHA". Group those under the normalized typed
    keyword instead of splitting them by the source casing. Every other rule
    still groups by the exact matched value so two different values sharing a
    mask never collapse into one row.
    """
    if match.rule == KEYWORD and match.keyword:
        return (match.rule, match.keyword.lower())
    return (match.rule, match.value)


def _split_keywords(raw: str) -> list[str]:
    parts = [item.strip() for item in re.split(r"[,\n;，；]", raw or "") if item.strip()]
    return list(dict.fromkeys(parts))


def detect_upload_kind(filename: str, content: bytes) -> str | None:
    """Identify supported uploads by magic bytes, falling back to extension."""

    suffix = Path(filename or "").suffix.lower()
    if content.startswith(b"%PDF-"):
        return "pdf"

    has_image_magic = (
        content.startswith(b"\xff\xd8\xff")  # JPEG
        or content.startswith(b"\x89PNG\r\n\x1a\n")  # PNG
        or content.startswith(b"BM")  # BMP
        or content.startswith(b"II*\x00")  # TIFF little-endian
        or content.startswith(b"MM\x00*")  # TIFF big-endian
        or (len(content) >= 12 and content[:4] == b"RIFF" and content[8:12] == b"WEBP")
    )
    if has_image_magic or suffix in IMAGE_INPUT_EXTENSIONS:
        return "image"
    if suffix == ".pdf":
        # A broken/truncated PDF; let the decoder produce the precise error.
        return "pdf"
    return None


def input_suffix(filename: str, kind: str) -> str:
    suffix = Path(filename or "").suffix.lower()
    allowed = IMAGE_INPUT_EXTENSIONS if kind == "image" else {".pdf"}
    if suffix in allowed:
        return suffix
    return ".jpg" if kind == "image" else ".pdf"


def _token_matches(candidate: str, token: str) -> bool:
    try:
        return secrets.compare_digest(
            candidate.encode("utf-8", errors="surrogatepass"),
            token.encode("utf-8"),
        )
    except (TypeError, UnicodeError):
        return False


def _as_bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def analyze_pdf_bytes(
    input_path: Path,
    rules: list[str],
    keywords: list[str],
    ocr: bool,
    ocr_language: str,
    ocr_dpi: int,
    ocr_all_pages: bool,
    image_input: bool = False,
) -> dict[str, Any]:
    try:
        opened = open_input(input_path)
    except PDFRedactorError as exc:
        raise PDFRedactorError(f"无法打开 PDF/图片文件：{exc}") from exc
    doc = opened.doc

    hits: list[dict[str, Any]] = []
    page_reports: list[dict[str, Any]] = []
    warnings: list[str] = []

    # Map exact (rule, value) pairs to opaque sequential IDs for UI grouping.
    # Raw values are never stored on hits or written to reports, and two
    # different values that share a mask never collapse into one group.
    group_ids: dict[tuple[str, str], str] = {}

    try:
        if doc.needs_pass:
            raise EncryptedPDFError("encrypted PDF")

        ocr_effective = ocr or image_input
        page_count = doc.page_count
        for page_index, page in enumerate(doc):
            native_text, native_spans = _page_text_and_word_spans(page)
            is_scanned = looks_like_scanned_page(page, native_text)
            used_ocr = False

            if ocr_effective and (ocr_all_pages or is_scanned or image_input):
                page_dpi = (
                    image_ocr_dpi(opened.pixel_size, ocr_dpi)
                    if image_input
                    else ocr_dpi
                )
                text, spans = _ocr_text_and_word_spans(page, ocr_language, page_dpi)
                used_ocr = True
            else:
                text, spans = native_text, native_spans

            matches = detect_matches(text, rules, keywords)
            rule_counts: dict[str, int] = {}
            examples: dict[str, list[str]] = {}

            for match_index, match in enumerate(matches):
                rects = _merge_rects(_rects_for_span(spans, match.start, match.end))
                if not rects:
                    continue
                exact_key = _group_key_for_match(match)
                group_key = group_ids.get(exact_key)
                if group_key is None:
                    group_key = f"g{len(group_ids) + 1}"
                    group_ids[exact_key] = group_key

                masked = mask_value(match.rule, match.value)
                rule_counts[match.rule] = rule_counts.get(match.rule, 0) + 1
                bucket = examples.setdefault(match.rule, [])
                if masked not in bucket and len(bucket) < 3:
                    bucket.append(masked)

                hit = {
                    "id": f"p{page_index + 1}-{match_index}-{match.rule}-{uuid.uuid4().hex[:8]}",
                    "groupKey": group_key,
                    "page": page_index + 1,
                    "rule": match.rule,
                    "masked": masked,
                    "rects": [[r.x0, r.y0, r.x1, r.y1] for r in rects],
                }
                if match.rule == KEYWORD and match.keyword:
                    hit["keyword"] = match.keyword
                hits.append(hit)

            page_reports.append(
                {
                    "page": page_index + 1,
                    "hit_count": sum(rule_counts.values()),
                    "hits": rule_counts,
                    "masked_examples": examples,
                }
            )

            if used_ocr:
                warnings.append(f"ocr_used:{page_index + 1}")
            elif is_scanned:
                warnings.append(f"scanned_or_image_page:{page_index + 1}")

        if image_input:
            warnings.append("image_input")

        if hasattr(doc, "embfile_count"):
            try:
                count = doc.embfile_count()
                if count:
                    warnings.append(f"embedded_attachments:{count}")
            except Exception:
                pass

        return {
            "kind": opened.kind,
            "pixelSize": list(opened.pixel_size) if opened.pixel_size else None,
            "pageCount": page_count,
            "hits": hits,
            "warnings": warnings,
            "pageReports": page_reports,
            "ocr": {
                "enabled": ocr_effective,
                "engine": "tesseract" if ocr_effective else None,
                "language": ocr_language if ocr_effective else None,
                "dpi": ocr_dpi if ocr_effective else None,
                "allPages": ocr_all_pages if ocr_effective else False,
                "forcedByImage": image_input,
            },
        }
    finally:
        if not doc.is_closed:
            doc.close()


def apply_selected_redactions(
    input_path: Path,
    output_path: Path,
    selected_hits: list[dict[str, Any]],
    rules: list[str] | None = None,
    keywords: list[str] | None = None,
    strip_attachments: bool = True,
    image_output: bool = False,
    pixel_size: tuple[int, int] | None = None,
) -> ResidualReport:
    opened = open_input(input_path)
    doc = opened.doc
    try:
        if doc.needs_pass:
            raise EncryptedPDFError("encrypted PDF")

        page_count = doc.page_count
        targets: dict[int, list[pymupdf.Rect]] = {}
        for hit in selected_hits:
            try:
                page_index = int(hit["page"]) - 1
            except (KeyError, TypeError, ValueError):
                continue
            if not 0 <= page_index < page_count:
                continue
            for coords in hit.get("rects", []):
                if len(coords) != 4:
                    continue
                targets.setdefault(page_index, []).append(pymupdf.Rect(*coords))

        residual = apply_redactions_and_cleanup(
            doc,
            targets,
            rules or [],
            keywords or [],
            strip_attachments=strip_attachments,
        )
        if image_output and output_path.suffix.lower() != ".pdf":
            save_image_output(doc, output_path, pixel_size or opened.pixel_size or (0, 0))
        else:
            save_document(doc, output_path)
        return residual
    finally:
        if not doc.is_closed:
            doc.close()


def build_web_report(
    original_name: str,
    output_name: str,
    analysis: dict[str, Any],
    selected_hits: list[dict[str, Any]],
    rules: list[str],
    residual: ResidualReport | None = None,
) -> dict[str, Any]:
    by_rule: dict[str, int] = {}
    examples: dict[str, list[str]] = {}
    pages_detail: dict[int, dict[str, Any]] = {}

    for hit in selected_hits:
        rule = hit["rule"]
        by_rule[rule] = by_rule.get(rule, 0) + 1
        bucket = examples.setdefault(rule, [])
        if hit["masked"] not in bucket and len(bucket) < 3:
            bucket.append(hit["masked"])

        page = int(hit["page"])
        detail = pages_detail.setdefault(
            page, {"page": page, "hit_count": 0, "hits": {}, "masked_examples": {}}
        )
        detail["hit_count"] += 1
        detail["hits"][rule] = detail["hits"].get(rule, 0) + 1
        masked_bucket = detail["masked_examples"].setdefault(rule, [])
        if hit["masked"] not in masked_bucket and len(masked_bucket) < 3:
            masked_bucket.append(hit["masked"])

    report = {
        "tool": "local-pdf-redaction",
        "version": __version__,
        "interface": "local-sidecar",
        "generated_at": _now_iso(),
        "input_file_name": original_name,
        "output_file_name": output_name,
        "pages": analysis["pageCount"],
        "input_kind": analysis.get("kind", "pdf"),
        "total_detected": len(analysis["hits"]),
        "redacted_hits": len(selected_hits),
        "selected_by_rule": by_rule,
        "masked_examples": examples,
        "pages_detail": [pages_detail[key] for key in sorted(pages_detail)],
        "warnings": analysis.get("warnings", []),
        "ocr": analysis.get("ocr", {}),
        "metadata_cleanup": (
            {"re_encoded_image": True, "exif_and_source_metadata_preserved": False}
            if analysis.get("kind") == "image"
            else {"info_dictionary_cleared": True, "xmp_metadata_cleared": True}
        ),
        "notice": "Report excludes raw matched values. Manually verify the output before distribution.",
    }
    if residual is not None:
        report["residual"] = residual_summary(residual)
    return report


class JobStore:
    """In-memory job index backed by a private temporary directory."""

    def __init__(self, root: Path | None = None) -> None:
        self._lock = threading.Lock()
        self._jobs: dict[str, dict[str, Any]] = {}
        self._root = root or Path(tempfile.mkdtemp(prefix="local-pdf-redaction-web-"))
        self._root.mkdir(parents=True, exist_ok=True)
        self._closed = False

    @property
    def root(self) -> Path:
        return self._root

    def create(self, original_name: str, content: bytes, suffix: str = ".pdf") -> tuple[str, Path]:
        job_id = uuid.uuid4().hex
        job_dir = self._root / job_id
        job_dir.mkdir(parents=True, exist_ok=True)
        input_path = job_dir / f"input{suffix}"
        input_path.write_bytes(content)
        try:
            os.chmod(input_path, 0o600)
        except OSError:
            pass
        with self._lock:
            self._jobs[job_id] = {
                "id": job_id,
                "created_at": time.time(),
                "last_used_at": time.time(),
                "original_name": original_name,
                "input_path": input_path,
                "dir": job_dir,
                "kind": "pdf",
                "pixel_size": None,
                "source_extension": suffix,
                "analysis": None,
                "pdf_path": None,
                "report_path": None,
                "rules": list(DEFAULT_RULES),
                "keywords": [],
            }
        return job_id, input_path

    def get(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is not None:
                # Keep a job alive while the user is still working on it.
                job["last_used_at"] = time.time()
            return job

    def update(self, job_id: str, **values: Any) -> None:
        with self._lock:
            if job_id in self._jobs:
                self._jobs[job_id].update(values)

    def delete(self, job_id: str) -> None:
        """Forget a job and delete its files (used when analysis fails)."""

        with self._lock:
            job = self._jobs.pop(job_id, None)
        if job:
            shutil.rmtree(job["dir"], ignore_errors=True)

    def purge_expired(self, ttl: int = JOB_TTL_SECONDS) -> int:
        cutoff = time.time() - ttl
        removed = 0
        with self._lock:
            expired = [
                key
                for key, job in self._jobs.items()
                if job.get("last_used_at", job["created_at"]) < cutoff
            ]
            for key in expired:
                job = self._jobs.pop(key)
                shutil.rmtree(job["dir"], ignore_errors=True)
                removed += 1
        return removed

    def close(self) -> None:
        """Delete every uploaded PDF. Called on exit so nothing stays on disk."""

        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._jobs.clear()
        shutil.rmtree(self._root, ignore_errors=True)


def make_handler(
    token: str,
    jobs: JobStore,
    capabilities: dict[str, Any] | None = None,
) -> type[BaseHTTPRequestHandler]:
    webapp_dir = Path(__file__).with_name("webapp")
    capabilities = capabilities if capabilities is not None else {}

    class WebHandler(BaseHTTPRequestHandler):
        server_version = f"LocalPDFRedactionWeb/{__version__}"
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt: str, *args: Any) -> None:
            # Keep desktop console quiet; errors are returned to the UI.
            return

        # ---------------------------------------------------------------- utils
        def _host_allowed(self) -> bool:
            """Reject DNS-rebinding style requests that target another host name."""

            host = (self.headers.get("Host") or "").strip().lower()
            if not host:
                return True
            port = self.server.server_address[1]
            allowed = {
                f"127.0.0.1:{port}",
                f"localhost:{port}",
                f"[::1]:{port}",
            }
            return host in allowed

        def _security_headers(self) -> None:
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Cache-Control", "no-store")

        def _authorized(self, query: dict[str, list[str]] | None = None) -> bool:
            header = self.headers.get("X-LPR-Token", "")
            query_token = ""
            if query is not None:
                query_token = (query.get("token") or [""])[0]
            # compare_digest raises TypeError on non-ASCII str; compare bytes so
            # malformed requests simply fail auth instead of dropping the socket.
            return _token_matches(header, token) or _token_matches(query_token, token)

        def _send_json(self, status: int, payload: dict[str, Any]) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self._security_headers()
            self.end_headers()
            self.wfile.write(body)

        def _send_html(self, path: Path) -> None:
            body = path.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header(
                "Content-Security-Policy",
                "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
                "img-src data:; connect-src 'self'; form-action 'none'; base-uri 'none'",
            )
            self._security_headers()
            self.end_headers()
            self.wfile.write(body)

        def _send_file(
            self, path: Path, download_name: str, content_type: str, fallback_name: str = "download.bin"
        ) -> None:
            size = path.stat().st_size
            encoded_name = quote(download_name)
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(size))
            self.send_header(
                "Content-Disposition",
                f"attachment; filename=\"{fallback_name}\"; filename*=UTF-8''{encoded_name}",
            )
            self._security_headers()
            self.end_headers()
            with path.open("rb") as handle:
                shutil.copyfileobj(handle, self.wfile, length=256 * 1024)

        # ------------------------------------------------------------------ GET
        def do_GET(self) -> None:  # noqa: N802
            if not self._host_allowed():
                self._send_json(HTTPStatus.FORBIDDEN, {"error": "非法的 Host 头"})
                return

            parsed = urlparse(self.path)
            query = parse_qs(parsed.query)

            if parsed.path == "/":
                if not self._authorized(query):
                    self._send_json(HTTPStatus.FORBIDDEN, {"error": "无效或缺失的本地访问令牌"})
                    return
                # A reload arrives right after pagehide; keep the server alive.
                self._cancel_pending_quit()
                index = webapp_dir / "index.html"
                if not index.exists():
                    self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "界面文件缺失，请重新安装"})
                    return
                self._send_html(index)
                return

            if parsed.path == "/api/info":
                if not self._authorized(query):
                    self._send_json(HTTPStatus.FORBIDDEN, {"error": "无效令牌"})
                    return
                languages = ocr_languages()
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "version": __version__,
                        "canQuit": bool(capabilities.get("allow_quit")),
                        "maxUploadBytes": MAX_UPLOAD_BYTES,
                        "ocr": {
                            "available": bool(languages),
                            "languages": languages,
                        },
                    },
                )
                return

            if parsed.path == "/api/download":
                if not self._authorized(query):
                    self._send_json(HTTPStatus.FORBIDDEN, {"error": "无效令牌"})
                    return
                job_id = (query.get("jobId") or [""])[0]
                kind = (query.get("type") or ["pdf"])[0]
                job = jobs.get(job_id)
                if not job:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "任务不存在或已清理，请重新上传"})
                    return

                if kind == "report":
                    path = job.get("report_path")
                    if not path or not Path(path).exists():
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": "报告不存在"})
                        return
                    self._send_file(
                        Path(path),
                        Path(path).name,
                        "application/json; charset=utf-8",
                        fallback_name="report.json",
                    )
                    return

                path = job.get("pdf_path")
                if not path or not Path(path).exists():
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "脱敏文件不存在"})
                    return
                output_name = Path(path).name
                guessed = mimetypes.guess_type(output_name)[0]
                content_type = guessed or IMAGE_MIME_TYPES.get(
                    Path(output_name).suffix.lower(), "application/octet-stream"
                )
                self._send_file(Path(path), output_name, content_type)
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})

        def _reject(self, status: int, message: str) -> None:
            """Refuse a request whose body is unread, then drop the connection."""

            self.close_connection = True
            self._send_json(status, {"error": message})

        # ----------------------------------------------------------------- POST
        def do_POST(self) -> None:  # noqa: N802
            if not self._host_allowed():
                self._reject(HTTPStatus.FORBIDDEN, "非法的 Host 头")
                return
            parsed = urlparse(self.path)
            query = parse_qs(parsed.query)
            if not self._authorized(query):
                self._reject(HTTPStatus.FORBIDDEN, "无效或缺失的本地访问令牌")
                return

            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = 0
            if length <= 0:
                self._reject(HTTPStatus.BAD_REQUEST, "请求为空")
                return
            if length > MAX_UPLOAD_BYTES:
                self._reject(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "文件超过 300 MB 限制")
                return

            body = self.rfile.read(length)

            try:
                jobs.purge_expired()
                if parsed.path == "/api/analyze":
                    self._handle_analyze(body)
                elif parsed.path == "/api/apply":
                    self._handle_apply(body)
                elif parsed.path == "/api/quit":
                    self._handle_quit()
                elif parsed.path == "/api/bye":
                    self._handle_bye()
                else:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
            except EncryptedPDFError:
                self._send_json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "PDF 已加密，请先解除打开密码"})
            except OCRError as exc:
                self._send_json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": f"OCR 失败：{exc}"})
            except (PDFRedactorError, ValueError) as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            except Exception as exc:  # pragma: no cover - defensive local API boundary
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": f"本地处理失败：{exc}"})

        def _handle_analyze(self, body: bytes) -> None:
            content_type = self.headers.get("Content-Type", "")
            if "multipart/form-data" not in content_type:
                raise ValueError("请使用 multipart/form-data 上传文件")

            fields, files = parse_multipart(body, content_type)
            upload = files.get("file")
            if not upload or not upload.get("content"):
                raise ValueError("未收到文件")

            content = upload["content"]
            if len(content) > MAX_UPLOAD_BYTES:
                raise ValueError("文件超过 300 MB 限制")

            original_name = upload["filename"] or "document"
            kind = detect_upload_kind(original_name, content)
            if kind is None:
                raise ValueError(
                    "仅支持 PDF 或常见图片（PNG/JPG/WebP/BMP/TIFF）；"
                    "请确认文件没有损坏或改传 PDF。"
                )
            suffix = input_suffix(original_name, kind)

            rules = _rules_from_fields(fields)
            keyword_field = fields.get("keywords") or [""]
            keywords = _split_keywords(keyword_field[0])
            if not rules and not keywords:
                raise ValueError("请至少选择一个识别规则或填写关键词")
            ocr = _as_bool((fields.get("ocr") or ["false"])[0])
            ocr_all_pages = _as_bool((fields.get("ocrAllPages") or ["false"])[0])
            ocr_language = (fields.get("ocrLang") or ["eng"])[0] or "eng"
            try:
                ocr_dpi = int((fields.get("ocrDpi") or ["300"])[0] or "300")
            except ValueError:
                ocr_dpi = 300
            if not 72 <= ocr_dpi <= 600:
                raise ValueError("OCR DPI 需在 72 到 600 之间")

            job_id, input_path = jobs.create(original_name, content, suffix=suffix)
            try:
                analysis = analyze_pdf_bytes(
                    input_path,
                    rules,
                    keywords,
                    ocr=ocr,
                    ocr_language=ocr_language,
                    ocr_dpi=ocr_dpi,
                    ocr_all_pages=ocr_all_pages,
                    image_input=(kind == "image"),
                )
            except Exception:
                # Never keep a copy of a file we could not analyze.
                jobs.delete(job_id)
                raise

            jobs.update(
                job_id,
                analysis=analysis,
                rules=rules,
                keywords=keywords,
                kind=kind,
                pixel_size=tuple(analysis["pixelSize"]) if analysis.get("pixelSize") else None,
                source_extension=suffix,
            )
            self._send_json(
                HTTPStatus.OK,
                {
                    "jobId": job_id,
                    "fileName": original_name,
                    **analysis,
                },
            )

        def _handle_apply(self, body: bytes) -> None:
            try:
                payload = json.loads(body.decode("utf-8") or "{}")
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise ValueError("请求格式不是有效的 JSON") from exc
            if not isinstance(payload, dict):
                raise ValueError("请求格式不正确")

            job_id = payload.get("jobId", "")
            selected_ids = payload.get("selectedIds", [])
            if not isinstance(job_id, str) or not job_id:
                raise ValueError("缺少 jobId")
            if not isinstance(selected_ids, list):
                raise ValueError("selectedIds 必须是数组")

            selected_set = {item for item in selected_ids if isinstance(item, str)}
            job = jobs.get(job_id)
            if not job or not job.get("analysis"):
                raise ValueError("识别任务不存在或已过期，请重新上传")

            analysis = job["analysis"]
            selected_hits = [hit for hit in analysis["hits"] if hit["id"] in selected_set]

            original_stem = _safe_stem(job.get("original_name", "document"))
            is_image_job = job.get("kind") == "image"
            if is_image_job:
                output_ext = image_output_extension(job.get("source_extension"))
                output_name = f"{original_stem}.redacted{output_ext}"
            else:
                output_name = f"{original_stem}.redacted.pdf"
            report_name = f"{original_stem}.redaction-report.json"
            output_path = job["dir"] / output_name
            report_path = job["dir"] / report_name

            residual = apply_selected_redactions(
                job["input_path"],
                output_path,
                selected_hits,
                job.get("rules") or list(DEFAULT_RULES),
                job.get("keywords") or [],
                image_output=is_image_job,
                pixel_size=job.get("pixel_size"),
            )
            report = build_web_report(
                job.get("original_name", "document.pdf"),
                output_name,
                analysis,
                selected_hits,
                job.get("rules") or list(DEFAULT_RULES),
                residual=residual,
            )
            report_path.write_text(
                json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
            jobs.update(job_id, pdf_path=output_path, report_path=report_path)

            query = urlencode_token(job_id, token)
            self._send_json(
                HTTPStatus.OK,
                {
                    "jobId": job_id,
                    "redactedHits": len(selected_hits),
                    "downloadUrl": f"/api/download?{query}&type=pdf",
                    "reportUrl": f"/api/download?{query}&type=report",
                    "report": report,
                    "residual": residual_summary(residual),
                },
            )

        def _cancel_pending_quit(self) -> None:
            timer = getattr(self.server, "pending_quit", None)
            if timer is not None:
                timer.cancel()
                self.server.pending_quit = None  # type: ignore[attr-defined]

        def _handle_bye(self) -> None:
            """Browser fallback: the page was closed, quit after a short grace.

            A reload sends GET / immediately afterwards and cancels this timer.
            """
            if not capabilities.get("allow_quit"):
                self._send_json(HTTPStatus.OK, {"status": "ignored"})
                return
            event = getattr(self.server, "quit_event", None)
            if event is None:
                self._send_json(HTTPStatus.OK, {"status": "ignored"})
                return
            self._cancel_pending_quit()
            grace = float(capabilities.get("page_close_grace", 2.0))
            timer = threading.Timer(grace, event.set)
            timer.daemon = True
            self.server.pending_quit = timer  # type: ignore[attr-defined]
            timer.start()
            self._send_json(HTTPStatus.OK, {"status": "quit-pending"})

        def _handle_quit(self) -> None:
            if not capabilities.get("allow_quit"):
                self._send_json(HTTPStatus.FORBIDDEN, {"error": "当前模式不支持从界面退出"})
                return
            self._send_json(HTTPStatus.OK, {"status": "quitting"})
            event = getattr(self.server, "quit_event", None)
            if event is not None:
                event.set()
            threading.Thread(target=self.server.shutdown, daemon=True).start()

    return WebHandler


def urlencode_token(job_id: str, token: str) -> str:
    return urlencode({"jobId": job_id, "token": token})


class SidecarHTTPServer(ThreadingHTTPServer):
    """Threading server that stops background cleanup on close."""

    daemon_threads = True

    def server_close(self) -> None:
        stop = getattr(self, "_cleanup_stop", None)
        if stop is not None:
            stop.set()
        pending = getattr(self, "pending_quit", None)
        if pending is not None:
            pending.cancel()
        super().server_close()


def find_available_port(start: int = 8765, attempts: int = 20) -> int:
    import socket

    for port in range(start, start + attempts):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    return 0


def start_server(
    port: int = 0,
    open_browser: bool = True,
    capabilities: dict[str, Any] | None = None,
) -> tuple[ThreadingHTTPServer, str, str]:
    jobs = JobStore()
    atexit.register(jobs.close)
    token = secrets.token_urlsafe(24)
    capabilities = capabilities if capabilities is not None else {}
    handler = make_handler(token, jobs, capabilities)
    if port == 0:
        port = find_available_port()
    try:
        httpd = SidecarHTTPServer(("127.0.0.1", port), handler)
    except OSError:
        if port == 0:
            raise
        # Fall back to a free port instead of failing with a raw traceback.
        httpd = SidecarHTTPServer(("127.0.0.1", find_available_port()), handler)

    actual_port = httpd.server_address[1]
    cleanup_stop = threading.Event()
    httpd._cleanup_stop = cleanup_stop  # type: ignore[attr-defined]

    def _cleanup_loop() -> None:
        while not cleanup_stop.wait(60):
            try:
                jobs.purge_expired()
            except Exception:
                pass

    threading.Thread(target=_cleanup_loop, name="lpr-job-cleanup", daemon=True).start()
    url = f"http://127.0.0.1:{actual_port}/?token={token}"
    httpd.quit_event = threading.Event()  # type: ignore[attr-defined]
    httpd.job_store = jobs  # type: ignore[attr-defined]

    thread = threading.Thread(target=httpd.serve_forever, name="lpr-sidecar", daemon=True)
    thread.start()

    if open_browser:
        webbrowser.open(url)
    return httpd, token, url


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Local PDF Redaction desktop Sidecar")
    parser.add_argument("--port", type=int, default=0, help="监听端口；默认自动选择")
    parser.add_argument("--no-browser", action="store_true", help="不自动打开浏览器")
    args = parser.parse_args(argv)

    httpd, _, url = start_server(args.port, open_browser=not args.no_browser)
    print("Local PDF Redaction 本地服务已启动")
    print(f"访问地址：{url}")
    print("按 Ctrl+C 退出。")
    try:
        while True:
            threading.Event().wait(3600)
    except KeyboardInterrupt:
        print("\n正在关闭本地服务…")
        httpd.shutdown()
        httpd.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())