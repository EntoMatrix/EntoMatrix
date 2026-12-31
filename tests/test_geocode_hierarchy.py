"""Coordinates → administrative fields + island, from the areas containing the centre point."""
import asyncio
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest
from playwright.sync_api import expect, sync_playwright

from app.services import geocoding
from app.services.geocoding import resolve_fields
from tests.server_log import read_log

REPO = Path(__file__).resolve().parents[1]


def _fields(iso, address, admin):
    return resolve_fields({"country_code": iso, **address}, {"admin": admin}, admin)


@pytest.mark.parametrize("iso,admin,county,municipality", [      # all measured 2026-12-24/29
    ("it", {6: "Firenze", 7: "Unione Montana dei Comuni del Mugello", 8: "Barberino di Mugello"},
     "Firenze", "Barberino di Mugello"),
    ("de", {7: "Bernbeuren (VGem)", 8: "Bernbeuren"}, "", "Bernbeuren"),
    ("es", {6: "Huesca", 7: "La Jacetania", 8: "Jaca"}, "Huesca", "Jaca"),
    ("fr", {6: "Drôme", 7: "Die", 8: "Saillans"}, "Drôme", "Saillans"),
    ("pt", {7: "Sintra", 8: "Sintra (Santa Maria e São Miguel)"}, "", "Sintra"),
    ("gr", {6: "Ρεθύμνης", 7: "Δήμος Ανωγείων"}, "Ρεθύμνης", "Δήμος Ανωγείων"),
    ("ch", {8: "Zermatt"}, "", "Zermatt"),
    ("be", {6: "Luxembourg", 7: "Marche-en-Famenne", 8: "La Roche-en-Ardenne"},
     "Luxembourg", "La Roche-en-Ardenne"),
    ("hu", {7: "Kecskeméti járás", 8: "Jakabszállás"}, "", "Jakabszállás"),
    ("ro", {7: "Zona Metropolitană Cluj", 8: "Săvădisla"}, "", "Săvădisla"),
    ("cz", {5: "okres Břeclav", 8: "Klentnice"}, "okres Břeclav", "Klentnice"),
    ("bg", {5: "Казанлък", 8: "Горно Черковище"}, "", "Казанлък"),
    ("ie", {6: "County Cork", 8: "Municipal District of Macroom"}, "County Cork", ""),
    ("fi", {7: "Imatran seutukunta", 8: "Ruokolahti"}, "", "Ruokolahti"),
    ("us", {6: "New York County", 7: "Manhattan"}, "New York County", ""),
    ("br", {8: "Rondinha", 9: "Rondinha"}, "", "Rondinha"),
    ("cl", {6: "Provincia de Huasco", 8: "Vallenar"}, "Provincia de Huasco", "Vallenar"),
    ("co", {5: "Sabana Occidente", 6: "Zipacón", 7: "Pueblo de Zipacón"}, "", "Zipacón"),
    ("in", {5: "Nadia", 6: "Ranaghat - II"}, "Nadia", ""),
    ("jp", {6: "葦北郡", 7: "芦北町"}, "葦北郡", "芦北町"),
    ("ph", {4: "Cagayan", 6: "Abulug"}, "Cagayan", "Abulug"),
])
def test_county_and_municipality_levels_are_those_of_the_country(iso, admin, county, municipality):
    f = _fields(iso, {}, {f"level{n}": name for n, name in admin.items()})
    assert (f["county"], f["municipality"]) == (county, municipality)


def test_a_country_without_levels_is_not_guessed():
    f = _fields("eg", {"ISO3166-2-lvl4": "EG-FYM"},
                {"level4": "Faiyum", "level6": "A", "level7": "B", "level8": "C"})
    assert (f["state"], f["county"], f["municipality"]) == ("Faiyum", "", "")
    assert not geocoding.knows_levels("EG") and geocoding.knows_levels("GB")


