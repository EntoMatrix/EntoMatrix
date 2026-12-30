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
from playwright.sync_api import TimeoutError as PlaywrightTimeout
from playwright.sync_api import expect, sync_playwright
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from tests.server_log import read_log
from app.models import BiologicalRelationship, CollectingEvent, Repository, Taxon
from app.services import events, persons
from app.services import repositories as repo_svc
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

from app.services import inaturalist as inat
async def _observations(ids):
    known = {
        1: inat.Observation(1, 'Otiorhynchus', 'ICZN', '2026-05-17', '', 47.46213, 11.25087, 12, False, 'Ann Example', 'genus'),
        2: inat.Observation(2, 'Novus novus', 'ICZN', '2026-05-18', '', 47.5, 11.3, 25000, True, 'Max Beispiel', 'complex')}
    def photo(n, by, licence):
        return inat.File('Image', f'https://static.inaturalist.org/{n}', '/static/beetle_white.png', by, licence,
                         f'https://www.inaturalist.org/photos/{n}', f'iNaturalist {n}.png')
    known[5] = inat.Observation(5, 'Otiorhynchus', 'ICZN', '2026-05-17', '', 47.46213, 11.25087, 12, False, 'Ann Example', 'genus',
        files=(photo(51, 'Max Beispiel', 'CC BY-NC'), photo(52, 'Ann Example', 'CC BY'),
               photo(53, 'Max Beispiel', 'All rights reserved'), photo(54, 'Broken', 'CC0')))
    known[6] = __import__('dataclasses').replace(known[5], id=6)
    if 500 in ids:
        raise inat.LookupFailed('iNaturalist did not answer in time. Try again.')
    return [known[i] for i in ids if i in known], [i for i in ids if i not in known]
inat.fetch = _observations
async def _photo(file):
    import asyncio
    await asyncio.sleep(2)
    if file.photographer == 'Broken':
        raise inat.LookupFailed('iNaturalist did not send the file')
    return b'photo ' + file.name.encode()
inat.download = _photo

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
tw.is_configured = lambda: True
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

# The Catalogue of Life without a network.
from app.services import col
def _col_answer(request):
    import httpx
    path = request.url.path.split('/dataset/3LR')[1]
    robur = {'id': 'R', 'status': 'accepted', 'label': 'Quercus robur L.', 'name': {
        'scientificName': 'Quercus robur', 'authorship': 'L.', 'rank': 'species',
        'genus': 'Quercus', 'code': 'botanical'}}
    if path == '/nameusage/suggest':
        if 'offline' in str(request.url):
            raise httpx.ConnectError('no network')
        return httpx.Response(200, json=[
            {'match': 'Quercus pedunculata Hoffm.', 'usageId': 'P', 'rank': 'species', 'context': 'Fagaceae',
             'status': 'synonym', 'acceptedName': 'Quercus robur', 'nomCode': 'botanical'},
            {'match': 'Quercus dubia X.', 'usageId': 'D', 'rank': 'species', 'context': 'Fagaceae',
             'status': 'ambiguous synonym', 'acceptedName': 'Quercus robur', 'nomCode': 'botanical'}])
    if path == '/nameusage/P':
        return httpx.Response(200, json={'id': 'P', 'status': 'synonym', 'label': 'Quercus pedunculata Hoffm.',
            'accepted': robur, 'name': {'scientificName': 'Quercus pedunculata', 'authorship': 'Hoffm.',
            'rank': 'species', 'genus': 'Quercus', 'code': 'botanical'}})
    return httpx.Response(200, json=[{'name': 'Fagaceae', 'rank': 'family'},
                                     {'name': 'Quercus', 'authorship': 'L.', 'rank': 'genus'}])
def _col_client():
    import httpx
    return httpx.AsyncClient(transport=httpx.MockTransport(_col_answer))
col._client = _col_client

@ui.page('/plant-search')
def plants_page():
    taxon_search.get_config = lambda: dataclasses.replace(real(), plant_source='col')
    state = taxon_search.build_taxon_search(factory, sources=('local', 'plants'))
    chosen = ui.label().props('data-testid=chosen')
    ui.timer(0.1, lambda: chosen.set_text(f"chosen {state['taxon_id']}"))

# As in the app: on a slow computer the browser may be away for a moment, and after the usual
# 3 seconds NiceGUI would load the page anew, without what was entered.
from app.services.session_resume import RECONNECT_SECONDS
@ui.page('/{layout}', reconnect_timeout=RECONNECT_SECONDS)
def page(layout: str):
    digitize_tab.get_config = lambda: dataclasses.replace(real(), digitize_layout=layout)
    add_map_assets()
    ui.add_head_html(f'<style>{theme_tokens.CSS}</style>')
    for css in (form_section.CSS, ready_button.CSS, step_keys.HEAD_HTML):
        ui.add_head_html(css)
    handle = digitize_tab.build_digitize_tab(
        factory, refreshers={}, mark_form_clean=lambda *_: None, bio_codes=[],
        mode_state=(mode := {'value': 'standard', 'handler': None, 'has_content': None}),
        on_open_event=lambda _: None)
    def switch(value):
        mode['value'] = value
        mode['handler'](value)
    for value in ('standard', 'visiting', 'mounting', 'observation'):
        ui.button('To ' + value, on_click=lambda v=value: switch(v))
    from app.ui.start_at_event import start_at_event
    where = ui.label('').props('data-testid=where')
    modes = [(m, l, 'science', '') for m, l in (('standard', 'Standard'), ('mounting', 'Mounting Session'),
             ('visiting', 'Digitize other Collection'), ('observation', 'Field occurrence'))]
    for eid in (1, 999):
        ui.button(f'Objects for event {eid}', on_click=lambda i=eid: start_at_event(
            i, digitize=handle, modes=modes, set_mode=lambda m: m == mode['value'] or switch(m), show=lambda: where.set_text(f"in {mode['value']}")))
    ui.button('Start loan', on_click=lambda: (switch('visiting'), handle['start_loan'](1)))

async def _place(lat, lon):
    return {'country': 'Germany', 'country_code': 'DE', 'state': 'Bavaria', 'state_code': 'DE-BY',
            'county': 'Garmisch-Partenkirchen',
            'municipality': 'Mittenwald', 'island': ''}
from pathlib import Path
from app.services import media
media.media_dir = lambda: Path(sys.argv[3])                 # never the real media store
from app.ui import collecting_event_form
from app.services import locate
locate.geocoding.lookup = _place
locate.offline_maps.installed = dict        # not the maps of whoever runs the tests

