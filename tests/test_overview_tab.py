"""Overview tab in a real browser, with a TaxonWorks made for the test (#185)."""
import json
import os
import socket
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from PIL import Image

pytest.importorskip("playwright.sync_api")

from alembic.command import upgrade
from alembic.config import Config
from playwright.sync_api import expect, sync_playwright
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.models import CollectingEvent, CollectionObject, Media, MediaAttachment, PrintQueue, Taxon, TaxonDetermination, TaxonomyCompare
from app.ui.overview_tab import _source_html, days_ago, when_text
from tests.helpers import take_event_away
from tests.test_taxonomy_tab import REPO, _SERVER as _TAXONOMY_SERVER, _fill
from tests.server_log import read_log

# The page of the Taxonomy test, with the Overview tab on it and TaxonWorks' answer written down.
_SERVER = _TAXONOMY_SERVER.replace(
    "from app.ui.taxonomy_tab import build_taxonomy_tab", """
from app.services import taxonworks as tw, tw_taxonomy_compare as compare
from app.ui.overview_tab import build_overview_tab
def row(id, name, rank, parent, author, valid=None, **more):
    return dict(id=id, cached=name, name=name.split()[-1], rank=rank, parent_id=parent, cached_author_year=author,
                cached_is_valid=valid is None, cached_valid_taxon_name_id=valid or id,
                nomenclatural_code='iczn', **more)
TW = {r['id']: r for r in (
    row(1, 'Curculionidae', 'family', None, 'Latreille, 1802'),
    row(2, 'Otiorhynchus', 'genus', 1, 'Germar, 1822'), row(3, 'Curculio', 'genus', 1, 'Linnaeus, 1758'),
    row(4, 'Otiorhynchus armadillo', 'species', 2, '(Rossi, 1792)'),
    row(5, 'Curculio armadillo', 'species', 3, 'Rossi, 1792', valid=4,
        _relation='subjective synonym of', _sources=['Rossi. <i>Mantissa</i> <script>alert(1)</script>']))}
broken, offline = {'on': False}, {'on': False}
import httpx
from pathlib import Path
from app import config, paths
from app.services import updates
config._DATA_DIR = Path(sys.argv[3]).parent
paths.version = lambda: '0.0.9'
async def github():
    if offline['on']:
        raise updates.CheckFailed('GitHub cannot be reached. Is there an internet connection?')
    return {'tag_name': 'v0.1.0', 'published_at': '2026-12-27T15:32:00Z',
            'html_url': updates.PROJECT + '/releases/tag/v0.1.0'}
updates._ask = github
async def fetch(names, *, otu_ids_trusted):
    if broken['on']:
        raise tw.TaxonWorksUnreachable('TaxonWorks did not answer.')
    got = compare.Fetched(rows=TW)
    for n in names.values():
        hit = compare._choose(n, TW.values())
        if isinstance(hit, dict):
            got.match[n.id] = hit
    return got
compare.fetch = fetch
""").replace("    handle = build_taxonomy_tab(factory, refreshers={'x': lambda: told.set_text(str(int(told.text) + 1))})\n"
             "    ui.timer(0.2, handle['on_shown'], once=True)", """
    opened = ui.label('-').props('id=opened')
    ui.button('break', on_click=lambda: broken.update(on=True))
    ui.button('no internet', on_click=lambda: offline.update(on=True))
    ui.button('pictures elsewhere', on_click=lambda: setattr(config.get_config(), 'media_dir', '/not/there/media'))
    if not config.get_config().media_dir:
        from nicegui import app as ng_app; ng_app.add_media_files('/media', Path(sys.argv[2].removeprefix('sqlite:///')).parent / 'store')
        from app.services import media
        really, tries = media.delete_stored_file, []
        def open_for_a_moment(path):                    # as on Windows: the first two tries fail
            tries.append(path)
            if tries.count(path) < 3:
                raise PermissionError(path)
            really(path)
        media.delete_stored_file = open_for_a_moment
    if not config.get_config().media_dir:                # a reload keeps what the button below has set
        config.get_config().media_dir = str(Path(sys.argv[2].removeprefix('sqlite:///')).parent / 'store')
    handle = build_overview_tab(factory, {'x': lambda: told.set_text(str(int(told.text) + 1))},
        on_open_specimen=lambda i: opened.set_text(f'specimen {i}'),
        show=lambda: opened.set_text('brought to the front'), on_open_event=lambda i: opened.set_text(f'event {i}'),
        on_open_explore=lambda g, view: opened.set_text(  # the parts Explore's filter chip is made of
            f"explore {len(g[0]['facets'][0]['key'])} {view}" if g[0]['facets'][0]['tag'] and g[0]['facets'][0]['label'] else '?'))
    ui.timer(0.3, handle['remind'], once=True)""")
