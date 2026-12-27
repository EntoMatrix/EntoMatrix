"""Field observations in Records and the window that adds several to an event, in a real
browser (#193)."""
import re
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest
from alembic.command import upgrade
from alembic.config import Config
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.models import (BiologicalRelationship, CollectingEvent, CollectionObject, ExternalIdentifier,
                        FieldOccurrence, Repository, Taxon)
from app.services import biological, events, external_ids, field_occurrence as fo_svc, persons, specimens

pytest.importorskip("playwright.sync_api")
from playwright.sync_api import expect, sync_playwright  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
NOW = "2026-01-01T00:00:00"

_SERVER = """
import sys
from pathlib import Path
from nicegui import app as ng_app, ui
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from app import config
tmp = Path(sys.argv[3])
config._CONFIG_PATH = tmp / 'config.json'
from app.services import inaturalist as inat, media as media_svc
media_svc.media_dir = lambda: tmp / 'media'
from app.ui import record_sheet
record_sheet.exports_dir = lambda: tmp / 'exports'
record_sheet.file_manager.reveal = lambda path: (tmp / 'shown').write_text(str(path))
from app.ui import dialog_keys, explore, form_section, ready_button, records_tab, taxon_search, theme_tokens
from app.ui.map_picker import add_map_assets
async def _nothing(term):
    return []
taxon_search.tw_svc.search_taxon_names = _nothing        # no network
async def _fetch(ids):
    known = {
        1: inat.Observation(1, 'Aus bus', 'ICZN', '2024-06-15', '14:32', 47.4432, 11.264, 10, False, 'Jane Doe', 'species'),
        2: inat.Observation(2, 'Cus dus', 'ICZN', '2024-06-18', '', 47.5, 11.264, 10, False, 'Jane Doe', 'species')}
    if 500 in ids:
        raise inat.LookupFailed('iNaturalist did not answer in time. Try again.')
    return [known[i] for i in ids if i in known], [i for i in ids if i not in known]
inat.fetch = _fetch
ng_app.add_static_files('/static', 'app/static')
sf = sessionmaker(create_engine(sys.argv[2]))

@ui.page('/')
def page(event: int = 0, observation: int = 0, dark: bool = False, limit: int = 0):
    if limit:
        real = records_tab.explore_svc.recent_observations
        records_tab.explore_svc.recent_observations = lambda s, **k: real(s, **{**k, 'limit': limit})
    ui.dark_mode(dark)
    ui.query('body').classes('dark' if dark else '')
    add_map_assets()
    ui.add_head_html(f'<style>{theme_tokens.CSS}</style>')
    from app.ui import dwc_help
    for css in (form_section.CSS, ready_button.CSS, dialog_keys.HEAD_HTML, dwc_help.HEAD_HTML):
        ui.add_head_html(css)
    with ui.column().classes('w-full'):
        handle = records_tab.build_records_tab(sf)
    if event:
        handle['open_event'](event)
    if observation:
        handle['open_observation'](observation)
    changed = ui.label().props('id=changed')
    ui.timer(0.3, lambda: changed.set_text('changed' if handle['has_content']() else 'clean'))

@ui.page('/explore')
def explore_page(dark: bool = False):
    ui.dark_mode(dark)
    ui.query('body').classes('dark' if dark else '')
    add_map_assets()
    ui.add_head_html(f'<style>{theme_tokens.CSS}</style>')
    told = ui.label().props('id=told')
    handle = explore.build_explore_panel(
        sf, on_open_specimen=lambda i: told.set_text(f'specimen {i}'),
        on_open_event=lambda i: told.set_text(f'event {i}'),
        on_open_observation=lambda i: told.set_text(f'observation {i}'))
    ui.button('for batch', on_click=lambda: told.set_text(f"batch {sorted(handle['specimen_ids']() or [])}"))
ui.run(host='127.0.0.1', port=int(sys.argv[1]), show=False, reload=False)
"""


