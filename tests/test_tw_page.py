"""The TaxonWorks page in a real browser, with a TaxonWorks made for the test (#184)."""
import socket
import subprocess
import sys
import time

import pytest

pytest.importorskip("playwright.sync_api")

from alembic.command import upgrade
from alembic.config import Config
from playwright.sync_api import expect, sync_playwright
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.models import CollectionObject, Repository, TaxonDetermination
from tests.server_log import read_log
from tests.test_taxonomy_tab import NOW, REPO, _SERVER as _TAXONOMY_SERVER, _fill

# OWN-2 is on TaxonWorks with another number of individuals; nothing real is asked or written.
_SERVER = _TAXONOMY_SERVER.replace("from app.ui.taxonomy_tab import build_taxonomy_tab", """
import asyncio, pathlib
import app.ui.tw_sync_tab as tab
from app.models import Taxon
from app.services import annotation_export, taxonworks as tw, tw_sync, tw_compare, tw_media_compare as mc
from app.services import tw_annotation_compare as ac, tw_association_compare as bc
from app.ui import dwc_help
world = {'broken': None, 'names': False, 'wait': False}
async def index(on_progress=None):
    if world['broken']:
        raise world['broken']
    while world['wait']:
        await asyncio.sleep(0.05)
    return tw_compare.build_catalog_index([dict(type='Identifier::Local::CatalogNumber',
        identifier_object_type='CollectionObject', cached='OWN-2', identifier='2', identifier_object_id=52,
        namespace_id=1, namespace={'short_name': 'OWN'})])
async def rows(numbers, on_progress=None):
    from app.models import CollectionObject
    from app.services import dwc_export
    with factory() as s:
        co = s.query(CollectionObject).filter_by(catalog_number='OWN-2').one()
        row = {**dwc_export.occurrence_row(s, co), 'individualCount': '7'}
    return {'OWN-2': [{**row, 'dwc_occurrence_object_id': 52, 'dwc_occurrence_object_type': 'CollectionObject'}]}
async def names(s, taxa, **_):
    status = 'match' if world['names'] else 'missing'
    return [tw_sync.NameCheck(t.id, t.scientific_name, t.scientific_name_authorship, t.taxon_rank, status,
                              None, (), (), None, None) for t in taxa]
async def nothing(result): return result
tw_compare.fetch_catalog_index, tw_compare.fetch_tw_rows_for_catalog_numbers = index, rows
tw_sync.check_names = names
mc.run_media_compare = lambda s, **k: nothing(mc.MediaCompareResult(1, 0, 0, (), 0))
ac.run_annotation_compare = lambda s, **k: nothing(ac.AnnotationCompareResult(1, (), ()))
bc.run_association_compare = lambda s, **k: nothing(bc.AssociationCompareResult(1, 0, (), (), (), (), (), (), (), 0, 0, 0, ()))
tab.save_config = lambda cfg: None
tab.taxonworks_export_dir = lambda: pathlib.Path(sys.argv[3])
""").replace("    handle = build_taxonomy_tab(factory, refreshers={'x': lambda: told.set_text(str(int(told.text) + 1))})\n"
             "    ui.timer(0.2, handle['on_shown'], once=True)", """
    ui.add_head_html(dwc_help.HEAD_HTML)
    opened = ui.label('-').props('id=opened')
    refreshers = {}
    ui.button('break', on_click=lambda: world.update(broken=tw.TaxonWorksUnreachable('TaxonWorks did not answer.')))
    ui.button('fault', on_click=lambda: world.update(broken=RuntimeError('something unforeseen')))
    ui.button('wait', on_click=lambda: world.update(wait=not world['wait']))
    ui.button('names', on_click=lambda: world.update(names=True))
    ui.button('changed', on_click=lambda: refreshers['twsync']())
    ui.button('come back', on_click=lambda: handle['on_shown']())
    ui.button('help', on_click=lambda: ui.run_javascript('dwcHelp.toggle()')).classes('dwc-help-btn')
    handle = tab.build_tw_sync_tab(factory, refreshers, open_specimen=lambda i: opened.set_text(f'specimen {i}'),
        open_explore=lambda g: opened.set_text(f"explore {len(g[0]['facets'][0]['key'])}"))""")
