"""A silent window keeps its form and the server; a closed one quits it.

On 2026-12-24 an open "leave page?" dialog froze the page, close-to-quit took the silence
for a closed window, and the server stopped under a form with unsaved edits. These tests
drive a real browser against a real server with close-to-quit switched on.
"""
import logging
import re
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest
from playwright.sync_api import expect, sync_playwright

from app.services.session_resume import RECONNECT_SECONDS

REPO = Path(__file__).resolve().parents[1]

# Prunes every second with no minimum age, so a session NiceGUI would delete after 60 s
# is at risk at once. Desktop notifications are switched off.
_SERVER = """
import logging, sys
logging.basicConfig(level=logging.INFO)
from nicegui import Client, app as ng_app, ui
from app.services import auto_shutdown, notify, session_resume

notify.notify = lambda *a, **k: None
session_resume.install(ng_app)
auto_shutdown.register(ng_app, grace=3, lost=4)
ng_app.timer(1, lambda: Client.prune_instances(client_age_threshold=0.5))

@ui.page('/', reconnect_timeout=float(sys.argv[2]))
def page():
    ui.add_head_html('''<script>window.addEventListener('beforeunload', function(e){
        if (window.dirty) { e.preventDefault(); e.returnValue = ''; } });</script>''')
    field = ui.input('locality')
    ui.button('echo', on_click=lambda: out.set_text('server has: ' + (field.value or '')))
    out = ui.label('')

ui.run(host='127.0.0.1', port=int(sys.argv[1]), show=False, reload=False)
"""


@pytest.fixture
def serve(tmp_path):
    procs = []

    def _start(reconnect: float):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        log_path = tmp_path / "server.log"
        with log_path.open("w") as log:
            proc = subprocess.Popen([sys.executable, "-c", _SERVER, str(port), str(reconnect)],
                                    cwd=REPO, stdout=log, stderr=subprocess.STDOUT)
        procs.append(proc)
        deadline = time.monotonic() + 120
        while True:
            with socket.socket() as s:
                if s.connect_ex(("127.0.0.1", port)) == 0:
                    return proc, f"http://127.0.0.1:{port}/", log_path
            if proc.poll() is not None or time.monotonic() > deadline:
                pytest.fail("server did not start:\n" + log_path.read_text())
            time.sleep(0.1)

    yield _start
    for proc in procs:
        if proc.poll() is None:
            proc.terminate()
        proc.wait(timeout=10)


@pytest.fixture
def browser():
    with sync_playwright() as p:
        b = p.chromium.launch(channel="chromium")
        yield b
        b.close()


def _fill(page, url):
    page.goto(url)
    page.wait_for_function("window.did_handshake")
    page.get_by_label("locality").click()
    page.keyboard.type("Barberino di Mugello")
    page.get_by_role("button", name="echo").click()
    expect(page.get_by_text("server has: Barberino di Mugello")).to_be_visible()


def test_open_leave_dialog_keeps_server_and_form(serve, browser):
    proc, url, log = serve(reconnect=600)
    page = browser.new_page()
    _fill(page, url)
    dialogs = []
    page.on("dialog", lambda d: dialogs.append(d))   # left open, as a user would
    page.evaluate("window.dirty = true; setTimeout(() => location.reload(), 0)")
    client_wait = time.monotonic() + 20          # ping loss 6 s + old timeouts 3 s + 5 s
    while time.monotonic() < client_wait:
        assert proc.poll() is None, "server quit under an open dialog:\n" + log.read_text()
        page.wait_for_timeout(500)
    assert len(dialogs) == 1
    dialogs[0].dismiss()                         # "stay on page"
    # Typed at once, before the page has reconnected: must reach the server all the same.
    page.get_by_label("locality").click()
    page.keyboard.press("End")
    page.keyboard.type("!")
    page.get_by_role("button", name="echo").click()
    expect(page.get_by_text("server has: Barberino di Mugello!")).to_be_visible(timeout=15000)
    expect(page.locator("#popup")).to_have_attribute("aria-hidden", "true")
    assert len(dialogs) == 1, "the page tried to reload again"


