"""Import / Export → Export in the browser: the header of the table as the editor, templates, the file."""
import csv
import re
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest
from alembic.command import upgrade
from alembic.config import Config
from playwright.sync_api import expect, sync_playwright
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.models import AnnotationTerm, CollectionObject, ExportTemplate, Person, Repository, Taxon, TaxonDetermination
from app.services import events, loans, media, persons

REPO = Path(__file__).parents[1]
_SERVER = """
import sys
import time
from pathlib import Path
from nicegui import ui, app as ng_app
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from app import config
config._CONFIG_PATH = Path(sys.argv[3]).parent / 'config.json'
config._instance = config.AppConfig(tw_token='t', tw_base='http://127.0.0.1:9')
from app.services import media
media.media_dir = lambda: Path(sys.argv[3]).parent / 'media'
from app.ui import dialog_keys, dwc_help, export_tab, form_section, theme_tokens
__import__('os').environ['ENTOMATRIX_SAVE_TO'] = str(sys.argv[3])
factory = sessionmaker(create_engine(sys.argv[2]))
found = {'ids': None, 'slow': 0, 'broken': False}
select = export_tab.svc.select
def slowly(*args, **kwargs):
    time.sleep(found['slow'])
    if found['broken']:
        raise RuntimeError('database is locked')
    return select(*args, **kwargs)
export_tab.svc.select = slowly

@ui.page('/')
def page():
    ui.add_head_html(f'<style>{theme_tokens.CSS}</style>')
    for css in (form_section.CSS, dwc_help.HEAD_HTML):
        ui.add_head_html(css)
    handle = export_tab.build_export_tab(factory, open_explore=lambda: None,
        explore_specimens=lambda: found['ids'], explore_observations=lambda: [])
    def show(ids):
        found['ids'] = ids
        return handle['on_shown']()
    ui.button('Show all', on_click=lambda: show(None))
    ui.button('Show one', on_click=lambda: show([1]))
    def take(key):
        handle['take'](key)
        return handle['on_shown']()
    ui.button('From the loan', on_click=lambda: take('loan:1'))
    ui.button('Again', on_click=lambda: handle['on_shown']())
    ui.button('Slow', on_click=lambda: found.update(slow=1.5))
    ui.button('Broken', on_click=lambda: found.update(broken=True))
    ui.button('Well again', on_click=lambda: found.update(slow=0, broken=False))

ui.run(host='127.0.0.1', port=int(sys.argv[1]), show=False, reload=False)
"""


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("export")
    db_url = f"sqlite:///{tmp / 'test.db'}"
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", db_url)
    upgrade(cfg, "head")
    engine = create_engine(db_url)
    real_store, media.media_dir = media.media_dir, lambda: tmp / "media"
    now = "2026-01-01T00:00:00"
    with Session(engine) as s, s.begin():
        persons.get_or_create_person(s, full_name="Ann Example").consent_approved = 1
        taxon = Taxon(scientific_name="Otiorhynchus", taxon_rank="genus", nomenclatural_code="ICZN",
                      created_at=now, updated_at=now)
        for r in s.query(Repository):
            r.is_default = 0
        s.flush()
        home = Repository(collection_full_name="Example Collection", collection_code="EXC", is_default=1,
                          created_at=now, updated_at=now)
        s.add_all([taxon, home])
        s.flush()
        for i in (1, 2, 3):
            event = events.create_collecting_event(s, event_date=f"2024-05-1{i}", locality="Mittenwald",
                                                   **persons.recorded_by_ids(s, "Ann Example"))
            co = CollectionObject(catalog_number=f"EXC-{i}", repository_id=home.id, collecting_event_id=event.id,
                                  confidential=int(i == 3), created_at=now, updated_at=now)
            s.add(co)
            s.flush()
            s.add(TaxonDetermination(collection_object_id=co.id, taxon_id=taxon.id, is_current=1,
                                     created_at=now, updated_at=now))
            for n in range(3 - i if i < 3 else 1):
                name = "x.wav" if (i, n) == (1, 1) else "x.jpg"
                media.add_attachment(s, target_kind="collection_object", target_id=co.id, data=f"{i}{n}".encode(),
                                     filename=name)
            if i == 2:
                media.add_attachment(s, target_kind="collecting_event", target_id=event.id, data=b"place", filename="p.jpg")
        loan = loans.save_loan(s, None, loans.LoanInput(loans.OUT, reference_number="7", person_id=persons.get_or_create_person(
            s, full_name="Bea Borrower").id))
        assert loan.id == 1 and loans.add_specimens(s, loan.id, [2, 3])[0] == 2
    media.media_dir = real_store
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    log_path, out = tmp / "server.log", tmp / "exports"
    with log_path.open("w") as log:
        proc = subprocess.Popen([sys.executable, "-c", _SERVER, str(port), db_url, str(out)], cwd=REPO,
                                stdout=log, stderr=subprocess.STDOUT)
        try:
            deadline = time.monotonic() + 120
            while True:
                with socket.socket() as sock:
                    if sock.connect_ex(("127.0.0.1", port)) == 0:
                        break
                if proc.poll() is not None or time.monotonic() > deadline:
                    pytest.fail("server did not start:\n" + log_path.read_text())
                time.sleep(0.1)
            yield f"http://127.0.0.1:{port}/", engine, out
            assert "Traceback" not in log_path.read_text(), log_path.read_text()[-3000:]
        finally:
            proc.terminate()
            proc.wait(timeout=10)