assert "build_tw_sync_tab(factory" in _SERVER


@pytest.fixture
def world(tmp_path, request):
    db_url = f"sqlite:///{tmp_path / 'test.db'}"
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", db_url)
    upgrade(cfg, "head")
    engine = create_engine(db_url)
    with Session(engine) as s, s.begin():
        ids = _fill(s)
        repo = s.query(Repository).filter_by(is_default=1).one()
        repo.institution_code = "OWN"
        co = CollectionObject(catalog_number="OWN-3", repository_id=repo.id, individual_count=1, confidential=1,
                              basis_of_record="PreservedSpecimen", created_at=NOW, updated_at=NOW,
                              collecting_event_id=s.query(CollectionObject).first().collecting_event_id)
        s.add(co)
        s.flush()
        s.add(TaxonDetermination(collection_object_id=co.id, taxon_id=ids["Otiorhynchus armadillo"],
                                 is_current=1, created_at=NOW, updated_at=NOW))
    out = tmp_path / "out"
    out.mkdir()
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    log = tmp_path / "log"
    proc = subprocess.Popen([sys.executable, "-c", _SERVER, str(port), db_url, str(out)], cwd=REPO,
                            stdout=subprocess.DEVNULL, stderr=log.open("w"))
    try:
        for _ in range(150):
            with socket.socket() as sock:
                if sock.connect_ex(("127.0.0.1", port)) == 0:
                    break
            time.sleep(0.1)
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="chromium")
            page = browser.new_page(viewport={"width": 1100, "height": 900})
            page.set_default_timeout(8000)
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(f"http://127.0.0.1:{port}/")
            page.wait_for_function("window.did_handshake")
            yield page, out
            browser.close()
            assert errors == []
        if "fault" not in request.node.name:
            assert "Traceback" not in read_log(log), read_log(log)[-3000:]
    finally:
        proc.terminate()
        proc.wait(timeout=10)


def _box(page, key):
    return page.locator(f'[data-box="{key}"]')


def _press(page, name):
    page.get_by_role("button", name=name, exact=True).click()


def test_from_the_first_check_to_the_file(world):
    page, out = world
    expect(_box(page, "total")).to_contain_text("3")
    expect(_box(page, "not_uploaded")).to_have_count(0)             # unknown, so not drawn
    _box(page, "check").click()
    expect(_box(page, "not_uploaded")).to_contain_text("1")
    expect(page.get_by_text("1 thing to fix before the export")).to_be_visible()
    expect(page.locator(".tw-warn").first).to_contain_text("Curculio armadillo Rossi, 1792 is not on TaxonWorks")
    expect(page.get_by_role("button", name="Export", exact=True)).to_be_disabled()
    _press(page, "names")
    _press(page, "Check again")
    expect(page.get_by_text("1 specimen ready")).to_be_visible()
    expect(page.locator(".tw-warn")).to_have_count(0)
    _press(page, "Export")
    expect(page.get_by_text("File with 1 specimen saved")).to_be_visible()
    expect(page.get_by_role("button", name="Upload in TaxonWorks")).to_be_visible()
    (file,) = out.glob("*.tsv")
    text = file.read_text()
    assert "OWN-1" in text and "OWN-2" not in text and "OWN-3" not in text
    expect(_box(page, "not_uploaded")).to_contain_text("1")          # a file is no upload
    _press(page, "come back")                                       # checks again: now in a file
    expect(page.locator(".tw-warn").first).to_contain_text("1 specimen is already in an earlier file")
    _press(page, "Export anyway")
    expect(page.locator(".q-dialog")).to_contain_text("creates every specimen twice")


