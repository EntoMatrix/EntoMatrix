"""The shared form parts in a real browser: what is typed in the framed sections arrives in
the state the save paths read, and a closed section says what it holds."""
import json
import re
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

pytest.importorskip("playwright.sync_api")

from alembic.command import upgrade
from alembic.config import Config
from playwright.sync_api import expect, sync_playwright
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.models import BiologicalRelationship, Taxon
from app.ui import main_tabs, dwc_help

REPO = Path(__file__).resolve().parents[1]

_SERVER = """
import json, sys
from nicegui import ui
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from app.ui import dwc_help, form_section, taxon_search
from app.ui.association_entry import build_association_entry
from app.ui.identification_list import build_identification_list
from app.ui.people_field import build_people_field
from app.services.persons import USED_AS_RECORDED_BY
from app.ui.specimen_form import build_specimen_form

async def _nothing(term):
    return []
taxon_search.tw_svc.search_taxon_names = _nothing        # no network
factory = sessionmaker(create_engine(sys.argv[2]))
from app.models import Person

@ui.page('/')
def page():
    ui.add_head_html(form_section.CSS)
    ui.add_head_html(dwc_help.HEAD_HTML)
    build_specimen_form(factory, identifier_policy='edit', initial={
        'individual_count': 1, 'life_stage': 'adult', 'basis_of_record': 'PreservedSpecimen',
        'catalog_number': 'X-1', 'other_catalog_numbers': 'OLD 7'})
    with ui.card().classes('w-full').props('id=ids'):
        dets = build_identification_list(factory)
    with ui.card().classes('w-full').props('id=assoc'):
        codes = ['ICN']
        entry = build_association_entry(factory, codes=codes, on_add=lambda: added.set_text(
            json.dumps([entry['rel_id'](), entry['taxon']['taxon_id'],
                        entry['qualifier']['get_value'](), codes])))
    added = ui.label().props('id=added')
    with ui.card().classes('w-full').props('id=people'):
        people = build_people_field(factory, 'recordedBy', further_label='also recordedBy',
                                    used_in=USED_AS_RECORDED_BY)
        ui.button('load two', on_click=lambda: people['set_value']('Ann One | Bob Two'))
        ui.button('lock', on_click=lambda: people['set_readonly'](True))
        ui.button('people?', on_click=lambda: who.set_text(str(people['get_value']())))
        who = ui.label().props('id=who')
        def save_people():
            with factory() as s, s.begin():
                ids = people['commit'](s)
                saved.set_text(json.dumps([s.get(Person, i).full_name for i in ids]))
        def load_stored():
            with factory() as s, s.begin():
                for name in ('Old | Entry', 'Old', 'Entry'):
                    s.add(Person(full_name=name, created_at='x', updated_at='x'))
            people['set_value'](None, ['Old', 'Entry'])
        ui.button('save people', on_click=save_people)
        ui.button('load stored', on_click=load_stored)
        saved = ui.label().props('id=saved')
    out = ui.label().props('id=out')
    with ui.dialog() as dlg, ui.card():
        ui.label('A window')
    ui.button('window', on_click=dlg.open)
    ui.button('help', on_click=lambda: ui.run_javascript('dwcHelp.toggle()')) \
        .classes('dwc-help-btn')
    ui.button('dump', on_click=lambda: out.set_text(json.dumps(dets['get_dets']())))

ui.run(host='127.0.0.1', port=int(sys.argv[1]), show=False, reload=False)
"""


