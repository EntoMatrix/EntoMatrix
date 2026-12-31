"""Controlled Vocabularies in a real browser, on a small database made for the test."""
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

from app.models import AnnotationTerm, Country, Person, Preparation, Repository
from app.services import annotations, catalog_numbers, events, persons, repositories
from app.services.vocabularies import namespace_vocab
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
from app.ui import dialog_keys, form_section, ready_button, step_keys, theme_tokens
from app.ui.controlled_vocab_tab import build_controlled_vocab_tab
factory = sessionmaker(create_engine(sys.argv[2]))

@ui.page('/')
def page(dark: bool = False):
    ui.dark_mode(dark)
    ui.add_head_html(f'<style>{theme_tokens.CSS}</style>')
    for css in (form_section.CSS, ready_button.CSS, step_keys.HEAD_HTML, dialog_keys.HEAD_HTML):
        ui.add_head_html(css)
    ui.add_head_html('<style>body{background:var(--tp-base-background)}.q-card{background:var(--tp-base-foreground)}'
                     '.section-label{font-size:.75rem;font-weight:700;letter-spacing:.1em;text-transform:uppercase}</style>')
    ui.query('body').classes('dark' if dark else '')
    build_controlled_vocab_tab(factory)

ui.run(host='127.0.0.1', port=int(sys.argv[1]), show=False, reload=False)
"""


@pytest.fixture
def world(tmp_path):
    db_url = f"sqlite:///{tmp_path / 'test.db'}"
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", db_url)
    upgrade(cfg, "head")
    engine = create_engine(db_url)
    with Session(engine) as s, s.begin():
        s.query(Repository).update({"is_default": 0})
        s.add(Repository(collection_full_name="Own", collection_code="OWN", is_default=1,
                         created_at=NOW, updated_at=NOW))
        events.create_collecting_event(s, event_date="2024-06-15", locality="Here",
                                       **persons.recorded_by_ids(s, "Ann Holder"))
        persons.create_person(s, full_name="A. Holder", abbreviated_name="A.H.")
        for i in range(60):
            persons.create_person(s, full_name=f"Person {i:02}")
        for name, code in (("Austria", None), ("Austria", "AT"), ("Germany", "DE")):
            s.add(Country(name=name, iso_code=code, created_at=NOW, updated_at=NOW))
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    proc = subprocess.Popen([sys.executable, "-c", _SERVER, str(port), db_url], cwd=REPO,
                            stdout=subprocess.DEVNULL, stderr=(tmp_path / "log").open("w"))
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
            page.goto(f"http://127.0.0.1:{port}")
            expect(page.get_by_role("button", name="Add person")).to_be_visible()
            yield page, engine
            browser.close()
            assert errors == []
            assert "Traceback" not in read_log(tmp_path / "log")
    finally:
        proc.terminate()
        proc.wait()


def _row(page, text):
    return page.locator("tbody tr").filter(has_text=text, visible=True)


def _tab(page, name):
    page.get_by_role("tab", name=name, exact=True).click()


def test_people_add_edit_merge_delete(world):
    page, engine = world
    page.get_by_role("button", name="Add person").click()
    dialog = page.get_by_role("dialog")
    name = dialog.get_by_label("Full name *")
    expect(name).to_be_focused()
    page.keyboard.press("Enter")                            # nothing entered: stays open
    page.wait_for_timeout(900)          # dialog_keys: no second Enter within 0.8 s
    expect(dialog.get_by_text("A name is needed")).to_be_visible()
    name.fill("Zoe New")
    expect(dialog.get_by_text("A name is needed")).to_be_hidden()
    dialog.get_by_role("button", name="Agreed to be named").click()
    name.press("Enter")
    expect(page.get_by_text("Person added")).to_be_visible()
    page.get_by_placeholder("Filter…").filter(visible=True).fill("con")
    expect(page.get_by_text("No matching records")).to_be_visible()     # not the hidden "consent"
    expect(page.get_by_text("Records per page")).to_have_count(0)
    # 63 people on two pages: the filter searches them all
    page.get_by_placeholder("Filter…").filter(visible=True).fill("zoe")
    expect(_row(page, "Zoe New")).to_contain_text("lock_open")
    _row(page, "Zoe New").get_by_role("button", name="Edit").click()
    expect(dialog.get_by_text("Asked, and agreed")).to_be_visible()
    dialog.get_by_role("button", name="Confidential").click()
    dialog.get_by_role("button", name="Save").click()
    expect(page.get_by_text("Person saved")).to_be_visible()
    with Session(engine) as s:
        zoe = s.query(Person).filter_by(full_name="Zoe New").one()
        assert (zoe.confidential, zoe.consent_approved) == (1, 0)

    page.get_by_placeholder("Filter…").filter(visible=True).fill("holder")
    _row(page, "Ann Holder").get_by_role("button", name="Merge").click()
    merge = dialog.get_by_role("button", name="Merge", exact=True)
    expect(merge).to_be_disabled()                          # nobody is pre-selected
    dialog.get_by_text("A. Holder · A.H.").click()
    expect(dialog.get_by_text("1 record will change to it")).to_be_visible()
    dialog.get_by_role("button", name="Swap").click()
    expect(dialog.get_by_text("No record uses the deleted entry")).to_be_visible()
    dialog.get_by_role("button", name="Swap").click()
    merge.click()
    expect(_row(page, "Ann Holder")).to_have_count(0)
    _row(page, "A. Holder").get_by_role("button", name="Delete").click()
    expect(page.get_by_text("still used")).to_be_visible()
    expect(_row(page, "A. Holder")).to_have_count(1)


def test_collections_share_one_form(world):
    page, engine = world
    _tab(page, "Collections / Institutions")
    _row(page, "Own").get_by_role("button", name="Edit").click()
    dialog = page.get_by_role("dialog")
    expect(dialog.get_by_text("The reserved identifiers of your own collection begin with this prefix")).to_be_visible()
    prefix = dialog.get_by_label("Catalog number prefix")
    own = prefix.input_value()
    assert own.endswith("-")
    prefix.fill("")
    dialog.get_by_role("button", name="Save").click()
    expect(page.get_by_text("Your own collection needs a catalog number prefix")).to_be_visible()
    prefix.fill(own)
    page.keyboard.press("Escape")
    page.get_by_role("button", name="Add collection").click()
    expect(dialog.get_by_label("Collection name *")).to_have_value("")
    dialog.get_by_label("Collection name *").fill("Museum")
    dialog.get_by_label("Catalog number prefix").fill("MUS-")
    dialog.get_by_label("TW collection id").fill("seven")
    dialog.get_by_role("button", name="Save").click()
    expect(page.get_by_text("TW collection id must be a number")).to_be_visible()
    dialog.get_by_label("TW collection id").fill("7")
    dialog.get_by_role("button", name="Save").click()
    expect(_row(page, "MUS-")).to_be_visible()
    with Session(engine) as s:
        museum = s.query(Repository).filter_by(collection_full_name="Museum").one()
        assert (museum.taxonworks_collection_id, catalog_numbers.prefix(s, museum.namespace_id), museum.is_default) == (7, "MUS-", 0)
    note = dialog.get_by_text("Museum also uses MUS-. Each of them can have a MUS-1.")
    page.get_by_role("button", name="Add collection").click()                # the same prefix elsewhere: allowed, but said
    dialog.get_by_label("Catalog number prefix").fill("MUS-")
    expect(note).to_be_visible()
    dialog.get_by_label("Catalog number prefix").fill("MUX-")
    expect(note).to_be_hidden()


def test_merging_the_namespaces_of_two_collections_warns_first(world):
    page, engine = world
    with Session(engine) as s, s.begin():
        for name, prefix in (("Museum A", "MUS-"), ("Museum B", "MUS-"), ("Museum C", "MUC-")):
            repositories.create_repository(s, collection_full_name=name, catalog_number_prefix=prefix)
        namespace_vocab.get_or_create(s, "Old ledger")
    page.reload()
    page.wait_for_function("window.did_handshake")
    _tab(page, "Namespaces")
    _row(page, "Museum A").get_by_role("button", name="Merge").click()
    dialog = page.get_by_role("dialog")
    warning = dialog.get_by_text("Only merge these if their collections take their numbers from one series.")
    merge = dialog.get_by_role("button", name="Merge", exact=True)
    expect(warning).to_be_hidden()                                          # nothing chosen yet
    dialog.get_by_text("Museum C (MUC-)", exact=True).click()
    expect(dialog.get_by_text("different prefixes: “MUC-” and “MUS-”")).to_be_visible()     # said at once, not after Merge
    expect(merge).to_be_disabled()
    expect(warning).to_be_hidden()
    dialog.get_by_text("Old ledger", exact=True).click()                    # belongs to no collection
    expect(merge).to_be_enabled()
    expect(warning).to_be_hidden()
    dialog.get_by_text("Museum B (MUS-)", exact=True).click()
    expect(warning).to_be_visible()
    merge.click()
    expect(page.get_by_text("Merged.")).to_be_visible()
    with Session(engine) as s:
        a, b = (s.query(Repository).filter_by(collection_full_name=n).one() for n in ("Museum A", "Museum B"))
        assert a.namespace_id == b.namespace_id and catalog_numbers.prefix(s, a.namespace_id) == "MUS-"
    # Whose numbers are in it is said everywhere, whatever it is called.
    row = _row(page, "Museum A | Museum B")
    expect(row).to_contain_text("MUS-")
    row.get_by_role("button", name="Edit").click()
    expect(dialog.get_by_text("Collections: Museum A | Museum B · Number prefix: MUS-")).to_be_visible()
    dialog.get_by_label("Name *").fill("House numbers")
    dialog.get_by_role("button", name="Save").click()
    expect(_row(page, "House numbers")).to_contain_text("Museum A | Museum B")
    page.get_by_role("button", name="Prev").click()                         # the page beside it
    expect(page.get_by_role("button", name="Add namespace")).to_be_hidden()
    expect(_row(page, "Museum A")).to_contain_text("House numbers")
    expect(_row(page, "Own")).to_contain_text("OWN-")
    _row(page, "Museum A").get_by_role("button", name="Edit").click()
    expect(dialog.get_by_text("Namespace: House numbers, shared with Museum B. The prefix is also that of Museum B.")).to_be_visible()
    page.keyboard.press("Escape")
    page.get_by_role("button", name="Add collection").click()
    expect(dialog.get_by_text("Namespace for catalog numbers")).to_be_visible()
    choose = dialog.get_by_role("combobox", name="Namespace")
    chosen = dialog.locator(".q-select").filter(has_text="Namespace").filter(visible=True)
    prefix = dialog.get_by_label("Catalog number prefix")
    for field, typed, said in (("Collection name *", "Museum D", "New: Museum D"), ("collectionCode", "MUD", "New: MUD"),
                               ("collectionCode", "", "New: Museum D"),
                               ("Collection name *", "Old Museum", "New: Old Museum (numbers)")):      # never taken over unasked
        if typed == "Old Museum":
            with Session(engine) as s, s.begin():
                namespace_vocab.get_or_create(s, "Old Museum")
        dialog.get_by_label(field).fill(typed)
        expect(chosen).to_contain_text(said)
    prefix.fill("MUD-")
    choose.click()
    expect(page.get_by_role("option", name="Museum C (MUC-)")).to_be_visible()
    expect(page.get_by_role("option", name="OWN")).to_have_count(0)         # its numbers are the reserved identifiers
    page.get_by_role("option", name="House numbers (Museum A | Museum B, MUS-)").click()
    expect(prefix).to_have_value("MUS-")
    expect(prefix).to_be_disabled()
    expect(dialog.get_by_text("Shared with Museum A and Museum B, also the prefix.")).to_be_visible()
    expect(dialog.get_by_text("also use MUS-")).to_be_hidden()              # one series: a number cannot be there twice
    choose.click()
    page.get_by_role("option", name="New: ").click()
    expect(prefix).to_have_value("MUD-")                                    # what was typed before
    expect(prefix).to_be_enabled()
    with Session(engine) as s, s.begin():                                   # one with a prefix and without a collection
        namespace_vocab.get_or_create(s, "Lost").catalog_number_prefix = "L-"
    dialog.get_by_label("Collection name *").fill("Museum")
    choose.click()
    page.get_by_role("option", name="Lost (L-)").click()
    expect(prefix).to_have_value("L-")
    expect(prefix).to_be_enabled()
    choose.click()
    page.get_by_role("option", name="New: ").click()
    expect(prefix).to_have_value("MUD-")
    choose.click()
    page.get_by_role("option", name="House numbers (").click()
    expect(prefix).to_have_value("MUS-")
    dialog.get_by_label("Collection name *").fill("Museum D")               # typing on keeps the choice
    expect(chosen).to_contain_text("House numbers")
    page.wait_for_timeout(900)
    dialog.get_by_role("button", name="Save").click()
    expect(page.get_by_text("Collection added.")).to_be_visible()           # said only once it is saved
    expect(dialog).to_have_count(0)
    with Session(engine) as s:
        assert "Museum D" in [r.collection_full_name for r in s.query(Repository)]
        a, d = (s.query(Repository).filter_by(collection_full_name=n).one() for n in ("Museum A", "Museum D"))
        assert a.namespace_id == d.namespace_id


def test_values_with_code_and_default(world):
    page, engine = world
    _tab(page, "Countries")
    page.get_by_role("button", name="Add country").click()
    dialog = page.get_by_role("dialog")
    expect(dialog.get_by_label("Name *")).to_be_focused()
    dialog.get_by_label("Name *").fill("Italy")
    dialog.get_by_label("ISO code").fill("IT")
    page.keyboard.press("Enter")
    expect(_row(page, "Italy")).to_contain_text("IT")
    # "Austria" without a code goes into the one with a code
    _row(page, "Austria").filter(has_not_text="AT").get_by_role("button", name="Merge").click()
    expect(dialog.get_by_role("button", name="Merge", exact=True)).to_be_enabled()
    dialog.get_by_role("button", name="Merge", exact=True).click()
    expect(_row(page, "Austria")).to_have_count(1)
    with Session(engine) as s:
        assert [c.iso_code for c in s.query(Country).filter_by(name="Austria")] == ["AT"]
        default = s.query(Preparation).filter_by(is_default=1).one_or_none()
        other = s.query(Preparation).filter_by(is_default=0).first()
        other_name = other.name if other else None
    _tab(page, "Preparations")
    if other_name:
        _row(page, other_name).first.get_by_role("button").first.click()
        expect(page.get_by_text("Value for new collection objects updated")).to_be_visible()
        with Session(engine) as s:
            assert s.query(Preparation).filter_by(is_default=1).one().name == other_name
    assert default is None or default.name != other_name


def test_tags_share_the_windows(world):
    page, engine = world
    with Session(engine) as s, s.begin():
        linked = annotations.create_term(s, kind="tag", name="Endemic", allow_specimen=True, css_color="#112233")
        linked.tw_id, linked.tw_name, linked.tw_host = 5, "Endemic", "tw.example"
        annotations.create_term(s, kind="tag", name="Other", allow_event=True)
        annotations.create_term(s, kind="data_attribute", name="Altitude")
    _tab(page, "Tags & data attributes")
    dialog = page.get_by_role("dialog")
    page.get_by_role("button", name="Add term").click()
    name = dialog.get_by_label("Name *")
    expect(name).to_be_focused()
    name.fill("Type material")
    dialog.get_by_text("events", exact=True).click()
    dialog.get_by_label("Colour").fill("not a colour")
    dialog.get_by_role("button", name="Save").click()
    expect(page.get_by_text("Not saved")).to_be_visible()                    # refused, nothing lost
    dialog.get_by_label("Colour").fill("#254d0d")
    dialog.get_by_role("button", name="Save").click()
    expect(_row(page, "Type material")).to_contain_text("collection objects, events")

    _row(page, "Type material").get_by_role("button", name="Edit").click()
    expect(name).to_have_value("Type material")
    dialog.get_by_role("button", name="Data attribute").click()
    dialog.get_by_text("collection objects", exact=True).click()
    dialog.get_by_role("button", name="Save").click()
    expect(_row(page, "Type material")).to_contain_text("Data attribute")
    with Session(engine) as s:
        t = s.query(AnnotationTerm).filter_by(name="Type material").one()
        assert (t.kind, t.allow_specimen, t.allow_event, t.css_color) == ("data_attribute", 0, 1, "#254d0d")

    _row(page, "Endemic").get_by_role("button", name="Edit").click()
    expect(dialog.get_by_label("Colour")).not_to_be_editable()               # it comes from TaxonWorks
    expect(dialog.get_by_label("Colour")).to_have_value("#112233")
    page.keyboard.press("Escape")

    _row(page, "Endemic").get_by_role("button", name="Merge").click()
    expect(dialog.get_by_text("Altitude")).to_have_count(0)                  # another type
    dialog.get_by_text("Other", exact=True).click()
    merge = dialog.get_by_role("button", name="Merge", exact=True)
    expect(dialog.get_by_text("Unlink 'Endemic' first")).to_be_visible()
    expect(merge).to_be_disabled()
    dialog.get_by_role("button", name="Swap").click()                        # the other way round it works
    merge.click()
    expect(_row(page, "Other")).to_have_count(0)
    expect(_row(page, "Endemic")).to_have_count(1)


def test_relationships_share_the_windows(world):
    page, engine = world
    _tab(page, "Biological relationships")
    page.get_by_role("button", name="Add relationship").click()
    dialog = page.get_by_role("dialog")
    expect(dialog.get_by_label("Name *")).to_be_focused()
    dialog.get_by_label("Name *").fill("eats often")
    page.keyboard.press("Enter")
    row = _row(page, "eats often")
    row.get_by_role("button", name="Edit").click()
    expect(dialog.get_by_label("Name *")).to_have_value("eats often")
    dialog.get_by_label("Name *").fill("eats rarely")
    dialog.get_by_role("button", name="Save").click()
    row = _row(page, "eats rarely")
    row.get_by_role("button", name="Delete").click()
    dialog.get_by_role("button", name="Delete").click()                      # asks first
    expect(row).to_have_count(0)
