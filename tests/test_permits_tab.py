"""The tab Permits & Projects in a real browser, on a small database made for the test."""
import re
import json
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

from tests.helpers import renumber
from app.models import CollectionObject, Permit, PermitSpecimen, Repository, Taxon, TaxonDetermination
from app.services import events, field_occurrence, permits, persons
from app.services.permits import PermitInput, TaxonRow
from app.services.vocabularies import disposition_vocab
from tests.server_log import read_log

REPO = Path(__file__).resolve().parents[1]
NOW = "2026-01-01T00:00:00"
SEARCH = "Search collection objects and field occurrences to add"
AREA = "POLYGON ((11.0 47.0, 11.2 47.0, 11.2 47.1, 11.0 47.1, 11.0 47.0))"

_SERVER = """
import sys
from pathlib import Path
from nicegui import app as ng_app, ui
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from app import config
from app.services import file_manager
from app.ui import dialog_keys, form_section, permits_tab, ready_button, record_summary, taxon_search, theme_tokens
from app.ui import specimen_map
from app.ui.map_picker import add_map_assets
from app.services import media as media_svc, regions
from app.services.permit_area import from_wkt

tmp = Path(sys.argv[3])
regions.boundaries_dir = lambda: tmp
loaded = []
def _region(name, kind, source, wkt):
    from dataclasses import replace
    return regions.Region(name, kind, 'Austria', 'AT', source, replace(from_wkt(wkt), name=name, source=source + ', a licence'))
async def _search(query):                                # no network
    if query == 'offline':
        raise regions.LookupFailed('no connection.')
    return [] if query == 'nowhere' else [
        _region('Karwendel', 'Nature reserve', 'OpenStreetMap', 'POLYGON ((11 47, 11.12 47, 11.12 47.1, 11 47.1, 11 47))')]
async def _load_country(code, on_progress):
    on_progress('3 MB')
    loaded.append(code)
regions.search, regions.load_country = _search, _load_country
regions.loaded_countries = lambda: list(loaded)
regions.search_loaded = lambda query: [
    _region('Tirol', 'Level 1', 'geoBoundaries 2020', 'POLYGON ((10 46.8, 13 46.8, 13 47.6, 10 47.6, 10 46.8))')] if loaded else []
media_svc.media_dir = lambda: tmp / 'media'
__import__('os').environ['ENTOMATRIX_SAVE_TO'] = str(tmp / 'reports')
from app.ui import loan_page
file_manager.reveal = lambda path: None
async def _nothing(term):
    return []
taxon_search.tw_svc.search_taxon_names = _nothing        # no network
factory = sessionmaker(create_engine(sys.argv[2]))
explored, found = [None], [None]
def family(name='Curculionidaea'):
    from app.models import Taxon
    from app.services import explore
    with factory() as s:
        chip = next(f for f in explore.search_facets(s, name) if f.kind == 'taxon')
        return {'groups': [{'op': 'and', 'facets': [explore.chip_dict(chip)]}], 'id_scope': ['current']}
def seen():
    from app.models import FieldOccurrence
    with factory() as s:
        return [i for i, in s.query(FieldOccurrence.id)]
ng_app.add_static_files('/static', 'app/static')

@ui.page('/')
def page(dark: bool = False):
    ui.dark_mode(dark)
    ui.add_head_html(f'<style>{theme_tokens.CSS}</style>')
    for css in ( form_section.CSS, ready_button.CSS, record_summary.CSS,
                dialog_keys.HEAD_HTML, specimen_map.HEAD_HTML):
        ui.add_head_html(css)
    ui.add_head_html('<style>body{background:var(--tp-base-background)}.q-card{background:var(--tp-base-foreground)}'
                     '.section-label{font-size:.75rem;font-weight:700;letter-spacing:.1em;text-transform:uppercase}</style>')
    ui.query('body').classes('dark' if dark else '')
    add_map_assets()
    opened = ui.label().props('id=opened')
    tab = permits_tab.build_permits_tab(factory, {}, on_open_specimen=lambda i: opened.set_text(f'open {i}'),
                                        on_open_observation=lambda i: opened.set_text(f'field occurrence {i}'),
                                        on_digitize_loan=lambda i: opened.set_text(f'digitize {i}'),
                                        on_export=lambda source: opened.set_text(f'export {source}'),
                                        explore_records=lambda: explored[0],
                                        explore_filter=lambda: found[0])
    ui.button('filter number', on_click=lambda: found.__setitem__(0, {'id_scope': ['current'], 'groups': [
        {'op': 'and', 'facets': [{'kind': 'catalog_numbers', 'key': ['TST-1'], 'label': 'TST-1', 'tag': 'Catalog number'}]}]}))
    ui.button('filter family', on_click=lambda: found.__setitem__(0, family()))
    tab['on_shown']()
    def repoint():
        from app.models import Taxon
        from app.services import stored_filters
        with factory() as s, s.begin():
            old = family()['groups'][0]['facets'][0]['key']
            stored_filters.repoint(s, 'taxon', old, s.query(Taxon.id).filter(Taxon.id != old).order_by(Taxon.id).first()[0])
    ui.button('repoint', on_click=repoint)
    ui.button('filter Explore', on_click=lambda: explored.__setitem__(0, ([1, 2], seen())))
    ui.button('dirty?', on_click=lambda: opened.set_text(str(tab['has_content']())))

@ui.page('/records')
def records():
    add_map_assets()
    ui.add_head_html(specimen_map.HEAD_HTML)
    ui.add_head_html(f'<style>{theme_tokens.CSS}</style>')
    ui.add_head_html(form_section.CSS)
    from app.ui.records_tab import build_records_tab
    handle = build_records_tab(factory)
    ui.button('open 5', on_click=lambda: handle['open_specimen'](5))

@ui.page('/batch')
def batch():
    from app.ui.batch_tab import build_batch_tab
    ui.add_head_html(f'<style>{theme_tokens.CSS}</style>')
    ui.add_head_html(form_section.CSS)
    import logging
    logging.getLogger('app.ui.refresh_all').disabled = True     # 'broken' fails on purpose
    told = ui.label().props('id=told')
    found = [None]
    handle = build_batch_tab(factory, {'broken': lambda: 1 / 0,
                                       'twsync': lambda: told.set_text('export plan dropped')},
                             show_in_explore=lambda chips: told.set_text(str(chips)),
                             explore_records=lambda: found[0])
    ui.button('filter none', on_click=lambda: found.__setitem__(0, ([], [7])))
    ui.button('filter 1 2', on_click=lambda: found.__setitem__(0, ([1, 2], [7])))
    ui.button('shown', on_click=lambda: handle['on_shown']())
    ui.button('send everything', on_click=lambda: handle['add'](list(range(1, 4001))))
    ui.button('send 4 5', on_click=lambda: handle['add']([4, 5]))
    ui.button('send 1 2', on_click=lambda: handle['add']([1, 2]))
    ui.button('send all', on_click=lambda: handle['add']([1, 2, 3, 99]))

ui.run(host='127.0.0.1', port=int(sys.argv[1]), show=False, reload=False)
"""