@pytest.fixture
def page(server):
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chromium")
        page = browser.new_page(viewport={"width": 1300, "height": 1000})
        page.set_default_timeout(8000)
        page.goto(server[0])
        page.wait_for_function("window.did_handshake")
        yield page
        browser.close()


def _button(page, name):
    return page.get_by_role("button", name=name, exact=True)


def _columns(page):
    return page.locator(".xt[data-row=table] .xt-c")


def _names(page, *expected):
    expect(page.locator(".xt[data-row=table] .xt-f > div:first-child")).to_have_text(list(expected))


def _files(out):
    return sorted(p.name for p in out.glob("*")) if out.exists() else []


def _wait_for_file(page, out, n):
    for _ in range(80):
        if len(_files(out)) >= n:
            return max(out.glob("*"), key=lambda p: p.stat().st_mtime_ns)
        page.wait_for_timeout(100)
    raise AssertionError(f"only {_files(out)}")


def test_from_the_first_field_to_the_file(page, server):
    _, engine, out = server
    _button(page, "Show all").click()
    expect(_columns(page)).to_have_count(9)                                    # "Short list" at first
    expect(page.get_by_role("button", name="Filtered in Explore")).to_be_disabled()
    expect(page.get_by_text("2 rows. 1 record will not be exported (confidential).")).to_be_visible()

    _button(page, "Clear").click()
    expect(_button(page, "Export")).to_be_disabled()
    expect(page.get_by_text("Add at least one field.")).to_be_visible()
    for name in ("catalogNumber", "locality", "scientificName"):
        page.locator(".xa-f:visible").get_by_text(name, exact=True).click()
        expect(page.locator(".xt[data-row=table] .xt-f").get_by_text(name, exact=True)).to_be_visible()
    expect(_columns(page).first).to_contain_text("EXC-1")                      # the example
    expect(page.locator(".xa-f:visible").get_by_text("locality", exact=True)).to_have_count(0)

    alias = page.get_by_label("Alias of locality")
    alias.fill("Fundort")
    page.get_by_label("Alias of scientificName").fill("fundort")
    expect(page.get_by_text("Two columns are called “fundort”.")).to_be_visible()
    expect(page.locator(".xt-twice")).to_have_count(2)
    expect(_button(page, "Export")).to_be_disabled()
    page.get_by_label("Alias of scientificName").fill("Art")
    expect(_button(page, "Export")).to_be_enabled()

    alias.press("Alt+ArrowLeft")                                               # moved by the keys …
    _names(page, "locality", "catalogNumber", "scientificName")
    expect(page.get_by_label("Alias of locality")).to_be_focused()
    expect(page.get_by_label("Alias of locality")).to_have_value("Fundort")
    names = page.locator(".xt[data-row=table] .xt-f > div:first-child")
    names.nth(2).drag_to(_columns(page).nth(0), target_position={"x": 5, "y": 12})        # … and the mouse
    _names(page, "scientificName", "locality", "catalogNumber")

    _button(page, "Field name and alias").click()
    _button(page, "CSV").click()
    _button(page, "Export").click()
    path = _wait_for_file(page, out, 1)
    assert path.name.startswith("Export ") and path.suffix == ".csv"
    with path.open(encoding="utf-8-sig", newline="") as f:
        assert list(csv.reader(f)) == [["scientificName", "locality", "catalogNumber"], ["Art", "Fundort", ""],
                                       ["Otiorhynchus", "Mittenwald", "EXC-1"], ["Otiorhynchus", "Mittenwald", "EXC-2"]]