def test_closing_the_window_quits_soon_and_says_why(serve, browser):
    proc, url, log = serve(reconnect=600)
    page = browser.new_page()
    _fill(page, url)
    page.close(run_before_unload=True)
    proc.wait(timeout=12)
    assert "Last window closed" in log.read_text()


def test_reload_does_not_quit(serve, browser):
    proc, url, _ = serve(reconnect=600)
    page = browser.new_page()
    _fill(page, url)
    page.reload()
    page.wait_for_function("window.did_handshake")
    page.wait_for_timeout(9000)
    assert proc.poll() is None
    page.get_by_role("button", name="echo").click()
    expect(page.get_by_text("server has:")).to_be_visible()


def test_a_crashed_window_does_not_hold_the_server_for_good(serve, browser):
    proc, url, log = serve(reconnect=600)
    ctx = browser.new_context()
    page = ctx.new_page()
    page.add_init_script("navigator.sendBeacon = () => true")   # a crash sends nothing
    _fill(page, url)
    ctx.close()
    time.sleep(8)
    assert proc.poll() is None                  # it may as well be asleep
    page = browser.new_page()                   # the next start opens a window on the same server
    _fill(page, url)
    page.close(run_before_unload=True)
    proc.wait(timeout=20)
    assert "Last window closed" in log.read_text()


@pytest.mark.skipif(sys.platform == "win32", reason="no signals")
@pytest.mark.parametrize("seconds", [10, 45])
def test_after_sleep_the_app_goes_on(serve, browser, seconds):
    """A stopped process sees what one on Windows sees after sleep: the clock went on, and every
    timer is over at once."""
    import signal
    proc, url, _ = serve(reconnect=RECONNECT_SECONDS)
    page = browser.new_page()
    _fill(page, url)
    page.evaluate("window.same = true")
    page.get_by_label("locality").click()
    page.keyboard.press("End")
    proc.send_signal(signal.SIGSTOP)        # NiceGUI's page reloads after 26 s of this
    page.keyboard.type(" (Firenze)" * 8)    # the page notices after 6 s only: must arrive all the same
    page.wait_for_timeout(seconds * 1000)
    proc.send_signal(signal.SIGCONT)
    page.wait_for_timeout(12000)                # the old connection ends after the new one began
    assert proc.poll() is None
    page.get_by_label("locality").click()
    page.keyboard.press("End")
    page.keyboard.type("!")
    page.get_by_role("button", name="echo").click()
    expect(page.get_by_text("server has: Barberino di Mugello" + " (Firenze)" * 8 + "!")).to_be_visible(timeout=15000)
    assert page.evaluate("window.same"), "the page was loaded anew"


def test_handshake_arriving_after_the_closed_report_does_not_keep_the_server(serve, browser):
    proc, url, log = serve(reconnect=600)
    ctx = browser.new_context()
    page = ctx.new_page()
    page.add_init_script("navigator.sendBeacon = () => true")    # reported by hand below
    _fill(page, url)
    page.evaluate("""async () => {
        window.socket.disconnect();
        await fetch('/_window_closed/' + window.clientId, {method: 'POST'});
        window.socket.connect();
    }""")
    expect(page.locator("#popup")).to_have_attribute("aria-hidden", "true")
    ctx.close()
    proc.wait(timeout=20)
    assert "Last window closed" in log.read_text()


