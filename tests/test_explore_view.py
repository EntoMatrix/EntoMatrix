"""Explore opens in the view it was left in."""
import json
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
NOW = "2026-01-01T00:00:00"

# As in the app: Explore is built while another tab is open.
_SERVER = """
import sys
from pathlib import Path
from nicegui import app as ng_app, ui
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from app import config
config._CONFIG_PATH = Path(sys.argv[3])        # never the user's own
from app.ui import record_summary, specimen_map, theme_tokens
from app.ui.explore import build_explore_panel
from app.ui.map_picker import add_map_assets
factory = sessionmaker(create_engine(sys.argv[2]))
ng_app.add_static_files('/static', 'app/static')

@ui.page('/')
def page():
    config._instance = None                    # as after a restart
    add_map_assets()
    ui.add_head_html(f'<style>{theme_tokens.CSS}</style>')
    ui.add_head_html(record_summary.CSS)
    ui.add_head_html(specimen_map.HEAD_HTML)
    with ui.tabs(value='first') as tabs:
        ui.tab('first')
        ui.tab('explore')
    with ui.tab_panels(tabs, value='first').classes('w-full'):
        with ui.tab_panel('first'):
            ui.button('events link', on_click=lambda: (handle['open_groups']([], 'events'), tabs.set_value('explore')))
            ui.button('link', on_click=lambda: (handle['open_groups']([]), tabs.set_value('explore')))
            ui.button('list', on_click=lambda: (handle['open_groups'](
                [{'op': 'and', 'facets': [{'kind': 'co_ids', 'key': [2, 3], 'tag': 'Temporary filter', 'label': 'record list from X'}]}]),
                tabs.set_value('explore')))
        with ui.tab_panel('explore'):
            sent = ui.label('-').props('id=sent')
            handle = build_explore_panel(factory, on_open_specimen=lambda i: None,
                                         on_open_event=lambda i: None)
            def rename():
                from app.models import Person
                from app.services import persons
                with factory() as s, s.begin():
                    persons.update_person(s, s.query(Person).filter_by(full_name='Ann Old').one().id, full_name='Ann New')
            ui.button('rename', on_click=rename)
            ui.button('for batch', on_click=lambda: sent.set_text(str(handle['specimen_ids']())))

ui.run(host='127.0.0.1', port=int(sys.argv[1]), show=False, reload=False)
"""


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    pytest.importorskip("playwright.sync_api")
    from alembic.command import upgrade
    from alembic.config import Config
    from playwright.sync_api import sync_playwright
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from app.models import CollectionObject, Person, Repository, Taxon, TaxonDetermination
    from app.services import events

    tmp = tmp_path_factory.mktemp("explore")
    db_url = f"sqlite:///{tmp / 'test.db'}"
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", db_url)
    upgrade(cfg, "head")
    engine = create_engine(db_url)
    with Session(engine) as s, s.begin():
        s.add(Person(full_name="Ann Old", created_at=NOW, updated_at=NOW))
        museum = Repository(collection_full_name="Museum", is_default=0, created_at=NOW, updated_at=NOW)
        genus = Taxon(scientific_name="Otiorhynchus", name_element="Otiorhynchus", taxon_rank="genus",
                      nomenclatural_code="ICZN", created_at=NOW, updated_at=NOW)
        s.add_all([museum, genus])
        s.flush()
        ev = events.create_collecting_event(s, event_date="2024-06-15", locality="Karwendel",
                                            decimal_latitude=47.44, decimal_longitude=11.26)
        co = CollectionObject(repository_id=museum.id, individual_count=1, basis_of_record="PreservedSpecimen",
                              collecting_event_id=ev.id, created_at=NOW, updated_at=NOW)
        s.add(co)
        s.add_all([CollectionObject(repository_id=museum.id, individual_count=1, catalog_number=n,
                                    basis_of_record="PreservedSpecimen", created_at=NOW, updated_at=NOW)
                   for n in ("MUS-7", "MUS-70", "MUS-8")])
        s.flush()
        s.add(TaxonDetermination(collection_object_id=co.id, taxon_id=genus.id, is_current=1,
                                 created_at=NOW, updated_at=NOW))
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    config = tmp / "config.json"
    proc = subprocess.Popen([sys.executable, "-c", _SERVER, str(port), db_url, str(config)], cwd=REPO,
                            stdout=subprocess.DEVNULL, stderr=(tmp / "log").open("w"))
    try:
        for _ in range(300):
            with socket.socket() as sock:
                if sock.connect_ex(("127.0.0.1", port)) == 0:
                    break
            time.sleep(0.1)
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="chromium")
            yield browser, f"http://127.0.0.1:{port}", config
            browser.close()
    finally:
        proc.terminate()
        proc.wait()


