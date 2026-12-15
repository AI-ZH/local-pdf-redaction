"""Desktop entry point for Local PDF Redaction.

Starts the loopback Sidecar in a daemon thread and opens a native window when
pywebview is available. Falls back to the system browser otherwise, and keeps a
working "quit" path in both modes so the packaged app can always be closed.
"""

from __future__ import annotations

import sys
import threading
import webbrowser

from local_pdf_redaction.web import start_server


def _run_browser(url: str, httpd) -> None:
    webbrowser.open(f"{url}&mode=browser")
    # Block until the UI asks the server to stop, so the process does not linger
    # invisibly after the user closes the tab.
    httpd.quit_event.wait()


def main() -> int:
    try:
        import webview  # type: ignore
    except Exception:
        webview = None  # type: ignore[assignment]

    capabilities = {"allow_quit": True}
    httpd, _token, url = start_server(port=0, open_browser=False, capabilities=capabilities)
    httpd.quit_event = threading.Event()  # type: ignore[attr-defined]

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