def test_a_large_text_arrives_and_a_too_large_one_is_told(serve, browser):
    _, url, _ = serve(reconnect=600)
    page = browser.new_page()
    _fill(page, url)
    paste = """n => { const d = new DataTransfer(); d.setData('text', 'x'.repeat(n));
        return document.activeElement.dispatchEvent(new ClipboardEvent('paste',
            {clipboardData: d, bubbles: true, cancelable: true})); }"""
    field = page.get_by_label("locality")
    field.fill("x" * 3_000_000)
    page.get_by_role("button", name="echo").click()
    page.wait_for_function("document.body.innerText.length > 3000000", timeout=20000)
    field.focus()
    assert page.evaluate(paste, 9_000_000) is True and page.evaluate(paste, 12_000_000) is False     # 3 + 12
    expect(page.get_by_text("Not pasted: the text is too long")).to_be_visible()
    field.select_text()
    assert page.evaluate(paste, 12_000_000) is True         # instead of the 3
    assert page.evaluate(paste.replace("'x'", "'\"'"), 4_000_000) is False     # 4 bytes each on the way
    field.fill("y" * 17_000_000)                            # not pasted: dropped with the mouse
    expect(page.get_by_text("Not taken, enter it again")).to_be_visible()
    field.fill("small again")
    page.get_by_role("button", name="echo").click()
    expect(page.get_by_text("server has: small again")).to_be_visible(timeout=15000)


def test_a_closed_page_is_dropped_though_its_old_connection_hangs(monkeypatch):
    import asyncio
    from types import SimpleNamespace

    from nicegui import Client

    from app.services import session_resume
    monkeypatch.setattr(session_resume, "_CLOSED_GRACE_SECONDS", 0.01)
    monkeypatch.setattr(session_resume, "_closed_handlers", [])

    def _left(after: dict) -> bool:
        gone = []
        client = SimpleNamespace(_socket_to_document_id={"old": "d"}, _delete_tasks={}, delete=lambda: gone.append(1))
        monkeypatch.setitem(Client.instances, "c", client)

        async def run():
            task = asyncio.ensure_future(session_resume._drop_closed("c"))
            await asyncio.sleep(0)
            client._socket_to_document_id = after
            await task
        asyncio.run(run())
        return bool(gone)
    assert _left({"old": "d"}) and _left({})
    assert not _left({"old": "d", "new": "d"})              # it came back


def test_an_event_sent_twice_is_done_once(monkeypatch):
    from types import SimpleNamespace

    from nicegui import Client
    from nicegui import nicegui as ng

    from app.services import session_resume
    done, client = [], SimpleNamespace(has_socket_connection=False)
    monkeypatch.setitem(Client.instances, "c", client)
    monkeypatch.setattr(ng, "_on_event", lambda sid, msg: done.append(msg))
    send = lambda **k: session_resume._receive("s", {"client_id": "c", **k})     # noqa: E731
    assert send(id=1, n=1) is False and not done            # before the handshake: not taken, not confirmed
    client.has_socket_connection = True
    assert send(id=1, n=1) and send(id=1, n=1) and send(id=2, n=2) and send(id=1, n=1) and send(id=3)
    assert [m["id"] for m in done] == [1, 2, 3]
    assert session_resume._receive("s", {"client_id": "gone", "n": 1}) is False


def test_app_page_keeps_sessions():
    src = (REPO / "app" / "ui" / "main.py").read_text(encoding="utf-8")
    assert '@ui.page("/", reconnect_timeout=RECONNECT_SECONDS)' in src


def test_migrating_leaves_the_apps_logging_alone(tmp_path):
    from alembic.command import upgrade
    from alembic.config import Config
    cfg = Config(str(REPO / "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{tmp_path / 't.db'}")
    root = logging.getLogger()
    before = root.level
    root.setLevel(logging.INFO)
    try:
        upgrade(cfg, "head")
        assert root.level == logging.INFO
    finally:
        root.setLevel(before)


def test_request_urls_are_not_logged():
    """TaxonWorks URLs carry the project token."""
    src = (REPO / "run.py").read_text(encoding="utf-8")
    assert re.search(r'\("httpx", "httpcore"\):\s+logging\.getLogger\(_name\)'
                     r'\.setLevel\(logging\.WARNING\)', src)