def test_each_box_shows_its_specimens(world):
    page, _ = world
    _box(page, "not_eligible").click()                              # known without a check
    expect(page.get_by_text("1 specimen stays here")).to_be_visible()
    expect(page.locator(".tw-row")).to_contain_text("confidential")
    _box(page, "check").click()
    _box(page, "diverged").click()
    expect(page.get_by_text("1 specimen differs")).to_be_visible()
    expect(page.locator(".dv-lines")).to_contain_text("individualCount")
    _press(page, "Edit here")
    expect(page.locator("#opened")).to_contain_text("specimen")
    _box(page, "total").focus()
    page.keyboard.press("Enter")
    expect(page.locator(".tw-row")).to_have_count(3)
    _press(page, "Show in Explore")
    expect(page.locator("#opened")).to_have_text("explore 3")


def test_after_a_change_or_a_failure_nothing_old_can_be_exported(world):
    page, out = world
    _press(page, "names")
    _box(page, "check").click()
    expect(page.get_by_role("button", name="Export", exact=True)).to_be_enabled()
    _press(page, "changed")
    expect(page.get_by_text("Changed since the check")).to_be_visible()
    expect(page.get_by_role("button", name="Export", exact=True)).to_have_count(0)
    _press(page, "break")
    _press(page, "Check again")
    expect(page.get_by_text("TaxonWorks did not answer.")).to_be_visible()
    expect(page.get_by_role("button", name="Export", exact=True)).to_have_count(0)
    expect(page.get_by_role("button", name="Check again")).to_be_enabled()
    assert not list(out.iterdir())


def test_an_unforeseen_fault_is_said_and_the_page_stays_usable(world):
    page, _ = world
    _press(page, "fault")
    _box(page, "check").click()
    expect(page.get_by_text("something unforeseen")).to_be_visible()
    expect(page.get_by_role("button", name="Check again")).to_be_enabled()


def test_another_taxon_during_a_check_does_not_mix_the_numbers(world):
    page, _ = world
    _press(page, "wait")
    _box(page, "check").click()
    page.locator(".tw-pick").click()
    page.get_by_placeholder("Only this taxon").fill("Otiorhynchus")
    page.locator(".tw-dropdown-item").first.click()
    expect(_box(page, "total")).to_contain_text("1")
    _press(page, "wait")
    expect(page.get_by_text("The taxon was changed during the check")).to_be_visible()
    expect(_box(page, "not_uploaded")).to_have_count(0)
    expect(_box(page, "diverged")).to_have_count(0)


def test_the_taxon_filter(world):
    page, _ = world
    page.locator(".tw-pick").click()
    page.get_by_placeholder("Only this taxon").fill("Otiorhynchus")
    page.locator(".tw-dropdown-item").first.click()
    expect(page.locator(".tw-pick i").nth(1)).to_have_text("Otiorhynchus")
    expect(_box(page, "total")).to_contain_text("1")
    page.locator(".tw-pick .q-icon").last.click()
    expect(page.locator(".tw-pick")).to_contain_text("All taxa")
    expect(_box(page, "total")).to_contain_text("3")


def test_explanations_are_behind_the_question_mark(world):
    page, _ = world
    _press(page, "names")
    _box(page, "check").click()
    expect(page.get_by_text("1 specimen ready")).to_be_visible()
    expect(page.get_by_text("descendants")).to_have_count(0)
    _press(page, "help")
    expect(page.locator(".dwc-bubble")).to_have_count(4)
    seen = ""
    for i in range(4):
        page.locator(".dwc-bubble").nth(i).hover(force=True)
        page.wait_for_timeout(150)
        seen += page.locator("#dwc-pop").inner_text() + "\n"
        page.mouse.move(5, 890)
        page.wait_for_timeout(350)
    for text in ("TaxonWorks allows only one collection (namespace) per upload.",
                 "e.g. Curculionoidea only", "or every row stages as NotReady",
                 'with " as the string delimiter', "associatedTaxa is [Not mapped]"):
        assert text in seen, text
