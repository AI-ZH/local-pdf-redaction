"""Desktop entry point for Local PDF Redaction.

Starts the loopback Sidecar in a daemon thread and opens a native window when
pywebview is available. Falls back to the system browser otherwise, and keeps a
working "quit" path in both modes so the packaged app can always be closed.
"""

from __future__ import annotations

import json
import os
import secrets
import shutil
import sys
import threading
import urllib.request
import webbrowser
from pathlib import Path
from typing import Any

from local_pdf_redaction import __version__
from local_pdf_redaction.web import start_server

SMOKE_LOG = "smoke.txt"

_FILE_FILTERS = {
    ".png": "PNG 图片 (*.png)",
    ".jpg": "JPEG 图片 (*.jpg)",
    ".jpeg": "JPEG 图片 (*.jpg)",
    ".pdf": "PDF 文件 (*.pdf)",
    ".json": "JSON 报告 (*.json)",
}


class DesktopApi:
    """Exposed to the web UI via ``window.pywebview.api``.

    The embedded webview does not reliably handle ``<a download>`` clicks, so
    saving goes through a native Save dialog and a server-side job file copy.
    """

    def __init__(self, httpd: Any, token: str) -> None:
        self._httpd = httpd
        self._token = token

    def save_output(self, job_id: str, kind: str = "file", token: str = "") -> dict[str, Any]:
        if not token or not secrets.compare_digest(str(token), self._token):
            return {"ok": False, "error": "访问令牌无效"}

        jobs = getattr(self._httpd, "job_store", None)
        job = jobs.get(job_id) if jobs is not None else None
        if not job:
            return {"ok": False, "error": "任务不存在或临时文件已清理，请重新生成"}

        if kind == "report":
            source = job.get("report_path")
        else:
            source = job.get("pdf_path")
        if not source or not Path(source).is_file():
            return {"ok": False, "error": "可下载文件尚未生成"}

        source = Path(source)
        try:
            import webview  # type: ignore

            window = webview.active_window()
            if window is None and webview.windows:
                window = webview.windows[0]
            if window is None:
                return {"ok": False, "error": "原生窗口不可用"}

            suffix = source.suffix.lower()
            file_types = (
                _FILE_FILTERS.get(suffix, "所有文件 (*.*)"),
                "所有文件 (*.*)",
            )
            chosen = window.create_file_dialog(
                webview.SAVE_DIALOG,
                save_filename=source.name,
                file_types=file_types,
            )
        except Exception as exc:  # noqa: BLE001 - surface to the UI instead of crashing
            return {"ok": False, "error": f"打开保存对话框失败：{exc}"}

        # SAVE_DIALOG returns a path string on most backends, a tuple on others.
        if not chosen:
            return {"ok": False, "canceled": True}
        destination = chosen[0] if isinstance(chosen, (tuple, list)) else chosen
        if not destination:
            return {"ok": False, "canceled": True}

        destination = Path(destination)
        try:
            shutil.copyfile(source, destination)
        except OSError as exc:
            return {"ok": False, "error": f"写入目标文件失败：{exc}"}

        return {"ok": True, "path": str(destination)}


def _configure_bundled_ocr() -> str | None:
    """Point Tesseract at the language data shipped inside the packaged app."""
    existing = os.environ.get("TESSDATA_PREFIX")
    if existing:
        return existing
    candidates: list[Path] = []
    bundle = getattr(sys, "_MEIPASS", None)
    if bundle:
        candidates.append(Path(bundle) / "tessdata")
    candidates.append(Path(__file__).resolve().parent / "packaging" / "tessdata")
    for candidate in candidates:
        if (candidate / "eng.traineddata").is_file():
            os.environ["TESSDATA_PREFIX"] = str(candidate)
            return str(candidate)
    return None


def _run_browser(url: str, httpd) -> None:
    webbrowser.open(f"{url}&mode=browser")
    # Block until the UI asks the server to stop, so the process does not linger
    # invisibly after the user closes the tab.
    httpd.quit_event.wait()


