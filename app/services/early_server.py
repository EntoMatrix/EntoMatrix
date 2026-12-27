"""Serves the start screen on the app's port while the app itself is still loading.

The start-up splash is a local file, and changing from it to a page of the app stops its rain
for a moment, as long as the browser needs to draw the new page. With this small server the
change happens right after the window opens instead of in the middle of the rain: the start
page is there at once, waits for the app and puts it under its rain without another change
(app/ui/boot_screen.py). `run.py` starts it and stops it just before the real server.

Standard library only: it has to be up before anything heavy is imported.
"""
from __future__ import annotations

import http.client
import logging
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

_log = logging.getLogger(__name__)
_STATIC = Path(__file__).resolve().parents[1] / "static"
_IMAGES = ("beetle_white.png", "collection_icon_green_rim.png")   # what splash and start page load
_NAME = "collection-starting"


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    # On Windows this option would let two servers share the port.
    allow_reuse_address = os.name != "nt"
    # When the splash was told that somebody answers, until it has fetched the start page.
    splash_coming: float | None = None
    patience = 2.0              # so many seconds `stop` waits for that


def start(port: int, start_path: str, page: str) -> _Server | None:
    """Serve *page* at *start_path*. Everything else is "503, not yet". None (logged) when the
    port is not free: the splash then waits for the app itself, as it can without this."""
    body = page.encode("utf-8")

    class Handler(BaseHTTPRequestHandler):
        def version_string(self) -> str:
            return _NAME

        def log_message(self, *args) -> None:
            pass

        def do_GET(self) -> None:
            path = self.path.split("?")[0]
            if path == start_path:
                self._answer(200, "text/html; charset=utf-8", body)
                self.server.splash_coming = None
            elif path.startswith("/static/") and path[8:] in _IMAGES:
                if "?" in self.path:             # the splash's probe (boot_screen.py)
                    self.server.splash_coming = time.monotonic()
                self._answer(200, "image/png", (_STATIC / path[8:]).read_bytes())
            else:
                self._answer(503, "text/plain; charset=utf-8", b"The app is starting.")

        def _answer(self, status: int, kind: str, content: bytes) -> None:
            try:
                self.send_response(status)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(content)))
                self.send_header("Cache-Control", "no-store")
                if status == 503:
                    self.send_header("Refresh", "1")     # opened by hand: tries again
                self.end_headers()
                self.wfile.write(content)
            except ConnectionError:
                pass                                     # the window was closed meanwhile

    try:
        server = _Server(("127.0.0.1", port), Handler)
    except OSError as exc:
        _log.warning("Start screen not served early (%s).", exc)
        return None
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02},
                     daemon=True).start()
    return server


def expect(server: _Server, seconds: float = 20) -> None:
    """The browser is being opened at the start page itself, not at the splash. It asks once, and
    an app that is just changing places with this server would be a page of the browser saying
    "cannot connect": `stop` waits until the page was fetched, `seconds` at most."""
    server.patience, server.splash_coming = seconds, time.monotonic()


def stop(server: _Server | None) -> None:
    """Free the port for the app. A splash that has just been answered is on its way to the
    start page and does not ask twice, so it gets that page first (2 s at most)."""
    if server is not None:
        while (coming := server.splash_coming) is not None and time.monotonic() - coming < server.patience:
            time.sleep(0.01)
        server.shutdown()
        server.server_close()


def app_is_serving(port: int) -> bool:
    """Does the app answer on *port*? Not this module's server: that only says it is starting."""
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
    try:
        connection.request("GET", "/static/" + _IMAGES[0])
        return connection.getresponse().getheader("Server") != _NAME
    except ConnectionRefusedError:
        return False
    except (OSError, http.client.HTTPException):
        # Something holds the port but does not answer properly. A server going down looks
        # like this for a moment, so ask again whether anybody still listens.
        import socket
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(0.5)
            return s.connect_ex(("127.0.0.1", port)) == 0
    finally:
        connection.close()
