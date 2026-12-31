"""The Settings page in a real browser, with a database and a config.json made for the test."""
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
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.models import CollectionObject, Repository
from app.services import offline_maps
from tests.server_log import read_log
from tests.test_offline_maps import GERMANY, github  # noqa: F401

REPO = Path(__file__).resolve().parents[1]
NOW = "2026-01-01T00:00:00"

_SERVER = """
import sys
from pathlib import Path
from nicegui import ui
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from app import config
tmp = Path(sys.argv[3])
config._DATA_DIR, config._CONFIG_PATH = tmp, tmp / 'config.json'
from app.services import offline_maps
offline_maps.BASE_URL = (tmp / 'maps_url').read_text() if (tmp / 'maps_url').exists() else 'http://127.0.0.1:9'
from app.ui import form_section, settings_page, step_keys, theme_tokens
from app.ui import person_field
settings_page.launcher.chromium_available = lambda: False
settings_page.file_manager.reveal = lambda p: (tmp / 'revealed').write_text(str(p))
factory = sessionmaker(create_engine(sys.argv[2]))

@ui.page('/')
def page(dark: bool = False):
    ui.dark_mode(dark)
    ui.add_head_html(f'<style>{theme_tokens.CSS}</style>')
    ui.add_head_html(form_section.CSS)
    ui.add_head_html(step_keys.HEAD_HTML)
    ui.add_head_html('<style>body{background:var(--tp-base-background)}.q-card{background:var(--tp-base-foreground)}'
                     '.section-label{font-size:.75rem;font-weight:700;letter-spacing:.1em;text-transform:uppercase}</style>')
    ui.query('body').classes('dark' if dark else '')
    log = ui.label().props('id=log')
    with ui.tabs() as tabs:
        ui.tab('other')
    with ui.tab_panels(tabs, value='settings').classes('w-full bg-transparent').props('keep-alive'):
        with ui.tab_panel('other'):
            ui.button('gear', on_click=lambda: (handle['open'](), tabs.set_value('settings')))
        with ui.tab_panel('settings'), ui.column().classes('w-full max-w-4xl mx-auto'):
            handle = settings_page.build_settings_page(
                factory, refreshers={}, on_saved=lambda c: log.set_text('saved ' + ','.join(sorted(c))),
                on_close=lambda: tabs.set_value('other'))

ui.run(host='127.0.0.1', port=int(sys.argv[1]), show=False, reload=False)
"""


@pytest.fixture
def world(tmp_path, github):  # noqa: F811
    (tmp_path / "maps_url").write_text(offline_maps.BASE_URL)
    db_url = f"sqlite:///{tmp_path / 'test.db'}"
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", db_url)
    upgrade(cfg, "head")
    engine = create_engine(db_url)
    with Session(engine) as s, s.begin():
        s.query(Repository).update({"is_default": 0})
        for name, code, default in (("Own", "OWN", 1), ("Museum", "MUS", 0), ("Nameless", None, 0)):
            s.add(Repository(collection_full_name=name, collection_code=code, is_default=default,
                             created_at=NOW, updated_at=NOW))
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"tw_token": "secret", "name_sources": [], "theme": "dark"}))
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    proc = subprocess.Popen([sys.executable, "-c", _SERVER, str(port), db_url, str(tmp_path)], cwd=REPO,
                            stdout=subprocess.DEVNULL, stderr=(tmp_path / "log").open("w"))
    try:
        for _ in range(100):
            with socket.socket() as sock:
                if sock.connect_ex(("127.0.0.1", port)) == 0:
                    break
            time.sleep(0.1)
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="chromium")
            page = browser.new_page(viewport={"width": 1000, "height": 900})
            page.set_default_timeout(8000)
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(f"http://127.0.0.1:{port}")
            expect(page.get_by_label("Default collection")).to_be_visible()
            yield page, engine, config
            browser.close()
            assert errors == []
            assert "Traceback" not in read_log(tmp_path / "log")
    finally:
        proc.terminate()
        proc.wait()


def _tab(page, name):
    page.get_by_role("tab", name=name).click()