def _fill(s) -> None:
    def taxon(name, rank, parent=None, code="ICZN"):
        t = Taxon(scientific_name=name, taxon_rank=rank, nomenclatural_code=code,
                  parent_name_usage_id=parent.id if parent else None, created_at=NOW, updated_at=NOW)
        s.add(t)
        s.flush()
        return t
    genus = taxon("Aus", "genus")
    beetle, other = taxon("Aus bus", "species", genus), taxon("Aus cus", "species", genus)
    plant = taxon("Petasites hybridus", "species", taxon("Petasites", "genus", code="ICN"), code="ICN")
    for r in s.query(Repository):
        r.is_default = 0
    s.flush()
    s.add(repo := Repository(collection_code="EXC", collection_full_name="Example Collection", is_default=1,
                             created_at=NOW, updated_at=NOW))
    rel = BiologicalRelationship(name="feeds upon", created_at=NOW, updated_at=NOW)
    s.add(rel)
    s.flush()
    jane = persons.get_or_create_person(s, full_name="Jane Doe")
    ev = events.create_collecting_event(
        s, country="Germany", locality="Isar bank", event_date="2024-06-15", recorded_by_id=jane.id,
        decimal_latitude=47.443, decimal_longitude=11.264, coordinate_uncertainty_in_meters=100)
    co = CollectionObject(catalog_number="EXC-1", repository_id=repo.id, individual_count=1,
                          collecting_event_id=ev.id, created_at=NOW, updated_at=NOW)
    s.add(co)
    s.flush()
    specimens.create_determination(s, collection_object_id=co.id, taxon_id=beetle.id)
    biological.save_association_as_field_occurrence(                                    # observation 1
        s, collection_object_id=co.id, biological_relationship_id=rel.id, taxon_id=plant.id)
    fo = fo_svc.create_field_occurrence(                                                # observation 2
        s, collecting_event_id=ev.id, taxon_id=other.id, sex="male", individual_count=3,
        life_stage="larva", occurrence_remarks="under bark", identified_by_id=jane.id)
    external_ids.add_identifier(s, target_kind="field_occurrence", target_id=fo.id,
                                value="https://www.inaturalist.org/observations/77")


@pytest.fixture
def world(tmp_path):
    (tmp_path / "media").mkdir()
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
        deadline = time.monotonic() + 30
        while True:
            with socket.socket() as sock:
                if sock.connect_ex(("127.0.0.1", port)) == 0:
                    break
            if proc.poll() is not None or time.monotonic() > deadline:
                pytest.fail("server did not start:\n" + log_path.read_text())
            time.sleep(0.1)
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="chromium")
            page = browser.new_page(viewport={"width": 1500, "height": 1000})
            page.set_default_timeout(8000)

            def go(path):
                page.goto(f"http://127.0.0.1:{port}/{path}")
                page.wait_for_function("window.did_handshake")
                return page
            yield go, engine
            browser.close()
        assert "Traceback" not in log_path.read_text(), log_path.read_text()[-3000:]
    finally:
        proc.terminate()
        proc.wait(timeout=10)


def _panel(page, title):
    return page.locator(".q-card").filter(has=page.locator(".rsheet-hd", has_text=title)).last


def test_the_sheet_of_an_observation(world):
    page = world[0]("?observation=2")
    expect(page.locator(".rsheet-hero")).to_contain_text("Aus cus")
    expect(page.locator(".rsheet-hero")).to_contain_text("3× male")
    for text in ("larva", "HumanObservation", "under bark"):
        expect(_panel(page, "Observation")).to_contain_text(text)
    expect(_panel(page, "Links").get_by_role("link")).to_have_attribute(
        "href", "https://www.inaturalist.org/observations/77")
    expect(_panel(page, "Collecting event")).to_contain_text("Observed by")
    expect(page.get_by_text("In the collection")).to_have_count(0)


def test_the_box_of_an_event_is_explained(world):
    page = world[0]("?event=1")
    expect(_panel(page, "Field observations")).to_be_visible()
    page.keyboard.press("Alt+Shift+Slash")
    page.locator(".dwc-bubble[data-dwc='help:']").hover()
    texts = page.locator("#dwc-pop p")
    expect(texts.nth(0)).to_contain_text("without a physical specimen")
    expect(texts.nth(0)).to_contain_text("a plant list")
    expect(texts.nth(1)).to_contain_text("HumanObservation")
    expect(texts.nth(2)).to_contain_text("are listed too")
    expect(_panel(page, "Field observations").locator(".ex-spec-row", has_text="Petasites")).to_have_count(1)