@pytest.fixture
def explore(world):
    browser, url, config = world
    pages = []

    def _open(kept=None, by="tab"):
        if kept is not None:
            config.write_text(json.dumps({"explore_view": kept}))
        page = browser.new_page(viewport={"width": 1300, "height": 900})
        pages.append(page)
        page.goto(url)
        page.wait_for_function("window.did_handshake")
        (page.get_by_role("tab", name="explore") if by == "tab"
         else page.get_by_role("button", name=by, exact=True)).click()
        page.get_by_role("button", name="Dashboard").wait_for()
        return page

    yield _open
    for page in pages:
        page.close()


def _open_view(page):
    """The view whose button is filled in."""
    names = ["Taxa", "Records", "Events", "Map", "Dashboard"]
    on = [n for n in names if "q-btn--flat" not in
          page.get_by_role("button", name=n, exact=True).get_attribute("class")]
    assert len(on) == 1, on
    return on[0]


def test_the_view_picked_last_is_open_the_next_time(explore, world):
    config = world[2]
    page = explore("taxa")
    assert _open_view(page) == "Taxa"
    page.get_by_role("button", name="Records", exact=True).click()
    page.get_by_text("Karwendel").first.wait_for()
    assert json.loads(config.read_text())["explore_view"] == "specimens"
    again = explore()
    assert _open_view(again) == "Records"
    again.get_by_text("Karwendel").first.wait_for()


@pytest.mark.parametrize("kept, name, drawn", [
    ("events", "Events", "text=Karwendel"),
    ("map", "Map", ".leaflet-interactive"),
    ("dashboard", "Dashboard", "canvas"),
])
def test_each_view_is_drawn_when_explore_starts_with_it(explore, kept, name, drawn):
    page = explore(kept)
    assert _open_view(page) == name
    thing = page.locator(drawn).first
    thing.wait_for()
    page.wait_for_timeout(500)
    box = thing.bounding_box()
    assert box["width"] > 5 and box["height"] > 5
    if kept != "events":
        whole = page.locator(".leaflet-container" if kept == "map" else "canvas").first.bounding_box()
        assert whole["width"] > 300 and whole["height"] > 150


def test_a_link_to_the_specimen_list_is_not_remembered(explore, world):
    page = explore("map", by="link")
    assert _open_view(page) == "Records"
    assert json.loads(world[2].read_text())["explore_view"] == "map"


def test_a_link_can_open_another_view(explore, world):
    page = explore("map", by="events link")
    assert _open_view(page) == "Events"
    page.get_by_text("Karwendel").first.wait_for()
    assert json.loads(world[2].read_text())["explore_view"] == "map"


def test_batch_tools_get_the_specimens_of_the_search(explore):
    page = explore("specimens")
    assert page.get_by_role("button", name="Batch tools").count() == 0
    send = page.get_by_role("button", name="for batch")
    send.click()
    page.wait_for_function("document.querySelector('#sent').textContent === 'None'")   # not the whole collection
    page.get_by_placeholder("Search taxa").first.fill("Otiorhynchus")
    page.locator(".ex-drop .ex-item").first.click()
    page.wait_for_timeout(500)
    send.click()
    page.wait_for_function("document.querySelector('#sent').textContent === '[1]'")