ui.run(host='127.0.0.1', port=int(sys.argv[1]), show=False, reload=False)
"""


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("next")
    db_url = f"sqlite:///{tmp / 'test.db'}"
    (media_dir := tmp / "media").mkdir()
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
        repo_svc.create_repository(s, collection_code="EXM", collection_full_name="Example Museum",
                                   catalog_number_prefix="EXM-")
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
        reserve_sequential_codes(s, "TEST-", 5)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    log_path = tmp / "server.log"
    with log_path.open("w") as log:
        proc = subprocess.Popen([sys.executable, "-c", _SERVER, str(port), db_url,
                                 str(media_dir)],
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
            assert "Traceback" not in read_log(log_path), log_path.read_text()[-3000:]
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
    """The list stayed shut twice at GitHub (2026-12-27) and never here: a failure tells what the page did."""
    page.evaluate("""() => { window.seen = []; for (const kind of ['focusin', 'focusout', 'input'])
        document.addEventListener(kind, e => seen.push([Math.round(performance.now()), kind,
            e.target.placeholder || e.target.ariaLabel || e.target.tagName, e.target.value]), true); }""")
    page.get_by_placeholder(placeholder).filter(visible=True).fill("Otiorhynchus")
    try:
        page.locator(".tw-dropdown-item:visible").first.click()
    except PlaywrightTimeout:
        pytest.fail("no list of names: " + str(page.evaluate("""() => ({now: Math.round(performance.now()), seen,
            focus: document.activeElement.placeholder || document.activeElement.ariaLabel,
            fields: [...document.querySelectorAll('input')].filter(e => e.getClientRects().length)
                .map(e => [e.placeholder || e.ariaLabel, e.value]),
            lists: [...document.querySelectorAll('[data-term]')]
                .map(e => [e.dataset.term, e.style.display, e.innerText.slice(0, 60)])})""")))


def _button(page, name):
    return page.get_by_role("button", name=name, exact=True).filter(visible=True)


REQUIRED, RECOMMENDED = re.compile("btn-required"), re.compile("btn-recommended")


def _outline(page, label):
    """red / orange / None: the colour of the field's border."""
    return page.evaluate("""label => {
        const f = [...document.querySelectorAll('.tp-dig-root input')].find(e =>
          e.getClientRects().length && [e.ariaLabel, e.placeholder].some(t => t?.startsWith(label)));
        return {'rgb(198, 40, 40)': 'red', 'rgb(172, 78, 8)': 'orange'}[
          getComputedStyle(f.closest('.q-field').querySelector('.q-field__control'), ':before')
            .borderTopColor] || null; }""", label)


def _expect_outline(page, label, colour):
    """The colour fades in, on a slow computer later than one thinks."""
    for _ in range(50):
        if _outline(page, label) == colour:
            return
        page.wait_for_timeout(100)
    assert _outline(page, label) == colour, label


def test_next_blocks_adds_and_recommends(open_page, server):
    page = open_page("single_card")
    nxt, save = _button(page, "Next"), _button(page, "Save collection object")
    note, chip = page.locator(".ready-note:visible"), page.locator(".tp-step-chip")

    expect(nxt).to_have_class(REQUIRED)
    expect(note).to_contain_text("Identifier code is missing")
    assert _outline(page, "identifier") == "red" and _outline(page, "individuals") is None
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
    expect(nxt).to_have_class(RECOMMENDED)
    expect(note).to_contain_text("2 recommended fields are empty")
    for field in ("identifiedBy", "dateIdentified"):
        _expect_outline(page, field, "orange")
    nxt.click()                                                      # adds and moves on
    expect(chip.nth(2)).to_have_class(re.compile("active"))
    expect(chip.nth(1)).to_have_class(re.compile("step-recommended"))

    expect(nxt).to_have_class(RECOMMENDED)
    expect(note).to_contain_text("6 recommended fields are empty")
    for field in ("latitude", "longitude", "country", "stateProvince", "municipality",
                  "eventDate", "recordedBy"):
        _expect_outline(page, field, "orange")
    assert _outline(page, "locality") is None
    page.get_by_label("latitude").fill("47.5")
    page.get_by_label("eventDate", exact=True).fill("2021-05-06")
    page.get_by_label("eventDate", exact=True).blur()
    expect(note).to_contain_text("5 recommended fields are empty")
    page.wait_for_timeout(500)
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
    expect(page.get_by_role("dialog").filter(visible=True)).to_contain_text(
        "Identification is missing Identified by, Date identified")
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
    _expect_outline(page, "municipality", None)


def test_a_button_that_is_not_ready_stays_readable_under_the_mouse(open_page):
    page = open_page("normal")
    save = _button(page, "Save collection object")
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
    save, note = _button(page, "Save collection object"), page.locator(".ready-note:visible")
    expect(note).to_have_text(re.compile("Missing: Identifier code · Taxon name$"))
    _pick_taxon(page, "Enter genus")
    expect(note).to_have_text(re.compile("Identifier code is missing$"))
    page.get_by_role("button", name="Add identification").click()
    remarks = page.get_by_label("remarks", exact=True).filter(visible=True)
    remarks.fill("worn")
    expect(note).to_have_text(re.compile("Missing: Identifier code · Taxon name$"))
    save.click()
    expect(page.get_by_text("Select an identifier code first.")).to_be_visible()
    page.locator(".ready-note:visible + .boxed-btn").click()             # the one beside Save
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


def _rows(server, sql, **values):
    with server[1].connect() as c:
        return c.execute(text(sql), values).all()


def _choose_collection(page):
    page.get_by_label("Collection *").click()
    page.locator(".pf-item:visible").filter(has_text="Example Museum").first.click()


def _replace_number(page, text_):
    """As a person does it. ``text_``: what is behind the prefix."""
    number = page.get_by_label("catalogNumber").filter(visible=True)
    number.click()
    page.wait_for_timeout(100)
    page.keyboard.press("ControlOrMeta+a")
    page.keyboard.press("Backspace")
    page.keyboard.type(text_)
    expect(number).to_have_value(text_)


def _locked(page):
    return page.locator(".field-locked:visible")


def test_the_event_search_opens_its_list_and_takes_the_cursor_from_nobody(open_page):
    """While the button's tooltip fades in, Quasar puts off its own focus(): the list stayed shut,
    and the late cursor left the field the user had gone on to."""
    page = open_page("normal")
    button = page.get_by_role("button", name="Reuse existing event")
    box = page.get_by_label("Search events to reuse")
    button.click()
    expect(page.locator(".q-menu .q-item").filter(has_text="Reused place")).to_be_visible()
    expect(box).to_be_focused()
    button.click()                                                   # closes the search
    expect(box).to_be_hidden()

    page.mouse.move(0, 0)
    expect(page.locator(".q-tooltip")).to_have_count(0)
    # On to another field as soon as the search box has been given the cursor.
    page.evaluate("""() => { const run = window.requestAnimationFrame, field = [...document.querySelectorAll(
            'input[aria-label="locality"]')].find(f => f.offsetParent);
        (function look() { const box = document.querySelector('input[aria-label^="Search events to reuse"]');
            box?.offsetParent ? setTimeout(() => field.focus(), 60) : run(look); })(); }""")
    button.click()
    page.wait_for_timeout(900)
    expect(page.get_by_label("locality", exact=True)).to_be_focused()