def test_a_template_is_saved_changed_and_opened_again(page, server):
    _button(page, "Show all").click()
    expect(_columns(page)).to_have_count(9)
    page.get_by_label("Alias of catalogNumber").fill("Nr.")
    _button(page, "Save as a new template").click()
    page.locator(".q-dialog").get_by_label("Name").fill("Museum & \\x")
    page.locator(".q-dialog").get_by_role("button", name="Save").click()
    entry = page.locator(".ex-fav--on:visible")
    expect(entry).to_contain_text("Museum")
    expect(_button(page, "Save the changes")).to_have_count(0)

    _button(page, "Leave out sex").click()
    expect(entry).to_contain_text("Museum & \\x · changed")
    _button(page, "Save the changes").click()
    expect(entry).not_to_contain_text("changed")
    page.locator(".ex-fav:visible", has_text="Everything").click()
    expect(page.get_by_text("All fields are in the table.")).to_be_visible()
    page.locator(".ex-fav", has_text="Museum").click()
    expect(_columns(page)).to_have_count(8)
    expect(page.get_by_label("Alias of catalogNumber")).to_have_value("Nr.")

    _button(page, "Menu of Museum & \\x").click()
    page.get_by_text("Set as default").click()
    expect(page.locator(".ex-fav-star")).to_have_count(1)
    page.reload()
    page.wait_for_function("window.did_handshake")
    _button(page, "Show all").click()
    expect(page.locator(".ex-fav--on:visible")).to_contain_text("Museum")              # the default opens
    expect(_columns(page)).to_have_count(8)
    _button(page, "Menu of Museum & \\x").click()
    page.get_by_text("Delete").click()
    expect(page.locator(".ex-fav--on:visible")).to_have_count(0)


def test_a_template_gets_another_name(page, server):
    """The window belongs to the page: in the menu, it would only be there while that is open."""
    _button(page, "Show all").click()
    expect(_columns(page)).to_have_count(9)
    _save_as(page, "Old name")
    _button(page, "Menu of Old name").click()
    page.get_by_text("Rename", exact=True).click()
    page.locator(".q-dialog").get_by_label("Name").fill("New name")
    page.locator(".q-dialog").get_by_role("button", name="Save").click()
    expect(page.locator(".ex-fav--on:visible")).to_have_text(re.compile("New name"))
    expect(page.locator(".q-dialog")).to_have_count(0)
    _button(page, "Menu of New name").click()
    page.get_by_text("Delete").click()
    expect(_button(page, "Menu of New name")).to_have_count(0)


def _save_as(page, name):
    _button(page, "Save as a new template").click()
    page.locator(".q-dialog").get_by_label("Name").fill(name)
    page.locator(".q-dialog").get_by_role("button", name="Save").click()
    expect(page.locator(".ex-fav--on:visible")).to_contain_text(name)
    expect(page.locator(".q-dialog")).to_have_count(0)


