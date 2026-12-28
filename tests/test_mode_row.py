"""The buttons below the tabs switch the page, also by keyboard, and follow a change from elsewhere."""
import socket
import subprocess
import sys
import time

from playwright.sync_api import expect, sync_playwright

_SERVER = """
import sys
from nicegui import ui
from app.ui.mode_row import build_mode_row
@ui.page("/")
def page():
    _, mark = build_mode_row([("a", "First", "upload_file", "blue"), ("b", "Second", "library_add", "teal")],
                             "a", lambda v: panels.set_value(v))
    with ui.tab_panels(value="a") as panels:
        panels.on_value_change(lambda e: mark(e.value))
        with ui.tab_panel("a"): ui.label("page one")
        with ui.tab_panel("b"): ui.label("page two")
    ui.button("back", on_click=lambda: panels.set_value("a"))
ui.run(host="127.0.0.1", port=int(sys.argv[1]), show=False, reload=False)
"""


def test_buttons_and_page_stay_together():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    proc = subprocess.Popen([sys.executable, "-c", _SERVER, str(port)],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        deadline = time.monotonic() + 120
        while True:
            with socket.socket() as sock:
                if sock.connect_ex(("127.0.0.1", port)) == 0:
                    break
            assert proc.poll() is None and time.monotonic() < deadline, "server did not start"
            time.sleep(0.1)
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="chromium")
            page = browser.new_page()
            page.goto(f"http://127.0.0.1:{port}/")
            page.wait_for_function("window.did_handshake")
            active = page.locator(".seg-btn.active")
            expect(active).to_contain_text("First")
            page.locator(".seg-btn", has_text="Second").click()
            expect(active).to_contain_text("Second")
            expect(page.get_by_text("page two")).to_be_visible()
            page.get_by_role("button", name="back").click()
            expect(active).to_contain_text("First")
            page.locator(".seg-btn", has_text="Second").press("Enter")
            expect(page.get_by_text("page two")).to_be_visible()
            browser.close()
    finally:
        proc.terminate()
        proc.wait(timeout=10)