def _fill(s: Session) -> None:
    ids = {}
    for name, rank, parent, author in (
            ("Coleopteraa", "order", None, None), ("Carabidaea", "family", "Coleopteraa", None),
            ("Curculionidaea", "family", "Coleopteraa", None), ("Carabusa", "genus", "Carabidaea", None),
            ("Carabusa auronitens", "species", "Carabusa", "Fabricius, 1792"),
            ("Otiora", "genus", "Curculionidaea", None),
            ("Otiora armadillo", "species", "Otiora", "(Rossi, 1792)")):
        t = Taxon(scientific_name=name, name_element=name.split()[-1], taxon_rank=rank,
                  scientific_name_authorship=author, nomenclatural_code="ICZN",
                  parent_name_usage_id=ids.get(parent), created_at=NOW, updated_at=NOW)
        s.add(t)
        s.flush()
        ids[name] = t.id
    for r in s.query(Repository):
        r.is_default = 0
    s.flush()
    repo = Repository(collection_full_name="Test", collection_code="TST", is_default=1,
                      created_at=NOW, updated_at=NOW)
    s.add(repo)
    s.flush()
    for i, (name, count, day, lat, lon, unc) in enumerate((
            ("Carabusa auronitens", 2, "2024-06-15", 47.05, 11.05, 100),
            ("Otiora armadillo", 3, "2024-06-15", 47.06, 11.15, 100),
            ("Otiora armadillo", 1, "2024-07-01", 47.05, 11.19, 3000),
            (None, 1, "2024-07-01", 47.05, 11.1, 100),
            ("Otiora armadillo", 1, "2019-07-01", 47.05, 11.1, 100)), start=1):
        ev = events.create_collecting_event(
            s, event_date=day, decimal_latitude=lat, decimal_longitude=lon, locality=f"Place {i}",
            coordinate_uncertainty_in_meters=unc, **persons.recorded_by_ids(s, "Ann Holder"))
        co = CollectionObject(catalog_number=f"TST-{i}", repository_id=repo.id, individual_count=count,
                              basis_of_record="PreservedSpecimen", collecting_event_id=ev.id,
                              created_at=NOW, updated_at=NOW)
        s.add(co)
        s.flush()
        if name:
            s.add(TaxonDetermination(collection_object_id=co.id, taxon_id=ids[name], is_current=1,
                                     created_at=NOW, updated_at=NOW))
    permits.save_permit(s, None, PermitInput(
        title="Alps, beetles", kind="permit", type="collecting permit", reference_number="EX-1", issued_by="Office",
        date_from="2024-04-01", date_to="2024-10-31", area_wkt=AREA, area_name="alps.gpkg",
        people=[persons.get_or_create_person(s, full_name="Ann Holder").id],
        include=[TaxonRow(ids["Coleopteraa"]), TaxonRow(ids["Carabidaea"], 1),
                 TaxonRow(ids["Curculionidaea"], 4)]))
    permits.save_permit(s, None, PermitInput(title="Weevil project", kind="project", mode="manual"))


@pytest.fixture
def world(tmp_path):
    db_url = f"sqlite:///{tmp_path / 'test.db'}"
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", db_url)
    upgrade(cfg, "head")
    engine = create_engine(db_url)
    with Session(engine) as s, s.begin():
        _fill(s)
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
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="chromium")
            page = browser.new_page(viewport={"width": 1360, "height": 1000})
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            url = f"http://127.0.0.1:{port}/"
            page.route("**/*", lambda r: r.continue_() if r.request.url.startswith(url) else r.abort())
            page.goto(url)
            page.wait_for_function("window.did_handshake")
            yield page, engine, tmp_path
            browser.close()
            assert errors == []
        assert "Traceback" not in read_log(log_path), read_log(log_path)[-3000:]
    finally:
        proc.terminate()
        proc.wait(timeout=10)


def _open(page, title: str) -> None:
    page.get_by_role("button", name=title).click()
    expect(page.locator(".pm-item--on")).to_contain_text(title)
    expect(page.locator(".text-xl")).to_have_text(title)


def _decisions(engine) -> list:
    with Session(engine) as s:
        return [(d.collection_object_id, d.decision) for d in s.query(PermitSpecimen)]


def _expect_decisions(engine, wanted: list) -> None:
    """The page can look finished a moment before the database is."""
    for _ in range(30):
        if _decisions(engine) == wanted:
            return
        time.sleep(0.1)
    assert _decisions(engine) == wanted


def test_page_groups_and_decisions(world):
    page, engine, _ = world
    _open(page, "Alps, beetles")
    expect(page.locator(".pm-item--on")).to_contain_text("5 collection objects · 2 to check · over the limit")
    expect(page.locator(".pm-lim").nth(0)).to_contain_text("2 of 1")
    expect(page.locator(".pm-lim").nth(1)).to_contain_text("3 of 4 +2?")
    expect(page.locator(".pm-lim").nth(1)).to_contain_text("Over the limit if all 2 to check count")
    expect(page.locator(".pm-map .sp-area")).to_have_count(1)
    expect(page.locator(".sp-dot--check")).to_have_count(2)
    expect(page.locator(".pm-row")).to_have_count(2)
    page.get_by_role("button", name="To check 2").click()
    expect(page.locator(".pm-row").nth(0)).to_contain_text("circle (3 km) crosses the border")
    expect(page.locator(".pm-row").nth(1)).to_contain_text("No identification")
    page.locator(".pm-row").nth(0).get_by_role("button", name="Count it").click()
    expect(page.get_by_role("button", name="To check 1")).to_be_visible()     # redrawn; still open
    page.locator(".pm-row").get_by_role("button", name="Exclude").click()
    expect(page.get_by_role("button", name="Covered by the permit 6")).to_be_visible()
    _expect_decisions(engine, [(3, "added"), (4, "excluded")])
    page.get_by_role("button", name="Excluded by you 1").click()
    page.get_by_role("button", name="Undo").click()
    expect(page.get_by_role("button", name="To check 1")).to_be_visible()
    page.get_by_role("button", name="Covered by the permit 6").click()
    expect(page.locator(".pm-row", has_text="TST-3")).to_contain_text("Added by you")
    expect(page.locator(".pm-row", has_text="TST-1")).to_contain_text("Found by the filters")
    page.locator(".pm-row .ex-spec-row").first.click()
    expect(page.locator("#opened")).to_have_text("open 1")


def test_what_the_permit_does_not_cover_is_shown_and_removed(world):
    page, engine, _ = world
    with Session(engine) as s, s.begin():
        far = events.create_collecting_event(s, event_date="2024-06-15", decimal_latitude=47.5, decimal_longitude=12.5,
                                             coordinate_uncertainty_in_meters=100, **persons.recorded_by_ids(s, "Ann Holder"))
        s.get(CollectionObject, 2).collecting_event_id = far.id
        s.get(CollectionObject, 5).collecting_event.decimal_latitude = 47.08       # a dot of its own
        permits.decide(s, s.query(Permit).filter_by(title="Alps, beetles").one().id, [1], permits.ADDED)
    page.reload()
    _open(page, "Alps, beetles")
    page.get_by_label(SEARCH).fill("TST-2 TST-5")
    page.get_by_text("Add these 2 collection objects").click()
    expect(page.locator(".pm-seg--on")).to_have_text("Not covered by the permit 4")
    rows = page.locator(".pm-row")
    expect(rows).to_have_count(2)
    expect(rows.filter(has_text="TST-2")).to_contain_text("Outside the area")
    expect(rows.filter(has_text="TST-5")).to_contain_text("Outside the time frame")
    expect(page.locator(".pm-item--on")).to_contain_text("4 not covered")
    expect(page.locator(".pm-lim").nth(1)).to_contain_text("0 of 4")            # they do not count

    level = "Object.values(spMap.maps).at(-1).getZoom()"
    page.locator(".pm-map .leaflet-control-zoom-in").click()
    page.wait_for_timeout(600)
    near = page.evaluate(level)
    page.locator(".sp-dot--not_covered").first.click()
    page.locator(".sp-act", has_text="Remove").click()
    expect(rows).to_have_count(1)
    page.locator(".pm-seg", has_text="Covered by the permit").first.click()          # drawn anew: still the same place
    expect(rows.first).to_contain_text("TST-1")
    page.locator(".pm-seg", has_text="Not covered").click()
    expect(rows).to_have_count(1)
    page.wait_for_timeout(500)
    assert page.evaluate(level) == near
    page.get_by_role("button", name="Remove all 1").click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_contain_text("Remove 1 collection object from “Alps, beetles”?")
    dialog.get_by_role("button", name="Remove").click()
    expect(page.locator(".pm-seg--on")).to_have_text("Not covered by the permit 0")
    _expect_decisions(engine, [(1, "added")])