assert "build_overview_tab(factory" in _SERVER


@pytest.fixture
def world(tmp_path, request):
    db_url = f"sqlite:///{tmp_path / 'test.db'}"
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", db_url)
    upgrade(cfg, "head")
    engine = create_engine(db_url)
    age = getattr(request, "param", 1)
    with Session(engine) as s, s.begin():
        ids = _fill(s)
        if age is not None:
            from app.services.taxonworks import configured_host
            stamp = (datetime.now() - timedelta(days=age)).isoformat(timespec="seconds")
            s.add(TaxonomyCompare(id=1, compared_at=stamp, host=configured_host(), name_count=4))
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    log = tmp_path / "log"
    proc = subprocess.Popen([sys.executable, "-c", _SERVER, str(port), db_url, str(tmp_path / "config.json")], cwd=REPO,
                            stdout=subprocess.DEVNULL, stderr=log.open("w"))
    try:
        for _ in range(150):
            with socket.socket() as sock:
                if sock.connect_ex(("127.0.0.1", port)) == 0:
                    break
            time.sleep(0.1)
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="chromium")
            page = browser.new_page(viewport={"width": 1200, "height": 900})
            page.set_default_timeout(8000)
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(f"http://127.0.0.1:{port}/")
            page.wait_for_function("window.did_handshake")
            yield page, engine, ids
            browser.close()
            assert errors == []
        assert "Traceback" not in read_log(log), read_log(log)[-3000:]
    finally:
        proc.terminate()
        proc.wait(timeout=10)


def _tile(page, key):
    return page.locator(f'[data-check="{key}"]')


def _window(page):
    return page.locator(".hc-window")


def _compare(page):
    page.get_by_role("button", name="Compare with TaxonWorks").click()


def test_a_new_synonymy_is_shown_reviewed_and_added(world):
    page, engine, ids = world
    expect(_tile(page, "invalid")).to_contain_text("OK")
    _compare(page)
    expect(_tile(page, "synonymy")).to_contain_text("1")
    expect(page.get_by_text("last compared today")).to_be_visible()
    page.get_by_role("button", name="Review").click()
    w = _window(page)
    for text in ("subjective synonym of", "Rossi. Mantissa <script>", "same taxon concept", "2 collection objects keep the name"):
        expect(w).to_contain_text(text)
    w.get_by_role("button", name="Show 2 collection objects").click()
    expect(page.locator("#opened")).to_have_text("explore 2 specimens")
    w.get_by_role("button", name="Add synonymy").click()
    expect(_tile(page, "synonymy")).to_contain_text("OK")
    expect(page.locator("#told")).to_have_text("1")
    expect(_tile(page, "invalid")).to_contain_text("2")
    with Session(engine) as s:
        assert s.get(Taxon, ids["Curculio armadillo"]).accepted_name_usage_id == ids["Otiorhynchus armadillo"]
    _tile(page, "invalid").click()
    expect(page.locator(".hc-rows .ex-spec-row")).to_have_count(2)
    page.locator(".hc-rows .ex-spec-row").first.click()
    expect(page.locator("#opened")).to_contain_text("specimen")


def test_the_figures_of_the_collection(world):
    page, engine, ids = world
    figs = page.locator(".ov-fig")
    expect(figs).to_have_count(4)
    expect(figs.nth(0)).to_contain_text("2")
    expect(figs.nth(2)).to_contain_text("100 %")
    expect(figs.nth(2).get_by_role("button")).to_have_count(0)
    expect(figs.nth(3)).to_contain_text("0 of 2 collection objects, 0 of 1 collecting events")
    assert figs.locator("[data-dwc-term]").evaluate_all("l => l.map(e => [e.textContent, e.dataset.dwcTerm])") == [
        ["Collection objects", "MaterialEntity"], ["collection objects", "MaterialEntity"], ["collecting events", "Event"]]
    expect(figs.nth(3).get_by_role("button")).to_have_count(1)
    figs.nth(3).get_by_role("button", name="show 1 event", exact=True).click()
    expect(page.locator("#opened")).to_have_text("explore 2 events")


