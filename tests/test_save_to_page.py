"""The page while the system asks where to save, and the question in the page itself."""
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
_SERVER = """
import sys
from pathlib import Path
from nicegui import app as ng_app, ui
tmp = Path(sys.argv[2])
from app import config, paths
config._CONFIG_PATH = tmp / 'config.json'
paths.data_dir = lambda: tmp / 'data'
from app.services import save_dialog
from app.ui import dialog_keys, save_to, theme_tokens
save_to.file_manager.reveal = lambda path: None
ng_app.on_shutdown(save_dialog.close)
def dialog(kind, title, start, name):
    if not (tmp / 'dialog').exists():
        raise save_dialog.NoDialog('none')
    wait = 'import sys, time, pathlib; t = pathlib.Path(sys.argv[1]); '
    wait += 'exec("while not t.exists(): time.sleep(0.05)"); print(t.read_text())'
    return [sys.executable, '-c', wait, str(tmp / 'answer')], lambda *_: False
save_dialog._command = dialog
save_dialog._BY_HAND = -1

@ui.page('/')
def page():
    ui.add_head_html(f'<style>{theme_tokens.CSS}</style>')
    ui.add_head_html(dialog_keys.HEAD_HTML)
    box = ui.column()
    def draw():
        box.clear()
        with box:
            ui.button('Export', on_click=lambda: save_to.save_bytes('list.csv', b'x'))
    draw()
    ui.timer(0.2, lambda: (tmp / 'redraw').exists() and ((tmp / 'redraw').unlink(), draw()))

ui.run(host='127.0.0.1', port=int(sys.argv[1]), show=False, reload=False)
"""


@pytest.fixture
def page(tmp_path):
    sync = pytest.importorskip("playwright.sync_api")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    for name in ("data", "out", "home"):
        (tmp_path / name).mkdir()
    env = {k: v for k, v in os.environ.items() if k != "ENTOMATRIX_SAVE_TO"} | {
        "HOME": str(tmp_path / "home"), "USERPROFILE": str(tmp_path / "home")}
    browsers = Path.home() / ".cache" / "ms-playwright"
    if browsers.is_dir():
        env.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(browsers))
    proc = subprocess.Popen([sys.executable, "-c", _SERVER, str(port), str(tmp_path)], cwd=REPO, env=env,
                            stdout=subprocess.DEVNULL, stderr=(tmp_path / "log").open("w"))
    try:
        for _ in range(300):
            with socket.socket() as sock:
                if sock.connect_ex(("127.0.0.1", port)) == 0:
                    break
            assert proc.poll() is None, (tmp_path / "log").read_text()
            time.sleep(0.1)
        with sync.sync_playwright() as p:
            browser = p.chromium.launch(channel="chromium")
            page = browser.new_page()
            page.set_default_timeout(8000)
            page.goto(f"http://127.0.0.1:{port}")
            page.wait_for_function("window.did_handshake")
            page.proc = proc
            yield page
            browser.close()
    finally:
        if proc.poll() is None:
            proc.terminate()
        proc.wait(timeout=10)
    assert "Traceback" not in (tmp_path / "log").read_text()


def _press(page, name):
    page.get_by_role("button", name=name, exact=True).click()


def test_the_button_is_drawn_anew_while_the_system_asks(page, tmp_path):
    (tmp_path / "dialog").touch()
    _press(page, "Export")
    page.get_by_text("Choose in the window of your system").wait_for()
    (tmp_path / "redraw").touch()
    while (tmp_path / "redraw").exists():
        page.wait_for_timeout(50)
    (tmp_path / "half").write_text(str(tmp_path / "out" / "mine.csv"), "utf-8")
    (tmp_path / "half").rename(tmp_path / "answer")
    page.get_by_text("Saved as mine.csv").wait_for()
    assert (tmp_path / "out" / "mine.csv").read_bytes() == b"x"
    page.get_by_text("Choose in the window of your system").wait_for(state="hidden")


def test_a_hidden_dialog_is_left_for_the_page(page, tmp_path):
    (tmp_path / "dialog").touch()
    _press(page, "Export")
    _press(page, "Cancel")
    page.get_by_text("Nothing was saved.").wait_for()
    _press(page, "Export")
    _press(page, "Choose here instead")
    folder = page.get_by_label("Folder")
    folder.fill("")
    page.wait_for_timeout(500)
    _press(page, "Save")                        # "" is no folder, though that of the user is listed
    page.get_by_text("This folder is not there.").wait_for()
    folder.fill(str(tmp_path / "out"))
    page.wait_for_timeout(500)
    _press(page, "Save")
    page.get_by_text("Saved as list.csv").wait_for()
    assert (tmp_path / "out" / "list.csv").read_bytes() == b"x"


@pytest.mark.skipif(sys.platform == "win32", reason="a signal ends it there without its shutdown")
def test_the_app_ends_while_the_system_asks(page, tmp_path):
    (tmp_path / "dialog").touch()
    _press(page, "Export")
    page.get_by_text("Choose in the window of your system").wait_for()
    page.proc.terminate()
    page.proc.wait(timeout=8)