def test_nothing_is_carried_over_and_an_event_can_be_reused(open_page, server):
    page = open_page("normal")
    page.get_by_role("button", name="To visiting").click()
    before = _rows(server, "SELECT count(*) FROM collecting_event")[0][0]
    _choose_collection(page)
    number = page.get_by_label("catalogNumber").filter(visible=True)
    expect(number).to_have_value("")
    number.press_sequentially("R-1")
    page.get_by_label("dateIdentified").filter(visible=True).fill("1987-06-05")
    page.get_by_label("municipality").fill("Mittenwald")
    page.get_by_label("eventDate", exact=True).fill("2024-06-15")
    _save_with_name(page)
    expect(page.get_by_text("Last saved")).to_be_attached()

    expect(page.get_by_label("municipality")).to_have_value("")
    expect(page.get_by_label("dateIdentified").filter(visible=True)).to_have_value("")
    expect(page.get_by_label("Collection *")).to_be_visible()
    page.get_by_role("button", name="Reuse existing event").click()
    page.get_by_label("Search events to reuse").fill("Mittenwald")
    page.locator(".q-menu .q-item").first.click()
    expect(page.get_by_label("municipality")).to_have_value("Mittenwald")
    _choose_collection(page)
    expect(number).to_have_value("")
    number.press_sequentially("R-2")
    _save_with_name(page)
    expect(page.get_by_label("municipality")).to_have_value("")

    saved = _rows(server, 'SELECT collecting_event_id FROM collection_object '
                          'WHERE "dwc:catalogNumber" IN (\'EXM-R-1\', \'EXM-R-2\')')
    assert len(saved) == 2 and saved[0] == saved[1]
    assert _rows(server, "SELECT count(*) FROM collecting_event")[0][0] == before + 1


def test_a_locked_collection_stays_until_unlocked(open_page, server):
    page = open_page("normal")
    page.get_by_role("button", name="To visiting").click()
    lock, bar = page.get_by_role("button", name="Lock collection"), page.get_by_role(
        "button", name="Locked: Example Museum")
    expect(lock).to_be_hidden()                                      # nothing to lock yet
    expect(_locked(page)).to_have_count(0)
    _choose_collection(page)
    lock.click()
    expect(_locked(page)).to_contain_text("Example Museum")
    expect(bar).to_be_visible()

    page.evaluate("""() => { window.shakes = 0; const a = Element.prototype.animate;
        Element.prototype.animate = function (...x) {
            if (this.textContent === 'lock') window.shakes++; return a.apply(this, x); }; }""")
    _locked(page).click()                                            # an attempt to change it
    page.wait_for_function("window.shakes === 1")
    _replace_number(page, "L-1")
    _pick_taxon(page, "Enter genus")
    _button(page, "Save collection object").click()
    page.get_by_role("button", name="Save anyway").click()
    expect(page.get_by_text("Last saved")).to_be_attached()
    expect(_locked(page)).to_contain_text("Example Museum")
    expect(page.get_by_label("catalogNumber").filter(visible=True)).to_have_value("")
    page.wait_for_function("window.shakes === 2")                    # reminds after the save

    # Renamed elsewhere: follow it, or the next save would create the old name again.
    with server[1].begin() as c:
        c.execute(text("UPDATE repository SET collection_full_name = 'Example Museum Vienna' "
                       "WHERE collection_full_name = 'Example Museum'"))
    expect(_locked(page)).to_contain_text("Example Museum Vienna")
    with server[1].begin() as c:
        c.execute(text("UPDATE repository SET collection_full_name = 'Example Museum' "
                       "WHERE collection_full_name = 'Example Museum Vienna'"))
    expect(_locked(page)).not_to_contain_text("Vienna")

    page.get_by_role("button", name="To standard").click()           # another mode: let go
    expect(bar).to_be_hidden()
    page.get_by_role("button", name="To visiting").click()
    expect(_locked(page)).to_have_count(0)
    expect(page.get_by_label("Collection *")).to_be_visible()


def test_looked_up_fields_are_marked_until_changed(open_page):
    page = open_page("normal")
    marks = page.locator(".filled-mark:visible")
    page.get_by_label("latitude").fill("47.442")
    page.get_by_label("longitude").fill("11.261")
    page.get_by_role("button", name="Detect location").click()
    expect(page.get_by_label("municipality")).to_have_value("Mittenwald")
    expect(marks).to_have_count(4)                                   # no admin. region or island: not filled
    page.get_by_label("municipality").fill("Krün")
    expect(marks).to_have_count(3)


def test_mounting_marks_the_default_person_and_date(open_page):
    page = open_page("normal")
    page.get_by_role("button", name="To mounting").click()
    page.get_by_role("button", name="Set identification").first.click()
    marks = page.locator(".filled-mark:visible")
    expect(marks).to_have_count(1)                                   # no default person set here
    page.get_by_label("dateIdentified").filter(visible=True).fill("2020")
    expect(marks).to_have_count(0)


def test_the_prefix_stands_in_front_and_the_number_is_typed_behind_it(open_page, server):
    page = open_page("normal")
    page.get_by_role("button", name="To visiting").click()
    number = page.get_by_label("catalogNumber").filter(visible=True)
    prefix = page.locator(".number-prefix").filter(visible=True)
    expect(prefix).to_have_count(0)
    page.get_by_label("Collection *").click()
    page.keyboard.type("Example")
    expect(page.locator(".pf-item:visible")).to_have_count(2)        # it, and "add Example"
    page.keyboard.press("Enter")                                     # on to the number …
    expect(number).to_be_focused()
    page.keyboard.type("77", delay=50)                               # … and type at once
    expect(prefix).to_have_text("EXM-")
    expect(number).to_have_value("77")
    page.get_by_role("button", name="Lock collection").click()
    _save_with_name(page)
    expect(number).to_have_value("")                                 # ready for the next one
    expect(prefix).to_have_text("EXM-")

    status = page.get_by_text("Last saved")
    first = status.text_content()
    _save_with_name(page)                                            # the prefix alone: no number
    expect(status).not_to_have_text(first)
    _replace_number(page, "exm-78")                                  # pasted with it, in another case
    page.keyboard.press("Tab")
    expect(number).to_have_value("78")
    page.get_by_role("button", name="Unlock collection").click()
    page.locator(".pf-clear-btn:visible").first.click()
    expect(prefix).to_have_count(0)                                  # it goes with the collection
    expect(number).to_have_value("78")
    saved = [r[0] for r in _rows(server, 'SELECT "dwc:catalogNumber" FROM collection_object '
                                         'ORDER BY id DESC LIMIT 2')]
    assert saved == [None, "EXM-77"]


def _slow_answers(page, ms):
    """What the server sends arrives ``ms`` later, in its order, as when the computer is busy."""
    page.evaluate("""ms => { const s = window.socket, now = s.onevent;
        s.onevent = function (p) { setTimeout(() => now.call(this, p), ms); }; }""", ms)