def test_one_catalog_number_is_typed(explore):
    page = explore("specimens")
    page.get_by_placeholder("Search taxa").fill("mus-7")
    items = page.locator(".ex-drop .ex-item")
    items.nth(1).wait_for()
    assert [t.split("MUS")[1] for t in items.all_text_contents()] == ["-7", "-70"]
    items.first.click()
    page.get_by_text("1 collection object", exact=True).wait_for()


def test_a_list_of_catalog_numbers_is_pasted(explore):
    page = explore("specimens")
    box = page.get_by_placeholder("Search taxa")
    box.evaluate("""e => { const d = new DataTransfer(); d.setData('text', 'MUS-7\\nMUS-8\\nMUS-99');
        e.dispatchEvent(new ClipboardEvent('paste', {clipboardData: d, bubbles: true, cancelable: true})); }""")
    dialog = page.get_by_role("dialog")
    dialog.get_by_role("button", name="Add filter").click()
    dialog.get_by_text("1 not found: MUS-99").wait_for()             # said before anything happens
    dialog.get_by_role("button", name="Add the 2 found").click()
    page.get_by_text("2 collection objects", exact=True).wait_for()
    page.locator(".ex-chip").get_by_text("2 numbers").wait_for()
    page.get_by_role("button", name="for batch").click()
    page.wait_for_function("document.querySelector('#sent').textContent.split(',').length === 2")

    page.get_by_role("button", name="Clear all").click()
    page.locator(".ex-chip").wait_for(state="detached")              # the bar is drawn anew
    page.get_by_role("button", name="Catalog numbers").click()
    page.get_by_role("dialog").get_by_label("Catalog numbers").fill("MUS-99")
    page.get_by_role("dialog").get_by_role("button", name="Add filter").click()
    assert page.get_by_role("dialog").get_by_role("button", name="Add the 0 found").is_disabled()


def test_an_unknown_view_opens_the_first_one(explore):
    assert _open_view(explore("drawers")) == "Taxa"


def test_count_and_view_buttons_share_a_row_and_the_buttons_stay_put(explore):
    page = explore("taxa")
    page.set_viewport_size({"width": 1500, "height": 900})
    places = []
    for view in ("Taxa", "Map", "Records"):
        page.get_by_role("button", name=view, exact=True).click()
        page.wait_for_timeout(600)
        places.append(page.get_by_role("button", name="Taxa", exact=True).bounding_box())
    switch = page.get_by_role("switch", name="Field occurrences").bounding_box()
    assert switch["x"] + switch["width"] < places[0]["x"]
    assert places[0]["y"] < switch["y"] + switch["height"] / 2 < places[0]["y"] + places[0]["height"]
    assert places[0] == places[1] == places[2]


def _draw(page, corners, close=True):
    """Click ``corners`` (pixels from the middle of the map) and the first one again."""
    page.locator(".sp-drawing").wait_for()
    box = page.locator(".sp-map").last.bounding_box()
    x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    for dx, dy in [*corners, *corners[:close]]:
        page.mouse.click(x + dx, y + dy)
        page.wait_for_timeout(350)                       # not a double-click


AROUND = [(-80, -80), (80, -80), (80, 80), (-80, 80)]