def test_manual_by_number(world):
    page, engine, _ = world
    _open(page, "Weevil project")
    search = page.get_by_label(SEARCH)
    search.fill("TST-2, TST-9 TST-5")
    expect(page.get_by_text("Add these 2 collection objects")).to_be_visible()
    expect(page.get_by_text("TST-9 not found")).to_be_visible()
    search.press("Enter")                               # not all of it is clear: nothing by itself
    expect(page.get_by_text("not certain to mean")).to_be_visible()
    page.get_by_text("Add these 2 collection objects").click()
    expect(page.locator(".pm-row")).to_have_count(2)
    page.locator(".pm-row").first.get_by_role("button", name="Remove").click()
    expect(page.locator(".pm-row")).to_have_count(1)
    _expect_decisions(engine, [(5, "added")])


def test_records_are_found_by_name_place_and_number(world):
    page, engine, _ = world
    with Session(engine) as s, s.begin():
        fo = field_occurrence.create_field_occurrence(
            s, collecting_event_id=s.get(CollectionObject, 1).collecting_event_id,
            taxon_id=s.query(Taxon).filter_by(scientific_name="Otiora armadillo").one().id).id
    _open(page, "Weevil project")
    search, rows = page.get_by_label(SEARCH), page.locator(".tw-dropdown-item:visible")
    search.fill("armadillo")
    expect(page.locator(".tw-section-label:visible")).to_have_text(["Collection objects", "Field occurrences"])
    page.keyboard.press("Enter")                        # several, none of them meant for certain
    expect(page.get_by_text("“armadillo” is no catalog number")).to_be_visible()
    expect(page.locator(".pm-row")).to_have_count(0)
    rows.last.click()
    expect(page.get_by_text("1 field occurrence added.")).to_be_visible()
    expect(page.get_by_role("button", name="Field occurrences 1")).to_be_visible()
    expect(page.locator(".pm-item--on")).to_contain_text("1 field occurrence")
    page.locator(".pm-row .ex-spec-row").click()
    expect(page.locator("#opened")).to_have_text(f"field occurrence {fo}")
    search.fill("TST-2")
    expect(rows.first).to_contain_text("TST-2")
    search.press("Enter")                               # as a scanner does
    expect(page.get_by_text("1 collection object added.")).to_be_visible()
    _expect_decisions(engine, [(2, "added")])
    expect(page.locator(".pm-row")).to_have_count(1)       # drawn anew, with an empty field
    with Session(engine) as s, s.begin():
        renumber(s, s.query(CollectionObject).filter_by(catalog_number="TST-3").one(), "TST-33")
    search.fill("TST-3")                                # does not exist, but is part of one that does
    expect(rows).to_have_count(1)
    search.press("Enter")
    expect(page.get_by_text("“TST-3” is no catalog number")).to_be_visible()
    _expect_decisions(engine, [(2, "added")])
    expect(page.locator(".pm-row")).to_have_count(1)       # drawn anew, with an empty field
    search.fill("TST-4, TST-9")
    page.get_by_text("Add the one collection object").click()
    expect(page.locator(".q-notification").filter(has_text="TST-9 not found")).to_be_visible()
    _expect_decisions(engine, [(2, "added"), (4, "added")])
    expect(page.locator(".pm-row")).to_have_count(2)       # drawn anew, with an empty field
    with Session(engine) as s, s.begin():
        renumber(s, s.query(CollectionObject).filter_by(catalog_number="TST-5").one(), "7")
    search.fill("TST-1,")                               # as pasted out of a list
    expect(rows.first).to_have_class(re.compile("dropdown-item--active"))
    search.press("Enter")
    _expect_decisions(engine, [(2, "added"), (4, "added"), (1, "added")])
    expect(page.locator(".pm-row")).to_have_count(3)       # drawn anew, with an empty field
    search.fill("7")                                    # one character is a number too
    expect(rows.first).to_have_class(re.compile("dropdown-item--active"))
    search.press("Enter")
    _expect_decisions(engine, [(2, "added"), (4, "added"), (1, "added"), (5, "added")])
    expect(page.locator(".pm-row")).to_have_count(4)       # drawn anew, with an empty field
    search.fill("7 TST-1")                              # numbers, or words of a record: both are offered
    expect(page.get_by_text("Add these 2 collection objects")).to_be_visible()
    search.fill(", ".join(f"NO-{n}" for n in range(13)))
    expect(page.get_by_text("Too many words for a search")).to_be_visible()
    expect(page.get_by_text("NO-12 not found")).to_be_visible()
    search.fill("no such thing")
    expect(page.get_by_text("Nothing found.")).to_be_visible()
    page.get_by_role("button", name="Field occurrences 1").click()
    expect(page.locator(".pm-row")).to_have_count(1)            # drawn anew
    page.get_by_role("button", name="Remove").click()
    expect(page.get_by_role("button", name="Field occurrences")).to_have_count(0)