def test_edit_an_observation_and_give_it_its_own_event(world):
    page, engine = world[0]("?observation=2"), world[1]
    page.get_by_role("button", name="Edit", exact=True).click()
    expect(page.get_by_text("Event #1 — shared by 1 specimen and 1 observation")).to_be_visible()
    expect(page.get_by_text("typeStatus").filter(visible=True)).to_have_count(0)
    expect(page.locator("#changed")).to_have_text("clean")
    page.get_by_label("individualCount").fill("7")
    expect(page.locator("#changed")).to_have_text("changed")
    page.get_by_role("button", name="Detach & copy event").click()
    expect(page.get_by_text("Save or drop your other changes first")).to_be_visible()
    page.get_by_label("individualCount").fill("3")
    expect(page.locator("#changed")).to_have_text("clean")
    page.get_by_role("button", name="Detach & copy event").click()
    expect(page.get_by_text("Event #2", exact=True)).to_be_visible()
    page.get_by_label("individualCount").fill("5")
    expect(page.locator("#changed")).to_have_text("changed")
    page.get_by_label("locality", exact=True).fill("Isar bank, south")
    page.get_by_role("button", name="Save changes").click()
    expect(_panel(page, "Collecting event")).to_contain_text("Isar bank, south")
    expect(page.locator("#changed")).to_have_text("clean")
    with Session(engine) as s:
        fo = s.get(FieldOccurrence, 2)
        assert (fo.individual_count, fo.collecting_event.locality) == (5, "Isar bank, south")
        assert s.get(CollectingEvent, 1).locality == "Isar bank"
        assert s.get(CollectionObject, 1).collecting_event_id == 1


def test_the_host_of_a_specimen(world):
    page = world[0]("?observation=1")
    expect(_panel(page, "Host of")).to_contain_text("EXC-1")
    expect(page.get_by_role("button", name="Delete")).to_have_count(0)
    page.get_by_role("button", name="Edit", exact=True).click()
    expect(page.get_by_role("button", name="Edit all")).to_be_visible()
    expect(page.get_by_role("button", name="Detach & copy event")).to_have_count(0)
    page.get_by_role("button", name="Drop changes").first.click()
    expect(page.get_by_role("button", name="Edit all")).to_have_count(0)       # drawn anew: a click before is lost
    # Under load the click was lost a few times (2026-12-27) and never alone: a failure tells where it went.
    page.evaluate("""() => { window.seen = []; for (const kind of ['mousedown', 'mouseup', 'click'])
        document.addEventListener(kind, e => seen.push([kind, e.clientY, e.target.id || e.target.className,
            !!e.target.closest('.ex-spec-row')]), true);
        new MutationObserver(all => all.forEach(m => m.addedNodes.length && seen.push(
            ['added', String(m.target.className).slice(0, 40)]))).observe(document.body, {childList: true, subtree: true}); }""")
    _panel(page, "Host of").locator(".ex-spec-row").click()
    try:
        expect(page.locator(".rsheet-hero")).to_contain_text("Aus bus")
    except AssertionError:
        pytest.fail(f"the specimen did not open: {page.evaluate('seen')}")


def test_delete_an_observation(world):
    page, engine = world[0]("?observation=2"), world[1]
    page.get_by_role("button", name="Delete").click()
    page.locator(".q-dialog").get_by_role("button", name="Delete").click()
    expect(page.get_by_text("Recently updated field observations")).to_be_visible()
    expect(page.locator(".tp-recent-row")).to_have_count(1)
    with Session(engine) as s:
        assert [f.id for f in s.query(FieldOccurrence)] == [1]


def test_an_old_observation_stays_open_while_others_are_added(world):
    """It is not among those the search box lists: its form must not close with what was typed."""
    page, engine = world[0]("?observation=2&limit=1"), world[1]
    page.get_by_role("button", name="Edit", exact=True).click()
    page.get_by_label("individualCount").fill("7")
    with Session(engine) as s, s.begin():
        for _ in range(2):
            fo_svc.create_field_occurrence(s, collecting_event_id=1, taxon_id=s.query(Taxon).first().id)
    page.wait_for_timeout(5000)                             # two rounds of the timer
    expect(page.get_by_label("individualCount")).to_have_value("7")