@pytest.mark.parametrize("large", [False, True])
def test_an_area_drawn_on_the_map_is_a_filter(explore, large):
    page = explore("map")
    page.locator(".sp-dot").wait_for()
    page.wait_for_timeout(400)
    page.get_by_text("Not shown: 3 collection objects without coordinates.").wait_for()
    if large:
        page.get_by_role("button", name="Large map").click()
        page.locator(".q-dialog .sp-dot").wait_for()
        page.wait_for_timeout(600)
    select = page.get_by_role("button", name="Select an area").last
    select.click()
    page.get_by_text("Click the corners.").wait_for()
    _draw(page, AROUND[:2], close=False)
    if not large:                                        # keys typed elsewhere are not the map's
        search = page.get_by_placeholder("Search taxa")
        search.fill("Otx")
        search.press("Backspace")
        assert search.input_value() == "Ot"
        page.get_by_role("button", name="Catalog numbers").click()
        page.get_by_role("dialog").get_by_role("button", name="Add filter").focus()
        page.keyboard.press("Escape")
        page.get_by_role("dialog").wait_for(state="detached")
        assert page.locator(".sp-corner").count() == 2
        search.fill("")
        search.blur()
    else:                                                # the map's own buttons keep the focus: still its keys
        page.locator(".q-dialog .leaflet-control-layers").hover()
        page.locator(".q-dialog .leaflet-control-layers-selector").nth(1).click()
    page.keyboard.press("Escape")                        # given up: nothing is filtered
    page.get_by_text("Click the corners.").wait_for(state="hidden")
    assert page.locator(".q-dialog").count() == large
    assert page.locator(".ex-chip").count() == 0
    select.click()
    _draw(page, [AROUND[0], AROUND[2], AROUND[1], AROUND[3]])
    page.get_by_text("The line crosses itself").wait_for()
    assert page.locator(".ex-chip").count() == 0
    select.click()
    _draw(page, AROUND)
    chip = page.locator(".ex-chip")
    chip.get_by_text("1 polygon").wait_for()
    page.locator(".q-dialog").wait_for(state="detached")
    page.locator(".sp-area").wait_for(state="attached")
    assert page.get_by_text("without coordinates").count() == 0
    page.get_by_role("button", name="for batch").click()
    page.wait_for_function("document.querySelector('#sent').textContent === '[1]'")
    page.get_by_role("button", name="Records", exact=True).click()
    page.get_by_text("1 collection object", exact=True).wait_for()            # in every view
    page.get_by_role("button", name="NOT", exact=True).click()
    page.get_by_text("3 collection objects", exact=True).wait_for()
    chip.locator(".ex-x").click()
    page.get_by_text("4 collection objects", exact=True).wait_for()


def test_extra_filters_have_one_apply(explore):
    page = explore("specimens")
    page.get_by_text("4 collection objects", exact=True).wait_for()
    page.get_by_role("button").filter(has_text="tune").click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_label("Disposition").click()
    page.get_by_role("option", name="on loan").click()
    dialog.get_by_text("Past identifications").click()
    dialog.get_by_role("button", name="Apply").click()
    dialog.wait_for(state="detached")
    chips = page.locator(".ex-chip")
    chips.get_by_text("on loan").wait_for()                          # both parts, by one button
    chips.get_by_text("current + past IDs").wait_for()
    page.get_by_text("0 collection object", exact=True).wait_for()
    page.get_by_role("button").filter(has_text="tune").click()       # opened again: nothing is added twice
    dialog.get_by_text("Past identifications").click()
    dialog.get_by_text("Current identification").click()
    dialog.get_by_role("button", name="Apply").click()
    page.get_by_text("Tick at least one kind of identification.").wait_for()
    dialog.get_by_text("Current identification").click()
    dialog.get_by_role("button", name="Apply").click()
    dialog.wait_for(state="detached")
    assert chips.count() == 1
    page.get_by_role("button").filter(has_text="tune").click()       # the identifications alone are no filter
    dialog.get_by_text("Verbatim").click()
    dialog.get_by_text("Current identification").click()
    dialog.get_by_role("button", name="Apply").click()
    dialog.wait_for(state="detached")
    chips.filter(has_text="on loan").locator(".ex-x").click()
    chips.filter(has_text="on loan").wait_for(state="detached")
    page.get_by_role("button", name="for batch").click()
    page.wait_for_function("document.querySelector('#sent').textContent === 'None'")
    page.get_by_role("button").filter(has_text="tune").click()       # but "past" alone does limit
    dialog.get_by_text("Verbatim").click()
    dialog.get_by_text("Past identifications").click()
    dialog.get_by_role("button", name="Apply").click()
    dialog.wait_for(state="detached")
    page.get_by_role("button", name="for batch").click()
    page.wait_for_function("document.querySelector('#sent').textContent === '[]'")