@pytest.mark.parametrize("iso,address,admin,county,municipality", [      # measured 2026-12-29
    ("gb", {"town": "Reading", "state": "England", "ISO3166-2-lvl4": "GB-ENG"},
     {"level6": "Reading", "level4": "England"}, "Reading", "Reading"),
    ("de", {"city": "Augsburg", "state": "Bayern", "ISO3166-2-lvl4": "DE-BY"},
     {"level6": "Augsburg", "level4": "Bayern"}, "Augsburg", "Augsburg"),
    ("at", {"city": "Salzburg", "state": "Salzburg", "ISO3166-2-lvl4": "AT-5"},
     {"level6": "Salzburg", "level4": "Salzburg"}, "Salzburg", "Salzburg"),
    ("at", {"city": "Wien", "ISO3166-2-lvl4": "AT-9"}, {"level4": "Wien"}, "", "Wien"),
    # the area is a county, or a province, that only shares its name with a town in it
    ("gb", {"city": "Derby", "county": "Derby", "ISO3166-2-lvl4": "GB-ENG"},
     {"level6": "Derby", "level4": "England"}, "Derby", ""),
    ("gb", {"town": "Woodley", "county": "Wokingham", "ISO3166-2-lvl4": "GB-ENG"},
     {"level6": "Wokingham", "level4": "England"}, "Wokingham", ""),
    ("am", {"city": "Երևան", "ISO3166-2-lvl4": "AM-ER"},      # below it are its quarters
     {"level4": "Երևան", "level5": "Կենտրոն"}, "", "Երևան"),
    ("ht", {"city": "Arrondissement de Port-au-Prince", "ISO3166-2-lvl4": "HT-OU"},
     {"level5": "Arrondissement de Port-au-Prince", "level8": "Port-au-Prince"},
     "Arrondissement de Port-au-Prince", "Port-au-Prince"),
    ("mw", {"city": "Lilongwe", "ISO3166-2-lvl3": "MW-C"},     # no municipalities: a district
     {"level3": "Central Region", "level4": "Lilongwe"}, "Lilongwe", ""),
    ("tr", {"city": "Antalya", "province": "Antalya", "county": "X", "ISO3166-2-lvl4": "TR-07"},
     {"level4": "Antalya"}, "", ""),
    ("us", {"city": "New York", "state": "New York", "county": "New York County",
            "ISO3166-2-lvl4": "US-NY"},
     {"level6": "New York County", "level4": "New York"}, "New York County", ""),
])
def test_a_town_that_is_its_own_county_or_state(iso, address, admin, county, municipality):
    f = _fields(iso, address, admin)
    assert (f["county"], f["municipality"]) == (county, municipality)


def test_a_town_that_is_a_state_is_not_guessed_in_a_country_without_levels():
    f = _fields("eg", {"city": "Luxor", "ISO3166-2-lvl4": "EG-LX"}, {"level4": "Luxor"})
    assert (f["state"], f["county"], f["municipality"]) == ("Luxor", "", "")


def test_a_first_order_subdivision_can_be_the_municipality():
    f = _fields("si", {"municipality": "Bovec", "ISO3166-2-lvl8": "SI-006"}, {"level8": "Bovec"})
    assert (f["state"], f["municipality"]) == ("Bovec", "Bovec")


def test_country_and_state_english_the_rest_local():
    f = resolve_fields(
        {"city": "Barberino di Mugello", "county": "Firenze", "ISO3166-2-lvl6": "IT-FI",
         "state": "Toscana", "ISO3166-2-lvl4": "IT-52", "island": "Isola", "country": "Italia",
         "country_code": "it"},
        {"country": "Italy", "admin": {"level6": "Florence", "level4": "Tuscany"}},
        {"level8": "Barberino di Mugello", "level6": "Firenze", "level4": "Toscana"})
    assert (f["country"], f["country_code"]) == ("Italy", "IT")
    assert (f["state"], f["state_code"]) == ("Tuscany", "IT-52")      # not the coded province
    assert (f["county"], f["island"]) == ("Firenze", "Isola")


def test_state_is_found_by_its_iso_tag_not_its_level():
    gr = resolve_fields({"ISO3166-2-lvl5": "GR-M", "country_code": "gr"},
                        {"admin": {"level5": "Region of Crete",
                                   "level4": "Decentralized Administration"}},
                        {"level5": "Περιφέρεια Κρήτης", "level4": "Αποκεντρωμένη Διοίκηση"})
    assert (gr["state"], gr["state_code"]) == ("Region of Crete", "GR-M")
    pt = resolve_fields({"ISO3166-2-lvl6": "PT-11", "country_code": "pt"},
                        {"admin": {"level7": "Sintra", "level6": "Lisbon"}},
                        {"level7": "Sintra", "level6": "Lisboa"})
    assert (pt["state"], pt["state_code"], pt["county"]) == ("Lisbon", "PT-11", "")


