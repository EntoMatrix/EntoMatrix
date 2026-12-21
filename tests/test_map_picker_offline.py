"""The map picker must start without internet, and say so when it cannot start.

Leaflet used to come from a CDN once per page load. A page opened before the network
was up (laptop just woken) had no Leaflet, and the picker stayed an empty box for good.
These tests drive the real picker in Chromium with every non-local request blocked.
"""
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
from nicegui import app as ng_app, ui
from app.ui.map_picker import add_map_assets, build_map_picker

ng_app.add_static_files('/static', 'app/static')

@ui.page('/')
def page():
    add_map_assets()
    picker = build_map_picker(lambda *_: None)
    ui.button('open-map', on_click=picker['open'])
    ui.button('fly-to', on_click=lambda: picker['fly_to'](48.1, 11.5, 100))

ui.run(host='127.0.0.1', port=int(sys.argv[1]), show=False, reload=False)
"""


@pytest.fixture(scope="module")
def picker_url(tmp_path_factory):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    log_path = tmp_path_factory.mktemp("picker") / "server.log"
    with log_path.open("w") as log:
        proc = subprocess.Popen([sys.executable, "-c", _SERVER, str(port)],
                                cwd=REPO, stdout=log, stderr=subprocess.STDOUT)
        try:
            deadline = time.monotonic() + 30
            while True:
                with socket.socket() as s:
                    if s.connect_ex(("127.0.0.1", port)) == 0:
                        break
                if proc.poll() is not None or time.monotonic() > deadline:
                    pytest.fail("picker server did not start:\n" + log_path.read_text())
                time.sleep(0.1)
            yield f"http://127.0.0.1:{port}/"
        finally:
            proc.terminate()
            proc.wait(timeout=10)


@pytest.fixture
def offline_page(picker_url):
    """A browser page that can reach the app's own server and nothing else."""
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chromium")  # the full build the app installs
        page = browser.new_page()
        page.route("**/*", lambda r: r.continue_()
                   if r.request.url.startswith(picker_url) else r.abort())
        yield page
        browser.close()


@pytest.mark.parametrize("button", ["open-map", "fly-to"])
def test_map_starts_without_internet(offline_page, picker_url, button):
    offline_page.goto(picker_url)
    offline_page.get_by_role("button", name=button).click()
    expect(offline_page.locator(".leaflet-control-zoom")).to_be_visible()
    expect(offline_page.locator(".leaflet-control-geocoder")).to_be_visible()
    offline_page.wait_for_timeout(4000)      # past the "could not start" delay
    expect(offline_page.get_by_text("The map could not start")).to_be_hidden()


@pytest.mark.parametrize("button", ["open-map", "fly-to"])
def test_message_when_the_map_cannot_start(offline_page, picker_url, button):
    offline_page.route("**/leaflet.js", lambda r: r.abort())
    offline_page.goto(picker_url)
    offline_page.get_by_role("button", name=button).click()
    expect(offline_page.get_by_text("The map could not start")).to_be_visible(timeout=8000)


def test_failed_map_can_be_closed(offline_page, picker_url):
    offline_page.route("**/leaflet.js", lambda r: r.abort())
    offline_page.goto(picker_url)
    offline_page.get_by_role("button", name="fly-to").click()
    done = offline_page.get_by_role("button", name="Done")
    expect(done).to_be_visible()
    done.click()
    offline_page.wait_for_timeout(500)       # the retry loop runs every 100 ms
    expect(done).to_be_hidden()