def test_a_list_from_another_page_is_a_temporary_filter(explore):
    page = explore("taxa", by="tab")
    page.get_by_placeholder("Search taxa").first.fill("Otiorhynchus")
    page.locator(".ex-drop .ex-item").first.click()
    chips = page.locator(".ex-chip")
    chips.first.wait_for()
    for _ in range(2):                                      # the second list does not hide what was before the first
        page.get_by_role("tab", name="first").click()
        page.get_by_role("button", name="list", exact=True).click()
        page.get_by_text("record list from X").wait_for()
    assert chips.count() == 1
    page.get_by_text("2 collection objects", exact=True).wait_for()
    page.get_by_role("button", name="Save current search").click()
    page.get_by_role("dialog").get_by_role("textbox").fill("Mine")
    page.get_by_role("dialog").get_by_role("button", name="Save").click()
    page.get_by_text("is a fixed list of collection objects").wait_for()
    page.keyboard.press("Escape")
    page.get_by_title("Remove, and back to the filters before").click()
    page.locator(".ex-chip", has_text="Otiorhynchus").wait_for()
    assert chips.count() == 1
    page.get_by_text("1 collection object", exact=True).wait_for()


def _search(page, text):
    page.get_by_placeholder("Search taxa").last.fill(text)
    page.locator(".ex-drop .ex-item").first.click()
    page.locator(".ex-chip", has_text=text).wait_for()


def test_what_a_temporary_filter_changed_comes_back(explore):
    from playwright.sync_api import expect
    page = explore("specimens")
    seen, chips = page.get_by_role("switch", name="Field occurrences"), page.locator(".ex-chip")

    def _list():
        page.get_by_role("tab", name="first").click()
        page.get_by_role("button", name="list", exact=True).click()
        expect(chips.first).to_contain_text("record list from X")
        expect(seen).not_to_be_checked()
    seen.click()
    _search(page, "Otiorhynchus")
    _list()
    page.get_by_role("button", name="Add another search").click()
    page.locator(".ex-group").first.locator("button", has_text="close").click()         # its search, not its chip
    expect(chips).to_have_count(1)
    expect(chips).to_contain_text("Otiorhynchus")
    expect(seen).to_be_checked()
    _list()
    page.get_by_role("button", name="Clear all").click()
    expect(chips).to_have_count(0)
    expect(seen).to_be_checked()
    seen.click()


def test_past_identifications_belong_to_a_favorite_and_are_cleared(explore):
    from playwright.sync_api import expect
    page = explore("specimens")
    chips, dialog = page.locator(".ex-chip"), page.get_by_role("dialog")
    _search(page, "Otiorhynchus")
    page.locator(".ex-group button", has_text="tune").click()
    dialog.get_by_role("checkbox", name="Past identifications").click()
    dialog.get_by_role("button", name="Apply").click()
    expect(chips).to_have_count(2)
    page.get_by_role("button", name="Save current search").click()
    dialog.get_by_role("textbox").fill("With past")
    dialog.get_by_role("button", name="Save").click()
    page.locator(".ex-fav-name", has_text="With past").wait_for()
    page.get_by_role("button", name="Clear all").click()
    expect(chips).to_have_count(0)
    page.locator(".ex-fav-name", has_text="With past").click()
    expect(chips).to_have_count(2)
    expect(chips.last).to_contain_text("past")


def test_the_filter_shows_a_new_name(explore):
    from playwright.sync_api import expect
    page = explore("specimens")
    _search(page, "Ann Old")
    page.get_by_role("button", name="NOT", exact=True).click()
    page.get_by_role("button", name="rename").click()
    expect(page.locator(".ex-chip")).to_contain_text("Ann New")