def _save(page, prefix=False):
    page.get_by_role("button", name="Save", exact=True).click()
    if prefix:                                                  # a default collection without one gets it, and is told
        expect(page.get_by_text(re.compile("new numbers will begin with “.+-”"))).to_be_visible()
        page.get_by_role("button", name="Make it the default collection").click()


def test_saves_every_category_and_keeps_the_rest(world):
    page, engine, config = world
    save = page.get_by_role("button", name="Save", exact=True)
    expect(save).to_be_hidden()                                 # nothing changed yet
    page.get_by_label("Default collection").click()
    expect(page.locator(".q-menu .q-item")).to_have_count(2)    # not the one without a code
    page.locator(".q-menu .q-item").filter(has_text="Museum").click()
    page.get_by_label("Default recordedBy").fill("Ann Holder")
    page.keyboard.press("Enter")
    page.get_by_role("button", name="App window").click()
    expect(page.get_by_text("None was found")).to_be_visible()
    page.get_by_label("Page shown first").click()
    expect(page.locator(".q-menu .q-item").filter(has_text="Overview")).to_be_visible()
    page.locator(".q-menu .q-item").filter(has_text="Records").click()
    _tab(page, "Digitize")
    page.get_by_role("button", name="Multi-card").click()
    page.get_by_text("ICZN", exact=True).click()
    _tab(page, "Labels")
    page.get_by_role("button", name="US Letter").click()
    page.get_by_role("button", name="None").first.click()
    _tab(page, "TaxonWorks")
    page.get_by_label("Project token").fill("")                 # clearing sticks
    _save(page, prefix=True)
    expect(page.locator("#log")).to_contain_text("saved")
    expect(save).to_be_hidden()
    data = json.loads(config.read_text())
    assert {k: data[k] for k in ("launch_mode", "start_tab", "digitize_layout", "bio_assoc_default_codes",
                                 "paper_format", "label_border_data", "label_border_identifier",
                                 "tw_token", "theme", "tw_export_nonconsent")} == {
        "launch_mode": "app", "start_tab": "records", "digitize_layout": "normal",
        "bio_assoc_default_codes": ["ICN", "ICZN"], "paper_format": "Letter",
        "label_border_data": "none", "label_border_identifier": "black", "tw_token": "",
        "theme": "dark", "tw_export_nonconsent": "name_removed"}
    with Session(engine) as s:
        assert [r.collection_full_name for r in s.query(Repository).filter_by(is_default=1)] == ["Museum"]
    with engine.connect() as c:
        assert c.execute(text("SELECT p.full_name FROM person_defaults d "
                              "JOIN person p ON p.id = d.default_recorded_by_id")).scalar() == "Ann Holder"


def test_unsaved_changes_stay_and_can_be_discarded(world):
    page, _, config = world
    _tab(page, "TaxonWorks")
    page.get_by_label("Project token").fill("other")
    page.get_by_role("button", name="Close").click()
    page.get_by_role("button", name="gear").click()
    expect(page.get_by_label("Project token")).to_have_value("other")
    page.get_by_role("button", name="Discard changes").click()
    expect(page.get_by_label("Project token")).to_have_value("secret")
    page.get_by_role("button", name="Close").click()
    config.write_text(json.dumps({"tw_token": "edited by hand"}))   # opening reads the file
    page.get_by_role("button", name="gear").click()
    expect(page.get_by_label("Project token")).to_have_value("edited by hand")


def test_the_taxonworks_switch(world):
    page, _, config = world
    _tab(page, "TaxonWorks")
    page.get_by_text("Use TaxonWorks").click()
    expect(page.get_by_label("Project token")).to_be_hidden()
    _save(page)
    expect(page.locator("#log")).to_have_text("saved tw_on")
    data = json.loads(config.read_text())
    assert data["tw_on"] is False and data["tw_token"] == "secret"


