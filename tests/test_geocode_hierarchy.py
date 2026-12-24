"""Coordinates → administrative fields + island, from the areas containing the centre point."""
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest
from playwright.sync_api import expect, sync_playwright

from app.ui.collecting_event_form import _admin_name, _resolve_hierarchy

REPO = Path(__file__).resolve().parents[1]


def _rows(iso, l7, l8):
    return [{"lvl": "2", "nm": iso, "iso1": iso}, {"lvl": "4", "nm": "S", "iso2": iso + "-X"},
            *({"lvl": lvl, "nm": nm} for lvl, nm in (("7", l7), ("8", l8)) if nm)]


@pytest.mark.parametrize("iso,l7,l8,expected", [      # all measured 2026-12-24
    ("IT", "Unione Montana dei Comuni del Mugello", "Barberino di Mugello", "Barberino di Mugello"),
    ("DE", "Bernbeuren (VGem)", "Bernbeuren", "Bernbeuren"),
    ("ES", "La Jacetania", "Jaca", "Jaca"),
    ("FR", "Arrondissement", "Commune", "Commune"),
    ("PT", "Sintra", "Sintra (Santa Maria e São Miguel)", "Sintra"),
    ("GR", "Δήμος Ανωγείων", "", "Δήμος Ανωγείων"),
    ("CH", "", "Zermatt", "Zermatt"),
])
def test_municipality_is_not_a_grouping_of_municipalities(iso, l7, l8, expected):
    assert _resolve_hierarchy(_rows(iso, l7, l8))["municipality"] == expected


class TestAdminLanguagePolicy:
    """CLAUDE.md: country + stateProvince in ENGLISH, everything below in the LOCAL name.
    _admin_name preferred name:en for every tier, so Augsburg's Regierungsbezirk came out as
    'Swabia' — a tier with no English exonym any German label would use."""

    ROWS = [
        {"lvl": "2", "nm": "Deutschland", "en": "Germany", "iso1": "DE", "iso2": ""},
        {"lvl": "4", "nm": "Bayern", "en": "Bavaria", "iso1": "", "iso2": "DE-BY"},
        {"lvl": "5", "nm": "Regierungsbezirk Schwaben", "en": "Swabia", "iso1": "", "iso2": ""},
        {"lvl": "6", "nm": "Augsburg", "en": "", "iso1": "", "iso2": ""},
    ]

    def test_country_and_state_are_english(self):
        h = _resolve_hierarchy(self.ROWS)
        assert h["country"] == "Germany" and h["country_code"] == "DE"
        assert h["state"] == "Bavaria" and h["state_code"] == "DE-BY"

    def test_the_regierungsbezirk_stays_local(self):
        h = _resolve_hierarchy(self.ROWS)
        assert h["region"] == "Regierungsbezirk Schwaben"
        assert h["region"] != "Swabia"

    def test_admin_name_falls_back_when_the_asked_for_language_is_missing(self):
        assert _admin_name({"nm": "Augsburg", "en": ""}, english=True) == "Augsburg"
        assert _admin_name({"nm": "", "en": "Swabia"}) == "Swabia"


# The real form on a throw-away database, with only the Overpass answer replaced.
_SERVER = """
import asyncio, sys
from nicegui import app as ng_app, ui
from alembic.command import upgrade
from alembic.config import Config
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
import app.ui.collecting_event_form as cef

url = 'sqlite:///' + sys.argv[2]
cfg = Config('alembic.ini'); cfg.set_main_option('sqlalchemy.url', url); upgrade(cfg, 'head')
adm = lambda **t: {'type': 'adm', 'tags': t}
CRETE = [adm(lvl='2', nm='Ellas', en='Greece', iso1='GR'),
         adm(lvl='5', nm='Kriti', en='Region of Crete', iso2='GR-M'),
         adm(lvl='6', nm='Rethymno'), adm(lvl='7', nm='Anogia'),
         {'type': 'relation', 'tags': {'name': 'Kreta', 'place': 'island'}}]

async def fake(query, **_):
    if 'is_in(1.0' in query: return None, 'HTTP 502'
    if 'is_in(2.0' in query: return [], ''
    return CRETE, ''
async def why(reason): return 'Overpass did not answer (' + reason + ').'
cef._overpass_post = fake
cef._overpass_failure_message = why
ng_app.add_static_files('/static', 'app/static')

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

ui.run(host='127.0.0.1', port=int(sys.argv[1]), show=False, reload=False)
"""


def test_lookup_fills_only_the_admin_fields_and_never_the_locality(tmp_path):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    log_path = tmp_path / "server.log"
    with log_path.open("w") as log:
        proc = subprocess.Popen([sys.executable, "-c", _SERVER, str(port), str(tmp_path / "t.db")],
                                cwd=REPO, stdout=log, stderr=subprocess.STDOUT)
    try:
        deadline = time.monotonic() + 40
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

            def look_up(lat):
                page.get_by_label("latitude").fill(lat)
                page.get_by_label("longitude").fill("24.9")
                page.get_by_role("button", name="Detect Locations").click()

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
            browser.close()
    finally:
        proc.terminate()
        proc.wait(timeout=10)
    assert "Traceback" not in log_path.read_text()