def test_confidential_only_when_switched_off_and_on_again_next_time(page, server):
    _, engine, out = server
    _button(page, "Show all").click()
    said = page.get_by_text("1 confidential in the file. A column to mark confidential records was added to the file.")
    _choose(page, "Confidential collection objects, field occurrences and events", "Exported")
    expect(said).to_be_visible()
    expect(page.get_by_text("3 rows.")).to_be_visible()
    _button(page, "As in Settings").click()
    expect(page.get_by_text("2 rows. 1 record will not be exported (confidential).")).to_be_visible()
    _button(page, "Everything").click()                                        # for one's own use
    expect(said).to_be_visible()
    expect(page.locator('[aria-label="Confidential collectors"] [aria-pressed=true]')).to_have_text("Exported with name")
    _button(page, "Show one").click()                                          # come back later
    expect(said).to_have_count(0)
    expect(page.get_by_text("1 row.")).to_be_visible()                         # and what Explore filtered

    # Another one is confidential since the page was opened: said before anything is written.
    for file in out.glob("*"):
        file.unlink()
    with Session(engine) as s, s.begin():
        s.query(Person).filter_by(full_name="Ann Example").one().consent_approved = 0
    try:
        _button(page, "Export").click()
        expect(page.get_by_text("Something changed meanwhile.")).to_be_visible()
        expect(page.get_by_text("1 record will be exported without the collectors’ names")).to_be_visible()
        assert _files(out) == []
        _button(page, "Export").click()
        path = _wait_for_file(page, out, 1)
        assert path.name.startswith("Short list ") and path.suffix == ".xlsx"
    finally:
        with Session(engine) as s, s.begin():
            s.query(Person).filter_by(full_name="Ann Example").one().consent_approved = 1


def test_an_attribute_deleted_meanwhile_is_not_exported(page, server):
    _, engine, out = server
    with Session(engine) as s, s.begin():
        s.add(AnnotationTerm(kind="data_attribute", name="C:\\users", allow_specimen=1))
    _button(page, "Show all").click()
    expect(_columns(page)).to_have_count(9)
    expect(_button(page, "Export")).to_be_enabled()
    page.locator(".xa-f:visible", has_text="attribute: C:").click()
    expect(page.get_by_label("Alias of attribute: C:\\users")).to_be_visible()
    before = _files(out)
    with Session(engine) as s, s.begin():
        s.query(AnnotationTerm).filter_by(name="C:\\users").one().name = "colour"  # the id stays, as with a new term
    _button(page, "Export").click()
    expect(page.get_by_text("No longer there and left out: attribute: C:\\users")).to_be_visible()
    expect(_columns(page)).to_have_count(9)
    assert _files(out) == before


def test_working_while_it_counts(page, server):
    _, engine, out = server
    _button(page, "Show all").click()
    expect(page.get_by_text("2 rows.")).to_be_visible()
    _button(page, "Slow").click()
    try:
        with Session(engine) as s, s.begin():          # one more to offer: still no reason to draw the table anew
            s.add(AnnotationTerm(kind="data_attribute", name="elytra", allow_specimen=1))
        _choose(page, "Confidential taxa", "Exported")
        expect(page.get_by_text("Counting …")).to_be_visible()
        expect(_button(page, "Export")).to_be_disabled()
        page.get_by_label("Alias of locality").press_sequentially("Fundort im Feld", delay=150)    # longer than the count
        expect(page.get_by_label("Alias of locality")).to_have_value("Fundort im Feld")
        expect(page.get_by_label("Alias of locality")).to_be_focused()
        expect(_button(page, "Export")).to_be_enabled()
        expect(page.locator(".xa-f:visible", has_text="attribute: elytra")).to_be_visible()

        for file in out.glob("*"):
            file.unlink()
        # a count started while it writes does not stop it
        _button(page, "Export").click()
        expect(_button(page, "Export")).to_be_disabled()
        _choose(page, "Confidential taxa", "Not exported")
        _wait_for_file(page, out, 1)
        expect(page.get_by_text("Something changed meanwhile.")).to_have_count(0)

        expect(page.get_by_text("Counting …")).to_have_count(0)     # or that count is the one that fails
        _button(page, "Broken").click()
        _choose(page, "Confidential taxa", "Exported")
        expect(page.get_by_text("could not be counted: database is locked")).to_be_visible()
        _button(page, "Well again").click()
        _button(page, "Count again").click()
        expect(page.get_by_text("2 rows.")).to_be_visible()
        expect(_button(page, "Count again")).to_have_count(0)
    finally:
        _button(page, "Well again").click()