def test_search_among_observations(world):
    page = world[0]("")
    page.get_by_role("button", name="Observations").click()
    expect(page.locator(".tp-recent-row")).to_have_count(2)
    page.get_by_label("Search field observations").fill("cus")
    page.locator(".q-menu .q-item").filter(has_text="Aus cus").click()
    expect(page.locator(".rsheet-hero")).to_contain_text("Aus cus")


def _add_window(page):
    _panel(page, "Field observations (2)").get_by_role("button", name="Add field observations").click()
    return page.locator(".ao-window")


def test_add_several_to_an_event(world):
    page, engine = world[0]("?event=1"), world[1]
    win = _add_window(page)
    expect(win.get_by_text("Jane Doe")).to_be_visible()
    win.get_by_label("dateIdentified").fill("2024-06-20")
    win.get_by_label("lifeStage").fill("adult")
    win.get_by_label("iNaturalist links").fill(
        "https://www.inaturalist.org/observations/1 https://www.inaturalist.org/observations/2\n"
        "https://www.inaturalist.org/observations/77 https://www.inaturalist.org/observations/99")
    win.get_by_role("button", name="Look up").click()
    rows = win.locator(".ao-row")
    expect(rows).to_have_count(2)
    expect(rows.nth(0)).to_contain_text("Aus bus")
    expect(rows.nth(0)).to_contain_text("22 m away (±10 m) · same day, 14:32")
    expect(rows.nth(0).locator(".ao-off")).to_have_count(0)
    expect(rows.nth(1).locator(".ao-off")).to_have_text(["6.3 km away (±10 m)", "3 days later"])
    expect(page.get_by_text("77 is already recorded on a field observation")).to_be_visible()
    expect(page.get_by_text("no public observation 99")).to_be_visible()
    save = win.locator(".btn-save")
    expect(win.get_by_text("Links that are not looked up yet").or_(
        win.get_by_text("One observation has no name")).first).to_be_visible()
    save.click()
    expect(rows).to_have_count(2)                                    # refused
    win.get_by_label("iNaturalist links").fill("")
    rows.nth(1).get_by_role("button", name="Remove").click()
    win.get_by_placeholder("Enter genus or species").fill("Aus cus")
    win.locator(".tw-dropdown-item:visible").first.click()
    win.get_by_role("button", name="Add", exact=True).click()
    expect(rows).to_have_count(2)
    rows.nth(1).get_by_label("count").fill("4")
    expect(save).to_have_text("saveSave all (2)")
    save.click()
    expect(_panel(page, "Field observations (4)")).to_be_visible()
    with Session(engine) as s:
        a, b = s.query(FieldOccurrence).filter(FieldOccurrence.id > 2).order_by(FieldOccurrence.id)
        for fo, name, count in ((a, "Aus bus", 1), (b, "Aus cus", 4)):
            det = fo.determinations[0]
            assert (det.taxon.scientific_name, fo.individual_count, fo.life_stage) == (name, count, "adult")
            assert (det.identified_by_person.full_name, det.date_identified) == ("Jane Doe", "2024-06-20")
            assert fo.collecting_event_id == 1
        links = s.query(ExternalIdentifier).filter(ExternalIdentifier.field_occurrence_id > 2).all()
        assert [(x.field_occurrence_id, x.value) for x in links] == [(a.id, "https://www.inaturalist.org/observations/1")]


def test_a_failed_look_up_keeps_the_links_and_cancel_asks(world):
    page, engine = world[0]("?event=1"), world[1]
    win = _add_window(page)
    field = win.get_by_label("iNaturalist links")
    field.fill("https://www.inaturalist.org/observations/500")
    win.get_by_role("button", name="Look up").click()
    expect(page.get_by_text("did not answer in time")).to_be_visible()
    expect(field).to_have_value("https://www.inaturalist.org/observations/500")
    field.fill("Aus bus")
    win.get_by_role("button", name="Look up").click()
    expect(page.get_by_text("Not a link to an iNaturalist observation: Aus")).to_be_visible()
    win.get_by_role("button", name="Cancel").click()
    page.get_by_role("button", name="Discard").click()
    expect(win).to_have_count(0)
    with Session(engine) as s:
        assert s.query(FieldOccurrence).count() == 2


