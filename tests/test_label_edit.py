"""Leaving a label in the print queue's preview: only a changed text is stored and announced."""
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest
from alembic.command import upgrade
from alembic.config import Config
from playwright.sync_api import expect, sync_playwright
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

import app.services.print_queue as pq
from app.models import PrintedLabel, PrintQueue
from tests.test_services import _event
from tests.annotation_helpers import make_specimen

REPO = Path(__file__).resolve().parents[1]


def _queue(session):
    """Two identical data labels: specimens of one event."""
    event = _event(session)
    for i in range(2):
        specimen = make_specimen(session, f"LBL-{i}", event_id=event.id)
        pq.enqueue_data(session, getattr(specimen, "id", specimen))
    session.flush()
    return [r.id for r in session.query(PrintQueue).order_by(PrintQueue.id)]


def _stored(session):
    return {r.text_override for r in session.query(PrintQueue)}


def test_edit_label(session):
    qid, _ = _queue(session)
    original = pq.row_current_html(session, qid)
    assert pq.edit_label(session, qid, original) == ("unchanged", 0)
    assert pq.edit_label(session, qid, "<div><br></div>") == ("unchanged", 0)
    assert _stored(session) == {None}

    assert pq.edit_label(session, qid, "<div>Short</div>") == ("edited", 2)
    assert pq.edit_label(session, qid, "<div>Short</div>") == ("unchanged", 0)
    assert pq.edit_label(session, qid, original) == ("cleared", 2)
    assert _stored(session) == {None}
    pq.edit_label(session, qid, "<div>Short</div>")
    assert pq.edit_label(session, qid, "") == ("cleared", 2)
    assert pq.edit_label(session, 999, "x") == ("unchanged", 0)


def test_an_explicit_save_reaches_labels_queued_later(session):
    first, later = _queue(session)
    pq.edit_label(session, first, "<div>Short</div>")
    session.get(PrintQueue, later).text_override = None
    text = pq.row_current_html(session, first)
    assert pq.edit_label(session, first, text) == ("unchanged", 0)
    assert pq.edit_label(session, first, text, apply_to_all=True) == ("edited", 2)
    assert _stored(session) == {"<div>Short</div>"}
    assert pq.edit_label(session, first, text, apply_to_all=True) == ("unchanged", 0)


def test_an_override_from_before_the_editor_is_unchanged_too(session):
    """Those are stored as plain text, one line per line."""
    qid, _ = _queue(session)
    session.get(PrintQueue, qid).text_override = "R & D\nsecond"
    assert pq.edit_label(session, qid, pq.row_current_html(session, qid)) == ("unchanged", 0)


_SERVER = """
import sys
from nicegui import ui
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from pathlib import Path
from app.services import print_queue
from app.ui import labels_tab
from app.ui.labels_tab import build_labels_tab
from app.ui import dwc_help
labels_tab.printed_pdf_dir = lambda: Path(sys.argv[3])
print_queue.build_pdf = lambda session, printed_at=None: b'%PDF-1.4'

@ui.page('/')
def page():
    ui.add_head_html(dwc_help.HEAD_HTML)
    # As in main.py's head script.
    ui.add_head_html('''<script>document.addEventListener('blur', e => {
        const el = e.target;
        if (el.matches && el.matches('.pq-edit[contenteditable][data-qid]'))
            emitEvent('pq_edit', {qid: el.getAttribute('data-qid'), html: el.innerHTML});
    }, true);</script>''')
    with ui.tabs() as tabs:
        ui.tab('labels')
    build_labels_tab(sessionmaker(create_engine(sys.argv[2])), refreshers={},
                     records_handle={}, main_tabs=tabs)

ui.run(host='127.0.0.1', port=int(sys.argv[1]), show=False, reload=False)
"""


@pytest.fixture
def server(tmp_path):
    db_url = f"sqlite:///{tmp_path / 'test.db'}"
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", db_url)
    upgrade(cfg, "head")
    engine = create_engine(db_url)
    with Session(engine) as s, s.begin():
        _queue(s)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    log_path = tmp_path / "server.log"
    with log_path.open("w") as log:
        proc = subprocess.Popen([sys.executable, "-c", _SERVER, str(port), db_url, str(tmp_path)],
                                cwd=REPO, stdout=log, stderr=subprocess.STDOUT)
        try:
            deadline = time.monotonic() + 120
            while True:
                with socket.socket() as sock:
                    if sock.connect_ex(("127.0.0.1", port)) == 0:
                        break
                if proc.poll() is not None or time.monotonic() > deadline:
                    pytest.fail("server did not start:\n" + log_path.read_text())
                time.sleep(0.1)
            yield f"http://127.0.0.1:{port}/", engine
        finally:
            proc.terminate()
            proc.wait(timeout=10)
            engine.dispose()