def test_arrow_keys_and_refusal(world):
    page, _, config = world
    page.keyboard.press("ArrowRight")
    expect(page.get_by_text("Multi-card")).to_be_visible()
    page.get_by_text("🌿 ICN").click()
    _tab(page, "Labels")
    _save(page)
    expect(page.get_by_text("Select at least one nomenclatural code")).to_be_visible()
    expect(page.get_by_text("Multi-card")).to_be_visible()          # brought to where it is
    assert "bio_assoc_default_codes" not in json.loads(config.read_text())
    _tab(page, "Name sources")
    expect(page.get_by_text("Not installed")).to_be_visible()
    page.get_by_role("button", name="Catalogue of Life").click()
    expect(page.get_by_text("No datasets added")).to_be_visible()


def test_saves_only_what_was_changed_here(world):
    page, engine, config = world
    page.get_by_label("Default identifiedBy").fill("J. Smith")
    expect(page.locator(".pf-dropdown").filter(visible=True)).to_contain_text("J. Smith")
    page.keyboard.press("Enter")
    _save(page)
    expect(page.locator("#log")).to_contain_text("saved identified_by_id")
    _tab(page, "Labels")
    page.wait_for_timeout(600)              # as below: a click on what still moves may miss
    page.get_by_role("button", name="US Letter").click()
    expect(page.get_by_role("button", name="US Letter")).to_have_attribute("aria-pressed", "true")
    _tab(page, "General")
    page.wait_for_timeout(600)              # the panel slides in; the field would lose the cursor
    page.get_by_label("Default recordedBy").fill("Ann Holder")
    expect(page.locator(".pf-dropdown").filter(visible=True)).to_contain_text("Ann Holder")
    page.keyboard.press("Enter")
    # meanwhile: a person renamed, and another window saved a setting
    with engine.begin() as c:
        c.execute(text("UPDATE person SET full_name = 'John Smith' WHERE full_name = 'J. Smith'"))
    data = json.loads(config.read_text()) | {"tw_export_nonconsent": "consented_only"}
    config.write_text(json.dumps(data))
    _save(page)
    expect(page.locator("#log")).to_have_text("saved paper_format,recorded_by_id")
    data = json.loads(config.read_text())
    assert (data["paper_format"], data["tw_export_nonconsent"]) == ("Letter", "consented_only")
    with engine.connect() as c:
        assert c.execute(text("SELECT full_name FROM person ORDER BY 1")).scalars().all() == \
            ["Ann Holder", "John Smith"]
        assert c.execute(text("SELECT p.full_name FROM person_defaults d JOIN person p "
                              "ON p.id = d.default_identified_by_id")).scalar() == "John Smith"


def test_a_config_edited_badly(world):
    page, _, config = world
    page.get_by_role("button", name="Close").click()
    config.write_text(json.dumps({"tw_token": "t", "default_license": None, "launch_mode": "app",
                                  "tw_export_nonconsent": "consented-only"}))
    page.get_by_role("button", name="gear").click()
    expect(page.get_by_text("unknown value for tw_export_nonconsent: “consented-only”")).to_be_visible()
    expect(page.get_by_text("none is installed")).to_have_count(0)      # nobody clicked it
    page.get_by_role("button", name="Close").click()
    config.write_text("{ broken")
    page.get_by_role("button", name="gear").click()
    expect(page.get_by_text("config.json cannot be read")).to_be_visible()
    _tab(page, "TaxonWorks")
    expect(page.get_by_label("Project token")).to_have_value("t")       # still what was read before


def test_says_which_part_was_saved(world):
    page, engine, config = world
    page.get_by_label("Default collection").click()
    page.locator(".q-menu .q-item").filter(has_text="Museum").click()
    _tab(page, "Labels")
    page.get_by_role("button", name="US Letter").click()
    config.unlink()
    config.mkdir()                                              # cannot be written
    _save(page, prefix=True)
    expect(page.get_by_text("The default collection and names were saved, the other settings not")).to_be_visible()
    with Session(engine) as s:
        assert s.query(Repository).filter_by(is_default=1).one().collection_full_name == "Museum"


def test_the_data_folder_opens_with_the_database_selected(world):
    page, _, config = world
    page.get_by_role("button", name="Open", exact=True).click()
    revealed = config.parent / "revealed"
    for _ in range(50):
        if revealed.exists() and revealed.read_text():          # there, and written
            break
        time.sleep(0.1)
    assert revealed.read_text() == str(config.parent / "collection.db")
    expect(page.get_by_text("Not saved yet")).to_be_hidden()       # it is no setting


