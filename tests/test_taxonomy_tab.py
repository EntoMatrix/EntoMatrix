"""Taxonomy tab and taxon window in a real browser, on a small database made for the test."""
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
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.models import CollectionObject, Repository, Taxon, TaxonDetermination
from app.services import events, explore, persons
from tests.server_log import read_log

REPO = Path(__file__).resolve().parents[1]
NOW = "2026-01-01T00:00:00"

_SERVER = """
import sys
from nicegui import ui
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from app import config
config._instance = config.AppConfig(tw_token='t')
config._CONFIG_PATH = __import__('pathlib').Path(sys.argv[3])        # never the user's own
from app.ui import dialog_keys, form_section, ready_button, record_summary, select_keys, step_keys, theme_tokens
from app.ui.taxonomy_tab import build_taxonomy_tab
factory = sessionmaker(create_engine(sys.argv[2]))

@ui.page('/')
def page(dark: bool = False):
    ui.dark_mode(dark)
    ui.add_head_html(f'<style>{theme_tokens.CSS}</style>')
    for css in (form_section.CSS, ready_button.CSS, record_summary.CSS, step_keys.HEAD_HTML,
                dialog_keys.HEAD_HTML, select_keys.HEAD_HTML):
        ui.add_head_html(css)
    ui.add_head_html('<style>body{background:var(--tp-base-background)}.q-card{background:var(--tp-base-foreground)}'
                     '.section-label{font-size:.75rem;font-weight:700;letter-spacing:.1em;text-transform:uppercase}</style>'
                     '<script>window._tpEmit = (n, v) => emitEvent(n, v)</script>')
    ui.query('body').classes('dark' if dark else '')
    told = ui.label('0').props('id=told')
    handle = build_taxonomy_tab(factory, refreshers={'x': lambda: told.set_text(str(int(told.text) + 1))})
    ui.timer(0.2, handle['on_shown'], once=True)
    for code in ('ICZN', 'ICN', 'ALL'):
        ui.button('show ' + code, on_click=lambda c=code: handle['show_code'](c))

ui.run(host='127.0.0.1', port=int(sys.argv[1]), show=False, reload=False)
"""


def _fill(s: Session) -> dict:
    ids = {t.scientific_name: t.id for t in s.query(Taxon)}
    zoo = ids.get("Animalia")
    if zoo is None:
        t = Taxon(scientific_name="Animalia", name_element="Animalia", taxon_rank="kingdom",
                  nomenclatural_code="ICZN", created_at=NOW, updated_at=NOW)
        s.add(t)
        s.flush()
        ids["Animalia"] = t.id
    for name, rank, parent, author in (
            ("Curculionidae", "family", "Animalia", "Latreille, 1802"),
            ("Otiorhynchus", "genus", "Curculionidae", "Germar, 1822"),
            ("Curculio", "genus", "Curculionidae", "Linnaeus, 1758"),
            ("Otiorhynchus armadillo", "species", "Otiorhynchus", "(Rossi, 1792)"),
            ("Curculio armadillo", "species", "Curculio", "Rossi, 1792")):
        t = Taxon(scientific_name=name, name_element=name.split()[-1], taxon_rank=rank,
                  scientific_name_authorship=author, nomenclatural_code="ICZN",
                  parent_name_usage_id=ids[parent], created_at=NOW, updated_at=NOW)
        s.add(t)
        s.flush()
        ids[name] = t.id
    s.query(Repository).update({"is_default": 0})
    repo = Repository(collection_full_name="Own", collection_code="OWN", is_default=1,
                      created_at=NOW, updated_at=NOW)
    s.add(repo)
    s.flush()
    ev = events.create_collecting_event(s, event_date="2024-06-15", locality="Here",
                                        **persons.recorded_by_ids(s, "Ann Holder"))
    for i in (1, 2):
        co = CollectionObject(catalog_number=f"OWN-{i}", repository_id=repo.id, individual_count=1,
                              basis_of_record="PreservedSpecimen", collecting_event_id=ev.id,
                              created_at=NOW, updated_at=NOW)
        s.add(co)
        s.flush()
        s.add(TaxonDetermination(collection_object_id=co.id, taxon_id=ids["Curculio armadillo"],
                                 is_current=1, created_at=NOW, updated_at=NOW))
    return ids


# Not in _SERVER: other tests replace its lines with their own tab.
_WITH_EXPLORE = _SERVER.replace("    told =", "    explored = ui.label().props('id=explored')\n    told =").replace(
    "refreshers={'x'", "on_open_explore=lambda g: explored.set_text("
    "__import__('json').dumps(g[0]['facets'][0])), refreshers={'x'")


