"""← / → do exactly what the visible Back / Next buttons do."""
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest
from playwright.sync_api import expect, sync_playwright

REPO = Path(__file__).resolve().parents[1]

_SERVER = """
import sys
from nicegui import ui
from app.ui import step_keys

@ui.page('/')
def page():
    ui.add_head_html(step_keys.HEAD_HTML)
    log = ui.label('').props('id=log')
    bars = {}
    for name in ('one', 'two'):
        with ui.row() as bars[name]:
            back = ui.button(f'back-{name}', on_click=lambda n=name: log.set_text(f'{log.text}{n}<'))
            next_ = ui.button(f'next-{name}', on_click=lambda n=name: log.set_text(f'{log.text}{n}>'))
        step_keys.mark(name, bars[name], back, next_)
    bars['two'].set_visibility(False)
    ui.input('field')
    def swap():
        bars['one'].set_visibility(False); bars['two'].set_visibility(True)
    ui.button('swap', on_click=swap)
    with ui.dialog() as dlg, ui.card():
        ui.label('a dialog')
    ui.button('dialog', on_click=dlg.open)

ui.run(host='127.0.0.1', port=int(sys.argv[1]), show=False, reload=False)
"""


@pytest.fixture(scope="module")
def page(tmp_path_factory):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    log_path = tmp_path_factory.mktemp("steps") / "server.log"
    with log_path.open("w") as log:
        proc = subprocess.Popen([sys.executable, "-c", _SERVER, str(port)],
                                cwd=REPO, stdout=log, stderr=subprocess.STDOUT)
        try:
            deadline = time.monotonic() + 120
            while True:
                with socket.socket() as s:
                    if s.connect_ex(("127.0.0.1", port)) == 0:
                        break
                if proc.poll() is not None or time.monotonic() > deadline:
                    pytest.fail("server did not start:\n" + log_path.read_text())
                time.sleep(0.1)
            with sync_playwright() as p:
                browser = p.chromium.launch(channel="chromium")
                page = browser.new_page()
                page.goto(f"http://127.0.0.1:{port}/")
                page.wait_for_function("window.did_handshake")
                yield page
                browser.close()
        finally:
            proc.terminate()
            proc.wait(timeout=10)


def test_arrows_press_the_visible_pair_only(page):
    log = page.locator("#log")
    page.keyboard.press("ArrowRight")
    expect(log).to_have_text("one>")
    page.keyboard.press("ArrowLeft")
    expect(log).to_have_text("one>one<")

    page.get_by_label("field").fill("ab")   # the cursor needs them
    page.keyboard.press("ArrowLeft")
    page.get_by_role("button", name="dialog").click()
    expect(page.get_by_text("a dialog")).to_be_visible()
    page.keyboard.press("ArrowRight")       # nothing moves behind a dialog
    page.keyboard.press("Escape")
    expect(page.locator(".q-dialog")).to_have_count(0)
    page.keyboard.press("Control+ArrowRight")
    page.wait_for_timeout(300)
    expect(log).to_have_text("one>one<")

    page.get_by_role("button", name="swap").click()
    expect(page.get_by_role("button", name="next-two")).to_be_visible()
    page.keyboard.press("ArrowRight")
    expect(log).to_have_text("one>one<two>")