def test_new_permit_with_everything(world):
    page, engine, tmp = world
    page.get_by_role("button", name="New", exact=False).first.click()
    save = page.get_by_role("button", name="Save")
    expect(page.get_by_label("title *")).to_be_hidden()          # first: permit or project
    expect(save).to_be_hidden()
    page.get_by_role("button", name="Permit", exact=True).click()
    save = page.get_by_role("button", name="Save")
    expect(page.get_by_label("title *")).to_be_focused()
    expect(page.get_by_text("Title is missing")).to_be_visible()
    save.click()
    expect(page.get_by_label("title *")).to_be_focused()         # Save goes to what is missing
    page.get_by_label("title *").fill("Everything")
    expect(page.get_by_text("Without a filter nothing is found")).to_be_visible()
    page.get_by_label("from", exact=True).fill("2024")           # a year is not a day
    page.get_by_label("to", exact=True).fill("2024-12-31")
    expect(page.get_by_text("“from” needs a full date")).to_be_visible()
    save.click()
    expect(page.get_by_text("“from” needs a full date")).to_have_count(2)    # note and message
    expect(page.get_by_label("from", exact=True)).to_be_focused()
    page.get_by_label("from", exact=True).fill("2025-01-01")
    expect(page.get_by_text("“to” is before “from”")).to_be_visible()
    page.get_by_label("from", exact=True).fill("1.4.2024")
    page.get_by_label("title *").focus()
    page.get_by_label("person", exact=True).fill("Ann")
    page.locator(".pf-item").first.click()
    page.locator(".pm-drop input[type=file]").first.set_input_files(
        {"name": "area.geojson", "mimeType": "application/json", "buffer": json.dumps(
            {"type": "Polygon", "coordinates": [[[11, 47], [11.2, 47], [11.2, 47.1], [11, 47.1], [11, 47]]]}
        ).encode()})
    expect(page.get_by_text("1 polygon, 169 km²")).to_be_visible()
    page.locator(".pm-drop input[type=file]").last.set_input_files(
        [{"name": n, "mimeType": "application/pdf", "buffer": b"%PDF-1.4 " + n.encode()}
         for n in ("scan.pdf", "second.pdf")])
    expect(page.get_by_text("scan.pdf")).to_be_visible()
    expect(page.get_by_text("second.pdf")).to_be_visible()
    taxon = page.get_by_placeholder("taxon, with everything in it")
    taxon.fill("Curculionid")
    expect(page.get_by_text("Pick “Curculionid” from the list")).to_be_visible()
    save.click()                                        # refused, nothing is dropped
    expect(page.get_by_label("title *")).to_be_visible()
    page.wait_for_timeout(400)                           # leaving the field closed its list
    taxon.focus()
    page.locator(".tw-dropdown-item").first.click()
    page.get_by_label("at most (collection objects)").fill("10")
    page.get_by_role("button", name="dirty?").click()
    expect(page.locator("#opened")).to_have_text("True")
    assert not (tmp / "media").exists() or not any((tmp / "media").rglob("*.pdf"))
    save.click()
    expect(page.locator(".pm-item--on")).to_contain_text("Everything")
    expect(page.get_by_role("link", name="scan.pdf")).to_be_visible()
    page.get_by_role("button", name="Save a copy of scan.pdf").click()
    expect(page.get_by_text("Saved as scan.pdf")).to_be_visible()
    assert (tmp / "reports" / "scan.pdf").read_bytes() in {f.read_bytes() for f in (tmp / "media").rglob("*.pdf")}
    expect(page.locator(".pm-lim")).to_contain_text("3 of 10 +2?")
    with Session(engine) as s:
        p = s.query(Permit).filter_by(title="Everything").one()
        assert (p.date_from, p.date_to, p.area_name) == ("2024-04-01", "2024-12-31", "area.geojson")
        assert [x.person.full_name for x in p.people] == ["Ann Holder"]
        assert [(t.taxon.scientific_name, t.maximum) for t in p.taxa] == [("Curculionidaea", 10)]
    page.get_by_role("button", name="Edit").click()
    page.get_by_role("button", name="Remove scan.pdf").click()
    page.get_by_role("button", name="Remove second.pdf").click()
    save.click()
    expect(page.locator(".text-xl")).to_have_text("Everything")
    expect(page.get_by_role("link", name="scan.pdf")).to_have_count(0)
    assert not list((tmp / "media").rglob("*.pdf"))


def test_changes_are_not_lost_unasked_and_delete(world):
    page, engine, _ = world
    _open(page, "Alps, beetles")
    page.get_by_role("button", name="Edit").click()
    expect(page.get_by_label("issued by")).to_have_value("Office")
    page.get_by_role("button", name="Cancel").click()           # nothing changed: no question
    expect(page.get_by_label("issued by")).to_have_count(0)
    page.get_by_role("button", name="Edit").click()
    page.get_by_label("issued by").fill("Another office")
    page.get_by_role("button", name="Weevil project").click()
    page.get_by_role("dialog").get_by_role("button", name="Cancel").click()
    expect(page.get_by_label("issued by")).to_have_value("Another office")
    page.get_by_role("button", name="Weevil project").click()
    page.get_by_role("button", name="Discard").click()
    expect(page.locator(".text-xl")).to_have_text("Weevil project")
    page.get_by_role("button", name="Edit").click()
    page.get_by_role("button", name="Delete").click()
    page.get_by_role("dialog").get_by_role("button", name="Delete").click()
    expect(page.locator(".pm-item")).to_have_count(1)
    with Session(engine) as s:
        assert [p.title for p in s.query(Permit)] == ["Alps, beetles"]


def test_wkt_and_export(world):
    page, engine, _ = world
    _open(page, "Alps, beetles")
    page.get_by_role("button", name="Edit").click()
    page.get_by_role("button", name="Remove area").click()
    page.get_by_role("button", name="Paste WKT").click()
    page.get_by_label("WKT").fill("POLYGON 1")
    page.get_by_role("button", name="Use", exact=True).click()
    expect(page.get_by_text("This is not valid WKT")).to_be_visible()
    page.get_by_label("WKT").fill(AREA)
    page.get_by_role("button", name="Use", exact=True).click()
    expect(page.get_by_text("pasted WKT")).to_be_visible()
    page.get_by_role("button", name="Save").click()
    page.get_by_role("button", name="Export", exact=True).click()
    expect(page.locator("#opened")).to_have_text("export permit:1")


def test_records_shows_and_changes_permits(world):
    page, engine, _ = world
    page.goto(page.url + "records")
    page.get_by_role("button", name="open 5").click()
    expect(page.get_by_text("TST-5").first).to_be_visible()
    expect(page.locator(".rsheet-hd", has_text="Permits")).to_have_count(0)        # of 2019: in none
    page.get_by_role("button", name="Edit", exact=True).click()
    page.get_by_label("permits / projects").click()
    page.locator(".q-menu .q-item").filter(has_text="Alps, beetles").click()
    page.keyboard.press("Escape")
    page.locator(".part-window .dlg-enter").click()
    expect(page.locator(".rsheet-hd", has_text="Permits")).to_be_visible()
    expect(page.get_by_text("added by you, not covered")).to_be_visible()
    expect(page.get_by_text("Outside the time frame")).to_be_visible()
    _expect_decisions(engine, [(5, "added")])
    page.get_by_role("button", name="Edit", exact=True).click()
    page.locator(".permit-select .q-chip__icon--remove").click()
    page.locator(".part-window .dlg-enter").click()
    expect(page.get_by_role("button", name="Reprint")).to_be_visible()
    expect(page.locator(".rsheet-hd", has_text="Permits")).to_have_count(0)
    _expect_decisions(engine, [])


def test_batch_tools_add_an_updated_identification(world):
    page, engine, _ = world
    page.goto(page.url + "batch")
    page.get_by_role("button", name="send 1 2").click()
    page.get_by_role("button", name="Identification", exact=True).click()
    page.get_by_role("button", name="Add updated identification").click()
    expect(page.locator(".ni-window")).to_contain_text("2 of 2 chosen")


