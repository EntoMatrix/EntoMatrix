"""Links in the app window open in the default browser, in a tab they stay in this one."""
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
_SERVER = """
import sys, webbrowser
from pathlib import Path
from nicegui import app, ui
asked = Path(sys.argv[2])
def opened(url):
    with asked.open('a') as f: f.write(url + chr(10))
    return 'broken' not in url
webbrowser.open = opened
from app.ui import outside_links
outside_links.install(app)

@app.get('/media/a.txt')
def file(): return 'a file'

@ui.page('/')
def page():
    ui.add_head_html(outside_links.HEAD_HTML)
    ui.link('site', 'https://example.org/a?b=1', new_tab=True)
    ui.link('file', '/media/a.txt', new_tab=True)
    ui.link('broken', '/media/a.txt?broken', new_tab=True)
    ui.button('go', on_click=lambda: ui.navigate.to('https://example.org/go', new_tab=True))

ui.run(host='127.0.0.1', port=int(sys.argv[1]), show=False, reload=False)
"""


@pytest.fixture
def server(tmp_path):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    asked = tmp_path / "asked"
    asked.touch()
    proc = subprocess.Popen([sys.executable, "-c", _SERVER, str(port), str(asked)], cwd=REPO,
                            stdout=subprocess.DEVNULL, stderr=(tmp_path / "log").open("w"))
    try:
        for _ in range(300):
            with socket.socket() as sock:
                if sock.connect_ex(("127.0.0.1", port)) == 0:
                    break
            assert proc.poll() is None, (tmp_path / "log").read_text()
            time.sleep(0.1)
        yield f"http://127.0.0.1:{port}", asked
    finally:
        proc.terminate()
        proc.wait(timeout=10)


@pytest.mark.parametrize("window", ["app", "tab"])
def test_where_links_open(server, tmp_path, window):
    sync = pytest.importorskip("playwright.sync_api")
    url, asked = server
    with sync.sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            str(tmp_path / "profile"), channel="chromium", args=[f"--app={url}/"] if window == "app" else [])
        context.route("https://example.org/**", lambda r: r.fulfill(body="outside"))
        page = context.pages[0]
        if window == "tab":
            page.goto(url)
        page.set_default_timeout(8000)
        page.get_by_text("site").wait_for()
        assert page.evaluate("matchMedia('(display-mode: standalone)').matches") == (window == "app")
        if window == "app":
            # Loaded again in full screen (played: no screen here), it still knows what it is.
            page.add_init_script("""const real = matchMedia; window.matchMedia = q => q.includes('standalone')
                ? Object.assign(new EventTarget(), {matches: false})
                : q.includes('fullscreen') ? {matches: true} : real.call(window, q)""")
            page.reload()
            page.wait_for_function("window.did_handshake !== false")
            for name in ("site", "file"):
                page.get_by_text(name).click()
            page.get_by_role("button", name="go").click()
            expected = ["https://example.org/a?b=1", f"{url}/media/a.txt", "https://example.org/go"]
            for _ in range(80):
                if len(asked.read_text().split()) == 3:
                    break
                page.wait_for_timeout(100)
            assert asked.read_text().split() == expected
            assert len(context.pages) == 1
            with context.expect_page() as other:                 # no browser to be had: as before
                page.get_by_text("broken").click()
            assert other.value.url.endswith("?broken")
        else:
            with context.expect_page() as other:
                page.get_by_text("site").click()
            assert other.value.url == "https://example.org/a?b=1" and not asked.read_text()
        context.close()


def test_only_our_own_page_may_ask(server):
    import httpx
    url, asked = server
    ask = f"{url}/open-in-browser"
    assert httpx.post(ask, json={"url": "https://example.org"}).status_code == 403
    assert httpx.post(ask, json={"url": "https://example.org"}, headers={"origin": "https://evil.example"}).status_code == 403
    assert httpx.post(ask, json={"url": "https://example.org"},
                      headers={"origin": "http://evil.example", "host": "evil.example"}).status_code == 403
    assert httpx.post(ask, json={"url": "file:///etc/passwd"}, headers={"origin": url}).status_code == 400
    assert not asked.read_text()
    assert httpx.post(ask, json={"url": "https://example.org"}, headers={"origin": url}).status_code == 204