def test_specimens_without_an_event_and_events_without_specimens_are_named(world):
    page, engine, ids = world
    card = page.locator("[data-card=orphans]")
    expect(card).to_be_hidden()
    with Session(engine) as s, s.begin():
        take_event_away(s, s.query(CollectionObject).first())
        s.add(CollectingEvent(created_at="2026-01-01T00:00:00", updated_at="2026-01-01T00:00:00"))
    page.reload()
    page.wait_for_function("window.did_handshake")
    objects, events = card.locator(".ce-section").all()
    expect(objects).to_contain_text("Collection objects without a collecting event")
    expect(events).to_contain_text("Collecting events without records")
    objects.get_by_role("button", name="Open").click()
    expect(page.locator("#opened")).to_contain_text("specimen ")
    expect(events.locator(".hc-item")).to_contain_text("Event #2")
    events.get_by_role("button", name="Open").click()
    expect(page.locator("#opened")).to_have_text("event 2")
    fig = page.locator(".ov-fig").nth(3)
    expect(fig).to_contain_text("0 of 2 collection objects, 0 of 2 collecting events")
    expect(fig).to_contain_text("1 event without collection objects")
    fig.get_by_role("button", name="show 1 event", exact=True).click()
    expect(page.locator("#opened")).to_have_text("explore 1 events")
    fig.get_by_role("button", name="show 1 collection object without an event").click()
    expect(page.locator("#opened")).to_have_text("explore 1 specimens")


def test_pictures_that_nothing_uses_are_listed_and_deleted(world):
    page, engine, ids = world
    store = Path(engine.url.database).parent / "store"
    paths = [store / (c * 2) / (c * 64 + ".jpg") for c in "abcd"]
    for path in paths + [store / "aa" / "my own note.txt"]:
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (640, 480), (90, 130, 60)).save(path) if path == paths[1] else path.write_bytes(b"x" * 200_000)
        if path != paths[3]:                                                # that one was written a moment ago
            os.utime(path, (1, 1))
    now = "2026-01-01T00:00:00"
    with Session(engine) as s, s.begin():
        used, lone = (Media(sha256=c * 64, relative_path=f"{c * 2}/{c * 64}.jpg", original_filename=f"{c}.jpg", category="Image",
                            byte_size=200_000, created_at=now, updated_at=now) for c in "ab")
        s.add_all([used, lone])
        s.flush()
        s.add(MediaAttachment(media_id=used.id, collection_object_id=s.query(CollectionObject.id).first()[0],
                              created_at=now, updated_at=now))
    page.reload()
    page.wait_for_function("window.did_handshake")
    card = page.locator("[data-card=orphans]")
    expect(card).to_contain_text("Pictures and files without records")
    expect(card.get_by_role("link")).to_contain_text(["b.jpg", "File without an entry: cccccccccccc….jpg"])
    expect(card.locator("img")).to_have_count(1)
    page.wait_for_function("document.querySelector('.ov-thumb img').complete")
    assert card.locator("img").evaluate_all("l => l.map(i => i.naturalWidth)") == [640]     # the other is no picture: an icon
    for path in paths[1:3]:
        card.get_by_role("button", name="Delete").first.click()
        assert path.exists()                                                # asks first
        page.get_by_role("dialog").get_by_role("button", name="Delete").click()
        expect(page.get_by_role("dialog")).to_have_count(0)
        expect(card.get_by_text(path.name[:1] + ".jpg" if path == paths[1] else "File without")).to_have_count(0)
        assert not path.exists()
    expect(card).to_be_hidden()
    assert paths[0].exists() and paths[3].exists() and (store / "aa" / "my own note.txt").exists()
    with Session(engine) as s:
        assert s.query(Media).count() == 1