@pytest.mark.parametrize("ms", [60, 400])
@pytest.mark.parametrize("how", ["enter", "mouse"])
def test_a_number_typed_before_the_server_answers_is_kept(open_page, server, how, ms):
    """The prefix comes from the server, late: it stands in front of what was typed until then (#187)."""
    page = open_page("normal")
    page.get_by_role("button", name="To visiting").click()
    number = page.get_by_label("catalogNumber").filter(visible=True)
    page.get_by_label("Collection *").click()
    page.keyboard.type("Example")
    row = page.locator(".pf-item:visible")
    # The list for the whole word: the one for "Exampl" has two rows as well.
    expect(page.locator(".pf-dropdown:visible")).to_have_attribute("data-term", "Example")
    expect(row).to_have_count(2)
    _slow_answers(page, ms)
    if how == "enter":
        page.keyboard.press("Enter")
    else:
        row.first.click()
        number.click()
    expect(number).to_be_focused()
    digits = f"{'4' if how == 'enter' else '5'}{ms}12"
    page.keyboard.type(digits, delay=15)
    page.keyboard.press("Tab")
    page.wait_for_timeout(2 * ms + 300)                              # all answers are there
    expect(number).to_have_value(digits)
    expect(page.locator(".number-prefix").filter(visible=True)).to_have_text("EXM-")
    _save_with_name(page)
    expect(number).to_have_value("")                                 # the collection is not locked
    assert _rows(server, 'SELECT "dwc:catalogNumber" FROM collection_object ORDER BY id DESC LIMIT 1')[0][0] \
        == f"EXM-{digits}"


def test_a_number_that_was_there_first_stays_and_gets_the_prefix(open_page):
    page = open_page("normal")
    page.get_by_role("button", name="To visiting").click()
    number = page.get_by_label("catalogNumber").filter(visible=True)
    number.fill("alt 7")
    _choose_collection(page)
    expect(page.locator(".number-prefix").filter(visible=True)).to_have_text("EXM-")
    expect(number).to_have_value("alt 7")


def test_a_prefix_changed_meanwhile_is_followed(open_page, server):
    page = open_page("normal")
    page.get_by_role("button", name="To visiting").click()
    number, prefix = page.get_by_label("catalogNumber").filter(visible=True), page.locator(".number-prefix")
    _choose_collection(page)
    number.fill("12")
    change = "UPDATE namespace SET catalog_number_prefix = :p WHERE name = 'EXM'"
    with server[1].begin() as c:
        c.execute(text(change), {"p": "NEW-"})
    try:
        expect(prefix.filter(visible=True)).to_have_text("NEW-")
        expect(number).to_have_value("12")
        number.fill("")
        _incremental(server, 1)
        plus = page.get_by_role("button", name="Add previous number +1", exact=True)
        number.fill("41")
        plus.click()
        expect(page.locator(".count-chip:visible")).to_contain_text("NEW-41")
        with server[1].begin() as c:
            c.execute(text(change), {"p": "NEWER-"})
        expect(prefix.filter(visible=True)).to_have_text("NEWER-")
        expect(page.locator(".count-chip:visible")).to_have_count(0)        # the series had the old one
        expect(number).to_have_value("41")
    finally:
        with server[1].begin() as c:
            c.execute(text(change), {"p": "EXM-"})
        _incremental(server, 0)


def _save_with_name(page):
    _pick_taxon(page, "Enter genus")
    _button(page, "Save collection object").click()
    page.get_by_role("button", name="Save anyway").click()


def test_plus_one_counts_on_from_the_last_number(open_page, server):
    page = open_page("normal")
    page.get_by_role("button", name="To visiting").click()
    number = page.get_by_label("catalogNumber").filter(visible=True)
    plus, stop = (page.get_by_role("button", name=n, exact=True)
                  for n in ("Add previous number +1", "Stop adding +1"))
    chip = page.locator(".count-chip:visible")
    expect(plus).to_be_hidden()                                      # no collection yet
    _choose_collection(page)
    expect(number).to_have_value("")                             # nothing by itself
    expect(plus).to_be_hidden()                                      # not set for this collection
    with server[1].begin() as c:
        c.execute(text("UPDATE repository SET catalog_number_incremental = 1 "
                       "WHERE collection_full_name = 'Example Museum'"))
    expect(plus).to_be_visible()
    _replace_number(page, "C-098")
    plus.click()                                                     # a typed number stays
    expect(number).to_have_value("C-098")
    expect(_locked(page)).to_have_count(1)                           # same collection
    expect(chip).to_contain_text("EXM-C-098")
    _save_with_name(page)
    expect(number).to_have_value("C-099")
    _replace_number(page, "C-998")                                         # corrected: on from there
    _save_with_name(page)
    expect(number).to_have_value("C-999")

    stop.click()
    expect(number).to_have_value("")
    expect(chip).to_have_count(0)
    plus.click()                                                     # from the database
    expect(number).to_have_value("C-999")
    _replace_number(page, "")                                              # one without a number
    expect(chip).to_contain_text("no number")
    _save_with_name(page)
    expect(number).to_have_value("C-999")

    _replace_number(page, "C-097")                                         # runs into a taken one
    _save_with_name(page)
    expect(number).to_have_value("C-098")
    expect(page.locator(".count-taken:visible")).to_have_count(1)
    expect(page.locator(".count-taken-note:visible")).to_have_text(
        "EXM-C-098 already exists in this collection")
    before = _rows(server, "SELECT count(*) FROM collection_object")
    _pick_taxon(page, "Enter genus")
    _button(page, "Save collection object").click()
    page.wait_for_timeout(800)
    assert _rows(server, "SELECT count(*) FROM collection_object") == before

    page.get_by_role("button", name="Unlock collection").click()     # lets go of both
    expect(plus).to_be_visible()
    expect(number).to_have_value("")


def test_mounting_marks_the_missing_identification_and_taxon(open_page):
    page = open_page("normal")
    page.get_by_role("button", name="To mounting").click()
    open_it = page.get_by_role("button", name="Set identification").filter(visible=True)
    expect(open_it).to_have_class(re.compile("boxed-recommended"))
    open_it.click()
    dialog, apply_ = page.locator(".det-dialog"), page.get_by_role("button", name="Apply", exact=True)
    expect(apply_).to_have_class(re.compile("btn-required"))
    colour = """() => getComputedStyle(document.querySelector('.det-dialog .q-field'
        + ':has([placeholder^="Enter genus"]) .q-field__control'), ':before').borderColor"""
    page.wait_for_timeout(500)                                       # the colour fades in
    red = page.evaluate(colour)
    apply_.click()
    expect(dialog).to_be_visible()                                   # refused
    dialog.get_by_placeholder("Enter genus").fill("Otior")
    page.locator(".tw-dropdown-item:visible").first.click()
    expect(apply_).not_to_have_class(re.compile("btn-required"))
    page.wait_for_timeout(500)
    assert page.evaluate(colour) != red
    apply_.click()
    expect(dialog).to_have_count(0)
    expect(page.get_by_role("button", name="Set identification").filter(visible=True)).to_have_count(0)