def _with_media(page, on=True):
    page.get_by_text("Export media", exact=True).click()
    expect(page.get_by_text(re.compile(r"^\d+ rows?\. \d+ files?, "))).to_have_count(int(on))


def _new_folder(page, out, before):
    expect(page.get_by_text(re.compile("rows? and .* files? saved in"))).to_be_visible()
    [folder] = [p for p in out.iterdir() if p.name not in before]
    assert folder.is_dir()
    return folder


def _pick(page, name):
    page.get_by_label("Saved file names").click()
    page.locator(".q-menu .q-item").get_by_text(name, exact=True).click()
    expect(page.locator(".q-menu")).to_have_count(0)


def _sheet(folder, title):
    from openpyxl import load_workbook
    [path] = folder.glob("*.xlsx")
    rows = list(load_workbook(path)[title].values)
    return [dict(zip(rows[0], r)) for r in rows[1:]]


def test_the_table_with_its_media(page, server):
    out = server[2]
    _button(page, "Show all").click()
    expect(_columns(page)).to_have_count(9)
    files_of = page.get_by_role("group", name="Files of")
    expect(files_of).to_be_hidden()
    _with_media(page)
    expect(files_of).to_be_visible()
    expect(_columns(page)).to_have_count(10)
    expect(_columns(page).last).to_contain_text("associatedMedia")
    expect(_columns(page).last).to_contain_text("EXC-1_1.jpg | EXC-1_2.wav")
    expect(page.get_by_text("2 rows. 3 files, 1 kB. 1 record will not be exported (confidential).")).to_be_visible()    # said once
    names = page.locator(".xm-ex b")
    expect(names).to_have_text(["EXC-2.jpg", "EXC-1_1.jpg, EXC-1_2.wav"])
    _pick(page, "Taxon name and catalog number")
    page.locator("[aria-label='Instead of spaces']").get_by_role("button", name="-", exact=True).click()
    expect(names.first).to_have_text("Otiorhynchus_EXC-2.jpg")
    expect(_columns(page).last).to_contain_text("Otiorhynchus_EXC-1_1.jpg")
    page.get_by_text("Collecting events (1)").click()
    expect(page.get_by_text("2 rows. 4 files, ")).to_be_visible()
    page.get_by_text("Sounds (1)").click()
    expect(names).to_have_text(["Otiorhynchus_EXC-1.jpg", "EXC-2_event.jpg"])

    # the column keeps its alias and its place, also while it is away
    alias = page.get_by_label("Alias of associatedMedia")
    alias.fill("Bilder")
    alias.press("Alt+ArrowLeft")
    expect(_columns(page).nth(8)).to_contain_text("associatedMedia")
    _with_media(page, False)
    expect(_columns(page)).to_have_count(9)
    expect(page.locator(".xa-f:visible").get_by_text("associatedMedia", exact=True)).to_have_count(0)
    _with_media(page)
    expect(_columns(page).nth(8)).to_contain_text("associatedMedia")
    expect(alias).to_have_value("Bilder")

    before = _files(out)
    _button(page, "Export").click()
    folder = _new_folder(page, out, before)
    assert folder.name.startswith("Short list ")
    assert _files(folder)[:3] == ["EXC-2_event.jpg", "Otiorhynchus_EXC-1.jpg", "Otiorhynchus_EXC-2.jpg"]
    assert len(_files(folder)) == 4 and _files(folder)[3].startswith("Short list ")
    assert [r["Bilder"] for r in _sheet(folder, "Table")] == ["Otiorhynchus_EXC-1.jpg", "Otiorhynchus_EXC-2.jpg | EXC-2_event.jpg"]
    assert {r["file"]: r["belongs to"] for r in _sheet(folder, "Media")}["EXC-2_event.jpg"] == "collecting event"

    _button(page, "Leave out associatedMedia").click()                          # the files are exported all the same
    expect(page.locator(".xa-f:visible").get_by_text("associatedMedia", exact=True)).to_be_visible()
    _button(page, "CSV").click()
    expect(page.get_by_text("media.csv, which has one row for each file")).to_be_visible()
    before = _files(out)
    _button(page, "Export").click()
    for _ in range(80):
        if len(_files(out)) > len(before) and len(new := _files(next(p for p in out.iterdir() if p.name not in before))) == 5:
            break
        page.wait_for_timeout(100)
    assert "media.csv" in new and sum(n.endswith(".csv") for n in new) == 2


