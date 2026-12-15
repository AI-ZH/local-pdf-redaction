"""Local-only Sidecar web service for browser-based PDF redaction.

The server binds to loopback by default and reuses the Python redaction core.
It is intentionally dependency-free beyond PyMuPDF so it can be packaged with
PyInstaller and launched as a desktop application.
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import os
import re
import secrets
import shutil
import tempfile
import threading
import uuid
import webbrowser
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, urlparse

import pymupdf

from . import __version__
from .patterns import ALL_RULES, DEFAULT_RULES, detect_matches, mask_value
from .redactor import (
    EncryptedPDFError,
    OCRError,
    PDFRedactorError,
    _apply_true_redactions,
    _ocr_text_and_word_spans,
    _page_text_and_word_spans,
    _rects_for_span,
    _scrub_metadata,
)

MAX_UPLOAD_BYTES = 300 * 1024 * 1024
JOB_TTL_SECONDS = 60 * 60


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _safe_stem(filename: str) -> str:
    stem = Path(filename or "document").stem
    stem = re.sub(r"[^\w\-. ()\[\]]+", "_", stem, flags=re.UNICODE).strip(" ._")
    return stem or "document"


def _parse_content_disposition(value: str) -> tuple[str | None, str | None]:
    name_match = re.search(r'name="([^"]*)"', value)
    filename_match = re.search(r'filename\*?=(?:UTF-8\'\')?"?([^";]+)"?', value, re.I)
    name = name_match.group(1) if name_match else None
    filename = filename_match.group(1) if filename_match else None
    if filename:
        try:
            from urllib.parse import unquote

            filename = unquote(filename)
        except Exception:
            pass
    return name, filename


def parse_multipart(body: bytes, content_type: str) -> tuple[dict[str, list[str]], dict[str, Any]]:
    """Parse a small-to-medium multipart/form-data request without cgi module."""
    boundary_match = re.search(r"boundary=(?:\"([^\"]+)\"|([^;]+))", content_type)
    if not boundary_match:
        raise ValueError("缺少 multipart boundary")

    boundary = (boundary_match.group(1) or boundary_match.group(2)).strip().encode()
    delimiter = b"--" + boundary
    fields: dict[str, list[str]] = {}
    files: dict[str, Any] = {}

    for raw_part in body.split(delimiter):
        if not raw_part or raw_part in (b"--", b"--\r\n", b"\r\n"):
            continue
        if raw_part.startswith(b"\r\n"):
            raw_part = raw_part[2:]
        if raw_part.endswith(b"\r\n"):
            raw_part = raw_part[:-2]
        if b"\r\n\r\n" not in raw_part:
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
    requested = fields.get("rules", [])
    if not requested:
        return list(DEFAULT_RULES)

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


def analyze_pdf_bytes(
    input_path: Path,
    rules: list[str],
    keywords: list[str],
    ocr: bool,
    ocr_language: str,
    ocr_dpi: int,
    ocr_all_pages: bool,
) -> dict[str, Any]:
    try:
        doc = pymupdf.open(input_path)
    except Exception as exc:
        raise PDFRedactorError(f"无法打开 PDF：{exc}") from exc

    hits: list[dict[str, Any]] = []
    page_reports: list[dict[str, Any]] = []
    warnings: list[str] = []

    try:
        if doc.needs_pass:
            raise EncryptedPDFError("encrypted PDF")

        page_count = doc.page_count
        for page_index, page in enumerate(doc):
            native_text, native_spans = _page_text_and_word_spans(page)
            is_scanned = len(native_text.strip()) < 20 and bool(page.get_images(full=True))
            used_ocr = False

            if ocr and (ocr_all_pages or is_scanned):
                text, spans = _ocr_text_and_word_spans(page, ocr_language, ocr_dpi)
                used_ocr = True
            else:
                text, spans = native_text, native_spans

            matches = detect_matches(text, rules, keywords)
            rule_counts: dict[str, int] = {}
            examples: dict[str, list[str]] = {}

            for match_index, match in enumerate(matches):
                rects = _rects_for_span(spans, match.start, match.end)
                if not rects:
                    continue

                masked = mask_value(match.rule, match.value)
                rule_counts[match.rule] = rule_counts.get(match.rule, 0) + 1
                bucket = examples.setdefault(match.rule, [])
                if masked not in bucket and len(bucket) < 3:
                    bucket.append(masked)

                hits.append(
                    {
                        "id": f"p{page_index + 1}-{match_index}-{match.rule}-{uuid.uuid4().hex[:8]}",
                        "page": page_index + 1,
                        "rule": match.rule,
                        "masked": masked,
                        "rects": [[r.x0, r.y0, r.x1, r.y1] for r in rects],
                    }
                )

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

        if hasattr(doc, "embfile_count"):
            try:
                count = doc.embfile_count()
                if count:
                    warnings.append(f"embedded_attachments:{count}")
            except Exception:
                pass

        return {
            "pageCount": page_count,
            "hits": hits,
            "warnings": warnings,
            "pageReports": page_reports,
            "ocr": {
                "enabled": ocr,
                "engine": "tesseract" if ocr else None,
                "language": ocr_language if ocr else None,
                "dpi": ocr_dpi if ocr else None,
                "allPages": ocr_all_pages if ocr else False,
            },
        }
    finally:
        doc.close()


def apply_selected_redactions(
    input_path: Path,
    output_path: Path,
    selected_hits: list[dict[str, Any]],
) -> None:
    doc = pymupdf.open(input_path)
    temporary_name: str | None = None
    try:
        if doc.needs_pass:
            raise EncryptedPDFError("encrypted PDF")

        targets: dict[int, list[pymupdf.Rect]] = {}
        for hit in selected_hits:
            page_index = int(hit["page"]) - 1
            for coords in hit.get("rects", []):
                if len(coords) != 4:
                    continue
                targets.setdefault(page_index, []).append(pymupdf.Rect(*coords))

        _apply_true_redactions(doc, targets)
        _scrub_metadata(doc)

        output_path.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary_name = tempfile.mkstemp(
            prefix=".lpr-web-", suffix=".pdf", dir=str(output_path.parent)
        )
        os.close(fd)
        doc.save(temporary_name, garbage=4, deflate=True, clean=True)
        doc.close()
        os.replace(temporary_name, output_path)
        temporary_name = None
    finally:
        if not doc.is_closed:
            doc.close()
        if temporary_name and os.path.exists(temporary_name):
            try:
                os.unlink(temporary_name)
            except OSError:
                pass


def build_web_report(
    original_name: str,
    output_name: str,
    analysis: dict[str, Any],
    selected_hits: list[dict[str, Any]],
    rules: list[str],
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

    return {
        "tool": "local-pdf-redaction",
        "version": __version__,
        "interface": "local-sidecar",
        "generated_at": _now_iso(),
        "input_file_name": original_name,
        "output_file_name": output_name,
        "pages": analysis["pageCount"],
        "total_detected": len(analysis["hits"]),
        "redacted_hits": len(selected_hits),
        "selected_by_rule": by_rule,
        "masked_examples": examples,
        "pages_detail": [pages_detail[key] for key in sorted(pages_detail)],
        "warnings": analysis.get("warnings", []),
        "ocr": analysis.get("ocr", {}),
        "metadata_cleanup": {"info_dictionary_cleared": True, "xmp_metadata_cleared": True},
        "notice": "Report excludes raw matched values. Manually verify the output before distribution.",
    }


class JobStore:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._jobs: dict[str, dict[str, Any]] = {}
        self._root = Path(tempfile.mkdtemp(prefix="local-pdf-redaction-web-"))

    def create(self, original_name: str, content: bytes) -> tuple[str, Path]:
        job_id = uuid.uuid4().hex
        job_dir = self._root / job_id
        job_dir.mkdir(parents=True, exist_ok=True)
        input_path = job_dir / "input.pdf"
        input_path.write_bytes(content)
        with self._lock:
            self._jobs[job_id] = {
                "id": job_id,
                "created_at": _now_iso(),
                "original_name": original_name,
                "input_path": input_path,
                "dir": job_dir,
                "analysis": None,
                "pdf_path": None,
                "report_path": None,
            }
        return job_id, input_path

    def get(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            return self._jobs.get(job_id)

    def update(self, job_id: str, **values: Any) -> None:
        with self._lock:
            if job_id in self._jobs:
                self._jobs[job_id].update(values)

    def cleanup(self) -> None:
        shutil.rmtree(self._root, ignore_errors=True)


def make_handler(token: str, jobs: JobStore) -> type[BaseHTTPRequestHandler]:
    webapp_dir = Path(__file__).with_name("webapp")

    class WebHandler(BaseHTTPRequestHandler):
        server_version = "LocalPDFRedactionWeb/0.1"

        def log_message(self, fmt: str, *args: Any) -> None:
            # Keep desktop console quiet; errors are returned to the UI.
            return

        def _authorized(self, query: dict[str, list[str]] | None = None) -> bool:
            header = self.headers.get("X-LPR-Token", "")
            query_token = ""
            if query is not None:
                query_token = (query.get("token") or [""])[0]
            return secrets.compare_digest(header, token) or secrets.compare_digest(query_token, token)

        def _send_json(self, status: int, payload: dict[str, Any]) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _send_file(self, path: Path, download_name: str, content_type: str) -> None:
            data = path.read_bytes()
            encoded_name = quote(download_name)
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header(
                "Content-Disposition",
                f"attachment; filename=\"redacted.pdf\"; filename*=UTF-8''{encoded_name}",
            )
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            query = parse_qs(parsed.query)

            if parsed.path == "/":
                if not self._authorized(query):
                    self._send_json(HTTPStatus.FORBIDDEN, {"error": "无效或缺失的本地访问令牌"})
                    return
                index = webapp_dir / "index.html"
                body = index.read_bytes()
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
                return

            if parsed.path == "/api/download":
                if not self._authorized(query):
                    self._send_json(HTTPStatus.FORBIDDEN, {"error": "无效令牌"})
                    return
                job_id = (query.get("jobId") or [""])[0]
                kind = (query.get("type") or ["pdf"])[0]
                job = jobs.get(job_id)
                if not job:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "任务不存在或已清理"})
                    return

                if kind == "report":
                    path = job.get("report_path")
                    if not path or not Path(path).exists():
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": "报告不存在"})
                        return
                    self._send_file(Path(path), Path(path).name, "application/json; charset=utf-8")
                    return

                path = job.get("pdf_path")
                if not path or not Path(path).exists():
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "脱敏文件不存在"})
                    return
                output_name = Path(path).name
                self._send_file(Path(path), output_name, mimetypes.guess_type(output_name)[0] or "application/pdf")
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})

        def do_POST(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            if not self._authorized():
                self._send_json(HTTPStatus.FORBIDDEN, {"error": "无效或缺失的本地访问令牌"})
                return

            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                length = 0
            if length <= 0:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "请求为空"})
                return
            if length > MAX_UPLOAD_BYTES:
                self._send_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": "文件超过 300 MB 限制"})
                return

            body = self.rfile.read(length)

            try:
                if parsed.path == "/api/analyze":
                    self._handle_analyze(body)
                elif parsed.path == "/api/apply":
                    self._handle_apply(body)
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
                raise ValueError("未收到 PDF 文件")

            original_name = upload["filename"] or "document.pdf"
            if not original_name.lower().endswith(".pdf") and upload.get("content_type") != "application/pdf":
                raise ValueError("仅支持 PDF 文件")

            rules = _rules_from_fields(fields)
            keywords_raw = (fields.get("keywords", [""])[0] or "")
            keywords = [item.strip() for item in re.split(r"[,\n;，；]", keywords_raw) if item.strip()]
            ocr = (fields.get("ocr", ["false"])[0] or "false").lower() in {"1", "true", "yes", "on"}
            ocr_all_pages = (fields.get("ocrAllPages", ["false"])[0] or "false").lower() in {"1", "true", "yes", "on"}
            ocr_language = fields.get("ocrLang", ["eng"])[0] or "eng"
            try:
                ocr_dpi = int(fields.get("ocrDpi", ["300"])[0] or "300")
            except ValueError:
                ocr_dpi = 300

            job_id, input_path = jobs.create(original_name, upload["content"])
            analysis = analyze_pdf_bytes(
                input_path,
                rules,
                keywords,
                ocr=ocr,
                ocr_language=ocr_language,
                ocr_dpi=ocr_dpi,
                ocr_all_pages=ocr_all_pages,
            )
            jobs.update(job_id, analysis=analysis, rules=rules, keywords=keywords)
            self._send_json(
                HTTPStatus.OK,
                {
                    "jobId": job_id,
                    "fileName": original_name,
                    **analysis,
                },
            )

        def _handle_apply(self, body: bytes) -> None:
            payload = json.loads(body.decode("utf-8") or "{}")
            job_id = payload.get("jobId", "")
            selected_ids = set(payload.get("selectedIds", []))
            job = jobs.get(job_id)
            if not job or not job.get("analysis"):
                raise ValueError("识别任务不存在或已过期，请重新上传")

            analysis = job["analysis"]
            all_hits = analysis["hits"]
            selected_hits = [hit for hit in all_hits if hit["id"] in selected_ids]

            original_stem = _safe_stem(job.get("original_name", "document.pdf"))
            output_name = f"{original_stem}.redacted.pdf"
            report_name = f"{original_stem}.redaction-report.json"
            output_path = job["dir"] / output_name
            report_path = job["dir"] / report_name

            apply_selected_redactions(job["input_path"], output_path, selected_hits)
            report = build_web_report(
                job.get("original_name", "document.pdf"),
                output_name,
                analysis,
                selected_hits,
                job.get("rules", list(DEFAULT_RULES)),
            )
            report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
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
                },
            )

    return WebHandler


def urlencode_token(job_id: str, token: str) -> str:
    from urllib.parse import urlencode

    return urlencode({"jobId": job_id, "token": token})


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


def start_server(port: int = 0, open_browser: bool = True) -> tuple[ThreadingHTTPServer, str, str]:
    jobs = JobStore()
    token = secrets.token_urlsafe(24)
    handler = make_handler(token, jobs)
    if port == 0:
        port = find_available_port()
    httpd = ThreadingHTTPServer(("127.0.0.1", port), handler)
    actual_port = httpd.server_address[1]
    url = f"http://127.0.0.1:{actual_port}/?token={token}"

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