@pytest.fixture(scope="module")
def url(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("sections")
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
            s.add(BiologicalRelationship(name="feeds on", created_at=now, updated_at=now))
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
        page.set_default_timeout(8000)
        page.goto(url)
        page.wait_for_function("window.did_handshake")
        yield page
        browser.close()


def _pick(page, box, placeholder):
    box.get_by_placeholder(placeholder).fill("Otiorhynchus")
    page.locator(".tw-dropdown-item:visible").first.click()


def _dets(page):
    page.get_by_role("button", name="dump").click()
    expect(page.locator("#out")).not_to_be_empty()
    return json.loads(page.locator("#out").inner_text())


def test_identification_fields_arrive_and_can_be_edited(page):
    box = page.locator("#ids")
    _pick(page, box, "Enter genus")
    box.get_by_label("qualifier").click()
    page.locator(".pf-item:visible", has_text="cf.").click()
    box.get_by_label("dateIdentified").fill("2024-05-06")
    box.get_by_label("remarks").fill("worn")
    box.get_by_role("button", name="Add identification").click()
    row = box.locator(".added").first
    expect(row).to_contain_text("Otiorhynchus")
    det = _dets(page)[0]
    assert (det["identification_qualifier"], det["date_identified"],
            det["identification_remarks"]) == ("cf.", "2024-05-06", "worn")

    box.locator("button", has_text="edit").first.click()
    remarks = box.get_by_label("remarks").filter(visible=True)      # one form, in the place of the new one
    expect(remarks).to_have_count(1)
    expect(remarks).to_have_value("worn")
    expect(box.get_by_text("Edit identification")).to_be_visible()
    expect(box.get_by_text("New identification")).to_be_hidden()
    remarks.fill("very worn")
    box.get_by_role("button", name="Save identification").click()
    expect(box.get_by_text("Edit identification")).to_have_count(0)
    expect(box.get_by_text("New identification")).to_be_visible()
    page.get_by_role("button", name="dump").click()
    expect(page.locator("#out")).to_contain_text("very worn")


def test_association_entry(page):
    box = page.locator("#assoc")
    box.get_by_text("Show animals too").click()
    box.get_by_label("Relationship").click()
    page.locator(".pf-item:visible").first.click()
    _pick(page, box, "Type plant")
    box.get_by_role("button", name="Add association").click()
    expect(page.locator("#added")).not_to_be_empty()
    rel, taxon, qualifier, codes = json.loads(page.locator("#added").inner_text())
    assert rel and taxon and qualifier is None and codes == []


def test_association_is_added_from_the_keyboard(page):
    box = page.locator("#assoc")
    box.get_by_text("Show animals too").click()
    box.get_by_label("Relationship").click()
    page.locator(".pf-item:visible").first.click()
    _pick(page, box, "Type plant")
    box.get_by_label("Qualifier").click()
    page.keyboard.type("cf")
    expect(page.locator(".pf-item:visible")).to_have_count(1)
    page.keyboard.press("Enter")
    expect(box.get_by_role("button", name="Add association")).to_be_focused()
    page.keyboard.press("Enter")
    expect(page.locator("#added")).to_contain_text("cf.")


def test_closed_details_say_what_they_hold(page):
    summary = page.get_by_text("adult · PreservedSpecimen · OLD 7")
    expect(summary).to_be_visible()
    expect(page.get_by_label("otherCatalogNumbers (without namespace)")).to_be_hidden()
    toggle = page.get_by_role("button", name="Details")
    toggle.click()
    page.get_by_label("otherCatalogNumbers (without namespace)").fill("OLD 8")
    toggle.click()
    expect(page.get_by_text("adult · PreservedSpecimen · OLD 8")).to_be_visible()


def test_every_mapped_label_has_an_official_text():
    assert dwc_help.USED == set(dwc_help.TERMS)
    assert all(t["definition"] for t in dwc_help.TERMS.values())


def test_help_mode_explains_the_fields(page):
    pop, shade = page.locator("#dwc-pop"), page.locator("#dwc-shade")
    bubbles = page.locator(".dwc-bubble")
    expect(bubbles).to_have_count(0)

    page.keyboard.press("Alt+Shift+Slash")
    page.locator(".dwc-bubble[data-dwc=individualCount]").hover()
    expect(pop).to_contain_text("The number of individuals present")
    expect(page.locator(".dwc-bubble[data-dwc=preparations]")).to_have_css("opacity", "0")
    link = pop.get_by_role("link")
    expect(link).to_have_attribute("href", "https://dwc.tdwg.org/list/#dwc_individualCount")
    link.hover()
    page.wait_for_timeout(400)
    expect(pop).to_be_visible()                              # the link can be reached

    page.mouse.move(0, 0)
    expect(pop).to_be_hidden()
    page.get_by_label("individuals").fill("3")                 # an explained field stays usable
    expect(shade).to_be_visible()
    page.mouse.click(2, 2)                                   # beside the fields: ends it
    expect(shade).to_have_count(0)
    expect(bubbles).to_have_count(0)

    page.evaluate("dwcHelp.toggle()")
    expect(shade).to_be_visible()
    page.keyboard.press("Escape")
    expect(shade).to_have_count(0)


def test_help_mode_explains_panels_and_unlabelled_values(page):
    page.evaluate("""() => {
        document.body.insertAdjacentHTML('afterbegin', `
          <div style="padding:40px"><div class="rsheet-hd">Collection objects (3)</div>
          <dl class="rsheet-grid"><dt>Life stage</dt><dd>adult</dd></dl>
          <span data-dwc-term="eventDate">2024-08-10</span>
          <div class="seg-btn"><i>grid_view</i>Mounting Session</div></div>`);
        dwcHelp.toggle(); }""")
    pop = page.locator("#dwc-pop")
    for term, title, anchor in (("MaterialEntity", "dwc:MaterialEntity (class)", "dwc_MaterialEntity"),
                                ("lifeStage", "dwc:lifeStage", "dwc_lifeStage"),
                                ("eventDate", "dwc:eventDate", "dwc_eventDate")):
        page.locator(f".dwc-bubble[data-dwc={term}]").first.hover()
        expect(pop.locator("b")).to_have_text(title)
        expect(pop.get_by_role("link")).to_have_attribute(
            "href", f"https://dwc.tdwg.org/list/#{anchor}")
        page.mouse.move(0, 0)
        expect(pop).to_be_hidden()
    page.locator(".dwc-bubble[data-dwc='tab:Mounting Session']").hover()
    expect(pop).to_contain_text("print queue")
    expect(pop.get_by_role("link")).to_have_count(0)


def test_a_choice_list_can_be_used_in_help_mode(page):
    page.evaluate("dwcHelp.toggle()")
    box = page.locator("#ids")
    box.get_by_label("sex").click()
    page.locator(".q-menu .q-item", has_text="female").click()
    expect(page.locator("#dwc-shade")).to_be_visible()
    expect(box.locator(".q-select", has_text="sex")).to_contain_text("female")
    box.get_by_label("qualifier").click()
    page.locator(".pf-item:visible", has_text="aff.").click()
    expect(page.locator("#dwc-shade")).to_be_visible()


def test_the_help_button_under_a_window_only_ends_the_help(page):
    page.get_by_role("button", name="window").click()
    expect(page.get_by_text("A window")).to_be_visible()
    page.wait_for_timeout(400)
    page.keyboard.press("Alt+Shift+Slash")
    expect(page.locator("#dwc-shade")).to_be_visible()
    r = page.locator(".dwc-help-btn").bounding_box()
    page.mouse.click(r["x"] + r["width"] / 2, r["y"] + r["height"] / 2)
    expect(page.locator("#dwc-shade")).to_have_count(0)
    page.wait_for_timeout(400)
    expect(page.get_by_text("A window")).to_be_visible()


def test_help_mode_lights_every_line_of_a_wrapped_value(page):
    dark = page.evaluate("""() => {
        document.body.insertAdjacentHTML('afterbegin', `<div id="wrap" style="width:230px;
          padding:40px;font:14px/20px sans-serif">
          <span data-dwc-term="eventDate">2024-08-10</span> ·
          <span data-dwc-term="recordedBy">leg. Somebody Withalongname</span> ·
          <span data-dwc-term="habitat">edge of a dry oak forest near the river</span> ·
          <span data-dwc-term="samplingProtocol">beating tray</span></div>`);
        dwcHelp.toggle();
        const out = [];
        for (const e of document.querySelectorAll('#wrap span')) for (const r of e.getClientRects())
          for (const x of [.1, .5, .9])
            if (document.elementFromPoint(r.left + r.width * x, r.top + r.height * .6).id === 'dwc-shade')
              out.push(e.dataset.dwcTerm);
        return out; }""")
    assert dark == []
    for term in ("eventDate", "recordedBy", "habitat", "samplingProtocol"):
        expect(page.locator(f".dwc-bubble[data-dwc={term}]").first).to_be_visible()


def test_every_tab_and_mode_is_explained():
    source = (Path(dwc_help.__file__).parent / "main.py").read_text("utf-8")
    tabs = [label for label, _icon in main_tabs._TABS.values()]
    modes = re.findall(r'\n *\("(?:standard|mounting|visiting|observation|assign|bulk|export)",\s*"([^"]+)"', source)
    assert len(modes) == 7 and set(tabs + modes) == set(dwc_help.TABS)


def test_mark_keeps_nothing_as_nothing_and_refuses_an_unknown_term():
    assert dwc_help.mark("eventDate", "") == ""
    with pytest.raises(ValueError):
        dwc_help.mark("eventdate", "x")


def _who(page):
    page.get_by_role("button", name="people?").click()
    return page.locator("#who")


def test_a_second_collector_is_added_and_moves_up(page):
    box = page.locator("#people")
    add = box.get_by_role("button", name="Add another person")
    expect(add).to_be_hidden()                              # nobody yet: nobody to add to
    box.get_by_label("recordedBy", exact=True).fill("Zoe Last")
    page.locator(".pf-item--new:visible").click()
    expect(_who(page)).to_have_text("Zoe Last")
    add.click()
    expect(add).to_be_hidden()
    second = box.get_by_label("also recordedBy")
    expect(second).to_be_focused()
    page.keyboard.type("Zoe Last")                          # the same person is refused
    page.locator(".pf-item--new:visible", has_text="Zoe Last").click()      # not while the list still changes
    expect(page.get_by_text("Zoe Last is already listed.")).to_be_visible()
    page.wait_for_timeout(400)          # a field left by that click empties itself after 0.2 s
    second.fill("Adam First")
    page.locator(".pf-item--new:visible").click()
    expect(_who(page)).to_have_text("Zoe Last | Adam First")
    box.locator(".pf-clear-btn:visible").first.click()      # the first goes: the second moves up
    expect(_who(page)).to_have_text("Adam First")
    expect(box.locator(".pf-clear-btn:visible")).to_have_count(1)


def test_loaded_people_can_be_locked(page):
    box = page.locator("#people")
    page.get_by_role("button", name="load two").click()
    expect(_who(page)).to_have_text("Ann One | Bob Two")
    page.get_by_role("button", name="lock").click()
    expect(box.locator(".pf-clear-btn:visible")).to_have_count(0)
    expect(box.get_by_role("button", name="Add another person")).to_be_hidden()
    expect(box.get_by_text("add Bob Two")).to_be_visible()


def test_two_people_in_one_field_and_stored_people_stay_two(page):
    page.locator("#people").get_by_label("recordedBy", exact=True).fill("Eve Three | Kim Four")
    page.locator(".pf-item--new:visible").click()
    page.get_by_role("button", name="save people").click()
    expect(page.locator("#saved")).to_have_text('["Eve Three", "Kim Four"]')
    page.get_by_role("button", name="load stored").click()      # an old entry "Old | Entry" exists
    page.get_by_role("button", name="save people").click()
    expect(page.locator("#saved")).to_have_text('["Old", "Entry"]')