def test_state_name_is_not_the_entry_before_its_tag():
    # Measured 2026-12-24 at 35.6586, 139.7454: jsonv2 leaves Tokyo itself out.
    jp = {"quarter": "芝公園", "city": "港区", "ISO3166-2-lvl4": "JP-13", "country_code": "jp"}
    f = resolve_fields(jp, {"country": "Japan", "admin": {"level7": "Minato", "level4": "Tokyo"}},
                       {"level7": "港区", "level4": "東京都"})
    assert (f["state"], f["state_code"], f["municipality"]) == ("Tokyo", "JP-13", "港区")
    f = resolve_fields(jp, {"country": "Japan"}, {})         # name not given: no code either
    assert (f["state"], f["state_code"]) == ("", "")


def _run_lookup(monkeypatch, handler):
    real = httpx.AsyncClient
    monkeypatch.setattr(geocoding.httpx, "AsyncClient",
                        lambda **k: real(transport=httpx.MockTransport(handler), **k))
    monkeypatch.setattr(geocoding, "_MIN_GAP_S", 0)
    monkeypatch.setattr(geocoding, "_RETRY_AFTER_S", 0)
    monkeypatch.setattr(geocoding, "_lock", asyncio.Lock())
    return asyncio.run(geocoding.lookup(1, 2))


def test_open_sea_is_not_a_failure(monkeypatch):
    assert _run_lookup(monkeypatch,
                       lambda r: httpx.Response(200, json={"error": "Unable to geocode"})) is None


@pytest.mark.parametrize("status,calls", [(503, 2), (429, 1), (403, 1), (400, 1)])
def test_refusals_are_loud_and_a_block_is_not_hammered(monkeypatch, status, calls):
    seen = []
    with pytest.raises(geocoding.LookupFailed, match=str(status)):
        _run_lookup(monkeypatch, lambda r: seen.append(r) or httpx.Response(status))
    assert len(seen) == calls


def test_each_language_comes_from_its_own_request(monkeypatch):
    def handler(request):
        if request.url.params["format"] == "jsonv2":
            assert "accept-language" not in request.url.params
            return httpx.Response(200, json={"address": {
                "island": "Κρήτη", "ISO3166-2-lvl5": "GR-M", "country_code": "gr"}})
        en = request.url.params.get("accept-language") == "en"
        return httpx.Response(200, json={"features": [{"properties": {"geocoding": {
            "country": "Greece" if en else "Ελλάς",
            "admin": {"level5": "Region of Crete" if en else "Περιφέρεια Κρήτης",
                      "level7": "Municipality of Anogia" if en else "Δήμος Ανωγείων"}}}}]})
    f = _run_lookup(monkeypatch, handler)
    assert (f["country"], f["state"], f["municipality"], f["island"]) == (
        "Greece", "Region of Crete", "Δήμος Ανωγείων", "Κρήτη")


def test_half_an_answer_is_refused(monkeypatch):
    def handler(request):
        if request.url.params["format"] == "jsonv2":
            return httpx.Response(200, json={"address": {"country": "Italy", "country_code": "it"}})
        return httpx.Response(200, json={"error": "x"})
    with pytest.raises(geocoding.LookupFailed):
        _run_lookup(monkeypatch, handler)