def test_specimens_can_stay_as_identified(world):
    page, engine, ids = world
    with Session(engine) as s, s.begin():
        s.get(Taxon, ids["Curculio armadillo"]).accepted_name_usage_id = ids["Otiorhynchus armadillo"]
    page.reload()
    page.wait_for_function("window.did_handshake")
    expect(_tile(page, "invalid")).to_contain_text("2")
    page.get_by_role("button", name="Keep old identification").click()
    expect(_tile(page, "invalid")).to_contain_text("OK")
    page.get_by_text("2 old identifications kept").click()
    page.get_by_role("button", name="List again").click()
    expect(_tile(page, "invalid")).to_contain_text("2")


def test_a_name_with_valid_names_below_says_so_first(world):
    page, engine, ids = world
    with Session(engine) as s, s.begin():
        s.add(Taxon(scientific_name="Curculio armadillo minor", name_element="minor", taxon_rank="subspecies",
                    nomenclatural_code="ICZN", parent_name_usage_id=ids["Curculio armadillo"],
                    created_at="2026-01-01", updated_at="2026-01-01"))
    _compare(page)
    page.get_by_role("button", name="Review").click()
    expect(_window(page)).to_contain_text("still has valid names below it (Curculio armadillo minor)")
    expect(_window(page).get_by_role("button", name="Add synonymy")).to_be_disabled()


def test_keep_mine_leaves_the_list_and_can_be_found_again(world):
    page, engine, ids = world
    _compare(page)
    page.get_by_role("button", name="Review").click()
    _window(page).get_by_role("button", name="Keep mine").click()
    expect(_tile(page, "synonymy")).to_contain_text("OK")
    _tile(page, "synonymy").click() if not page.get_by_text("1 kept as you have it").is_visible() else None
    page.get_by_text("1 kept as you have it").click()
    expect(page.get_by_role("button", name="Review")).to_be_visible()
    with Session(engine) as s:
        assert s.get(Taxon, ids["Curculio armadillo"]).accepted_name_usage_id is None


def test_an_unreachable_taxonworks_keeps_the_last_result(world):
    page, _engine, _ids = world
    page.get_by_role("button", name="break").click()
    _compare(page)
    expect(page.get_by_text("Not compared: TaxonWorks did not answer.")).to_be_visible()
    expect(page.get_by_text("last compared yesterday")).to_be_visible()


@pytest.mark.parametrize("world", [45, None], indirect=True, ids=["old", "never"])
def test_the_reminder(world, request):
    page, _engine, _ids = world
    if "never" in request.node.name:
        expect(page.get_by_text("has not been compared with TaxonWorks yet")).to_be_visible()
        expect(_tile(page, "synonymy")).to_contain_text("not compared yet")
    else:
        expect(page.get_by_text("45 days ago. There may be")).to_be_visible()
    page.get_by_role("button", name="Later").click()
    expect(page.locator(".q-dialog")).to_have_count(0)
    page.wait_for_function("localStorage.getItem('tp-taxonomy-reminder')")
    page.reload()
    page.wait_for_function("window.did_handshake")
    page.wait_for_timeout(1200)
    expect(page.locator(".q-dialog")).to_have_count(0)          # asked once a day
    page.evaluate("localStorage.clear()")
    page.reload()
    page.get_by_role("button", name="Compare now").click()
    expect(page.get_by_text("brought to the front")).to_be_visible()
    expect(page.get_by_text("last compared today")).to_be_visible()


def test_no_reminder_after_a_recent_comparison(world):
    page, _engine, _ids = world
    page.wait_for_timeout(1200)
    expect(page.locator(".q-dialog")).to_have_count(0)


def test_texts():
    assert [when_text(n) for n in (0, 1, 31)] == ["today", "yesterday", "31 days ago"]
    assert days_ago("2026-01-31T23:59:00", datetime(2026, 2, 1, 0, 1)) == 1
    assert _source_html("A & <i>B</i> <img src=x>") == "A &amp; <i>B</i> &lt;img src=x&gt;"