def test_batch_tools_works_on_one_collection_of_the_set(world):
    page, engine, _ = world
    with Session(engine) as s, s.begin():
        museum = Repository(collection_full_name="Museum", is_default=0, created_at=NOW, updated_at=NOW)
        s.add(museum)
        s.flush()
        s.get(CollectionObject, 3).repository_id = museum.id
    page.goto(page.url + "batch")
    page.get_by_role("button", name="send all").click()
    expect(page.get_by_text("1 collection object of the set no longer exists.")).to_be_visible()
    expect(page.get_by_text("1 collection object in Museum: not changed.")).to_be_visible()
    expect(_set(page)).to_have_count(3)                                          # all are listed
    expect(page.locator(".bt-out")).to_contain_text("TST-3")
    expect(page.get_by_text("2 collection objects in TST — Test will be changed.")).to_be_visible()
    page.get_by_role("button", name="Work on these instead").click()
    expect(page.locator(".bt-out")).to_have_count(2)
    expect(page.get_by_text("1 collection object in Museum will be changed.")).to_be_visible()

    page.get_by_text("Reassign collection").click()
    page.get_by_label("Move to collection").click()
    page.locator(".q-menu .q-item").filter(has_text="Test").click()
    page.get_by_role("button", name="Reassign", exact=True).click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_contain_text("Move 1 collection object to")
    with Session(engine) as s:
        assert s.get(CollectionObject, 3).repository_id != s.get(CollectionObject, 1).repository_id
    dialog.get_by_role("button", name="Reassign").click()
    expect(page.get_by_text("Moved 1 collection object(s)")).to_be_visible()
    expect(page.get_by_text("2 collection objects in TST — Test: not changed.")).to_be_visible()  # still to do
    with Session(engine) as s:
        assert s.get(CollectionObject, 3).repository_id == s.get(CollectionObject, 1).repository_id


def test_batch_tools_follow_changes_on_other_pages(world):
    page, engine, _ = world
    page.goto(page.url + "batch")
    page.get_by_role("button", name="send 1 2").click()
    expect(_set(page)).to_have_count(2)
    page.get_by_text("Reassign collection").click()
    page.get_by_role("button", name="shown").click()                 # nothing new: the choice stays
    page.wait_for_timeout(400)
    expect(page.get_by_label("Move to collection")).to_be_visible()
    with Session(engine) as s, s.begin():
        museum = Repository(collection_full_name="Museum", is_default=0, created_at=NOW, updated_at=NOW)
        s.add(museum)
        s.flush()
        s.get(CollectionObject, 2).repository_id = museum.id
    page.get_by_role("button", name="shown").click()
    expect(page.locator(".bt-out")).to_have_count(1)
    expect(page.get_by_text("1 collection object in Museum: not changed.")).to_be_visible()

    with Session(engine) as s, s.begin():                            # to choose from, not in the set
        s.add(Repository(collection_full_name="Zoo", is_default=0, created_at=NOW, updated_at=NOW))
    page.get_by_role("button", name="shown").click()
    page.wait_for_timeout(300)
    page.get_by_text("Reassign collection").click()
    page.get_by_label("Move to collection").click()
    expect(page.locator(".q-menu .q-item").filter(has_text="Zoo")).to_be_visible()
    page.keyboard.press("Escape")
    expect(page.get_by_role("button", name="Add to")).to_have_count(0)       # on the page of the permit or loan only


def test_batch_tools_confidential_events(world):
    page, engine, _ = world
    with Session(engine) as s, s.begin():                # TST-3 was collected with TST-1
        s.get(CollectionObject, 3).collecting_event_id = s.get(CollectionObject, 1).collecting_event_id
    page.goto(page.url + "batch")
    page.get_by_role("button", name="send 1 2").click()
    page.get_by_role("button", name="Confidential", exact=True).click()
    page.get_by_role("button", name="Collecting events").click()
    expect(page.get_by_text("Apply to:", exact=True)).to_be_visible()
    left, right = (page.get_by_role("button", name=n).bounding_box() for n in ("Collecting events", "Mark as confidential"))
    assert right["x"] - left["x"] - left["width"] >= 20                     # two choices, not one

    def flags():
        with Session(engine) as s:
            return [(co.confidential, co.collecting_event.confidential)
                    for co in s.query(CollectionObject).order_by(CollectionObject.id)][:4]

    page.get_by_role("button", name="Mark as confidential").click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_contain_text("Mark 2 collecting event(s) as confidential?")
    expect(dialog).to_contain_text("1 more collection object(s) in this collection and 0 in other")
    dialog.get_by_role("button", name="Cancel").click()
    expect(dialog).to_have_count(0)
    assert flags() == [(0, 0)] * 4
    page.get_by_role("button", name="send all").click()                         # now TST-3 is in the list, but excluded
    page.get_by_role("button", name="Included: TST-3, click to switch").click()
    page.get_by_role("button", name="Mark as confidential").click()
    expect(dialog).to_contain_text("And 1 that is in your list but not to be changed")
    expect(dialog).not_to_contain_text("not in your set")
    dialog.get_by_role("button", name="Cancel").click()
    expect(dialog).to_have_count(0)
    page.get_by_role("button", name="Mark as confidential").click()
    page.get_by_role("dialog").get_by_role("button", name="Mark as confidential").click()
    expect(page.get_by_text("Marked 2 collecting event(s) as confidential.")).to_be_visible()
    assert flags() == [(0, 1), (0, 1), (0, 1), (0, 0)]
    expect(page.get_by_role("cell", name="collecting event", exact=True)).to_have_count(3)
    expect(page.locator("#told")).to_have_text("export plan dropped")    # a prepared file is outdated
    expect(page.get_by_text("not shown everywhere yet (broken)")).to_be_visible()


def test_records_keeps_a_mark_set_elsewhere_while_the_form_was_open(world):
    """The open form still shows the old value; saving another field must not write it back."""
    page, engine, _ = world

    def flags():
        with Session(engine) as s:
            co = s.get(CollectionObject, 5)
            return co.confidential, co.collecting_event.confidential, co.individual_count

    page.goto(page.url + "records")
    page.get_by_role("button", name="open 5").click()
    page.get_by_role("button", name="Edit", exact=True).click()
    page.set_default_timeout(5000)
    page.get_by_role("spinbutton", name="individuals").fill("7")
    with Session(engine) as s, s.begin():
        co = s.get(CollectionObject, 5)
        co.confidential = co.collecting_event.confidential = 1
    page.locator(".part-window .dlg-enter").click()
    expect(page.locator(".part-window")).to_have_count(0)
    assert flags() == (1, 1, 7)
    page.get_by_role("button", name="Edit", exact=True).click()                      # changed here: written
    page.get_by_role("checkbox", name="Confidential").click()
    page.locator(".part-window .dlg-enter").click()
    expect(page.locator(".part-window")).to_have_count(0)
    assert flags()[:2] == (0, 1)