@pytest.fixture
def world(tmp_path):
    db_url = f"sqlite:///{tmp_path / 'test.db'}"
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", db_url)
    upgrade(cfg, "head")
    engine = create_engine(db_url)
    with Session(engine) as s, s.begin():
        ids = _fill(s)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    log = tmp_path / "log"
    proc = subprocess.Popen([sys.executable, "-c", _WITH_EXPLORE, str(port), db_url, str(tmp_path / "config.json")], cwd=REPO,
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


def _taxon(engine, name: str):
    with Session(engine) as s:
        return s.query(Taxon).filter(Taxon.scientific_name == name).first()


def _edit(page, taxon_id: int):
    page.wait_for_timeout(500)
    page.evaluate(f"window._tpEmit('tax_edit', 'taxon-{taxon_id}')")
    window = page.locator(".taxon-window")
    expect(window).to_be_visible()
    return window


def _pick(window, placeholder: str, term: str, wanted: str) -> None:
    window.get_by_placeholder(placeholder).fill(term)
    window.locator(".tw-dropdown-item").filter(has_text=wanted).first.click()


def test_new_taxon_says_what_is_missing_and_takes_the_code_of_the_parent(world):
    page, engine, ids = world
    page.get_by_role("button", name="New taxon").click()
    window = page.locator(".taxon-window")
    expect(window).to_contain_text("Missing: name · parent")
    expect(window.get_by_label("name element *")).to_be_focused()      # on opening
    window.get_by_label("authorship").focus()
    window.get_by_role("button", name="Save").click()
    expect(window.get_by_label("name element *")).to_be_focused()
    window.get_by_label("name element *").fill("rugosostriatus")
    window.get_by_label("authorship").fill("(Goeze, 1777)")
    # a parent has a higher rank: no species is offered for a species
    window.get_by_placeholder("parent taxon *").fill("otiorh")
    expect(window.locator(".tw-dropdown-item")).to_have_count(1)
    window.locator(".tw-dropdown-item").click()
    expect(window).to_contain_text("ICZN, from the parent")
    expect(window).to_contain_text("Valid name")
    expect(window.locator(".te-name i")).to_have_text("Otiorhynchus rugosostriatus")
    window.get_by_role("button", name="Save").click()
    expect(window).to_have_count(0)
    new = _taxon(engine, "Otiorhynchus rugosostriatus")
    assert (new.nomenclatural_code, new.taxon_rank, new.parent_name_usage_id) == (
        "ICZN", "species", ids["Otiorhynchus"])
    expect(page.locator("#told")).to_have_text("1")


def test_the_empty_parent_field_offers_the_kingdoms(world):
    """In a new collection there is nothing else, and nobody knew what to type (user, 0.1.0)."""
    page, engine, _ids = world
    page.get_by_role("button", name="New taxon").click()
    window = page.locator(".taxon-window")
    window.get_by_label("name element").fill("Coleoptera")
    window.get_by_label("rank").click()
    page.locator(".q-menu .q-item").filter(has_text=re.compile("^order$")).click()
    window.get_by_placeholder("parent taxon").click()
    kingdom = window.locator(".tw-dropdown-item:visible").filter(has_text="Animalia")
    expect(kingdom).to_be_visible()
    page.keyboard.press("Tab")                                          # going on chooses nothing
    expect(kingdom).to_have_count(0)
    window.get_by_placeholder("parent taxon").click()
    page.keyboard.type("Curcul")                                        # still a search
    expect(kingdom).to_have_count(0)
    page.keyboard.press("ControlOrMeta+a")
    page.keyboard.press("Delete")
    kingdom.click()
    window.get_by_role("button", name="Save").click()
    expect(window).to_have_count(0)
    with Session(engine) as s:
        order = s.query(Taxon).filter_by(scientific_name="Coleoptera").one()
        assert s.get(Taxon, order.parent_name_usage_id).scientific_name == "Animalia"


def test_the_opening_window_leaves_the_cursor_where_the_user_put_it(world):
    page, _, _ = world
    page.get_by_role("button", name="New taxon").click()
    author = page.locator(".taxon-window").get_by_label("authorship")
    author.focus()
    page.wait_for_timeout(1000)
    expect(author).to_be_focused()


def test_a_name_becomes_a_synonym_and_valid_again(world):
    page, engine, ids = world
    window = _edit(page, ids["Curculio armadillo"])
    expect(window).to_contain_text("in use: 2 collection objects")
    expect(window.get_by_role("button", name="Delete")).to_be_disabled()
    window.get_by_role("button", name="Synonym of …").click()
    expect(window).to_contain_text("The valid name is needed")
    window.get_by_role("button", name="Save").click()
    expect(window.get_by_placeholder("valid name *")).to_be_focused()
    _pick(window, "valid name *", "otiorhynchus arm", "armadillo")
    window.get_by_role("button", name="Save").click()
    expect(window).to_have_count(0)
    assert _taxon(engine, "Curculio armadillo").accepted_name_usage_id == ids["Otiorhynchus armadillo"]

    window = _edit(page, ids["Otiorhynchus armadillo"])
    expect(window).to_contain_text("Synonyms of this name:")
    expect(window).to_contain_text("in use: 1 synonym")
    window.get_by_role("button", name="Cancel").click()

    window = _edit(page, ids["Curculio armadillo"])
    window.get_by_role("button", name="Valid name").click()
    window.get_by_role("button", name="Save").click()
    expect(window).to_have_count(0)
    assert _taxon(engine, "Curculio armadillo").accepted_name_usage_id is None


def test_a_wrong_otu_id_is_refused_not_dropped(world):
    page, engine, ids = world
    window = _edit(page, ids["Otiorhynchus"])
    window.get_by_role("button", name="TaxonWorks").click()
    window.get_by_label("OTU id").fill("12x")
    expect(window).to_contain_text("The OTU id must be a number")
    window.get_by_label("OTU id").fill("12")
    window.get_by_role("button", name="Save").click()
    expect(window).to_have_count(0)
    assert _taxon(engine, "Otiorhynchus").taxonworks_otu_id == 12


def test_delete_an_unused_name(world):
    page, engine, ids = world
    window = _edit(page, ids["Otiorhynchus armadillo"])
    window.get_by_role("button", name="Delete").click()
    page.get_by_role("button", name="Delete").last.click()
    expect(window).to_have_count(0)
    assert _taxon(engine, "Otiorhynchus armadillo") is None
    expect(page.locator("#told")).to_have_text("1")


def test_a_cancelled_window_leaves_no_red_fields_behind(world):
    page, engine, ids = world
    page.get_by_role("button", name="New taxon").click()
    expect(page.locator(".taxon-window")).to_be_visible()
    page.keyboard.press("Escape")
    expect(page.locator(".taxon-window")).to_have_count(0)
    page.wait_for_timeout(300)
    assert not page.evaluate("[...document.querySelectorAll('style')].some(s => s.textContent.includes('.taxon-window .q-field:has'))")


def test_a_name_without_a_parent_can_be_repaired(world):
    page, engine, ids = world
    with Session(engine) as s, s.begin():
        s.get(Taxon, ids["Curculionidae"]).parent_name_usage_id = None
    page.evaluate(f"window._tpEmit('tax_edit', 'taxon-{ids['Curculionidae']}')")
    expect(page.locator(".taxon-window")).to_contain_text("A parent is needed")
    page.keyboard.press("Escape")
    page.wait_for_timeout(500)
    page.evaluate(f"window._tpEmit('tax_edit', 'taxon-{ids['Animalia']}')")
    expect(page.locator(".taxon-window")).to_be_visible()
    expect(page.locator(".taxon-window")).not_to_contain_text("is needed")


def test_a_confidential_taxon_covers_what_is_below_it(world):
    page, engine, ids = world
    window = page.locator(".taxon-window")
    page.evaluate(f"window._tpEmit('tax_edit', 'taxon-{ids['Curculio']}')")
    window.get_by_role("checkbox", name="Confidential").click()
    expect(window).to_contain_text("all its synonyms: 2 collection objects now, and all to come")
    window.get_by_role("button", name="Save").click()
    expect(window).to_have_count(0)
    with Session(engine) as s:
        assert s.get(Taxon, ids["Curculio"]).confidential == 1
    page.evaluate(f"window._tpEmit('tax_edit', 'taxon-{ids['Curculio armadillo']}')")
    expect(window).to_contain_text("Confidential through Curculio")
    expect(window.get_by_role("checkbox", name="Confidential")).to_be_hidden()


def test_the_code_buttons_choose_the_names(world):
    page = world[0]
    tree, options = page.locator(".q-tree"), page.locator(".q-menu .q-item")

    def offered(count: int) -> None:
        field = page.get_by_label("Filter by taxon")
        field.fill("Otiorhynchus")
        expect(options.filter(has_text="Otiorhynchus")).to_have_count(count)
        field.fill("")
        page.keyboard.press("Escape")
    expect(tree).to_contain_text("Otiorhynchus")
    offered(2)
    page.get_by_role("button", name="show ICN", exact=True).click()
    expect(tree).not_to_contain_text("Otiorhynchus")                     # animals only in this one
    offered(0)
    page.get_by_role("button", name="show ALL", exact=True).click()
    expect(tree).to_contain_text("Otiorhynchus")


def _tree(page):
    return page.locator(".checklist-tree")


def _shown(page, *names: str) -> None:
    """These rows are seen, in this order, and no others."""
    expect(_tree(page).locator(".q-tree__node-header:visible span[class^=rank]")).to_have_text(names)


def test_drawer_order_by_box_arrow_keys_and_buttons(world):
    page, engine, ids = world
    with Session(engine) as s, s.begin():
        for name in ("Anthribidae", "Brentidae"):
            s.add(Taxon(scientific_name=name, name_element=name, taxon_rank="family", nomenclatural_code="ICZN",
                        parent_name_usage_id=ids["Animalia"], created_at=NOW, updated_at=NOW))
    page.get_by_role("button", name="show ICZN", exact=True).click()        # reads the names again
    page.get_by_role("button", name="Family", exact=True).click()
    _shown(page, "Anthribidae", "Brentidae", "Curculionidae")
    boxes = _tree(page).get_by_role("checkbox")
    expect(boxes).to_have_count(0)
    page.get_by_role("button", name="Reorder").click()
    expect(boxes).to_have_count(3)                                   # families, no genera
    up = page.get_by_role("button", name="Move up")
    expect(up).to_be_disabled()
    boxes.nth(2).click()
    expect(boxes.nth(2)).to_be_checked()
    _shown(page, "Anthribidae", "Brentidae", "Curculionidae")        # a box does not fold
    page.keyboard.press("ArrowUp")
    _shown(page, "Anthribidae", "Curculionidae", "Brentidae")
    page.keyboard.press("ArrowUp")
    _shown(page, "Curculionidae", "Anthribidae", "Brentidae")
    page.get_by_role("button", name="Move down").click()             # still ticked
    _shown(page, "Anthribidae", "Curculionidae", "Brentidae")
    page.keyboard.press("ArrowDown")                                 # also with the focus on a button
    _shown(page, "Anthribidae", "Brentidae", "Curculionidae")
    up.click()
    _shown(page, "Anthribidae", "Curculionidae", "Brentidae")
    page.get_by_role("button", name="Done").click()
    expect(boxes).to_have_count(0)
    _shown(page, "Anthribidae", "Curculionidae", "Brentidae")

    page.get_by_role("button", name="Reorder").click()
    expect(up).to_be_disabled()                                      # nothing ticked any more
    page.get_by_role("button", name="Back to alphabetical").click()
    page.locator(".q-dialog").get_by_role("button", name="Back to alphabetical").click()
    _shown(page, "Anthribidae", "Brentidae", "Curculionidae")
    expect(page.get_by_role("button", name="Back to alphabetical")).to_be_disabled()


def test_the_count_opens_the_specimens_in_explore(world):
    page, engine, ids = world
    with Session(engine) as s, s.begin():
        s.get(Taxon, ids["Curculio armadillo"]).accepted_name_usage_id = ids["Otiorhynchus armadillo"]
        s.get(Taxon, ids["Curculio armadillo"]).parent_name_usage_id = ids["Curculio"]
    page.get_by_role("button", name="show ICZN", exact=True).click()
    pills = _tree(page).get_by_role("button", name="2 collection objects")
    expect(pills).to_have_count(4)              # family, genus, species and the synonym
    for i, kind in ((0, "Family"), (3, "Identified as")):
        pills.nth(i).click()
        expect(page.locator("#explored")).to_contain_text(kind)
        facet = json.loads(page.locator("#explored").inner_text())
        with Session(engine) as s:
            assert len(explore.query_specimens(s, [{"op": "and", "facets": [facet]}])) == 2
    _shown(page, "Curculionidae", "Curculio", "Otiorhynchus", "Otiorhynchus armadillo", "=\u00a0Curculio armadillo")


def test_only_ticked_groups_that_are_seen_move(world):
    page, engine, ids = world
    with Session(engine) as s, s.begin():
        order = Taxon(scientific_name="Coleoptera", name_element="Coleoptera", taxon_rank="order",
                      nomenclatural_code="ICZN", parent_name_usage_id=ids["Animalia"], created_at=NOW, updated_at=NOW)
        s.add(order)
        s.flush()
        s.get(Taxon, ids["Curculionidae"]).parent_name_usage_id = order.id
        s.add(Taxon(scientific_name="Brentidae", name_element="Brentidae", taxon_rank="family",
                    nomenclatural_code="ICZN", parent_name_usage_id=order.id, created_at=NOW, updated_at=NOW))
    page.get_by_role("button", name="show ICZN", exact=True).click()
    page.get_by_role("button", name="Family", exact=True).click()
    _shown(page, "Coleoptera", "Brentidae", "Curculionidae")
    page.get_by_role("button", name="Reorder").click()
    expect(page.get_by_label("Filter by taxon")).to_be_hidden()
    boxes = _tree(page).get_by_role("checkbox")
    expect(boxes).to_have_count(2)                                   # the only order has a grey one
    page.evaluate("document.querySelectorAll('[role=checkbox].tax-box').forEach(b => b.click())")
    expect(_tree(page).get_by_role("checkbox", checked=True)).to_have_count(2)      # however fast
    boxes.first.click()
    page.get_by_role("button", name="Order", exact=True).click()     # folds the ticked family away
    _shown(page, "Coleoptera")
    page.keyboard.press("ArrowUp")
    page.get_by_role("button", name="Move up").click()
    expect(page.get_by_text("folded away")).to_be_visible()
    with Session(engine) as s:
        assert s.query(Taxon).filter(Taxon.sort_order.isnot(None)).count() == 0
    page.get_by_role("button", name="show ICN", exact=True).click()
    expect(page.get_by_role("button", name="Move up")).to_be_disabled()


def test_the_view_and_the_rank_are_remembered(world):
    page = world[0]
    everything = ["Curculionidae", "Curculio", "Curculio armadillo", "Otiorhynchus", "Otiorhynchus armadillo"]
    _shown(page, *everything)
    left = lambda name: _tree(page).get_by_text(name, exact=True).bounding_box()["x"]      # noqa: E731
    page.get_by_role("button", name="Indented").click()
    expect(_tree(page)).to_have_class(re.compile("indented"))
    assert left("Curculionidae") < left("Curculio") < left("Curculio armadillo")
    page.get_by_role("button", name="Genus", exact=True).click()
    _shown(page, "Curculionidae", "Curculio", "Otiorhynchus")

    page.reload()
    page.wait_for_function("window.did_handshake")
    _shown(page, "Curculionidae", "Curculio", "Otiorhynchus")
    expect(_tree(page)).to_have_class(re.compile("indented"))
    page.get_by_label("Filter by taxon").fill("Otiorhynchus")
    page.locator(".q-menu .q-item").first.click()
    _shown(page, "Otiorhynchus", "Otiorhynchus armadillo")           # what was looked for is open
    field = page.get_by_label("Filter by taxon")
    field.fill("Curculio")                                           # below Curculionidae in the list
    expect(page.locator(".q-menu .q-manual-focusable--focused")).to_contain_text("Genus")
    page.keyboard.press("Enter")
    _shown(page, "Curculio", "Curculio armadillo")
    field.fill("Curcul")
    expect(page.locator(".q-menu .q-manual-focusable--focused")).to_contain_text("Family")
    box = page.locator(".q-menu .q-item").nth(2).bounding_box()
    page.mouse.move(box["x"] + 40, box["y"] + 8)
    page.mouse.move(box["x"] + 60, box["y"] + 10)                    # a row chosen with the mouse
    expect(page.locator(".q-menu .q-manual-focusable--focused")).to_contain_text("Species")
    page.keyboard.press("Enter")
    _shown(page, "Curculio armadillo")
    field.fill("Curcul")
    lit = page.locator(".q-menu .q-manual-focusable--focused")
    expect(lit).to_contain_text("Family")
    page.keyboard.press("Tab")                                       # several match: no choice made
    _shown(page, "Curculio armadillo")
    field.fill("Curcul")
    expect(lit).to_contain_text("Family")
    page.keyboard.press("ArrowDown")                                 # or with the keys, from there on
    expect(lit).to_contain_text("Genus")
    page.keyboard.press("Enter")
    _shown(page, "Curculio", "Curculio armadillo")
    page.get_by_role("button", name="Flat").click()
    expect(_tree(page)).not_to_have_class(re.compile("indented"))


def test_a_click_on_a_row_folds_it(world):
    page = world[0]
    tree = page.locator(".checklist-tree")
    expect(tree.get_by_text("Otiorhynchus", exact=True)).to_be_visible()
    page.wait_for_timeout(500)                                       # the opening "expand all"
    tree.get_by_text("Curculionidae", exact=True).click()
    expect(tree.get_by_text("Otiorhynchus", exact=True)).to_be_hidden()
    tree.get_by_text("Curculionidae", exact=True).click()
    expect(tree.get_by_text("Otiorhynchus", exact=True)).to_be_visible()
