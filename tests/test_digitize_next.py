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

from app.models import BiologicalRelationship, CollectingEvent, Repository, Taxon
from app.services.identifiers import reserve_sequential_codes
from app.services.validation import missing_event_fields
from app.ui.digitize_tab import _RECOMMENDED_FIELDS
from app.ui.ready_button import summary

REPO = Path(__file__).resolve().parents[1]

_SERVER = """
import asyncio, dataclasses, sys
from nicegui import app as ng_app, ui
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from app.models import Taxon
from app.ui import digitize_tab, form_section, ready_button, step_keys, taxon_search, theme_tokens
from app.ui.map_picker import add_map_assets

# TaxonWorks without a network: it knows "Quercus robur" (already here as Quercus once
# imported) and "Quercus nova" (new here), and takes a while to send either.
async def _names(term):
    return [{'id': i, 'label': n, 'name': n.split()[1]} for i, n in
            ((1, 'Quercus robur'), (2, 'Quercus nova')) if term in n]
async def _name(tw_id):
    return {'cached': {1: 'Quercus robur', 2: 'Quercus nova'}[tw_id], 'nomenclatural_code': 'icn'}
async def _slow(tw_id):
    await asyncio.sleep(1.5)
    return {'id': tw_id}
async def _no_otu(tw_id):
    return None
def _import(session, tw, **_):
    if tw['id'] == 1:
        return session.query(Taxon).filter_by(scientific_name='Quercus').one()
    now = '2026-01-01T00:00:00'
    taxon = Taxon(scientific_name='Quercus nova', taxon_rank='species',
                  nomenclatural_code='ICN', created_at=now, updated_at=now)
    session.add(taxon)
    session.flush()
    return taxon
tw = taxon_search.tw_svc
tw.search_taxon_names, tw.fetch_taxon_name = _names, _name
tw.fetch_full_classification, tw.fetch_otu_id_for_taxon_name = _slow, _no_otu
taxon_search.svc_taxa.get_or_create_from_tw_data = _import
real = digitize_tab.get_config
factory = sessionmaker(create_engine(sys.argv[2]))
ng_app.add_static_files('/static', 'app/static')

@ui.page('/taxon-search')
def search_page():
    state = taxon_search.build_taxon_search(factory)
    chosen = ui.label().mark('chosen').props('data-testid=chosen')
    ui.timer(0.1, lambda: chosen.set_text(f"chosen {state['taxon_id']}"))
    ui.button('Clear it', on_click=state['clear'])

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
        for name in ("Quercus", "Fagus"):
            s.add(Taxon(scientific_name=name, taxon_rank="genus", nomenclatural_code="ICN",
                        created_at=now, updated_at=now))
        s.add(CollectingEvent(locality="Reused place",
                              created_at=now, updated_at=now))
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


def _taxon_id(server, name):
    with server[1].connect() as c:
        return c.execute(text('SELECT id FROM taxon WHERE "dwc:scientificName" = :n'),
                         {"n": name}).scalar()


def _pick(page, term, name):
    page.locator("input:visible").first.fill(term)
    page.locator(".tw-dropdown-item:visible").filter(has_text=name).first.click()


def test_a_cleared_import_does_not_come_back(open_page, server):
    page = open_page("taxon-search")
    chosen = page.get_by_test_id("chosen")
    _pick(page, "Quercus rob", "Quercus robur")
    expect(chosen).to_have_text("chosen -1")                         # importing
    page.get_by_role("button", name="Clear it").click()
    page.wait_for_timeout(2200)                                      # it has arrived by now
    expect(chosen).to_have_text("chosen None")

    _pick(page, "Quercus rob", "Quercus robur")                      # left alone it is chosen
    expect(chosen).to_have_text(f"chosen {_taxon_id(server, 'Quercus')}")


def test_another_taxon_replaces_a_running_import(open_page, server):
    page = open_page("taxon-search")
    chosen, fagus = page.get_by_test_id("chosen"), _taxon_id(server, "Fagus")
    _pick(page, "Quercus rob", "Quercus robur")
    page.get_by_role("button", name="Clear it").click()
    _pick(page, "Fagus", "Fagus")
    expect(chosen).to_have_text(f"chosen {fagus}")
    page.wait_for_timeout(2200)
    expect(chosen).to_have_text(f"chosen {fagus}")
    expect(page.locator(".tw-selected-content")).to_contain_text("Fagus")


def test_an_import_cleared_while_its_window_is_open_is_not_applied(open_page, server):
    page = open_page("taxon-search")
    _pick(page, "Quercus nov", "Quercus nova")
    apply = page.get_by_role("button", name="Apply import")
    expect(apply).to_be_visible()
    page.get_by_role("button", name="Clear it", include_hidden=True).dispatch_event("click")
    expect(page.get_by_test_id("chosen")).to_have_text("chosen None")
    apply.click()
    expect(page.get_by_text("Not imported")).to_be_visible()
    expect(page.get_by_test_id("chosen")).to_have_text("chosen None")
    assert _taxon_id(server, "Quercus nova") is None


def test_a_reused_events_empty_fields_are_named(open_page):
    page = open_page("single_card")
    page.locator(".tp-step-chip").nth(2).click()
    page.get_by_role("button", name="Reuse existing event").click()
    page.get_by_label("Search events to reuse").fill("Reused place")
    page.locator(".q-menu .q-item").first.click()
    expect(page.locator(".ready-note:visible")).to_contain_text(
        "Recommended: Coordinates, country, state/province, municipality, date, recorded by")
    assert _outline(page, "municipality") is None


def test_a_button_that_is_not_ready_stays_readable_under_the_mouse(open_page):
    page = open_page("normal")
    save = _button(page, "Save specimen")
    expect(save).to_have_class(REQUIRED)
    save.hover()
    page.wait_for_timeout(500)
    colour, background = save.evaluate(
        "b => [getComputedStyle(b).color, getComputedStyle(b).backgroundColor]")
    assert colour == "rgb(198, 40, 40)"
    alpha = re.search(r"(?:, |/ )([\d.]+)\)$", background)
    assert float(alpha.group(1)) <= 0.15, background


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