def _ocr_probe() -> str | None:
    """OCR a generated image-only page and return an error string on mismatch."""
    import pymupdf

    from local_pdf_redaction.redactor import _ocr_text_and_word_spans

    source = pymupdf.open()
    scanned = pymupdf.open()
    try:
        page = source.new_page(width=420, height=120)
        page.insert_text((24, 70), "Email: alice@example.com", fontsize=18)
        pixmap = page.get_pixmap(dpi=150)
        target = scanned.new_page(width=420, height=120)
        target.insert_image(target.rect, pixmap=pixmap)
        text, _spans = _ocr_text_and_word_spans(target, "eng", 200)
    except Exception as exc:  # noqa: BLE001 - report any OCR failure verbatim
        return f"OCR probe failed: {exc}"
    finally:
        scanned.close()
        source.close()
    if "alice@example.com" not in text.replace(" ", ""):
        return f"OCR probe mismatch: {text!r}"
    return None


def _smoke_test(url: str, token: str) -> int:
    """Verify the packaged app really boots: probe the Sidecar from inside."""
    base = url.split("?", 1)[0]
    problems: list[str] = []
    info: dict = {}
    try:
        request = urllib.request.Request(
            f"{base}api/info", headers={"X-LPR-Token": token}
        )
        with urllib.request.urlopen(request, timeout=15) as response:
            info = json.loads(response.read().decode("utf-8"))
    except Exception as exc:  # noqa: BLE001 - surface any startup failure as a string
        problems.append(f"request failed: {exc}")

    if info and info.get("version") != __version__:
        problems.append(f"version mismatch: {info.get('version')} != {__version__}")
    if info and not info.get("canQuit"):
        problems.append("quit capability missing")
    ocr = info.get("ocr") or {}
    if getattr(sys, "frozen", False) and not ocr.get("available"):
        problems.append("bundled OCR language data missing")
    elif ocr.get("available"):
        probe_error = _ocr_probe()
        if probe_error:
            problems.append(probe_error)

    result = {
        "ok": not problems,
        "version": __version__,
        "info": info,
        "problems": problems,
    }
    payload = json.dumps(result, ensure_ascii=False, indent=2)
    try:
        Path(SMOKE_LOG).write_text(payload, encoding="utf-8")
    except OSError:
        pass
    stream = sys.stdout or sys.stderr
    if stream is not None:
        print(payload, file=stream)
    return 0 if not problems else 1


def main() -> int:
    _configure_bundled_ocr()
    try:
        import webview  # type: ignore
    except Exception:
        webview = None  # type: ignore[assignment]

    capabilities = {"allow_quit": True}
    httpd, token, url = start_server(port=0, open_browser=False, capabilities=capabilities)
    httpd.quit_event = threading.Event()  # type: ignore[attr-defined]

    if "--smoke-test" in sys.argv:
        try:
            return _smoke_test(url, token)
        finally:
            try:
                httpd.shutdown()
                httpd.server_close()
            except Exception:
                pass

    try:
        if webview is not None:
            try:
                desktop_api = DesktopApi(httpd, token)
                webview.create_window(
                    "Local PDF Redaction",
                    f"{url}&mode=webview",
                    width=1440,
                    height=960,
                    min_size=(980, 700),
                    js_api=desktop_api,
                )
                webview.start()
                return 0
            except Exception as exc:  # missing WebView2 runtime or driver issue
                if sys.stderr:
                    print(f"Native window unavailable, fallback to browser: {exc}", file=sys.stderr)
                _run_browser(url, httpd)
                return 0
        _run_browser(url, httpd)
        return 0
    except KeyboardInterrupt:
        return 0
    finally:
        try:
            httpd.shutdown()
            httpd.server_close()
        except Exception:
            pass


if __name__ == "__main__":
    raise SystemExit(main())