def test_no_file_to_export_stops_it(page, server):
    _button(page, "Show all").click()
    _with_media(page)
    page.get_by_text("Collection objects (3)").click()
    expect(page.get_by_text("No file to export: choose others, or untick “Export media”.")).to_be_visible()
    expect(_button(page, "Export")).to_be_disabled()
    page.get_by_text("Export media", exact=True).click()
    expect(_button(page, "Export")).to_be_enabled()


def test_a_template_with_media(page, server):
    _, engine, _ = server
    _button(page, "Show all").click()
    _with_media(page)
    page.get_by_text("Collecting events (1)").click()
    _pick(page, "Taxon name")
    _save_as(page, "With pictures")
    entry = page.locator(".ex-fav--on:visible")
    expect(entry).not_to_contain_text("changed")
    page.get_by_text("Sounds (1)").click()
    expect(entry).to_contain_text("With pictures · changed")
    _button(page, "Save the changes").click()
    expect(entry).not_to_contain_text("changed")
    _pick(page, "For TaxonWorks")                                              # counts anew, and is a change as well
    expect(entry).to_contain_text("With pictures · changed")
    _pick(page, "Taxon name")
    expect(entry).not_to_contain_text("changed")
    # one saved before there were media in it, and a ready-made one, leave them as they are
    with Session(engine) as s, s.begin():
        s.add(ExportTemplate(name="Old", payload='{"header": "alias", "columns": [{"field": "catalogNumber", "alias": ""}]}',
                             sort_order=9, created_at="x", updated_at="x"))
    page.locator(".ex-fav:visible", has_text="Short list").click()
    expect(entry).to_have_text(re.compile("Short list$"))
    expect(_columns(page)).to_have_count(10)
    page.locator(".ex-fav:visible", has_text="Old").click()
    expect(_columns(page)).to_have_count(2)
    expect(entry).not_to_contain_text("changed")
    _with_media(page, False)
    expect(entry).to_contain_text("Old · changed")
    page.locator(".ex-fav:visible", has_text="With pictures").click()           # brings them back
    expect(page.locator(".xm-ex b")).to_have_text(["Otiorhynchus_1.jpg", re.compile("event.jpg")])
    expect(_columns(page)).to_have_count(10)
    _button(page, "Menu of With pictures").click()
    page.get_by_text("Set as default").click()
    page.reload()
    page.wait_for_function("window.did_handshake")
    _button(page, "Show all").click()                                           # the page opens with them
    expect(page.get_by_text("2 rows. 3 files, ")).to_be_visible()
    for name in ("With pictures", "Old"):
        _button(page, f"Menu of {name}").click()
        page.get_by_text("Delete").click()
        expect(_button(page, f"Menu of {name}")).to_have_count(0)