def test_mounting_saves_an_unidentified_specimen_after_asking(open_page, server):
    page = open_page("normal")
    page.get_by_role("button", name="To mounting").click()
    count = "SELECT (SELECT count(*) FROM collection_object), " \
            "(SELECT count(*) FROM taxon_determination WHERE collection_object_id IS NOT NULL)"
    objects, dets = _rows(server, count)[0]
    last = _rows(server, "SELECT coalesce(max(id), 0) FROM print_queue")[0][0]
    save = page.get_by_role("button", name="Save collection objects and print labels")
    save.click()
    question = page.locator(".q-dialog").get_by_text("Row 1 has no identification", exact=True)
    expect(question).to_be_visible()
    page.get_by_role("button", name="Cancel").click()
    expect(question).to_have_count(0)
    assert _rows(server, count)[0] == (objects, dets)
    save.click()
    page.get_by_role("button", name="Save anyway").click()
    expect(page.get_by_text("Saved 1 collection object")).to_be_visible()
    assert _rows(server, count)[0] == (objects + 1, dets)
    assert sorted(r[0] for r in _rows(
        server, "SELECT label_type FROM print_queue WHERE id > :i", i=last)) == ["data", "identifier"]


def _stage_event_media(page, name):
    """Attach a file to the event in the form; the text is its name."""
    page.locator("button", has=page.get_by_text("collections", exact=True)) \
        .filter(visible=True).last.click()
    page.locator(".q-dialog input[type=file]").set_input_files(
        {"name": name, "mimeType": "text/plain", "buffer": name.encode()})
    expect(page.locator(".q-dialog").get_by_text(name).last).to_be_visible()
    page.locator(".q-dialog").get_by_role("button", name="Close").click()
    expect(page.locator(".q-dialog")).to_have_count(0)


_EVENT_MEDIA = """SELECT e."dwc:locality" FROM media_attachment a JOIN media m ON m.id = a.media_id
    JOIN collecting_event e ON e.id = a.collecting_event_id WHERE m.original_filename = :name"""


@pytest.mark.parametrize("button, saved", [
    ("Save collection objects and print labels", "Saved 1 collection object"),
    ("Save event only", "Saved collecting event")])
def test_mounting_saves_the_events_media(open_page, server, button, saved):
    """#177: it was dropped, and stayed in the button."""
    page = open_page("normal")
    page.get_by_role("button", name="To mounting").click()
    name = button.split()[1] + ".txt"
    page.get_by_label("locality", exact=True).filter(visible=True).fill(name)
    _stage_event_media(page, name)
    page.get_by_role("button", name=button).click()
    page.locator(".q-dialog").get_by_role("button", name="Save anyway").click()   # incomplete
    expect(page.get_by_text(saved)).to_be_visible()
    assert _rows(server, _EVENT_MEDIA, name=name) == [(name,)]


def test_a_decimal_comma_becomes_a_point(open_page):
    page = open_page("normal")
    lat, lon = (page.get_by_label(n).filter(visible=True) for n in ("latitude", "longitude"))
    lat.press_sequentially("48,137", delay=150)              # slowly: nothing changes meanwhile
    expect(lat).to_have_value("48,137")
    lat.press("Tab")
    expect(lat).to_have_value("48.137")
    expect(lon).to_have_value("")
    lon.fill("11,575")
    lon.press("Tab")
    expect(lon).to_have_value("11.575")
    lat.fill("47,1; 12,2")
    lat.press("Tab")
    expect(lat).to_have_value("47.1")
    expect(lon).to_have_value("12.2")
    lat.fill("48,137,11")                                    # could be read in two ways
    lat.press("Tab")
    expect(page.get_by_role("button", name="Detect location")).to_be_disabled()
    expect(lat).to_have_value("48,137,11")


def test_pasted_coordinates(open_page):
    page = open_page("normal")
    page.wait_for_timeout(1000)                              # the paste hook installs itself
    lat, lon, unc = (page.get_by_label(n).filter(visible=True)
                     for n in ("latitude", "longitude", "uncertainty m"))

    def paste(text):
        page.evaluate("""text => { const t = document.createElement('textarea');
            const f = document.activeElement; document.body.append(t); t.value = text;
            t.select(); document.execCommand('copy'); t.remove(); f.focus(); }""", text)
        page.keyboard.press("ControlOrMeta+V")
    lat.press_sequentially("-")
    paste("33,9")                                            # behind the minus, not over it
    expect(lat).to_have_value("-33,9")
    lat.press("Tab")
    expect(lat).to_have_value("-33.9")
    lat.click()
    paste("48.137\t11.575\t250")                             # the app's own Copy buttons
    expect(lat).to_have_value("48.137")
    expect(lon).to_have_value("11.575")
    expect(unc).to_have_value("250")


@pytest.mark.parametrize("answer, attached", [("Save without them", 0), ("Add them to event", 1)])
def test_media_for_a_reused_event_is_asked_about(open_page, server, answer, attached):
    page = open_page("normal")
    page.get_by_role("button", name="To mounting").click()
    name = f"reused{attached}.txt"
    _stage_event_media(page, name)
    page.get_by_role("button", name="Reuse existing event").click()
    page.get_by_label("Search events to reuse").fill("Reused place")
    page.locator(".q-menu .q-item").first.click()
    expect(page.get_by_label("locality", exact=True)).to_have_value("Reused place")
    page.get_by_role("button", name="Save collection objects and print labels").click()
    window = page.locator(".q-dialog", has_text="Add media to an existing event?")
    window.get_by_role("button", name=answer).click()
    expect(window).to_have_count(0)
    page.locator(".q-dialog").get_by_role("button", name="Save anyway").click()
    expect(page.get_by_text("Saved 1 collection object")).to_be_visible()
    assert _rows(server, _EVENT_MEDIA, name=name) == [("Reused place",)] * attached


def _incremental(server, on):
    with server[1].begin() as c:
        c.execute(text("UPDATE repository SET catalog_number_incremental = :on "
                       "WHERE collection_full_name = 'Example Museum'"), {"on": on})


def test_plus_one_keeps_to_its_series(open_page, server):
    _incremental(server, 1)
    page = open_page("normal")
    page.get_by_role("button", name="To visiting").click()
    number = page.get_by_label("catalogNumber").filter(visible=True)
    _choose_collection(page)
    _replace_number(page, "7098")
    page.get_by_role("button", name="Add previous number +1", exact=True).click()
    _save_with_name(page)
    expect(number).to_have_value("7099")
    _replace_number(page, "odd 5")                                   # a single other one
    _save_with_name(page)
    expect(number).to_have_value("7099")

    page.get_by_role("button", name="Stop adding +1", exact=True).click()
    _replace_number(page, "D-098")
    page.get_by_role("button", name="Add previous number +1", exact=True).click()
    _save_with_name(page)
    expect(number).to_have_value("D-099")
    _replace_number(page, "D-")                                  # only the digits deleted
    expect(page.locator(".count-chip:visible")).to_contain_text("no number")
    _save_with_name(page)
    expect(number).to_have_value("D-099")
    assert _rows(server, 'SELECT "dwc:catalogNumber" FROM collection_object '
                         'ORDER BY id DESC LIMIT 1') == [(None,)]
    _incremental(server, 0)


