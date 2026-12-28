"""Mounting's identification dialog starts with the user and today; both can be removed."""
import socket
import subprocess
import sys
import time
from datetime import date
from pathlib import Path

import pytest
from alembic.command import upgrade
from alembic.config import Config
from playwright.sync_api import expect, sync_playwright
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

import app.services.person_defaults as pd_svc
from app.models.person import Person
from app.models.taxon import Taxon

REPO = Path(__file__).resolve().parents[1]

_SERVER = """
import sys
from nicegui import ui
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from app.ui import taxon_search
from app.ui.mounting_session import build_mounting_session_section

async def _nothing(term):
    return []
taxon_search.tw_svc.search_taxon_names = _nothing        # no network
factory = sessionmaker(create_engine(sys.argv[2]))

@ui.page('/')
def page():
    build_mounting_session_section(factory, collect_event_fields=dict,
                                   commit_event=lambda s: {}, bio_state={'associations': []},
                                   on_saved=lambda: None)

ui.run(host='127.0.0.1', port=int(sys.argv[1]), show=False, reload=False)
"""


@pytest.fixture(scope="module")
def url(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("mounting")
    db_url = f"sqlite:///{tmp / 'test.db'}"
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", db_url)
    upgrade(cfg, "head")
    engine = create_engine(db_url)
    with Session(engine) as s, s.begin():
        now = "2026-01-01T00:00:00"
        person = Person(full_name="A. Collector", created_at=now, updated_at=now)
        s.add(person)
        s.add(Taxon(scientific_name="Otiorhynchus", taxon_rank="genus",
                    nomenclatural_code="ICZN", created_at=now, updated_at=now))
        s.flush()
        pd_svc.set_defaults(s, identified_by_id=person.id, recorded_by_id=None)
    engine.dispose()
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    log_path = tmp / "server.log"
    with log_path.open("w") as log:
        proc = subprocess.Popen([sys.executable, "-c", _SERVER, str(port), db_url],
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
            yield f"http://127.0.0.1:{port}/"
        finally:
            proc.terminate()
            proc.wait(timeout=10)


@pytest.fixture
def page(url):
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chromium")
        page = browser.new_page()
        page.goto(url)
        page.wait_for_function("window.did_handshake")
        page.get_by_role("button", name="Set identification").click()
        yield page
        browser.close()


def _pick_taxon_and_apply(page):
    page.get_by_placeholder("Enter genus").fill("Otiorhynchus")
    page.locator(".tw-dropdown-item").first.click()
    page.get_by_role("button", name="Apply", exact=True).click()
    expect(page.locator(".q-dialog")).to_have_count(0)


def test_user_and_today_are_filled_in(page):
    today = date.today().isoformat()
    dlg = page.locator(".q-dialog")
    expect(dlg.locator(".pf-selected-content:visible")).to_have_text("A. Collector")
    expect(dlg.get_by_label("dateIdentified")).to_have_value(today)
    _pick_taxon_and_apply(page)
    expect(page.get_by_text(f"det. A. Collector · {today}")).to_be_visible()


def test_filled_in_fields_pulse_once(page):
    fields = page.locator(".q-dialog .filled-pulse")
    expect(fields).to_have_count(2)                       # the window may still be opening
    for i in range(2):                                    # the style: the animation itself ends
        expect(fields.nth(i)).to_have_css("animation-name", "filled-pulse")
        expect(fields.nth(i)).to_have_css("animation-iteration-count", "1")
    _pick_taxon_and_apply(page)
    page.get_by_role("button", name="Otiorhynchus").click()         # the user's by now
    expect(page.locator(".q-dialog .filled-wrap")).to_have_count(2)
    expect(page.locator(".q-dialog .filled-pulse")).to_have_count(0)
    page.get_by_role("button", name="Cancel").click()


def test_removed_values_stay_removed(page):
    dlg = page.locator(".q-dialog")
    field = dlg.get_by_label("dateIdentified")
    box = dlg.locator(".q-field", has=page.get_by_label("dateIdentified"))
    clear = box.locator(".pf-clear-btn")
    clear.click()
    expect(field).to_have_value("")
    expect(clear).to_be_hidden()                          # and the pin is back
    expect(box.get_by_role("button")).to_be_visible()
    dlg.locator(".pf-selected-display:visible .pf-clear-btn").click()
    _pick_taxon_and_apply(page)
    expect(page.get_by_text("det. A. Collector")).to_have_count(0)

    page.get_by_role("button", name="Otiorhynchus").click()         # open it again
    expect(dlg.get_by_label("dateIdentified")).to_have_value("")
    expect(dlg.locator(".pf-selected-content", has_text="A. Collector")).to_have_count(0)