def test_a_new_identification_for_the_specimens_of_an_invalid_name(world):
    page, engine, ids = world
    with Session(engine) as s, s.begin():
        s.get(Taxon, ids["Curculio armadillo"]).accepted_name_usage_id = ids["Otiorhynchus armadillo"]
        s.query(TaxonDetermination).update({"type_status": "Paratype"})
    page.reload()
    page.wait_for_function("window.did_handshake")
    page.get_by_role("button", name="Add updated identification").click()
    w = page.locator(".ni-window")
    for text in ("2 of 2 chosen", "Otiorhynchus armadillo", "2 recommended fields are empty",
                 "2 collection objects are types (paratype)", "stays as an earlier identification"):
        expect(w).to_contain_text(text)
    w.get_by_role("checkbox", name="OWN-2").click()
    expect(w).to_contain_text("1 of 2 chosen")
    w.get_by_role("checkbox", name="OWN-1").click()
    expect(w).to_contain_text("No collection object is chosen")
    expect(w.get_by_text("What happens")).to_be_hidden()
    w.get_by_role("checkbox", name="OWN-1").click()
    w.get_by_role("checkbox", name="Queue 1 identification label").click()
    w.get_by_role("button", name="Identify 1 collection object").click()
    expect(w).to_have_count(0)
    expect(_tile(page, "invalid")).to_contain_text("1")
    expect(page.locator("#told")).to_have_text("1")
    with Session(engine) as s:
        now = s.query(TaxonDetermination).filter_by(is_current=1, taxon_id=ids["Otiorhynchus armadillo"]).one()
        assert now.collection_object.catalog_number == "OWN-1"
        assert s.query(TaxonDetermination).count() == 3 and s.query(PrintQueue).count() == 1


def test_the_two_buttons_are_explained(world):
    page, engine, ids = world
    with Session(engine) as s, s.begin():
        s.get(Taxon, ids["Curculio armadillo"]).accepted_name_usage_id = ids["Otiorhynchus armadillo"]
    page.reload()
    page.wait_for_function("window.did_handshake")
    for name, words in (("Add updated identification", "stays as an earlier one"),
                        ("Keep old identification", "Changes nothing on the collection objects")):
        button = page.get_by_role("button", name=name)
        expect(button).to_have_attribute("data-help", name)
        assert words in button.get_attribute("data-help-text")


def test_the_version_card(world):
    page, engine, _ = world
    card = page.locator('[data-card="version"]')
    expect(card).to_contain_text("EntoMatrix 0.0.9")
    expect(card).to_contain_text("not checked yet")
    card.get_by_role("button", name="Check now").click()
    expect(card).to_contain_text("EntoMatrix 0.1.0 is available (published 2026-12-27)")
    expect(card).to_contain_text("last checked today")
    link = card.get_by_role("link", name="What is new and download")
    assert (link.get_attribute("href"), link.get_attribute("target")) == \
        ("https://github.com/EntoMatrix/EntoMatrix/releases/tag/v0.1.0", "_blank")
    expect(card).to_contain_text("Back up the data folder before installing updates")
    expect(card).to_contain_text("Close the app first, then copy the whole folder to another place.")
    expect(card).to_contain_text(str(Path(engine.url.database).parent))
    expect(card.get_by_role("button", name="Open data folder")).to_be_visible()
    expect(card).not_to_contain_text("Copy the pictures")
    expect(card.get_by_text("This copy runs from its source code: update it there, not with the installer.", exact=True)).to_be_visible()
    assert card.get_by_role("link", name="Repository").get_attribute("href") == "https://github.com/EntoMatrix/EntoMatrix"
    page.get_by_role("button", name="no internet").click()
    card.get_by_role("button", name="Check now").click()
    expect(page.get_by_text("GitHub cannot be reached")).to_be_visible()
    expect(card).to_contain_text("0.1.0 is available")                  # still known
    card.get_by_role("checkbox", name="Check once a day").click()
    expect(card.get_by_role("checkbox", name="Check once a day")).not_to_be_checked()
    saved = Path(engine.url.database).with_name("config.json")
    for _ in range(50):
        if saved.exists() and not json.loads(saved.read_text(encoding="utf-8"))["update_check"]:
            break
        time.sleep(0.1)
    page.get_by_role("button", name="pictures elsewhere").click()
    page.reload()
    page.wait_for_function("window.did_handshake")
    expect(card.get_by_role("checkbox", name="Check once a day")).not_to_be_checked()
    elsewhere = (Path(engine.url.database).parent / "/not/there/media").resolve()        # on Windows with the drive of the data folder
    expect(card).to_contain_text(f"Copy the pictures and files, too: {elsewhere}")