def test_reuse_locality_takes_the_place_of_the_event_that_is_chosen_already(open_page, server):
    with Session(server[1]) as s, s.begin():
        ev = events.create_collecting_event(s, locality="Taken moor", municipality="Moorstadt", event_date="2020-03-19",
                                            field_number="F 7", **persons.recorded_by_ids(s, "Ada Moor")).id
        persons.create_person(s, full_name="A. Moor | B. Moor")                 # an old entry
    page = open_page("normal")
    chip, where = page.locator(".ev-chip"), page.get_by_label("locality", exact=True)
    date, number = page.get_by_label("eventDate", exact=True), page.get_by_label("fieldNumber")
    town = page.get_by_label("municipality")
    who = page.locator(".pf-selected-display", has_text="recordedBy").locator(".pf-selected-content").filter(visible=True)
    again = page.get_by_role("button", name="Reuse locality")
    search = page.get_by_label("Search localities")

    def choose(how):
        page.get_by_role("button", name=how).first.click()
        page.get_by_label("Search events to").fill("Taken moor")
        page.locator(".q-menu .q-item").first.click()
        expect(date).to_have_value("2020-03-19")
        expect(who).to_have_text("Ada Moor")

    def is_new_event_there(day):
        expect(chip).to_have_text(re.compile(f"Locality from #{ev}"))
        expect(where).to_have_value("Taken moor")
        expect(town).to_have_value("Moorstadt")
        expect(date).to_have_value(day)
        expect(number).to_have_value("")
        expect(who).to_have_count(0)
        expect(where).to_be_editable()
        expect(page.get_by_text("Detach & copy to edit")).to_have_count(0)
        expect(search).to_be_hidden()

    choose("Reuse existing event")
    again.click()
    is_new_event_there("")
    again.click()                                                               # another place, perhaps
    expect(search).to_be_visible()

    choose("Detach and copy")
    expect(chip).to_have_text(re.compile(f"Copied from #{ev}"))
    date.fill("2021-04-05")
    date.press("Tab")
    again.click()
    is_new_event_there("2021-04-05")                                            # typed for the new event: it stays

    choose("Detach and copy")
    page.locator(".pf-selected-display", has_text="recordedBy").locator(".pf-clear-btn").click()
    page.get_by_label("recordedBy").first.fill("A. Moor")
    page.locator(".pf-item:visible", has_text="A. Moor | B. Moor").first.click()
    again.click()
    expect(chip).to_have_text(re.compile("Locality from"))
    expect(who).to_have_text("A. Moor | B. Moor")                              # one old entry, not two people

    choose("Detach and copy")
    town.fill("Elsewhere")
    town.press("Tab")
    again.click()                                                               # its place is no longer that of the event
    expect(search).to_be_visible()
    expect(town).to_have_value("Elsewhere")
    expect(date).to_have_value("2020-03-19")


def test_collection_objects_are_added_from_an_event_in_records(open_page, server):
    """#203."""
    page = open_page("normal")
    start, window = page.get_by_role("button", name="Objects for event 1", exact=True), page.locator(".mode-window")
    where, locality = page.get_by_test_id("where"), page.get_by_label("locality", exact=True).filter(visible=True)
    start.click()
    expect(window.get_by_role("button")).to_have_count(4)                       # no field occurrence; Cancel
    window.get_by_role("button", name="Digitize other Collection").click()
    expect(where).to_have_text("in visiting")
    expect(page.get_by_text("Collecting event #1 is chosen.")).to_be_visible()
    there = _rows(server, 'SELECT "dwc:locality" FROM collecting_event WHERE id = 1')[0][0]
    expect(locality).to_have_value(there)
    expect(page.get_by_text("Detach & copy to edit").filter(visible=True)).to_have_count(1)     # linked, not copied
    search = page.get_by_label("Search events to reuse…").filter(visible=True)
    expect(page.locator("button.active", has_text="Reuse existing event").filter(visible=True)).to_have_count(1)
    expect(search).to_have_value(re.compile(re.escape(there)))                  # as if it was picked there
    page.get_by_role("button", name="Map", exact=True).filter(visible=True).click()             # locked there, too
    overlay = page.locator(".mp-overlay:visible")
    expect(overlay.get_by_text("No coordinates")).to_be_visible()
    overlay.locator(".leaflet-container").click(position={"x": 200, "y": 300})
    page.wait_for_timeout(400)
    expect(page.locator(".leaflet-marker-icon:visible")).to_have_count(0)
    overlay.get_by_role("button", name="Done").click()
    expect(page.get_by_text("Detach & copy to edit").filter(visible=True)).to_have_count(1)     # still linked
    start.click()                                                               # only the event: nothing would be lost
    window.get_by_role("button", name="Mounting Session").click()
    expect(where).to_have_text("in mounting")
    expect(locality).to_have_value(there)
    start.click()
    window.get_by_role("button", name="Standard").click()
    expect(where).to_have_text("in standard")

    refused = page.get_by_text("Digitization holds data that is not saved. Save or clear it first.")
    name = page.get_by_placeholder("Enter genus").filter(visible=True)
    name.fill("Otiorhynchus su")                                                # typed, not picked
    page.wait_for_timeout(500)
    start.click()
    expect(refused).to_be_visible()
    expect(window).to_have_count(0)
    expect(name).to_have_value("Otiorhynchus su")
    expect(refused).to_have_count(0, timeout=9000)
    page.get_by_role("button", name="To standard").click()
    page.get_by_text("Details", exact=True).filter(visible=True).click()
    page.get_by_label("lifeStage").filter(visible=True).click()
    page.get_by_role("option", name="larva").click()
    start.click()
    expect(refused).to_be_visible()
    page.get_by_role("button", name="To visiting").click()
    _choose_collection(page)
    page.get_by_role("button", name="Lock collection").click()
    start.click()
    window.get_by_role("button", name="Digitize other Collection").click()
    expect(locality).to_have_value(there)
    expect(_locked(page)).to_have_count(1)                                      # stays in the mode that is open
    start.click()
    expect(window.locator(".dlg-enter")).to_have_text(re.compile("Digitize other Collection"))      # Enter keeps it
    window.get_by_role("button", name="Cancel").click()
    page.get_by_role("button", name="To standard").click()
    page.get_by_role("button", name="Objects for event 999").click()
    window.get_by_role("button", name="Mounting Session").click()
    expect(page.get_by_text("That event no longer exists.")).to_be_visible()
    expect(where).to_have_text("in visiting")                                   # stays in Records
    expect(page.get_by_role("button", name="Save collection object")).to_be_visible()           # and Digitize as it was


def test_a_number_typed_in_full_before_its_collection_gets_no_second_prefix(open_page, server):
    page = open_page("normal")
    page.get_by_role("button", name="To visiting").click()
    _replace_number(page, "EXM-F-1")
    page.keyboard.press("Tab")
    page.wait_for_timeout(300)
    _choose_collection(page)
    _save_with_name(page)
    expect(page.get_by_label("catalogNumber").filter(visible=True)).to_have_value("")
    assert _rows(server, 'SELECT "dwc:catalogNumber" FROM collection_object ORDER BY id DESC LIMIT 1') == [("EXM-F-1",)]