def test_permits_and_projects_are_told_apart(world):
    page, engine, _ = world
    groups = page.locator(".pm-group")
    expect(groups).to_contain_text(["Permits", "Projects"])
    expect(page.locator(".pm-item", has_text="Alps, beetles")).to_contain_text("expired")
    expect(page.locator(".pm-item", has_text="Weevil project").locator(".pm-status")).to_have_count(0)
    page.get_by_role("button", name="New", exact=True).click()
    page.get_by_role("button", name="Permit", exact=True).click()
    expect(page.get_by_text("New permit", exact=True)).to_be_visible()
    expect(page.get_by_label("title *")).to_be_focused()
    find = page.get_by_role("switch", name="Find collection objects by these filters")
    expect(find).to_be_checked()
    page.get_by_label("title *").fill("Study")
    page.get_by_label("reference no.").fill("X-7")
    page.get_by_label("at most (collection objects)").fill("5")
    page.get_by_role("button", name="Change", exact=True).click()
    page.get_by_role("button", name="Project", exact=True).click()        # would lose two entries
    dialog = page.get_by_role("dialog")
    expect(dialog).to_contain_text("reference no. “X-7”, 1 limit")
    dialog.get_by_role("button", name="Cancel").click()
    expect(page.get_by_label("reference no.")).to_have_value("X-7")
    page.get_by_role("button", name="Project", exact=True).click()
    dialog.get_by_role("button", name="Remove and make it a project").click()
    expect(page.get_by_text("New project", exact=True)).to_be_visible()
    for gone in ("reference no.", "issued by", "at most (collection objects)"):
        expect(page.get_by_label(gone)).to_be_hidden()
    expect(find).not_to_be_checked()
    expect(page.locator(".ready-note")).to_be_hidden()                    # nothing recommended
    find.click()
    expect(page.locator(".ready-note")).to_contain_text("Without a filter nothing is found")
    page.get_by_role("button", name="Add taxon").click()                  # a new row has no limit
    expect(page.get_by_placeholder("taxon, with everything in it")).to_have_count(2)
    expect(page.locator('[aria-label="at most (collection objects)"]:visible')).to_have_count(0)
    find.click()
    page.get_by_role("button", name="Save").click()
    expect(page.locator(".text-xl")).to_have_text("Study")
    with Session(engine) as s:
        p = s.query(Permit).filter_by(title="Study").one()
        assert (p.kind, p.mode, p.reference_number, p.taxa) == ("project", "manual", None, [])


def test_an_entry_from_before_is_asked_about(world):
    page, engine, _ = world
    with engine.begin() as c:                # as migration 0079 leaves it
        c.exec_driver_sql("DROP TRIGGER trg_permit_kind_upd")
        c.exec_driver_sql("UPDATE permit SET kind = NULL")
    page.reload()
    page.wait_for_function("window.did_handshake")
    expect(page.locator(".pm-group")).to_contain_text(["Permit or project?"])
    _open(page, "Alps, beetles")
    page.get_by_role("button", name="Project", exact=True).click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_contain_text("“EX-1”, issued by “Office”, 2 limits")
    dialog.get_by_role("button", name="Cancel").click()
    page.get_by_role("button", name="Permit", exact=True).click()
    expect(page.locator(".pm-group")).to_contain_text(["Permit or project?", "Permits"])
    expect(page.locator(".pm-lim")).to_have_count(2)                      # nothing lost
    _open(page, "Weevil project")
    page.get_by_role("button", name="Project", exact=True).click()
    expect(page.locator(".pm-group")).to_contain_text(["Permits", "Projects"])
    with Session(engine) as s:
        assert {p.title: p.kind for p in s.query(Permit)} == {
            "Alps, beetles": "permit", "Weevil project": "project"}


def _set(page):
    return page.locator(".bt-list tbody tr", has=page.locator("button"))


def test_batch_tools_put_a_set_together(world):
    """User, 2026-12-28: from Explore, exclude a few, include a few, one list, and back to Explore."""
    page, engine, _ = world
    page.goto(page.url + "batch")
    explore, dialog = page.get_by_role("button", name="Add from Explore"), page.get_by_role("dialog")
    explore.click()
    expect(page.get_by_text("Nothing is filtered in Explore yet.")).to_be_visible()       # not the whole collection
    page.get_by_role("button", name="filter none").click()
    explore.click()
    expect(page.get_by_text("No collection object matches the filters in Explore.")).to_be_visible()
    expect(page.locator(".bt-list")).to_have_count(0)
    page.get_by_role("button", name="filter 1 2").click()
    explore.click()
    expect(dialog).to_contain_text("2 collection objects filtered in Explore will be added to the set. "
                                   "1 field occurrence found there cannot be changed here.")
    dialog.get_by_role("button", name="Add").click()
    expect(_set(page)).to_have_count(2)
    page.get_by_role("button", name="Included: TST-2, click to switch").click()
    expect(page.locator(".bt-out")).to_contain_text("TST-2")
    expect(page.get_by_text("2 collection objects, 1 excluded")).to_be_visible()
    expect(page.get_by_text("1 collection object in TST — Test will be changed.")).to_be_visible()

    # more of it: what is excluded stays so, unless it is picked by hand
    page.get_by_role("button", name="send all").click()
    expect(page.get_by_text("2 collection objects added, 2 were in the set already, 1 of them stays excluded.")).to_be_visible()
    expect(page.locator(".bt-out")).to_have_count(1)
    page.get_by_role("button", name="Show in Explore").click()
    expect(page.locator("#told")).to_contain_text("'record list from Batch tools', 'key': [1, 3]")
    page.get_by_label("Search collection objects to add").fill("TST-2")
    page.locator(".tw-dropdown-item.dropdown-item--active").wait_for()
    page.keyboard.press("Enter")
    expect(page.get_by_text("1 collection object included again.")).to_be_visible()
    expect(page.locator(".bt-out")).to_have_count(0)

    # an operation changes what is included and nothing else
    page.get_by_role("button", name="Included: TST-3, click to switch").click()
    expect(page.get_by_text("2 collection objects in TST — Test will be changed.")).to_be_visible()
    page.get_by_role("button", name="Confidential", exact=True).click()
    page.get_by_role("button", name="Mark as confidential").click()
    dialog.get_by_role("button", name="Mark as confidential").click()
    expect(page.get_by_text("Marked 2 collection object(s) as confidential.")).to_be_visible()
    with Session(engine) as s:
        assert [s.get(CollectionObject, i).confidential for i in (1, 2, 3)] == [1, 1, 0]
    expect(page.locator(".bt-out")).to_contain_text("TST-3")

    page.get_by_label("Find in the list").fill("TST-3")
    expect(_set(page)).to_have_count(1)
    for n in (1, 2):
        page.get_by_label("Find in the list").fill(f"TST-{n}")
        page.get_by_role("button", name=f"Included: TST-{n}, click to switch").click()
    expect(page.get_by_text("Reassign collection")).to_be_hidden()               # nothing to change
    page.get_by_role("button", name="Empty the set").click()
    page.get_by_role("dialog").get_by_role("button", name="Empty", exact=True).click()
    expect(page.locator(".bt-list")).to_have_count(0)


def test_batch_tools_show_thousands_in_one_list(world):
    page, engine, _ = world
    with Session(engine) as s, s.begin():
        repo, had = s.get(CollectionObject, 1).repository_id, s.query(CollectionObject).count()
        s.add_all(CollectionObject(repository_id=repo, catalog_number=f"TST-{n:05}", individual_count=1,
                                   basis_of_record="PreservedSpecimen", created_at=NOW, updated_at=NOW)
                  for n in range(10_000 + had + 1, 14_001))
    page.goto(page.url + "batch")
    page.get_by_role("button", name="send everything").click()
    expect(page.get_by_text("4,000 collection objects in TST — Test will be changed.")).to_be_visible(timeout=15_000)
    assert _set(page).count() < 200                                               # drawn as one scrolls
    listed = page.locator(".bt-list .q-virtual-scroll, .bt-list.q-virtual-scroll, .bt-list .scroll").first
    for _ in range(4):
        listed.evaluate("e => e.scrollTop = e.scrollHeight")
        page.wait_for_timeout(250)
    page.get_by_role("button", name="Included: TST-14000, click to switch").click()
    expect(page.get_by_text("4,000 collection objects, 1 excluded")).to_be_visible()
    page.wait_for_timeout(300)
    expect(page.get_by_role("button", name="Excluded: TST-14000, click to switch")).to_be_visible()  # not back at the top