def test_a_name_that_is_not_here_is_picked_by_hand(world):
    page, engine = world[0]("?event=1"), world[1]
    win = _add_window(page)
    win.get_by_label("iNaturalist links").fill("https://www.inaturalist.org/observations/2")
    win.get_by_role("button", name="Look up").click()
    row = win.locator(".ao-row")
    expect(row).to_contain_text("there: Cus dus")
    expect(win.get_by_text("One observation has no name").first).to_be_visible()
    row.locator("input").first.click()
    expect(row.locator("input").first).to_have_value("Cus dus")
    row.locator("input").first.fill("Aus cus")
    row.locator(".tw-dropdown-item:visible").first.click()
    win.locator(".btn-save").click()
    expect(win).to_have_count(0)
    with Session(engine) as s:
        fo = s.get(FieldOccurrence, 3)
        assert fo.determinations[0].taxon.scientific_name == "Aus cus"


def test_explore_with_and_without_observations(world):
    page = world[0]("explore")
    told, switch = page.locator("#told"), page.get_by_role("switch", name="Field observations")
    page.get_by_role("button", name="Specimens", exact=True).click()
    rows = page.locator(".ex-spec-row")
    expect(rows).to_have_count(1)
    switch.click()
    expect(rows).to_have_count(3)
    expect(page.get_by_text("1 specimen and 2 observations")).to_be_visible()
    expect(rows.filter(has_text="host of EXC-1")).to_contain_text("Petasites hybridus")
    rows.filter(has_text="Aus cus").click()
    expect(told).to_have_text("observation 2")
    rows.filter(has_text="Aus bus").click()
    expect(told).to_have_text("specimen 1")
    page.get_by_role("button", name="Taxa", exact=True).click()
    expect(page.locator(".ex-pill")).to_have_text(["1 obs.", "1", "1 obs."])
    page.get_by_role("button", name="Events", exact=True).click()
    expect(page.locator(".rs-badge").filter(has_text="obs.")).to_have_text("2\u00a0obs.")
    page.get_by_role("button", name="Map", exact=True).click()
    expect(page.get_by_text("3 records and 1 event georeferenced")).to_be_visible()
    page.get_by_role("button", name="Dashboard", exact=True).click()
    expect(page.get_by_text("Specimens and observations over time")).to_be_visible()
    page.reload()                                                       # remembered
    page.wait_for_function("window.did_handshake")
    expect(switch).to_be_checked()
    switch.click()
    expect(page.get_by_text("Specimens over time")).to_be_visible()


def test_a_copy_of_a_picture(world, tmp_path):
    """Under a name one can read, in the folder of the exports."""
    go, engine = world
    from app.services import media
    with Session(engine) as s, s.begin():
        real, media.media_dir = media.media_dir, lambda: tmp_path / "media"
        try:
            for data in (b"one", b"two"):
                media.add_attachment(s, target_kind="field_occurrence", target_id=2, data=data, filename="IMG.JPG")
        finally:
            media.media_dir = real
    page, out = go("?observation=2"), tmp_path / "exports"
    panel = _panel(page, "Media")
    panel.get_by_role("button", name="Save a copy").filter(visible=True).click()
    expect(page.get_by_text(re.compile("Saved as Aus_cus_seen.*_1.jpg"))).to_be_visible()
    one = next(out.glob("*.jpg"))
    assert one.read_bytes() == b"one"
    panel.get_by_role("button", name="Save all (2)").click()
    expect(page.get_by_text(re.compile("2 files saved in Aus_cus_seen"))).to_be_visible()
    folder = next(p for p in out.iterdir() if p.is_dir())
    assert sorted(p.read_bytes() for p in folder.iterdir()) == [b"one", b"two"]
    page.wait_for_timeout(300)
    assert (tmp_path / "shown").read_text().startswith(str(folder))