def test_a_number_may_begin_like_its_prefix(open_page, server):
    change = ("UPDATE namespace SET catalog_number_prefix = :p WHERE id = "
              "(SELECT namespace_id FROM repository WHERE collection_full_name = 'Example Museum')")
    _incremental(server, 1)
    with server[1].begin() as c:
        c.execute(text(change), {"p": None})
    try:
        page = open_page("normal")
        page.get_by_role("button", name="To visiting").click()
        number, prefix = page.get_by_label("catalogNumber").filter(visible=True), page.locator(".number-prefix")
        _choose_collection(page)
        _replace_number(page, "MM0012")                                # from before there was a prefix
        _save_with_name(page)
        expect(number).to_have_value("")
        with server[1].begin() as c:
            c.execute(text(change), {"p": "M"})
        _choose_collection(page)                                       # it was not locked
        expect(prefix.filter(visible=True)).to_have_text("M")
        page.get_by_role("button", name="Add previous number +1", exact=True).click()
        expect(number).to_have_value("M0013")
        number.click()
        page.keyboard.press("Tab")                                     # leaving the field cuts nothing
        page.wait_for_timeout(300)
        expect(number).to_have_value("M0013")
        _save_with_name(page)
        expect(number).to_have_value("M0014")
        assert _rows(server, 'SELECT "dwc:catalogNumber" FROM collection_object ORDER BY id DESC LIMIT 1') == [("MM0013",)]
    finally:
        with server[1].begin() as c:
            c.execute(text(change), {"p": "EXM-"})
        _incremental(server, 0)


def test_what_is_added_stands_out_with_the_current_identification_on_top(open_page):
    page = open_page("normal")
    rows, date = page.locator(".added:visible"), page.get_by_label("dateIdentified", exact=True)
    for day in ("1987", "2020-05-01"):
        _pick_taxon(page, "Enter genus")
        date.filter(visible=True).fill(day)
        page.get_by_role("button", name="Add identification").click()
        expect(rows.filter(has_text=day)).to_have_count(1)
    expect(rows).to_contain_text(["2020-05-01", "1987"])         # entered second, but current
    expect(rows.first).to_have_class(re.compile("added--current"))
    expect(rows.first.locator("i:not(.q-icon)")).to_have_text("Otiorhynchus")
    add = page.get_by_role("button", name="Add identification")
    assert rows.first.bounding_box()["y"] > add.bounding_box()["y"]        # below the input
    rows.nth(1).get_by_role("button", name="Set current").click()
    expect(rows).to_contain_text(["1987", "2020-05-01"])
    rows.nth(1).get_by_role("button", name="Edit identification").click()
    expect(date.filter(visible=True).last).to_have_value("2020-05-01")    # the row clicked
    rows.first.get_by_role("button", name="Remove identification").click()    # the current one
    expect(rows).to_have_count(1)
    expect(rows).to_contain_text("2020-05-01")
    expect(rows).to_have_class(re.compile("added--current"))                 # takes its place
    page.get_by_label("Relationship").filter(visible=True).click()
    page.locator(".pf-item:visible").filter(has_text="collected from").click()
    page.get_by_placeholder("Type plant").filter(visible=True).fill("Fagus")
    page.locator(".tw-dropdown-item:visible").first.click()
    page.get_by_role("button", name="Add association").click()
    plant = rows.filter(has_text="collected from")
    expect(plant.locator("i:not(.q-icon)")).to_have_text("Fagus")
    entry = page.get_by_role("button", name="Add association")
    assert plant.bounding_box()["y"] > entry.bounding_box()["y"]           # below the input
    plant.get_by_role("button", name="Remove association").click()
    expect(plant).to_have_count(0)


def test_person_and_date_of_an_identification_are_recommended(open_page):
    page = open_page("normal")
    checks = page.get_by_text("Identified by is missing", exact=True)
    expect(page.get_by_text("Taxon name is missing", exact=True).first).to_be_visible()
    expect(checks).to_have_count(0)                              # nothing before there is a name
    _pick_taxon(page, "Enter genus")
    expect(checks).to_be_visible()
    page.get_by_label("dateIdentified", exact=True).filter(visible=True).fill("2020-05-01")
    expect(page.get_by_text("Date identified is missing", exact=True)).to_have_count(0)
    page.get_by_role("button", name="Add identification").click()
    expect(page.locator(".added:visible")).to_have_count(1)
    expect(checks).to_be_visible()                               # still true of the added one


def test_an_open_edit_keeps_the_step_from_being_done(open_page):
    page = open_page("single_card")
    page.get_by_label("identifier *").click()
    page.locator(".q-menu .q-item").first.click()
    _button(page, "Next").click()
    _pick_taxon(page, "Enter genus")
    page.get_by_role("button", name="Add identification").click()
    page.get_by_role("button", name="Edit identification").click()
    page.locator(".added-edit").get_by_label("remarks").fill("x")
    expect(page.get_by_text("An identification is still being edited").filter(visible=True).first).to_be_visible()
    page.get_by_role("button", name="Cancel editing").click()
    expect(page.get_by_text("An identification is still being edited").filter(visible=True)).to_have_count(0)


def test_the_edit_form_is_scrolled_to_below_the_header(open_page):
    page = open_page("normal")
    page.set_viewport_size({"width": 1400, "height": 500})
    _pick_taxon(page, "Enter genus")
    page.get_by_role("button", name="Add identification").click()
    pencil = page.get_by_role("button", name="Edit identification")
    page.evaluate("document.documentElement.style.setProperty('--tp-header-h', '110px')")
    page.evaluate("document.body.style.paddingTop = '110px'")      # the room the header takes in the app
    pencil.evaluate("b => window.scrollBy(0, b.getBoundingClientRect().top - 200)")
    form = page.locator(".added-edit")
    pencil.evaluate("b => b.click()")                  # as it stands: Playwright would scroll first
    expect(form).to_be_visible()
    page.wait_for_function("""() => { const y = document.querySelector('.added-edit').getBoundingClientRect().top;
        const same = y === window._y; window._y = y; return same; }""", polling=300)
    assert form.bounding_box()["y"] >= 110


def test_save_asks_about_an_older_identification_without_a_date_too(open_page):
    page = open_page("normal")
    page.get_by_label("identifier *").click()
    page.locator(".q-menu .q-item").first.click()
    _pick_taxon(page, "Enter genus")
    page.get_by_label("dateIdentified", exact=True).filter(visible=True).fill("2020-05-01")
    page.get_by_label("identifiedBy", exact=True).filter(visible=True).fill("Ann Holder")
    expect(page.locator(".pf-item:visible", has_text="Ann Holder")).to_be_visible()
    page.keyboard.press("Enter")
    page.get_by_role("button", name="Add identification").click()
    expect(page.locator(".added:visible")).to_have_count(1)
    expect(page.locator(".added:visible")).to_contain_text("det. Ann Holder")
    _pick_taxon(page, "Enter genus")                             # a second one, without either
    page.get_by_role("button", name="Save collection object").click()
    expect(page.get_by_role("dialog").filter(visible=True)).to_contain_text(
        "Identification is missing Identified by, Date identified")
    page.get_by_role("dialog").get_by_role("button", name="Cancel").click()