# The real form on a throw-away database, with only the service's answer replaced.
_SERVER = """
import asyncio, sys
from nicegui import app as ng_app, ui
from alembic.command import upgrade
from alembic.config import Config
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
import app.ui.collecting_event_form as cef
from app.services import geocoding

url = 'sqlite:///' + sys.argv[2]
cfg = Config('alembic.ini'); cfg.set_main_option('sqlalchemy.url', url); upgrade(cfg, 'head')
CRETE = dict(country='Greece', country_code='GR', state='Region of Crete', state_code='GR-M',
             county='Rethymno', municipality='Anogia', island='Kreta')

async def fake(lat, lon):
    if lat == 1.0: raise geocoding.LookupFailed('HTTP 502')
    if lat == 3.0: return dict(CRETE, state='', state_code='')
    if lat == 5.0: return dict(CRETE, country='Egypt', country_code='EG', county='', municipality='')
    if lat == 6.0: return dict(CRETE, country='Puerto Rico', country_code='PR', state='Florida', state_code='')
    if lat == 4.0: await asyncio.sleep(1.5)
    return None if lat == 2.0 else CRETE
from app.services import locate
locate.geocoding.lookup = fake
locate.offline_maps.installed = dict        # not the maps of whoever runs the tests
from app.services.vocabularies import state_province_vocab
with sessionmaker(create_engine(url))() as s, s.begin():
    state_province_vocab.get_or_create(s, 'Florida', code='US-FL')
ng_app.add_static_files('/static', 'app/static')
from app.services import session_resume
session_resume.install(ng_app)

@ui.page('/')
def page():
    from app.ui.map_picker import add_map_assets
    add_map_assets()
    form = cef.build_collecting_event_form(sessionmaker(create_engine(url)))
    out = ui.label('')
    def show():
        f = form['collect_fields']()
        out.set_text('|'.join(str(f.get(k) or '-') for k in ('country', 'state_province',
            'administrative_region', 'county', 'municipality', 'island', 'locality')))
    ui.button('show', on_click=show)
    ui.button('codes', on_click=lambda: out.set_text('codes {country_iso}/{state_province_iso}.'.format(
        **form['collect_fields']())))
    ui.button('reuse', on_click=lambda: form['load_place'](
        dict.fromkeys(cef.PLACE_FIELDS) | dict(country='Germany', locality='Uffing')))
    florida = dict(country='Puerto Rico', country_iso='PR', state_province='Florida', state_province_iso=None)
    ui.button('place PR', on_click=lambda: form['load_place'](dict.fromkeys(cef.PLACE_FIELDS) | florida))
    ui.button('event PR', on_click=lambda: form['load'](florida))
    ui.button('coords', on_click=lambda: out.set_text('server has {decimal_latitude} '
              '{decimal_longitude}'.format(**form['collect_fields']())))

ui.run(host='127.0.0.1', port=int(sys.argv[1]), show=False, reload=False)
"""


