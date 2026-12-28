"""TaxonWorks switched off (#182): every tab, no request to it and no mention of it."""
import asyncio
import json
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

import app.config as config
import app.services.taxonworks as tw
from app.config import AppConfig
from tests.server_log import read_log
from app.services import (tw_annotation_compare, tw_association_compare, tw_compare, tw_links,
                          tw_media_compare)

REPO = Path(__file__).resolve().parents[1]
NOW = "2026-01-01T00:00:00"


def test_without_a_token_it_is_off_as_well():
    """A new installation: the switch is on, but nothing is connected."""
    assert AppConfig().tw_on and not AppConfig().taxonworks_enabled
    assert not AppConfig(tw_token="t", tw_base=" ").taxonworks_enabled


def test_the_help_texts_do_not_mention_it():
    """They are shown whether it is on or off; only the text of its own tab may."""
    from app.ui import dwc_help
    texts = {k: v for k, v in dwc_help.TABS.items() if k != "TaxonWorks"}
    assert not [k for k, v in texts.items() if "TaxonWorks" in v or "TaxonPages" in v]


def test_the_switch_keeps_the_connection():
    cfg = AppConfig(tw_token="t", tw_on=False)
    assert not cfg.taxonworks_enabled and cfg.tw_token == "t"
    assert AppConfig(tw_token="t").taxonworks_enabled


def test_no_request_leaves_the_services(monkeypatch):
    monkeypatch.setattr(config, "_instance", AppConfig(tw_token="t", tw_on=False))
    monkeypatch.setattr("httpx.AsyncClient.send", lambda *a, **k: pytest.fail("a request"))
    calls = [tw.search_taxon_names("Carabus"), tw.fetch_taxon_name(1), tw.fetch_full_classification(1),
             tw.fetch_taxon_names_exact("Carabus"), tw.fetch_taxon_names_by_otu(1),
             tw.fetch_otu_id_for_taxon_name(1), tw_compare.fetch_catalog_index(["A"]),
             tw_compare.fetch_tw_rows_for_catalog_numbers(["A-1"])]
    for call in calls:
        with pytest.raises(tw.TaxonWorksUnreachable, match="switched off"):
            asyncio.run(call)
    for module in (tw_links, tw_annotation_compare, tw_association_compare):
        with pytest.raises(tw.TaxonWorksUnreachable, match="switched off"):
            module._client()


