"""The small server that shows the start screen until the app takes over its port."""
import http.client
import socket
import subprocess
import sys
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread

import pytest

from app.services import early_server

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture
def port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _get(port, path):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    c.request("GET", path)
    answer = c.getresponse()
    return answer.status, answer.read()


def test_shows_the_start_page_and_says_not_yet(port):
    server = early_server.start(port, "/start", "Entering … ü")
    try:
        assert _get(port, "/start?x=1") == (200, "Entering … ü".encode())
        assert _get(port, "/static/beetle_white.png")[0] == 200
        for path in ("/", "/?raining=1", "/static/../../data/config.json", "/static/dwc_terms.json"):
            assert _get(port, path)[0] == 503
        assert not early_server.app_is_serving(port)           # it is not the app
    finally:
        early_server.stop(server)


def test_the_port_is_free_for_the_app_at_once(port):
    server = early_server.start(port, "/start", "x")
    _get(port, "/start")
    early_server.stop(server)
    assert not early_server.app_is_serving(port)

    class App(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(404)
            self.end_headers()

        def log_message(self, *args):
            pass
    app = HTTPServer(("127.0.0.1", port), App)
    Thread(target=app.serve_forever, daemon=True).start()
    try:
        assert early_server.app_is_serving(port)
        assert early_server.start(port, "/start", "x") is None  # taken: goes on without
    finally:
        app.shutdown()
        app.server_close()
    early_server.stop(None)


def test_imports_nothing_heavy():
    code = ("import sys, app.services.early_server;"
            "print([m for m in ('nicegui', 'sqlalchemy', 'app.services.taxa') if m in sys.modules])")
    out = subprocess.run([sys.executable, "-c", code], cwd=REPO, capture_output=True,
                         text=True, check=True)
    assert out.stdout.strip() == "[]"


def test_run_py_hands_the_port_over_last():
    src = (REPO / "run.py").read_text(encoding="utf-8")
    src = src[src.index("import app.ui.boot_screen as _boot_screen\n\n"):]      # after the question for the folder
    assert (src.index("wait_for_turn(") < src.index("_early_server.start(")
            < src.index("from nicegui import") < src.index("_early_server.stop(")
            < src.index("\nui.run("))


def test_a_splash_on_its_way_still_gets_the_start_page(port):
    server = early_server.start(port, "/start", "x")
    assert _get(port, "/static/beetle_white.png?123")[0] == 200     # the splash's probe
    stopping = Thread(target=early_server.stop, args=(server,))
    stopping.start()
    time.sleep(0.3)
    assert _get(port, "/start")[0] == 200
    stopping.join(1)
    assert not stopping.is_alive() and not early_server.app_is_serving(port)


def test_a_browser_opened_at_the_start_page_gets_it(port):
    """No splash that asks again: the port is not given away before the browser has asked."""
    server = early_server.start(port, "/start", "x")
    early_server.expect(server)
    stopping = Thread(target=early_server.stop, args=(server,))
    stopping.start()
    time.sleep(2.5)                                             # a browser that starts slowly
    assert _get(port, "/start")[0] == 200
    stopping.join(1)
    assert not stopping.is_alive()


def test_a_browser_that_never_asks_does_not_stop_the_start(port):
    server = early_server.start(port, "/start", "x")
    early_server.expect(server, 0.3)
    t0 = time.monotonic()
    early_server.stop(server)
    assert time.monotonic() - t0 < 2


def test_without_a_browser_the_app_does_not_wait(port, monkeypatch):
    from app.services import launcher
    monkeypatch.setattr(launcher, "open_ui", lambda url, mode: False)
    server = early_server.start(port, "/start", "x")
    launcher.open_start_page(server, "http://127.0.0.1/start")
    t0 = time.monotonic()
    early_server.stop(server)
    assert time.monotonic() - t0 < 2


def test_the_app_goes_on_while_the_browser_is_opened(port, monkeypatch):
    from app.services import launcher
    monkeypatch.setattr(launcher, "open_ui", lambda url, mode: time.sleep(3) or True)
    server = early_server.start(port, "/start", "x")
    t0 = time.monotonic()
    launcher.open_start_page(server, "http://127.0.0.1/start")
    assert time.monotonic() - t0 < 1
    _get(port, "/start")
    early_server.stop(server)


@pytest.mark.parametrize("known", [True, False])
def test_an_installed_app_names_its_log(tmp_path, known):
    """Also where the system does not say where settings go: the app must get as far as saying so."""
    code = """if 1:
        import sys
        from pathlib import Path
        from app import paths
        paths.is_installed = lambda: True
        def nowhere(): raise paths.NoDataFolder('x')
        paths.user_dir = (lambda: Path(sys.argv[1])) if sys.argv[2] == 'True' else nowhere
        from app.ui import boot_screen
        print(boot_screen.start_document())"""
    page = subprocess.run([sys.executable, "-c", code, str(tmp_path), str(known)], cwd=REPO, capture_output=True,
                          text=True, encoding="utf-8", check=True, env={**__import__("os").environ, "PYTHONUTF8": "1"}).stdout
    assert (str(tmp_path / "log_previous.txt") if known else "file log_previous.txt") in page
    assert "Start-Collection.bat" not in page