@pytest.fixture
def form_page(tmp_path):
    """The form in a real browser; fails on any traceback in the server log."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    log_path = tmp_path / "server.log"
    with log_path.open("w") as log:
        proc = subprocess.Popen([sys.executable, "-c", _SERVER, str(port), str(tmp_path / "t.db")],
                                cwd=REPO, stdout=log, stderr=subprocess.STDOUT)
    try:
        deadline = time.monotonic() + 120
        while True:
            with socket.socket() as s:
                if s.connect_ex(("127.0.0.1", port)) == 0:
                    break
            if proc.poll() is not None or time.monotonic() > deadline:
                pytest.fail("server did not start:\n" + log_path.read_text())
            time.sleep(0.1)
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="chromium")
            page = browser.new_page()
            page.goto(f"http://127.0.0.1:{port}/")
            page.wait_for_function("window.did_handshake")
            yield page
            browser.close()
    finally:
        proc.terminate()
        proc.wait(timeout=10)
    assert "Traceback" not in read_log(log_path)


def test_lookup_fills_only_the_admin_fields_and_never_the_locality(form_page):
    page = form_page

    def look_up(lat):
        page.get_by_label("latitude").fill(lat)
        page.get_by_label("longitude").fill("24.9")
        page.get_by_role("button", name="Detect location").click()

    def shows(text):
        page.get_by_role("button", name="show").click()
        expect(page.get_by_text(text, exact=True)).to_be_visible()

    page.get_by_label("locality", exact=True).fill("my oak")
    look_up("35.2")
    expect(page.get_by_text("Location fields filled")).to_be_visible()
    shows("Greece|Region of Crete|-|Rethymno|Anogia|Kreta|my oak")
    look_up("1.0")          # service down: say so, leave nothing of the last point
    expect(page.get_by_text("fields are left empty")).to_be_visible()
    shows("-|-|-|-|-|-|my oak")
    look_up("2.0")          # open sea
    expect(page.get_by_text("No administrative area contains")).to_be_visible()
    look_up("3.0")          # a gap in a field that is normally there must be named
    expect(page.get_by_text("Not supplied: stateProvince, admin. region.")).to_be_visible()
    look_up("5.0")          # a country whose levels are not known: say why these two are empty
    expect(page.get_by_text("not set up for Egypt")).to_be_visible()
    look_up("6.0")          # a state without a code never takes the one of its namesake in another country
    expect(page.locator(".custom-dropdown-field", has_text="Florida")).to_be_visible()
    page.get_by_role("button", name="codes").click()
    expect(page.get_by_text("codes PR/.", exact=True)).to_be_visible()


def test_only_a_replaced_level_clears_the_finer_ones_and_never_the_locality(form_page):
    page = form_page

    def pick(label, name):
        page.get_by_label(label, exact=True).click()
        page.keyboard.type(name)
        page.locator(".pf-item:visible", has_text=name).first.click()

    def shows(text):
        page.get_by_role("button", name="show").click()
        expect(page.get_by_text(text, exact=True)).to_be_visible()

    page.get_by_label("locality", exact=True).fill("my oak")
    page.get_by_label("municipality", exact=True).fill("Opi")
    pick("county", "Aquila")
    pick("stateProvince", "Abruzzo")
    pick("country", "Italy")                 # coarsest last: nothing entered is lost
    shows("Italy|Abruzzo|-|Aquila|Opi|-|my oak")
    page.locator(".custom-dropdown-field", has_text="Italy").locator(".pf-clear-btn").click()
    shows("-|-|-|-|-|-|my oak")


def test_a_late_lookup_never_lands_in_a_place_filled_meanwhile(form_page):
    page = form_page
    page.get_by_label("latitude").fill("4.0")
    page.get_by_label("longitude").fill("24.9")
    page.get_by_role("button", name="Detect location").click()
    page.get_by_role("button", name="reuse").click()
    expect(page.get_by_text("its result was not used")).to_be_visible()
    page.get_by_role("button", name="show").click()
    expect(page.get_by_text("Germany|-|-|-|-|-|Uffing", exact=True)).to_be_visible()


def test_detect_is_disabled_without_usable_coordinates_and_says_why(form_page):
    page = form_page
    button = page.get_by_role("button", name="Detect location")

    def why(text):
        expect(button).to_be_disabled()
        page.mouse.move(5, 700)
        expect(page.locator(".q-tooltip")).to_have_count(0)
        box = button.bounding_box()             # a real mouse move, as over a dead button
        page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
        expect(page.locator(".q-tooltip")).to_contain_text(text)

    why("No latitude and longitude set")
    page.get_by_label("latitude").fill("35.2")
    why("No longitude set")
    page.get_by_label("longitude").fill("24,9")
    why("“24,9” is not valid")
    page.get_by_label("longitude").fill("24.9")
    expect(button).to_be_enabled()
    page.get_by_label("latitude").fill("95")
    why("“95” is not valid")
    page.get_by_label("latitude").fill("35.2")
    button.click()
    expect(page.get_by_text("Location fields filled")).to_be_visible()
    expect(button).to_be_enabled()
    page.get_by_role("button", name="Clear").click()
    why("No latitude and longitude set")


def test_clear_empties_the_whole_place_section_and_nothing_else(form_page):
    page = form_page
    page.get_by_label("latitude").fill("47.2")
    page.get_by_label("longitude").fill("9.9")
    page.get_by_role("button", name="Detect location").click()
    expect(page.get_by_text("Location fields filled")).to_be_visible()
    for label in ("uncertainty m", "elev min m", "elev max m"):
        page.get_by_label(label).fill("100")
    page.get_by_label("locality", exact=True).fill("Sonntag")
    page.get_by_label("verbatimLocality").fill("Sonntag, Alpe")
    page.get_by_label("eventDate", exact=True).fill("2026-07-01")
    page.get_by_label("fieldNumber").fill("F1")

    page.get_by_role("button", name="Clear").click()
    page.wait_for_timeout(500)
    for label in ("latitude", "longitude", "uncertainty m", "elev min m", "elev max m",
                  "locality", "verbatimLocality", "municipality"):
        expect(page.get_by_label(label, exact=True)).to_have_value("")
    page.get_by_role("button", name="show").click()
    expect(page.locator("#log, body")).to_contain_text("-|-|-|-|-|-")
    expect(page.get_by_label("eventDate", exact=True)).to_have_value("2026-07-01")
    expect(page.get_by_label("fieldNumber")).to_have_value("F1")


def _while_disconnected(page, act):
    page.evaluate("window.socket.disconnect()")
    act()
    page.evaluate("window.socket.connect()")
    expect(page.locator("#popup")).to_have_attribute("aria-hidden", "true")


def _paste(page, text):
    page.get_by_label("latitude").evaluate("""(el, text) => {
        const dt = new DataTransfer(); dt.setData('text', text);
        el.dispatchEvent(new ClipboardEvent('paste', {clipboardData: dt, cancelable: true}));
    }""", text)


def test_input_made_while_disconnected_arrives_in_order(form_page):
    """A Save must not overtake the coordinates pasted before it, nor an old paste win.
    Repeated, because the order used to depend on which 10 ms timer fired first."""
    page = form_page
    page.wait_for_timeout(1000)                      # the paste hook installs itself
    for n in range(10, 22):
        def act():
            _paste(page, f"{n}.5, 1.5")
            page.wait_for_timeout(3 + n % 7)
            _paste(page, f"{n}.25, 2.25")
            page.wait_for_timeout(n % 5)
            page.get_by_role("button", name="coords").evaluate("b => b.click()")
        _while_disconnected(page, act)
        expect(page.get_by_text(f"server has {n}.25 2.25", exact=True)).to_be_visible()


def test_coordinates_entered_while_disconnected_reach_the_server(form_page):
    """Paste and map pin talk to the socket directly, so they must be held as well."""
    page = form_page
    page.wait_for_timeout(1000)                      # the paste hook installs itself
    _while_disconnected(page, lambda: _paste(page, "35.25, 24.75"))
    page.get_by_role("button", name="coords").click()
    expect(page.get_by_text("server has 35.25 24.75", exact=True)).to_be_visible()

    page.get_by_role("button", name="Map", exact=True).click()
    canvas = page.locator(".leaflet-container")
    expect(canvas).to_be_visible()
    page.wait_for_timeout(1000)
    _while_disconnected(page, lambda: canvas.click(position={"x": 150, "y": 150}))
    page.wait_for_timeout(500)
    page.get_by_role("button", name="coords").evaluate("b => b.click()")
    expect(page.get_by_text("server has ")).to_be_visible()
    expect(page.get_by_text("server has 35.25 24.75", exact=True)).not_to_be_visible()


def test_the_map_shows_what_the_form_holds_and_nothing_of_before(form_page):
    page = form_page
    lat, lon, radius = (page.get_by_label(n) for n in ("latitude", "longitude", "uncertainty"))
    shown, marker = page.locator("[id$=coord]"), page.locator(".leaflet-marker-icon")

    def open_map():
        page.get_by_role("button", name="Map", exact=True).click()
        expect(page.get_by_role("button", name="Done")).to_be_visible()

    def done():
        page.get_by_role("button", name="Done").click()
        expect(page.get_by_role("button", name="Done")).to_be_hidden()
    lat.fill("47.7")
    lon.fill("11.1")
    radius.fill("500")
    open_map()
    expect(shown).to_have_text("47.700000, 11.100000")
    expect(page.locator("[id$=uncinput]")).to_have_value("500")
    done()
    radius.fill("")                                 # the radius of before is not kept, either
    open_map()
    expect(page.locator("[id$=uncinput]")).to_have_value("")
    done()
    for empty in (lambda: (lat.fill(""), lon.fill("")), lambda: lat.fill("95"),
                  lambda: page.get_by_role("button", name="reuse").click()):
        lat.fill("47.7")
        lon.fill("11.1")
        open_map()
        expect(marker).not_to_have_count(0)
        done()
        empty()
        open_map()
        expect(marker).to_have_count(0)
        expect(shown).to_have_text("Click the map to set a point")
        done()
    open_map()                                      # and the other way round
    page.locator("[id$=map].leaflet-container").click(position={"x": 200, "y": 200})
    expect(shown).to_contain_text(", ")
    done()
    south, east = shown.text_content().split(", ")
    assert abs(float(lat.input_value()) - float(south)) < 1e-5 and abs(float(lon.input_value()) - float(east)) < 1e-5


@pytest.mark.parametrize("button", ["place PR", "event PR"])
def test_a_loaded_state_without_a_code_stays_without(form_page, button):
    """The list knows only the Florida of the US."""
    form_page.get_by_role("button", name=button).click()
    expect(form_page.locator(".custom-dropdown-field", has_text="Florida")).to_be_visible()
    form_page.get_by_role("button", name="codes").click()
    expect(form_page.get_by_text("codes PR/.", exact=True)).to_be_visible()