def test_a_file_name_put_together(page, server):
    """The example of #200: habitat pictures of the event named after its collection objects."""
    _button(page, "Show all").click()
    _with_media(page)
    page.get_by_text("Collecting events (1)").click()
    _button(page, "Clear").last.click()
    expect(page.get_by_text("Add at least one field to the file name.")).to_be_visible()
    expect(_button(page, "Export")).to_be_disabled()
    pill = lambda name: page.locator(".xm-name .xa-f:visible").get_by_text(name, exact=True)  # noqa: E731
    cells = page.locator(".xt[data-row=name] .xt-c")
    for n, name in enumerate(("increment", "catalogNumber", "separator if needed", "if collecting event"), 1):
        pill(name).click()
        expect(cells).to_have_count(n)
    expect(page.get_by_text("A text is missing in the file name.")).to_be_visible()
    text = page.get_by_label("Text of if collecting event")
    text.press_sequentially("Hab/itat", delay=60)
    expect(page.get_by_text("“/” cannot stand in a file name.")).to_be_visible()
    text.fill("Habitat")
    cells.nth(0).locator(".xt-f > div").first.drag_to(cells.nth(3), target_position={"x": 85, "y": 12})
    expect(cells.nth(3)).to_contain_text("increment")
    names = page.locator(".xm-ex b")
    expect(names).to_have_text(["EXC-2.jpg", "EXC-1_1.jpg, EXC-1_2.wav", "EXC-2_Habitat.jpg"])
    expect(cells.nth(0).locator(".xt-e")).to_have_text(re.compile("e.g. EXC-"))
    page.locator(".xa-f:visible", has_text="relationship").click()                                             # no file of a host
    expect(cells.nth(4).locator(".xt-e")).to_have_text("empty here")
    for n in range(4):                                                         # nothing left: what stands in for it
        cells.get_by_role("button", name=re.compile("^Leave out ")).first.click()
        expect(cells).to_have_count(4 - n)
    expect(cells.nth(0).locator(".xt-e")).to_have_text(re.compile("e.g. "))
    for n, name in enumerate(("catalogNumber", "separator if needed", "if collecting event", "increment"), 2):
        pill(name).click()
        expect(cells).to_have_count(n)
    page.get_by_label("Text of if collecting event").fill("Habitat")
    _button(page, "Leave out relationship").click()
    expect(cells).to_have_count(4)
    page.get_by_label("Text of separator if needed").press("Alt+ArrowLeft")
    expect(cells.nth(0)).to_contain_text("separator if needed")
    expect(page.get_by_label("Text of separator if needed")).to_be_focused()
    page.keyboard.press("Alt+ArrowRight")
    expect(cells.nth(0)).to_contain_text("catalogNumber")

    menu = _button(page, "Menu of the file name")
    menu.click()
    page.get_by_text("Save this file name").click()
    page.locator(".q-dialog").get_by_label("Name").fill("With habitat")
    page.locator(".q-dialog").get_by_role("button", name="Save").click()
    saved = page.locator(".xm-name .q-select")
    expect(saved).to_contain_text("With habitat")
    menu.click()
    page.get_by_text("Rename", exact=True).click()
    page.locator(".q-dialog").get_by_label("Name").fill("Habitat too")
    page.locator(".q-dialog").get_by_role("button", name="Save").click()
    expect(saved).to_contain_text("Habitat too")
    menu.click()
    page.get_by_text("Set as default").click()
    _pick(page, "Taxon name")
    page.reload()
    page.wait_for_function("window.did_handshake")
    _button(page, "Show all").click()
    _with_media(page)
    expect(cells).to_have_count(4)                                             # the default opens
    expect(saved).to_contain_text("Habitat too")
    page.get_by_label("Text of if collecting event").fill("Place")
    expect(saved).to_contain_text("Habitat too · changed")
    menu.click()
    page.get_by_text("Save the changes").click()
    expect(saved).not_to_contain_text("changed")
    menu.click()
    page.get_by_text("Delete").click()
    expect(saved).not_to_contain_text("Habitat too")
    expect(cells).to_have_count(4)                                             # the name itself stays