def test_a_first_page_that_is_not_there_is_overview(monkeypatch):
    from app import config as app_config
    from app.ui import main_tabs
    for chosen, token, shown in (("records", "", "records"), ("twsync", "", "overview"),
                                 ("gone", "", "overview"), ("twsync", "t", "twsync")):
        cfg = app_config.AppConfig(start_tab=chosen, tw_token=token, tw_on=True, tw_base="https://tw.example")
        monkeypatch.setattr(main_tabs, "get_config", lambda: cfg)
        assert main_tabs.start_tab() == shown


def test_the_privacy_overview_counts_and_its_choice_is_saved(world):
    page, engine, config = world
    count = lambda step: page.locator(f'[data-step="{step}"] .pv-n')            # noqa: E731
    expect(count("full")).to_have_text("…")                                     # nothing is counted until it opens
    with Session(engine) as s, s.begin():
        own = s.query(Repository).filter_by(is_default=1).one().id
        for n, secret in ((1, 0), (2, 1), (3, 1)):
            s.add(CollectionObject(catalog_number=f"OWN-{n}", repository_id=own, individual_count=1, confidential=secret,
                                   basis_of_record="PreservedSpecimen", created_at=NOW, updated_at=NOW))
    page.get_by_role("tab", name="other").click()
    page.get_by_role("button", name="gear").click()                             # counted again when it opens
    expect(count("collection object")).to_have_text("2")
    expect(count("full")).to_have_text("1")
    page.get_by_label("Collectors without a recorded consent to be named").click()
    page.locator(".q-menu .q-item").filter(has_text="Not exported").click()
    expect(page.locator(".q-menu")).to_have_count(0)
    page.get_by_label("Confidential collectors").click()
    page.locator(".q-menu .q-item").filter(has_text="Without the collector").click()
    _save(page)
    expect(page.locator("#log")).to_have_text("saved export_confidential_collector,tw_export_nonconsent")
    saved = json.loads(config.read_text())
    assert (saved["tw_export_nonconsent"], saved["export_confidential_collector"]) == ("consented_only", "name_removed")


def test_offline_maps_are_downloaded_updated_and_removed(world, github, tmp_path):  # noqa: F811
    page, _, config = world
    files, publish = github
    europe = page.locator('[data-map="europe.db"]')
    expect(page.locator(".om-row")).to_have_count(7)
    expect(page.locator(".head-warning")).to_contain_text("not necessarily correct")
    expect(europe).to_contain_text("117 MB")
    europe.get_by_role("button", name="Download").click()
    expect(europe).to_contain_text("Installed")
    assert (tmp_path / "maps" / "europe.db").read_bytes() == files["europe.db"]
    page.get_by_role("button", name="Check for updates").click()
    expect(page.get_by_text("Your maps are up to date.")).to_be_visible()
    publish(areas=GERMANY[:2])
    page.get_by_role("button", name="Check for updates").click()
    expect(page.get_by_text("1 of your maps has a newer version.")).to_be_visible()
    europe.get_by_role("button", name="Update").click()
    expect(europe).to_contain_text("Installed")
    assert (tmp_path / "maps" / "europe.db").read_bytes() == files["europe.db"]
    del files["maps.json"]                      # GitHub does not answer as it should: said in the row
    page.locator('[data-map="asia.db"]').get_by_role("button", name="Download").click()
    expect(page.locator('[data-map="asia.db"]')).to_contain_text("HTTP 404")
    europe.get_by_role("button", name="More for Europe").click()
    page.get_by_text("Remove", exact=True).click()
    page.get_by_role("dialog").get_by_role("button", name="Remove").click()
    expect(europe.get_by_role("button", name="Download")).to_be_visible()
    assert list((tmp_path / "maps").iterdir()) == []
    page.get_by_role("button", name="Nominatim only").click()
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page.locator("#log")).to_have_text("saved location_source")
    assert json.loads(config.read_text())["location_source"] == "nominatim"
