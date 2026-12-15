"""Desktop entry point for Local PDF Redaction.

Starts the loopback Sidecar in a daemon thread and opens a native window when
pywebview is available. Falls back to the system browser otherwise.
"""

from __future__ import annotations

import sys
import threading
import webbrowser

from local_pdf_redaction.web import start_server


def main() -> int:
    httpd, _token, url = start_server(port=0, open_browser=False)
    server_thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    server_thread.start()

    try:
        import webview  # type: ignore

        window = webview.create_window(
            "Local PDF Redaction",
            url,
            width=1440,
            height=960,
            min_size=(980, 700),
        )
        webview.start()
    except Exception:
        # Typical fallback when WebView2 or desktop dependencies are unavailable.
        webbrowser.open(url)
        try:
            while True:
                threading.Event().wait(3600)
        except KeyboardInterrupt:
            pass
    finally:
        try:
            httpd.shutdown()
            httpd.server_close()
        except Exception:
            pass

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
