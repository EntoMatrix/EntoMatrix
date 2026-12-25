"""Next and Save on the Digitize tab: red while something required is missing or an entry is
half filled in, orange for recommended fields; a complete entry is added by the button."""
import re
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest
from alembic.command import upgrade
from alembic.config import Config
from playwright.sync_api import expect, sync_playwright
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.models import BiologicalRelationship, Repository, Taxon
from app.services.identifiers import reserve_sequential_codes
from app.services.validation import missing_event_fields
from app.ui.digitize_tab import _RECOMMENDED_FIELDS
from app.ui.ready_button import summary

REPO = Path(__file__).resolve().parents[1]

_SERVER = """
import dataclasses, sys
from nicegui import app as ng_app, ui
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from app.ui import digitize_tab, form_section, ready_button, step_keys, taxon_search, theme_tokens
from app.ui.map_picker import add_map_assets

async def _nothing(term):
    return []
taxon_search.tw_svc.search_taxon_names = _nothing        # no network
real = digitize_tab.get_config
factory = sessionmaker(create_engine(sys.argv[2]))
ng_app.add_static_files('/static', 'app/static')

@ui.page('/{layout}')
def page(layout: str):
    digitize_tab.get_config = lambda: dataclasses.replace(real(), digitize_layout=layout)
    add_map_assets()
    ui.add_head_html(f'<style>{theme_tokens.CSS}</style>')
    for css in (form_section.CSS, ready_button.CSS, step_keys.HEAD_HTML):
        ui.add_head_html(css)
    digitize_tab.build_digitize_tab(
        factory, refreshers={}, mark_form_clean=lambda *_: None, bio_codes=[],
        mode_state={'value': 'standard', 'handler': None, 'has_content': None},
        on_open_event=lambda _: None)

ui.run(host='127.0.0.1', port=int(sys.argv[1]), show=False, reload=False)
"""


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("next")
    db_url = f"sqlite:///{tmp / 'test.db'}"
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", db_url)
    upgrade(cfg, "head")
    engine = create_engine(db_url)
    with Session(engine) as s, s.begin():
        now = "2026-01-01T00:00:00"
        s.add(Taxon(scientific_name="Otiorhynchus", taxon_rank="genus",
                    nomenclatural_code="ICZN", created_at=now, updated_at=now))
        if not s.query(BiologicalRelationship).count():
            s.add(BiologicalRelationship(name="collected from", created_at=now, updated_at=now))
        for r in s.query(Repository):
            r.is_default = 0
        s.flush()
        s.add(Repository(collection_code="TEST", collection_full_name="Test Collection",
                         is_default=1, created_at=now, updated_at=now))
        s.flush()
        reserve_sequential_codes(s, "TEST", 5)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    log_path = tmp / "server.log"
    with log_path.open("w") as log:
        proc = subprocess.Popen([sys.executable, "-c", _SERVER, str(port), db_url],
                                cwd=REPO, stdout=log, stderr=subprocess.STDOUT)
        try:
            deadline = time.monotonic() + 30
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


@pytest.fixture
def open_page(server):
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chromium")
        page = browser.new_page(viewport={"width": 1300, "height": 1000})
        page.set_default_timeout(8000)

        def _open(layout):
            page.goto(server[0] + layout)
            page.wait_for_function("window.did_handshake")
            return page
        yield _open
        browser.close()


def _pick_taxon(page, placeholder):
    page.get_by_placeholder(placeholder).filter(visible=True).fill("Otiorhynchus")
    page.locator(".tw-dropdown-item:visible").first.click()


def _button(page, name):
    return page.get_by_role("button", name=name, exact=True).filter(visible=True)


REQUIRED, RECOMMENDED = re.compile("btn-required"), re.compile("btn-recommended")


def _outline(page, label):
    """red / orange / None: the colour of the field's border."""
    return page.evaluate("""label => {
        const f = [...document.querySelectorAll('.tp-dig-root input')].find(e =>
          e.getClientRects().length && [e.ariaLabel, e.placeholder].some(t => t?.startsWith(label)));
        return {'rgb(198, 40, 40)': 'red', 'rgb(180, 83, 9)': 'orange'}[
          getComputedStyle(f.closest('.q-field').querySelector('.q-field__control'), ':before')
            .borderTopColor] || null; }""", label)