def _permits(server, *inputs):
    from app.services import permits
    with Session(server[1]) as s, s.begin():
        return [permits.save_permit(s, None, i).id for i in inputs]


def _drop_permits(server):
    with server[1].begin() as c:
        c.execute(text("PRAGMA foreign_keys = ON"))
        c.execute(text("DELETE FROM permit"))


def _choose_permit(page, title):
    field = page.get_by_label("permits / projects").filter(visible=True)
    field.click()
    page.locator(".q-menu .q-item").filter(has_text=title).first.click()
    page.keyboard.press("Escape")


def test_permits_in_the_specimen_form(open_page, server):
    from app.services.permits import PermitInput, TaxonRow
    page = open_page("normal")
    page.get_by_role("button", name="To visiting").click()
    expect(page.get_by_label("Collection *")).to_be_visible()
    expect(page.locator(".permit-select:visible")).to_have_count(0)      # none exists yet
    beetle = _taxon_id(server, "Otiorhynchus")
    try:
        manual, _ = _permits(server, PermitInput(title="Loan 7", kind="permit", mode="manual"), PermitInput(
            title="Weevils 1993", kind="permit", date_from="1993-01-01", date_to="1993-12-31",
            include=[TaxonRow(beetle, 3)]))
        expect(page.locator(".permit-select:visible")).to_have_count(1)
        _choose_permit(page, "Loan 7")
        page.get_by_role("button", name="Lock permits").click()
        bar = page.get_by_role("button", name="Locked: Loan 7")
        expect(bar).to_be_visible()
        # At GitHub the cursor once came back here 5 s later: Quasar puts it into a field only when no
        # list or hint is fading any more. So wait for that.
        page.mouse.move(0, 0)
        expect(page.locator(".q-menu, .q-tooltip")).to_have_count(0)
        _choose_collection(page)
        _replace_number(page, "PM-1")
        checks = page.locator(".tp-check")
        _pick_taxon(page, "Enter genus")
        expect(checks).not_to_contain_text("Weevils 1993")               # no date entered yet
        page.get_by_label("eventDate", exact=True).fill("1993-05-06")
        expect(checks).to_contain_text("Covered by: Weevils 1993")
        expect(checks).to_contain_text("Weevils 1993: Otiorhynchus 1 of 3")
        page.get_by_label("individuals").filter(visible=True).fill("4")
        expect(checks).to_contain_text("Weevils 1993: limit reached, Otiorhynchus 4 of 3")
        page.get_by_label("eventDate", exact=True).fill("1992-12-30/1993-01-02")
        expect(checks).to_contain_text("Weevils 1993, to check: Date range")
        _button(page, "Save collection object").click()
        page.get_by_role("button", name="Save anyway").click()
        expect(page.get_by_text("Last saved")).to_be_attached()
        expect(bar).to_be_visible()                                      # stays for the next one
        assert _rows(server, """SELECT p.permit_id, p.decision, c."dwc:catalogNumber"
            FROM permit_specimen p JOIN collection_object c ON c.id = p.collection_object_id""") \
            == [(manual, "added", "EXM-PM-1")]
        page.get_by_role("button", name="To standard").click()           # another mode: let go
        expect(bar).to_be_hidden()
        expect(page.locator(".permit-select:visible .q-chip")).to_have_count(0)
    finally:
        _drop_permits(server)


def test_permits_in_a_mounting_session(open_page, server):
    from app.services.permits import PermitInput
    try:
        manual, = _permits(server, PermitInput(title="Trip", kind="project", mode="manual"))
        page = open_page("normal")
        page.get_by_role("button", name="To mounting").click()
        page.get_by_role("button", name="Add row").click()
        _choose_permit(page, "Trip")
        page.get_by_role("button", name="Save collection objects and print labels").click()
        page.get_by_role("button", name="Save anyway").click()
        expect(page.get_by_text("labels queued for printing")).to_be_visible()
        assert _rows(server, "SELECT count(*) FROM permit_specimen WHERE permit_id = :p",
                     p=manual) == [(2,)]
        expect(page.locator(".permit-select:visible .q-chip")).to_have_count(0)
    finally:
        _drop_permits(server)


def test_a_plant_from_the_catalogue_of_life(open_page, server):
    page = open_page("plant-search")
    field = page.locator(".tw-search-wrap input")
    field.fill("offline")
    expect(page.get_by_text("cannot be reached")).to_be_visible()
    field.fill("Quercus pedun")
    blocked = page.locator(".tw-dropdown-item--blocked")
    expect(blocked).to_contain_text("a synonym of more than one name")
    page.locator(".tw-dropdown-item--wcvp").filter(has_text="Quercus pedunculata").click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_contain_text("Catalogue of Life")
    dialog.get_by_role("button", name="Import").click()
    expect(page.get_by_test_id("chosen")).to_contain_text(re.compile(r"chosen \d+"))
    try:
        assert _rows(server, """SELECT t."dwc:scientificName", a."dwc:scientificName", p."dwc:scientificName"
            FROM taxon t JOIN taxon a ON a.id = t."dwc:acceptedNameUsageID"
            JOIN taxon p ON p.id = t."dwc:parentNameUsageID" """) \
            == [("Quercus pedunculata", "Quercus robur", "Quercus")]
    finally:
        with server[1].begin() as c:                # the other tests know no species of Quercus
            for name in ("Quercus pedunculata", "Quercus robur"):
                c.execute(text('DELETE FROM taxon WHERE "dwc:scientificName" = :n'), {"n": name})


def test_a_number_from_elsewhere_is_saved_with_the_object(open_page, server):
    from app.models import CollectionObject
    page = open_page("normal")
    page.get_by_role("button", name="To visiting").click()
    _choose_collection(page)
    number = page.get_by_label("catalogNumber").filter(visible=True)
    expect(number).to_have_value("")
    number.press_sequentially("900")
    page.get_by_role("button", name="Details").filter(visible=True).first.click()
    page.get_by_label("otherCatalogNumbers", exact=True).filter(visible=True).fill("Z 5")
    expect(page.locator(".ready-note:visible")).to_contain_text("otherCatalogNumbers")
    namespace = page.get_by_label("Namespace", exact=True).filter(visible=True)
    namespace.fill("Zoo")
    page.locator(".pf-item:visible", has_text="Zoo").first.click()                 # not added: Save takes it along
    _save_with_name(page)
    expect(page.get_by_label("otherCatalogNumbers", exact=True).filter(visible=True)).to_have_value("")
    expect(page.locator(".added", has_text="Zoo")).to_have_count(0)                # the next one starts empty
    with Session(server[1]) as s:
        co = s.query(CollectionObject).filter_by(catalog_number="EXM-900").one()
        assert [(r.number, r.namespace.name) for r in co.catalog_numbers] == [("EXM-900", "EXM"), ("Z 5", "Zoo")]
