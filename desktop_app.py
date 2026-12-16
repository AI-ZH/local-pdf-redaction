"""Desktop entry point for Local PDF Redaction.

Starts the loopback Sidecar in a daemon thread and opens a native window when
pywebview is available. Falls back to the system browser otherwise, and keeps a
working "quit" path in both modes so the packaged app can always be closed.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import urllib.request
import webbrowser
from pathlib import Path

from local_pdf_redaction import __version__
from local_pdf_redaction.web import start_server

SMOKE_LOG = "smoke.txt"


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
                webview.create_window(
                    "Local PDF Redaction",
                    f"{url}&mode=webview",
                    width=1440,
                    height=960,
                    min_size=(980, 700),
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