def test_next_blocks_adds_and_recommends(open_page, server):
    page = open_page("single_card")
    nxt, save = _button(page, "Next"), _button(page, "Save specimen")
    note, chip = page.locator(".ready-note:visible"), page.locator(".tp-step-chip")

    expect(nxt).to_have_class(REQUIRED)
    expect(note).to_contain_text("Identifier code is missing")
    assert _outline(page, "identifier") == "red" and _outline(page, "specimens") is None
    nxt.click()
    expect(page.get_by_label("identifier *")).to_be_focused()        # stays, cursor in the field
    page.locator(".tp-step-chip.active").click()
    page.locator(".section-label:visible").first.click()
    page.keyboard.press("Escape")
    page.evaluate("document.activeElement.blur()")
    page.keyboard.press("ArrowRight")                                # the way past it
    expect(chip.nth(1)).to_have_class(re.compile("active"))
    expect(chip.nth(0)).to_have_class(re.compile("step-required"))

    expect(note).to_contain_text("Taxon name is missing")
    assert _outline(page, "Enter genus") == "red" and _outline(page, "qualifier") is None
    nxt.click()
    expect(page.get_by_placeholder("Enter genus")).to_be_focused()
    _pick_taxon(page, "Enter genus")
    expect(nxt).not_to_have_class(REQUIRED)
    nxt.click()                                                      # adds and moves on
    expect(chip.nth(2)).to_have_class(re.compile("active"))
    expect(chip.nth(1)).to_have_class(re.compile("step-ok"))

    expect(nxt).to_have_class(RECOMMENDED)
    expect(note).to_contain_text("6 recommended fields are empty")
    for field in ("latitude", "longitude", "country", "stateProvince", "municipality",
                  "eventDate", "recordedBy"):
        assert _outline(page, field) == "orange", field
    assert _outline(page, "locality") is None
    page.get_by_label("latitude").fill("47.5")
    page.get_by_label("eventDate", exact=True).fill("2024-05-06")
    page.get_by_label("eventDate", exact=True).blur()
    expect(note).to_contain_text("5 recommended fields are empty")
    assert [_outline(page, f) for f in ("latitude", "longitude", "eventDate")] == [
        None, "orange", None]
    page.get_by_label("latitude").fill("")
    nxt.click()                                                      # orange still works
    expect(chip.nth(2)).to_have_class(re.compile("step-recommended"))

    page.get_by_label("Relationship").click()
    page.locator(".pf-item:visible").first.click()
    expect(note).to_contain_text("Missing: Identifier code · Associated taxon")
    _button(page, "Clear entry").click()
    expect(note).to_have_text(re.compile("Identifier code is missing$"))
    expect(save).to_have_class(REQUIRED)
    save.click()                                                     # goes to what is missing
    expect(chip.nth(0)).to_have_class(re.compile("active"))
    expect(page.get_by_label("identifier *")).to_be_focused()
    page.get_by_label("identifier *").click()
    page.locator(".q-menu .q-item").first.click()
    expect(nxt).not_to_have_class(REQUIRED)

    chip.nth(3).click()
    page.get_by_label("Relationship").click()
    page.locator(".pf-item:visible").first.click()
    page.get_by_text("Show animals too").click()
    _pick_taxon(page, "Type plant")
    expect(save).to_have_class(RECOMMENDED)
    save.click()                                                     # adds the association
    page.get_by_role("button", name="Save anyway").click()
    expect(page.get_by_text("Last saved")).to_be_attached()
    expect(chip.nth(0)).to_have_class(re.compile("active"))
    with server[1].connect() as c:
        counts = [c.execute(text(f"SELECT count(*) FROM {t}")).scalar() for t in
                  ("collection_object", "biological_association")]
        dets = c.execute(text("SELECT count(*) FROM taxon_determination "
                              "WHERE collection_object_id IS NOT NULL")).scalar()
    assert counts == [1, 1] and dets == 1


def test_a_half_entered_second_identification_blocks(open_page):
    page = open_page("normal")
    save, note = _button(page, "Save specimen"), page.locator(".ready-note:visible")
    expect(note).to_have_text(re.compile("Missing: Identifier code · Taxon name$"))
    _pick_taxon(page, "Enter genus")
    expect(note).to_have_text(re.compile("Identifier code is missing$"))
    page.get_by_role("button", name="Add identification").click()
    remarks = page.get_by_label("remarks", exact=True).filter(visible=True)
    remarks.fill("worn")
    expect(note).to_have_text(re.compile("Missing: Identifier code · Taxon name$"))
    save.click()
    expect(page.get_by_text("Select an identifier code first.")).to_be_visible()
    _button(page, "Clear entry").click()
    expect(remarks).to_have_value("")
    expect(note).to_have_text(re.compile("Identifier code is missing$"))


def test_what_is_required_comes_first_and_alone():
    b = [{"what": "Identifier code", "text": "Identifier code is missing"},
         {"what": "Taxon name", "text": "Taxon name is missing"}]
    assert summary(b[:1], ["Date"]) == ("required", "Identifier code is missing")
    assert summary(b, []) == ("required", "Missing: Identifier code · Taxon name")
    assert summary([], ["Coordinates", "Date"]) == ("recommended", "Recommended: Coordinates, date")
    assert summary([], ["Date"], in_view=True) == ("recommended", "1 recommended field is empty")
    assert summary([], []) == ("", "")


def test_every_recommended_field_can_be_outlined():
    assert set(_RECOMMENDED_FIELDS) == set(missing_event_fields({}, recorded_by=False))