def test_batch_tools_add_the_objects_of_a_project(world):
    page, engine, _ = world
    with Session(engine) as s, s.begin():
        project = s.query(Permit).filter_by(title="Weevil project").one()
        permits.decide(s, project.id, [4, 5], permits.ADDED)
    page.goto(page.url + "batch")
    source = page.get_by_label("Add from permit, project or loan")
    source.click()
    page.locator(".q-menu .q-item").filter(has_text="Weevil project").click()
    expect(_set(page)).to_have_count(2)
    expect(source).to_have_value("")
    # what is still to check is told; a loan deleted meanwhile as well
    source.click()
    page.locator(".q-menu .q-item").filter(has_text="Alps, beetles").click()
    expect(page.get_by_text(re.compile("Alps, beetles”: .*still to check, not included"))).to_be_visible()
    with Session(engine) as s, s.begin():
        permits.delete_permit(s, s.query(Permit).filter_by(title="Weevil project").one().id)
    source.click()
    page.locator(".q-menu .q-item").filter(has_text="Weevil project").click()
    expect(page.get_by_text("This permit no longer exists.")).to_be_visible()


def test_batch_tools_forget_a_disposition_that_got_another_name(world):
    page, engine, _ = world
    with Session(engine) as s, s.begin():
        old = disposition_vocab.get_or_create(s, "Loand").id
    page.goto(page.url + "batch")
    page.get_by_role("button", name="send 1 2").click()
    field = page.get_by_label("Disposition", exact=True)
    field.fill("Loand")
    page.locator(".pf-item", has_text="Loand").click()
    chosen = page.locator(".pf-selected-content", has_text="Loand")
    expect(chosen).to_be_visible()
    page.get_by_role("button", name="Confidential", exact=True).click()
    with Session(engine) as s, s.begin():
        disposition_vocab.get_or_create(s, "Another")
    page.get_by_role("button", name="shown").click()
    page.wait_for_timeout(400)
    expect(page.get_by_role("button", name="Confidential", exact=True)).to_have_attribute("aria-pressed", "true")    # all is kept
    page.get_by_role("button", name="Set disposition").click()
    expect(chosen).to_be_visible()
    with Session(engine) as s, s.begin():
        disposition_vocab.update(s, old, name="Loaned")
    page.get_by_role("button", name="shown").click()
    expect(page.get_by_text("The disposition “Loand” no longer exists under this name.")).to_be_visible()
    expect(field).to_be_visible()
    expect(chosen).to_have_count(0)
    # an empty field would take the disposition away: asked first
    with Session(engine) as s, s.begin():
        s.get(CollectionObject, 1).disposition_id = old
    dialog = page.get_by_role("dialog")
    for button, left in (("Cancel", old), ("Remove", None)):
        page.get_by_role("button", name="Apply disposition").click()
        expect(dialog).to_contain_text("Remove the disposition from 2 collection objects?")
        expect(dialog).to_contain_text("Now: 1 Loaned.")
        dialog.get_by_role("button", name=button).click()
        expect(dialog).to_have_count(0)
        if left is None:
            expect(page.get_by_text("Removed the disposition from 2 collection object(s).")).to_be_visible()
        with Session(engine) as s:
            assert s.get(CollectionObject, 1).disposition_id == left
    # another one takes the place of what is there: told first
    with Session(engine) as s, s.begin():
        s.get(CollectionObject, 1).disposition_id = old
    field.fill("Another")
    page.locator(".pf-item", has_text="Another").click()
    page.get_by_role("button", name="Apply disposition").click()
    expect(dialog).to_contain_text("Set the disposition of 2 collection objects to “Another”?")
    expect(dialog).to_contain_text("It replaces the one they have now. Now: 1 Loaned.")
    dialog.get_by_role("button", name="Set", exact=True).click()
    expect(page.get_by_text("Set disposition on 2 collection object(s).")).to_be_visible()


def test_add_what_is_filtered_in_explore(world):
    page, engine, _ = world
    with Session(engine) as s, s.begin():
        field_occurrence.create_field_occurrence(s, collecting_event_id=1, taxon_id=5)
    _open(page, "Weevil project")
    add, dialog = page.get_by_role("button", name="Add from Explore"), page.get_by_role("dialog")
    add.click()
    expect(page.get_by_text("Nothing is filtered in Explore yet.")).to_be_visible()
    page.get_by_role("button", name="filter Explore").click()
    add.click()
    expect(dialog).to_contain_text("2 collection objects and 1 field occurrence filtered in Explore will be added "
                                   "to “Weevil project”.")
    dialog.get_by_role("button", name="Cancel").click()
    expect(page.locator(".pm-seg").first).to_have_text("Added by you 0")
    add.click()
    expect(dialog).to_be_visible()
    page.wait_for_timeout(400)              # Enter counts only then (dialog_keys)
    page.keyboard.press("Enter")
    expect(page.get_by_text("3 records added.")).to_be_visible()
    expect(page.locator(".pm-seg")).to_have_text(["Added by you 5", "Field occurrences 1"])
    add.click()
    dialog.get_by_role("button", name="Add", exact=True).click()
    expect(page.get_by_text("Already added.")).to_be_visible()


def test_adding_from_explore_keeps_what_was_decided(world):
    """The permit finds 1 and 2 by its conditions; 1 is excluded by hand."""
    page, engine, _ = world
    _open(page, "Alps, beetles")
    page.locator(".pm-row", has_text="TST-1").get_by_role("button", name="Exclude").click()
    expect(page.locator(".pm-seg", has_text="Excluded by you 2")).to_be_visible()          # each click draws the page anew
    page.locator(".pm-seg", has_text="Not covered").click()
    expect(page.locator(".pm-seg--on")).to_contain_text("Not covered by the permit 0")
    page.get_by_role("button", name="filter Explore").click()
    page.get_by_role("button", name="Add from Explore").click()
    page.get_by_role("dialog").get_by_role("button", name="Add", exact=True).click()
    expect(page.get_by_text("1 collection object excluded by you: not added.")).to_be_visible()
    with Session(engine) as s:
        assert [(x.collection_object_id, x.decision) for x in s.query(PermitSpecimen)] == [(1, permits.EXCLUDED)]


def test_a_taxon_is_included_or_excluded_and_a_click_on_the_box_opens_the_file_dialog(world):
    page, engine, _ = world
    _open(page, "Alps, beetles")
    page.get_by_role("button", name="Edit", exact=True).click()
    rows = page.locator(".pm-taxon")
    expect(rows.first).to_be_visible()
    before = rows.count()
    first = rows.first.get_by_role("button", name="Include, click to switch")
    expect(first).to_have_attribute("data-help-text", re.compile("Will include a taxon and its descendants"))
    first.click()
    turned = rows.first.get_by_role("button", name="Exclude, click to switch")
    expect(turned).to_have_attribute("data-help-text", re.compile("Will exclude the taxon"))
    expect(rows.first.get_by_label("at most (collection objects)")).to_be_hidden()
    zone = page.locator(".pm-drop", has_text="Drop PDFs or scans here or click")
    zone.scroll_into_view_if_needed()
    box = zone.bounding_box()
    # One listener for all: `expect_file_chooser` turns it on for each click, and the click can be there first.
    opened = []
    page.on("filechooser", lambda chooser: opened.append(chooser))
    page.wait_for_timeout(300)
    for n, part in enumerate((0.05, 0.5, 0.95), 1):
        page.mouse.click(box["x"] + box["width"] * part, box["y"] + box["height"] / 2)
        for _ in range(30):
            if len(opened) < n:
                page.wait_for_timeout(100)
        assert len(opened) == n, part
    page.get_by_role("button", name="Save").click()
    expect(page.locator(".pm-kv")).to_contain_text("Except")
    with Session(engine) as s:
        kinds = [t.kind for t in s.query(Permit).filter_by(title="Alps, beetles").one().taxa]
    assert len(kinds) == before and "except" in kinds