def test_the_preview_says_only_what_happened(server):
    url, engine = server

    def stored():
        with Session(engine) as s:
            return _stored(s)
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chromium")
        page = browser.new_page(viewport={"width": 1300, "height": 1000})
        page.goto(url)
        page.wait_for_function("window.did_handshake")
        label = page.locator(".pq-edit[data-qid]").first
        expect(label).to_contain_text("Berchtesgaden")
        note = page.locator(".q-notification")

        def leave():
            label.evaluate("el => el.blur()")
        label.click()                                        # in and out again
        leave()
        page.wait_for_timeout(800)
        expect(note).to_have_count(0)

        label.fill("")                                       # emptied: the original text prints
        leave()
        expect(label).to_contain_text("Berchtesgaden")
        expect(note).to_have_count(0)
        assert stored() == {None}

        label.evaluate("el => { el.focus(); el.innerHTML += '<div><br></div>'; el.blur(); }")
        page.wait_for_function("""() => !document.querySelector('.pq-edit[data-qid]')
            .innerHTML.includes('<br>')""")                  # a blank line does not print
        expect(note).to_have_count(0)

        label.fill("Short")
        leave()
        expect(note).to_contain_text("Applied edit on 2 identical labels.")
        expect(page.locator(".pq-edit", has_text="Short")).to_have_count(2)
        expect(note).to_have_count(0, timeout=10000)
        label.click()                                        # an edited label, in and out
        leave()
        page.wait_for_timeout(800)
        expect(note).to_have_count(0)

        label.fill("")
        leave()
        expect(note).to_contain_text("2 labels left with no changes to the original text.")
        expect(label).to_contain_text("Berchtesgaden")
        assert stored() == {None}
        browser.close()


def test_undo_in_the_print_queue(server):
    url, engine = server
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chromium")
        page = browser.new_page(viewport={"width": 1300, "height": 1000})
        page.goto(url)
        page.wait_for_function("window.did_handshake")
        undo = page.get_by_role("button", name="Undo")
        labels = page.locator(".pq-edit[data-qid]")
        n = labels.count()
        expect(undo).to_be_disabled()
        labels.first.fill("Short")
        labels.first.evaluate("el => el.blur()")
        expect(page.locator(".pq-edit", has_text="Short")).to_have_count(2)
        page.get_by_role("button", name="Clear").click()
        page.get_by_role("button", name="Clear without printing").click()
        expect(labels).to_have_count(0)
        undo.click()
        expect(labels).to_have_count(n)
        expect(page.locator(".pq-edit", has_text="Short")).to_have_count(2)
        undo.click()
        expect(page.locator(".pq-edit", has_text="Short")).to_have_count(0)
        expect(undo).to_be_disabled()
        with Session(engine) as s:
            assert _stored(s) == {None}
        browser.close()


def test_every_help_text_can_be_read(server):
    from app.ui.labels_help import TEXTS
    url, _ = server
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chromium")
        page = browser.new_page(viewport={"width": 1300, "height": 2400})      # all of it in sight
        page.goto(url)
        page.wait_for_function("window.did_handshake")
        page.keyboard.press("Alt+Shift+Slash")
        bubbles, box, read = page.locator('.dwc-bubble[data-dwc="help:"]'), page.locator("#dwc-pop"), set()
        expect(bubbles).to_have_count(len(TEXTS))
        for i in range(len(TEXTS)):
            bubbles.nth(i).hover()
            expect(box).to_be_visible()
            title = box.locator("b").inner_text()
            assert [x.inner_text() for x in box.locator("p").all()] == list(TEXTS[title])
            read.add(title)
            page.mouse.move(1, 1)
            expect(box).to_be_hidden()
        assert read == set(TEXTS)
        browser.close()


def test_printing_is_noted_and_undo_takes_it_back(server, tmp_path):
    url, engine = server

    def counts():
        with Session(engine) as s:
            return s.query(PrintQueue).count(), s.query(PrintedLabel).count()
    queued = counts()[0]
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chromium")
        page = browser.new_page(viewport={"width": 1300, "height": 1000})
        page.goto(url)
        page.wait_for_function("window.did_handshake")
        page.get_by_role("button", name="Print all").click()
        expect(page.get_by_text("queue cleared")).to_be_visible()
        assert counts() == (0, queued)
        with Session(engine) as s:
            assert {x.pdf_name for x in s.query(PrintedLabel)} == {f.name for f in tmp_path.glob("labels_*.pdf")}
        page.get_by_role("button", name="Undo").click()
        expect(page.locator(".pq-edit[data-qid]").first).to_be_visible()
        assert counts() == (queued, 0)
        browser.close()