def test_pictures_for_taxonworks(page, server):
    out = server[2]
    _button(page, "Show all").click()
    expect(page.get_by_text("2 rows.")).to_be_visible()
    _button(page, "Everything").click()                                         # not for TaxonWorks, whatever was chosen
    expect(page.get_by_text("3 rows.")).to_be_visible()
    _with_media(page)
    _pick(page, "For TaxonWorks")
    expect(page.get_by_text("As in Settings, because the files are named for TaxonWorks.")).to_be_visible()
    expect(page.get_by_text("2 rows. 2 files, ")).to_be_visible()
    records = page.locator('[aria-label="Confidential collection objects, field occurrences and events"]')
    expect(records.locator("[aria-pressed=true]")).to_have_text("Not exported")
    expect(records.get_by_role("button", name="Exported", exact=True)).to_be_disabled()
    expect(_button(page, "Everything")).to_be_disabled()
    names = page.locator(".xm-ex b")
    expect(names).to_have_text(["EXC-1.jpg"])                                   # the sound is no picture
    expect(page.locator(".xt[data-row=name]")).to_be_hidden()
    expect(page.get_by_text("Collecting events (1)")).to_be_hidden()
    before = _files(out)
    _button(page, "Export").click()
    folder = _new_folder(page, out, before)
    assert _files(folder)[:2] == ["EXC-1.jpg", "EXC-2.jpg"] and len(_files(folder)) == 3
    assert [r["catalogNumber"] for r in _sheet(folder, "Table")] == ["EXC-1", "EXC-2"]
    _pick(page, "Catalog number")
    expect(page.locator(".xt[data-row=name]")).to_be_visible()
    expect(_button(page, "Everything")).to_be_enabled()
    expect(records.locator("[aria-pressed=true]")).to_have_text("Not exported")


def _choose(page, what, answer):
    page.locator(f'[aria-label="{what}"]').get_by_role("button", name=answer, exact=True).click()


def test_the_records_of_a_loan(page, server):
    out, before = server[2], len(_files(server[2]))
    _button(page, "Show all").click()
    expect(page.get_by_text("2 rows. 1 record will not be exported (confidential).")).to_be_visible()
    source = page.get_by_label("Permit, project or loan")
    expect(source).to_be_hidden()
    _button(page, "Permit, project or loan").click()                           # chosen here …
    expect(page.get_by_text("0 rows.")).to_be_visible()
    source.click()
    page.locator(".q-menu .q-item").filter(has_text="Loan: Bea Borrower, 7").click()
    expect(page.get_by_text("1 row. 1 record will not be exported (confidential).")).to_be_visible()
    _button(page, "CSV").click()
    _button(page, "Export").click()
    path = _wait_for_file(page, out, before + 1)
    assert path.name.startswith("Bea Borrower, 7")
    with path.open(encoding="utf-8-sig", newline="") as f:
        assert [r[0] for r in csv.reader(f)][1:] == ["EXC-2"]
    _button(page, "All collection objects").click()
    expect(page.get_by_text("2 rows. 1 record will not be exported (confidential).")).to_be_visible()
    _button(page, "From the loan").click()                                     # … or on its page
    expect(source).to_have_value("Loan: Bea Borrower, 7")
    expect(page.get_by_text("1 row. 1 record will not be exported (confidential).")).to_be_visible()
    _button(page, "Again").click()                                             # stays
    expect(source).to_have_value("Loan: Bea Borrower, 7")
    _with_media(page)
    expect(page.get_by_text("1 row. 1 file, ")).to_be_visible()


def test_all_stays_chosen(page, server):
    of = page.get_by_role("button", name="All collection objects")
    _button(page, "Show one").click()
    expect(page.get_by_text("1 row.")).to_be_visible()
    of.click()
    expect(page.get_by_text("2 rows.")).to_be_visible()
    _button(page, "Again").click()
    expect(of).to_have_attribute("aria-pressed", "true")
    _button(page, "Open Explore").click()                                      # to filter there
    _button(page, "Again").click()
    expect(page.get_by_text("1 row.")).to_be_visible()