def test_what_was_excluded_stays_so_when_nothing_is_found_by_filters(world):
    page, engine, _ = world
    with Session(engine) as s, s.begin():
        project = s.query(Permit).filter_by(title="Weevil project").one().id
        permits.decide(s, project, [1], permits.EXCLUDED)
        permits.decide(s, project, [2], permits.ADDED)
        permits.add_field_occurrences(s, project, [field_occurrence.create_field_occurrence(
            s, collecting_event_id=1, taxon_id=5).id])
    page.reload()
    _open(page, "Weevil project")
    page.get_by_role("button", name="filter Explore").click()
    page.get_by_role("button", name="Add from Explore").click()
    page.get_by_role("dialog").get_by_role("button", name="Add", exact=True).click()
    expect(page.get_by_text("1 collection object excluded by you: not added.")).to_be_visible()
    with Session(engine) as s:
        assert permits.decisions(s, project) == {1: permits.EXCLUDED, 2: permits.ADDED}


def test_a_number_is_not_lost_with_an_excluded_row_without_a_taxon(world):
    page, *_ = world
    _open(page, "Alps, beetles")
    page.get_by_role("button", name="Edit", exact=True).click()
    expect(page.locator(".pm-taxon").first).to_be_visible()
    before = page.locator(".pm-taxon").count()
    page.get_by_role("button", name="Add taxon").click()
    row = page.locator(".pm-taxon").nth(before)
    row.get_by_label("at most (collection objects)").fill("20")
    row.get_by_role("button", name="Include, click to switch").click()
    page.get_by_role("button", name="Save").click()
    expect(page.get_by_text("Pick the taxon to exclude, or remove the row").last).to_be_visible()


def test_a_project_finds_its_objects_by_the_filter_of_explore(world):
    page, engine, _ = world
    _open(page, "Weevil project")
    page.get_by_role("button", name="Edit", exact=True).click()
    use = page.get_by_role("button", name="Use filter set from Explore")
    expect(use).to_have_attribute("data-help-text", re.compile("replaces the other filters"))
    use.click()
    expect(page.get_by_text("Nothing is filtered in Explore yet.")).to_be_visible()
    people = page.locator(".ce-title", has_text=re.compile("^People$"))
    expect(people).to_be_visible()
    page.get_by_role("button", name="filter number").click()
    use.click()
    expect(page.get_by_text("The filter “TST-1” is a fixed list of collection objects")).to_be_visible()     # at once
    expect(people).to_be_visible()
    page.get_by_role("button", name="filter family").click()
    use.click()
    expect(page.locator(".pm-form")).to_contain_text("Curculionidaea")
    expect(people).to_be_hidden()
    expect(page.locator(".ce-title", has_text="Time frame")).to_be_hidden()        # a project has no validity
    expect(page.get_by_role("switch", name="Find collection objects by these filters")).to_be_checked()
    page.get_by_role("button", name="Save").click()
    expect(page.locator(".pm-kv")).to_contain_text("From Explore")
    with Session(engine) as s:
        project = s.query(Permit).filter_by(title="Weevil project").one().id
        inside = {e.facts.co_id for e in permits.view_of(s, project).group(permits.COVERED)}
        tree = permits.TaxonTree(s)
        root = next(i for i, n in tree.name.items() if n == "Curculionidaea")
        assert inside and inside == {f.co_id for f in permits.load_facts(s)
                                     if f.taxon_id and tree.place(f.taxon_id, root)[0] == permits.IN}

    page.get_by_role("button", name="Edit", exact=True).click()                        # and back
    page.get_by_role("button", name="Remove filter").click()
    expect(people).to_be_visible()
    page.get_by_role("button", name="Save").click()
    expect(page.locator(".pm-kv")).to_contain_text("Time frame")


def test_an_open_form_follows_a_merge_and_undoes_nothing(world):
    """Review of 0.2.1: the form kept the filter as it was when it was opened, and Save wrote that back."""
    from app.services import explore
    page, engine, _ = world
    with Session(engine) as s, s.begin():
        chip = next(explore.chip_dict(f) for f in explore.search_facets(s, "Curculionidaea") if f.kind == "taxon")
        old = chip["key"]
        p = s.query(Permit).filter_by(title="Weevil project").one()
        p.explore_filter = json.dumps({"groups": [{"op": "and", "facets": [chip]}], "id_scope": ["current"]})
        project = p.id
        new = next(i for i, in s.query(Taxon.id).filter(Taxon.id != old).order_by(Taxon.id))
    _open(page, "Weevil project")
    page.get_by_role("button", name="Edit", exact=True).click()
    expect(page.locator(".pm-form")).to_contain_text("Curculionidaea")
    page.get_by_role("button", name="repoint").click()                          # as a merge does, on another page
    with Session(engine) as s:
        name = s.get(Taxon, new).scientific_name
    expect(page.locator(".pm-form")).to_contain_text(name)
    page.get_by_role("button", name="dirty?").click()
    expect(page.locator("#opened")).to_have_text("False")                       # nobody typed anything
    page.get_by_label("title *").fill("Weevil project 2")
    page.get_by_role("button", name="Save").click()
    expect(page.locator(".text-xl")).to_have_text("Weevil project 2")
    with Session(engine) as s:
        stored = json.loads(s.get(Permit, project).explore_filter)
        assert stored["groups"][0]["facets"][0]["key"] == new and "changed" not in stored


def test_batch_tools_say_which_numbers_change(world):
    from app.services import catalog_numbers
    page, engine, _ = world
    with Session(engine) as s, s.begin():
        museum = Repository(collection_full_name="Museum", is_default=0, created_at=NOW, updated_at=NOW)
        s.add(museum)
        s.flush()
        s.refresh(museum)
        catalog_numbers.add_other(s, 1, museum.namespace_id, "MUS 7")
    page.goto(page.url + "batch")
    page.get_by_role("button", name="send 1 2").click()
    page.get_by_text("Reassign collection").click()
    page.get_by_label("Move to collection").click()
    page.locator(".q-menu .q-item").filter(has_text="Museum").click()
    page.get_by_role("button", name="Reassign", exact=True).click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_contain_text("1 collection object already has a number from there and will go by it: TST-1 → MUS 7.")
    expect(dialog).to_contain_text("The others keep theirs.")
    dialog.get_by_role("button", name="Reassign").click()
    expect(page.get_by_text("1 now goes by the number from there.")).to_be_visible()
    with Session(engine) as s:
        assert [s.get(CollectionObject, i).catalog_number for i in (1, 2)] == ["MUS 7", "TST-2"]