_SERVER = """
import re, sys
from pathlib import Path
from nicegui import app as ng_app, ui
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from app import config
tmp = Path(sys.argv[3])
config._DATA_DIR, config._CONFIG_PATH = tmp, tmp / 'config.json'
import httpx
async def _refuse(self, request, **_):
    print('REQUEST', request.url, file=sys.stderr, flush=True)
    raise httpx.ConnectError('no network in tests')
httpx.AsyncClient.send = _refuse
from app.services import media as media_svc
media_svc.media_dir = lambda: tmp / 'media'
from app.ui import form_section, ready_button, record_summary, specimen_map, step_keys, theme_tokens
from app.ui.map_picker import add_map_assets
from app.ui.batch_tab import build_batch_tab
from app.ui.bulk_import_tab import build_bulk_import_tab
from app.ui.controlled_vocab_tab import build_controlled_vocab_tab
from app.ui.digitize_tab import build_digitize_tab
from app.ui.explore import build_explore_panel
from app.ui.import_assign import build_import_assign_tab
from app.ui.labels_tab import build_labels_tab
from app.ui.overview_tab import build_overview_tab
from app.ui.permits_tab import build_permits_tab
from app.ui.records_tab import build_records_tab
from app.ui.settings_page import build_settings_page
from app.ui.taxonomy_tab import build_taxonomy_tab
factory = sessionmaker(create_engine(sys.argv[2]))
ng_app.add_static_files('/static', 'app/static')

def _mentions(client):
    '''Everything on the page, tooltips and closed parts too.'''
    out = []
    for el in client.elements.values():
        if any('tw-only' in e._classes and not e.visible for e in el.ancestors(include_self=True)):
            continue
        for text in (getattr(el, '_text', ''), str(el._props), *(s.template or '' for s in el.slots.values())):
            out += re.findall(r'.{0,60}(?:TaxonWorks|\\bTW\\b|\\bOTU\\b).{0,60}', str(text or ''))
    return out

@ui.page('/{tab}')
async def page(tab: str, step: int = 0):
    add_map_assets()
    ui.add_head_html(f'<style>{theme_tokens.CSS}</style>')
    for css in (form_section.CSS, ready_button.CSS, record_summary.CSS, step_keys.HEAD_HTML,
                specimen_map.HEAD_HTML):
        ui.add_head_html(css)
    mode = {'value': 'standard', 'handler': None, 'has_content': None}
    nothing = lambda *_, **__: None
    if tab == 'digitize':
        build_digitize_tab(factory, refreshers={}, mode_state=mode, mark_form_clean=nothing,
                           bio_codes=[], on_open_event=nothing)
        for value in ('visiting', 'mounting'):
            ui.button('To ' + value, on_click=lambda v=value: (mode.update(value=v), mode['handler'](v)))
    elif tab == 'records':
        handle = build_records_tab(factory)
        ui.button('open', on_click=lambda: handle['open_specimen'](1))
    elif tab == 'explore':
        build_explore_panel(factory, on_open_specimen=nothing, on_open_event=nothing)
    elif tab == 'import':
        build_import_assign_tab(factory, {})
    elif tab == 'bulk':
        build_bulk_import_tab(factory)
    elif tab == 'batch':
        build_batch_tab(factory, show_in_explore=nothing, explore_records=nothing)['add']([1])
    elif tab == 'taxonomy':
        handle = build_taxonomy_tab(factory, refreshers={})
        ui.timer(0.2, handle['on_shown'], once=True)
    elif tab == 'vocab':
        build_controlled_vocab_tab(factory)
    elif tab == 'labels':
        with ui.tabs() as tabs:
            ui.tab('labels')
        build_labels_tab(factory, refreshers={}, records_handle={}, main_tabs=tabs)
    elif tab == 'permits':
        build_permits_tab(factory, {}, explore_records=nothing, explore_filter=nothing, on_open_specimen=nothing, on_open_observation=nothing, on_digitize_loan=nothing, on_export=nothing)['on_shown']()
    elif tab == 'overview':
        build_overview_tab(factory, {}, on_open_specimen=nothing, on_open_explore=nothing, on_open_event=nothing)
    client = ui.context.client
    result = ui.label().props('id=mentions')
    ui.button('look', on_click=lambda: result.set_text('found ' + repr(_mentions(client))))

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

    from app.models import (AnnotationTerm, CollectionObject, Repository, Taxon,
                            TaxonDetermination)
    from app.services import events, persons

    tmp = tmp_path_factory.mktemp("notw")
    db_url = f"sqlite:///{tmp / 'test.db'}"
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", db_url)
    upgrade(cfg, "head")
    engine = create_engine(db_url)
    with Session(engine) as s, s.begin():
        s.query(Repository).update({"is_default": 0})
        s.add(Repository(collection_full_name="Own", collection_code="OWN", is_default=1,
                         taxonworks_collection_id=7, created_at=NOW, updated_at=NOW))
        museum = Repository(collection_full_name="Museum", is_default=0, created_at=NOW, updated_at=NOW)
        genus = Taxon(scientific_name="Otiorhynchus", name_element="Otiorhynchus", taxon_rank="genus",
                      nomenclatural_code="ICZN", taxonworks_otu_id=5, created_at=NOW, updated_at=NOW)
        s.add_all([museum, genus, AnnotationTerm(
            kind="tag", name="Adventive", tw_id=3, tw_name="Adventive", tw_host="sfg.taxonworks.org",
            allow_specimen=1, created_at=NOW, updated_at=NOW)])
        s.flush()
        ev = events.create_collecting_event(s, event_date="2024-06-15", locality="Here",
                                            **persons.recorded_by_ids(s, "Ann Holder"))
        # no number, unasked collector, a genus only: every export mark would show
        co = CollectionObject(repository_id=museum.id, individual_count=1, basis_of_record="PreservedSpecimen",
                              collecting_event_id=ev.id, created_at=NOW, updated_at=NOW)
        s.add(co)
        s.flush()
        s.add(TaxonDetermination(collection_object_id=co.id, taxon_id=genus.id, is_current=1,
                                 created_at=NOW, updated_at=NOW))
    (tmp / "config.json").write_text(json.dumps({"tw_token": "secret", "tw_on": False, "digitize_layout": "normal"}))
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    log = tmp / "log"
    proc = subprocess.Popen([sys.executable, "-c", _SERVER, str(port), db_url, str(tmp)], cwd=REPO,
                            stdout=subprocess.DEVNULL, stderr=log.open("w"))
    try:
        for _ in range(150):
            with socket.socket() as sock:
                if sock.connect_ex(("127.0.0.1", port)) == 0:
                    break
            time.sleep(0.1)
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="chromium")
            yield browser, f"http://127.0.0.1:{port}", log
            browser.close()
    finally:
        proc.terminate()
        proc.wait()


def _type(page, placeholder, term):
    page.get_by_placeholder(placeholder).filter(visible=True).first.fill(term)
    page.wait_for_timeout(600)


def _steps(page, tab):
    """Use the tab, so that what only appears on use is looked at too."""
    if tab == "digitize":
        _type(page, "Enter genus", "Otio")
        for mode in ("visiting", "mounting"):
            page.get_by_role("button", name="To " + mode).click()
            page.wait_for_timeout(300)
        page.get_by_role("button", name="Set identification").click()
        page.wait_for_timeout(300)
    elif tab == "records":
        page.get_by_role("button", name="open", exact=True).click()
        page.wait_for_timeout(600)
        page.get_by_role("button", name="Edit").first.click()
        page.wait_for_timeout(600)


@pytest.mark.parametrize("tab", ["digitize", "records", "explore", "import", "bulk", "batch", "taxonomy",
                                 "vocab", "labels", "permits", "overview"])
def test_no_mention_and_no_request(world, tab):
    from playwright.sync_api import expect
    browser, url, log = world
    page = browser.new_page(viewport={"width": 1400, "height": 1000})
    page.set_default_timeout(8000)
    page.goto(f"{url}/{tab}")
    look = page.get_by_role("button", name="look", exact=True)
    expect(look).to_be_attached()
    page.wait_for_timeout(700)
    look.dispatch_event("click")
    expect(page.locator("#mentions")).to_have_text("found []")
    _steps(page, tab)
    # Links to TaxonPages, and what templates have really drawn.
    assert page.evaluate("""() => [...document.body.querySelectorAll('a[href*="/otus/"], a[href*="taxonworks"], ' +
        'a[href*="curculionoidea"]')].map(a => a.href)""") == []
    assert "TaxonPages" not in page.locator("body").inner_text()
    look.dispatch_event("click")
    page.wait_for_timeout(300)
    expect(page.locator("#mentions")).to_have_text("found []")
    page.close()
    assert "REQUEST" not in read_log(log) and "Traceback" not in read_log(log)


def test_a_stored_link_can_still_be_removed(world):
    """Merging a linked entry asks for it, so it must be possible with TaxonWorks off."""
    from playwright.sync_api import expect
    browser, url, log = world
    page = browser.new_page(viewport={"width": 1400, "height": 1000})
    page.set_default_timeout(8000)
    page.goto(f"{url}/vocab")
    page.get_by_role("tab", name="Tags & data attributes").click()
    row = page.locator("tbody tr").filter(has_text="Adventive", visible=True)
    row.get_by_role("button", name="Unlink").click()
    expect(page.get_by_text("Remove the link?")).to_be_visible()
    page.get_by_role("dialog").get_by_role("button", name="Unlink").click()
    expect(row.get_by_role("button", name="Unlink")).to_have_count(0)
    expect(row).to_have_count(1)
    page.close()
    assert "Traceback" not in read_log(log)
