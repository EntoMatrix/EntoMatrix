"""Import / Export → Export: its files and the states that are photographed."""
from __future__ import annotations

import re

TITLE = "Export"
_TAB, _MEDIA, _RAIL, _SAVE = "app/ui/export_tab.py", "app/ui/export_media.py", "app/ui/saved_rail.py", "app/ui/save_to.py"
FILES = (_TAB, _MEDIA, _RAIL, _SAVE, "app/services/table_export.py", "app/services/media_export.py",
         "app/services/file_names.py", "app/services/export_templates.py", "app/services/file_name_templates.py",
         "app/services/template_store.py", "app/services/save_dialog.py", "app/ui/dwc_help.py")
KEYS = ("GROUPS", "_OFFERED", "READY_MADE", "Data attributes")       # dicts whose keys are shown
ALSO = ((_TAB, "Data attributes"), (_MEDIA, "separator"), (_MEDIA, "increment"), (_MEDIA, "text"), (_MEDIA, "e.g. \0"), ("app/services/file_names.py", "space"),
        *(("app/services/media_export.py", x) for x in ("file", "place", "kind", "caption", "photographer", "licence", "source", "note")))
ONLY = {"app/ui/dwc_help.py": ("Write records into an Excel or CSV file", "Import from a CSV file, in two ways")}
SKIP = ("confidential_reasons", "privacy_steps", "_REPORT_NAME", "select", "gather", "last_folder", "_on_shown",
        "__post_init__",
        "Image", "{MEDIA FIELD} is only there with an export of media.",        # never on the page
        "No such header or file: {header}, {kind}", "No such header: {header}")
HAND = ("Short list",)
ROLES = {**dict.fromkeys(("_OWN_TEXT", "_PRIVACY_HELP", "_TAXONWORKS", "_OWN_FIELDS", "_HELP", "_HELP_MEDIA", "WHAT", "TABS"), "help"),
         **dict.fromkeys(("KINDS", "_WHOLE", "_PERSON", "SOURCES", "WITHOUT_NUMBER", "HEADERS", "SPACES"), "choice"),
         **dict.fromkeys(("_ONLY", "_TITLES", "_OFFERED", "GROUPS", "_PRIVACY", "READY_MADE", "_examples", "_LIST", "TAXONWORKS", "_mark", "_show_saved",
                          "Column.title", "sources", "not_included", "size_text", "_count"), "label"),
         "_template_name": "name of the file", "build": "name of the sheet in the file", "write": "name of the folder",
         **dict.fromkeys(("problem", "not_there", "refuse"), "message"),
         **dict.fromkeys(("_HEAD", "_BELONGS", "list_rows", "NO_NUMBER", "_plan_for_taxonworks"), "in the list of files")}


_LIST_WHEN = "In the list of files: the sheet Media, or media.csv."
WHEN = {
    "Not exported: {error}": "Message when writing fails, e.g. the disk is full.",
    "No record to export.": "Message after Export, when the last record was deleted or made confidential meanwhile.",
    "Something changed meanwhile. Look at the numbers and press Export again.":
        "Message after Export, when the records changed since the page counted them.",
    "A value in “{name}” is too long for Excel. Choose CSV instead.": "Message after Export, behind “Not exported: ”.",
    "one file of several objects": "Beside an example of a file name: one picture belongs to several collection objects.",
    "without a catalog number": "Beside an example of a file name: the collection object has no number.",
    "a field occurrence": "Beside an example of a file name.",
    "{by taxon} without a catalog number {is/are} named after the taxon.": "Below the cards, beside the number of files.",
    "{number} of several objects: TaxonWorks shows {it/them} with the first only, see {where}.":
        "Below the cards, with the file name For TaxonWorks.",
    "{number} {why}, see {where}.": "Below the cards: e.g. “3 left out: no catalog number, see the list of files.”",
    "{number of files} will be exported without the photographer’s name (a collector who is not to be named).":
        "Below the cards, when a photographer is confidential or has not agreed.",
    "{number of files} will be exported with the name of a photographer without a recorded consent to be named.": "Below the cards, with the privacy choice Exported with name.",
    "{number of files} will not be exported (confidential).": "Below the cards, when a photographer or a host is confidential, but not the record.",
    "{marked} confidential in the folder. A column to mark confidential records was added to {where}.":
        "Below the cards, when only files are confidential, e.g. for their photographer.",
    "The files are named for TaxonWorks, which is switched off in Settings. Choose a file name.": "Message after choosing such a template.",
    "Folder for the table and the files": "Title of the window of the system that asks for a folder.",
    "Copying {done} of {number of files} …": "In place of the number of files, while many are copied.",
    "{number of files} could not be copied: missing in the media folder. See {…}.": "Message after Export.",
    "the sheet “Media”": "In place of {where} in other texts, with Excel; with CSV it is media.csv.",
    "Field occurrences": "A choice under Files, when a field occurrence has pictures.",
    "Sequences": "A choice under Files, when there are DNA sequences.",
    "This is the folder of the app's own data. Choose another one.": "Message after choosing where to save.",
    "This is the folder of the program, which an update empties. Choose another one.": "Message after choosing where to save.",
    "Saved as {name} in {parent}": "Message after saving a small file, e.g. on other pages.",
    "Not saved: {error}": "Message when a small file could not be written.",
    "This folder is not there.": "Message when the app itself asks where to save.",
    "{number} still to check, not included.": "Beside the number of rows, with a permit or project chosen.",
    "{number} field occurrence{/s} not included.": "Beside the number of rows, with a permit, project or loan chosen.",
    **{t.replace("_", " "): _LIST_WHEN for t in ("place", "kind", "caption", "licence", "source", "note", "file")},
    **dict.fromkeys(("left out: no catalog number", "left out: confidential", "left out: this number stands in several collections",
                     "left out: this number cannot be a file name", "not copied: the file is missing in the media folder",
                     "TaxonWorks shows it with {number} only: add it to this one there by hand"), _LIST_WHEN + " Column note."),
    "Media": "Heading of the card, and name of the sheet with the list of files.",
    "Not enough space: {size} are needed in {parent}": "Message after Export, behind “Not exported: ”.",
    "The file is missing in the media folder.": "Message when a file is to be opened or copied.",
    "0 kB": "The size, when there is no file.",
    "This file name would be too long: {name} …": "In red beside Export, when the text in a file name is very long.",
    "Nothing to save: add at least one field first.": "Message when saving a template without a field; another one usually comes first.",
    "Import from a CSV file, in two ways, or write records into a table of your own.": "Behind the “?” on the tab Import / Export.",
    "Write records into an Excel or CSV file, with the columns, headings and order you choose. Nothing in the database is changed.":
        "Behind the “?” on Export, below the tab Import / Export.",
}


def texts():
    import extract
    return extract.texts(FILES, also=ALSO, skip=SKIP, roles=ROLES, only=ONLY, keys=KEYS, hand=HAND)


# ── the invented collection ──────────────────────────────────────────────────

def build(session, folder) -> None:
    """Beetles of Bavaria; every name of a person is invented."""
    from app.models import AnnotationTerm, CollectionObject, Repository, Taxon, TaxonDetermination
    from app.services import biological, events, loans, media, persons

    s, now = session, "2026-01-01T00:00:00"
    stamp = dict(created_at=now, updated_at=now)
    persons.get_or_create_person(s, full_name="Anna Example").consent_approved = 1
    persons.get_or_create_person(s, full_name="Carl Sample").consent_approved = 0
    borrower = persons.get_or_create_person(s, full_name="Bea Borrower").id
    for r in s.query(Repository):
        r.is_default = 0
    s.flush()
    home = Repository(collection_full_name="Example Collection", collection_code="EXC", is_default=1, **stamp)
    s.add(home)

    def species(genus, epithet, author, code):
        g = Taxon(scientific_name=genus, taxon_rank="genus", nomenclatural_code=code, **stamp)
        s.add(g)
        s.flush()
        t = Taxon(scientific_name=f"{genus} {epithet}", taxon_rank="species", nomenclatural_code=code,
                  scientific_name_authorship=author, parent_name_usage_id=g.id, **stamp)
        s.add(t)
        s.flush()
        return t
    beetle = species("Leptinotarsa", "decemlineata", "(Say, 1824)", "ICZN")
    ground = species("Carabus", "auronitens", "Fabricius, 1792", "ICZN")
    potato = species("Solanum", "tuberosum", "L.", "ICN")
    s.add(AnnotationTerm(kind="data_attribute", name="body length", allow_specimen=1))
    feeds = biological.create_relationship(s, "feeds on")

    def picture(kind, target, name):
        media.add_attachment(s, target_kind=kind, target_id=target, data=f"{kind}{target}{name}".encode() * 9000, filename=name)
    for i, (taxon, place, who) in enumerate(((ground, "Mittenwald", "Anna Example"), (beetle, "Freising", "Anna Example"),
                                             (beetle, "Freising", "Anna Example"), (ground, "Oberstdorf", "Anna Example"),
                                             (ground, "Berchtesgaden", "Carl Sample")), 1):
        event = events.create_collecting_event(s, event_date=f"2024-06-1{i}", locality=place,
                                               **persons.recorded_by_ids(s, who))
        co = CollectionObject(catalog_number=f"EXC-0000{i}", repository_id=home.id, collecting_event_id=event.id,
                              confidential=int(i == 4), **stamp)
        s.add(co)
        s.flush()
        s.add(TaxonDetermination(collection_object_id=co.id, taxon_id=taxon.id, is_current=1, **stamp))
        s.flush()
        for name in ("habitus.jpg", "side.jpg", "song.wav")[:3 if i == 1 else 1]:
            picture("collection_object", co.id, name)
        if i == 3:
            for name in ("walking.mp4", "letter.pdf", "data.zip"):
                picture("collection_object", co.id, name)
        if i == 2:
            picture("collecting_event", event.id, "field.jpg")
            link = biological.save_association_as_field_occurrence(
                s, collection_object_id=co.id, biological_relationship_id=feeds.id, taxon_id=potato.id)
            picture("biological_association", link.id, "plant.jpg")
    loan = loans.save_loan(s, None, loans.LoanInput(loans.OUT, reference_number="7", person_id=borrower))
    loans.add_specimens(s, loan.id, [2, 3])


# The Export page alone, without the header of the app. GET /do?key=value sets the state below.
SERVER = """
import os, sys, time
from pathlib import Path
from nicegui import app as ng_app, ui
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
home = Path(sys.argv[3])
from app import config
config._CONFIG_PATH = home / 'config.json'
(home / 'Documents').mkdir(exist_ok=True)
config._instance = config.AppConfig(tw_token='t', tw_base='http://127.0.0.1:9', export_folder=str(home / 'Documents'))
from app.services import media, save_dialog
media.media_dir = lambda: home / 'media'
from app.ui import dialog_keys, dwc_help, export_media, export_tab, form_section, theme_tokens
KEEP = 'ENTOMATRIX_SAVE_TO'
os.environ[KEEP] = str(home / 'exports')
factory = sessionmaker(create_engine(sys.argv[2]))
do = {'ids': '', 'slow': '0', 'broken': '', 'dialog': ''}

def ask(*args):                       # never the dialog of the system
    if os.environ.get(KEEP):
        Path(os.environ[KEEP]).mkdir(exist_ok=True)
        return Path(os.environ[KEEP]) / args[0] if '.' in args[0] else Path(os.environ[KEEP])
    if do['dialog'] == 'none':
        raise save_dialog.NoDialog('')
    if do['dialog'] == 'wait':
        time.sleep(4)
    return None
save_dialog.ask_file = save_dialog.ask_folder = ask

def through(module, name):
    real = getattr(module, name)
    def run(*args, **kwargs):
        time.sleep(float(do['slow']))
        if do['broken']:
            raise RuntimeError('database is locked')
        return real(*args, **kwargs)
    setattr(module, name, run)
through(export_tab.svc, 'select')
through(export_media.svc, 'gather')

@ng_app.get('/do')
def set_state(request: __import__('fastapi').Request):
    do.update(request.query_params)
    os.environ[KEEP] = '' if do['dialog'] else str(home / 'exports')
    return do

@ui.page('/')
def page():
    ui.add_head_html(f'<style>{theme_tokens.CSS}</style>')
    for css in (form_section.CSS, dwc_help.HEAD_HTML):
        ui.add_head_html(css)
    ids = lambda: [int(i) for i in do['ids'].split(',')] if do['ids'] else None
    handle = export_tab.build_export_tab(factory, open_explore=lambda: None, explore_specimens=ids,
                                         explore_observations=lambda: [])
    ui.timer(0.2, handle['on_shown'], once=True)

ui.run(host='127.0.0.1', port=int(sys.argv[1]), show=False, reload=False)
"""


# ── the states ───────────────────────────────────────────────────────────────

PARTS = ("table", "messages", "templates", "saving", "files", "names", "help")


def scenes(part, page, shot, do, session, folder) -> None:
    """One of ``PARTS``; each runs on a copy of its own, at the same time as the others.
    ``shot(title, area)`` takes the picture. ``do(key=value)`` sets the state of the server."""
    from app.models import AnnotationTerm, ExportTemplate

    def button(name):
        return page.get_by_role("button", name=name, exact=True).filter(visible=True)

    def fresh(**state):
        do(**{"ids": "", "slow": 0, "broken": "", "dialog": "", **state})
        page.reload()
        page.wait_for_function("window.did_handshake")
        page.get_by_text(re.compile(r"^\d+ rows?\.")).filter(visible=True).wait_for()
        page.wait_for_timeout(400)

    def files(**state):
        fresh(**state)
        page.set_viewport_size({"width": 1300, "height": 2150})
        page.get_by_text("Export media", exact=True).click()
        page.get_by_text(re.compile(r"^\d+ rows?\. \d+ files?, ")).filter(visible=True).wait_for()

    def pick(name):
        page.get_by_label("Saved file names").click()
        page.locator(".q-menu .q-item").get_by_text(name, exact=True).click()

    def menu(entry):
        button("Menu of the file name").click()
        page.get_by_text(entry, exact=True).click()

    def choose(question, answer):
        page.get_by_role("group", name=question, exact=True).or_(page.locator(f'[aria-label="{question}"]')).first \
            .get_by_role("button", name=answer, exact=True).click()

    def save_as(name):
        button("Save as a new template").click()
        page.locator(".q-dialog input").fill(name)

    if part == "table":
        fresh()
        shot("The page as it opens", "table")
        fresh(ids="1,2,3")
        shot("After filtering in Explore", "table")
        button("Permit, project or loan").click()
        page.get_by_role("combobox").first.click()
        page.wait_for_timeout(500)
        shot("Records of a loan", "table")
        fresh()
        button("Everything").first.click()
        page.get_by_text("Also the field occurrences").click()
        shot("Privacy: everything", "table")
        fresh()
        choose("Collectors without a recorded consent to be named", "Not exported")
        choose("Confidential collection objects, field occurrences and events", "Exported")
        shot("Privacy: a collector left out", "table")
        fresh()
        button("Clear").click()
        shot("No field chosen", "table")
        fresh()
        page.get_by_label("Alias of locality").fill("Place")
        page.get_by_label("Alias of country").fill("place")
        shot("Two columns with the same name", "table")
        page.get_by_label("Alias of country").fill("confidential")
        shot("A name that is taken", "table")
    elif part == "messages":
        fresh()
        page.set_viewport_size({"width": 1300, "height": 2600})
        page.locator(".ex-fav:visible", has_text="Everything").click()
        shot("All fields in the table", "table")
        page.set_viewport_size({"width": 1300, "height": 1500})
        fresh()
        page.get_by_placeholder("Find a field").fill("wing")
        shot("No field found", "table")
        fresh()
        do(slow=2)
        choose("Confidential taxa", "Exported")
        shot("While it counts", "table", wait=300)
        fresh()
        do(broken=1)
        choose("Confidential taxa", "Exported")
        shot("It could not be counted", "table")
        fresh()
        button("Export").click()
        page.get_by_text(re.compile(" saved (as|in) ")).wait_for()
        shot("Exported", "table")
        fresh()
        with session() as s, s.begin():
            s.add(AnnotationTerm(kind="data_attribute", name="wing colour", allow_specimen=1))
        fresh()
        page.locator(".xa-f:visible", has_text="wing colour").click()
        with session() as s, s.begin():
            s.query(AnnotationTerm).filter_by(name="wing colour").one().name = "elytra colour"
        button("Export").click()
        page.get_by_text("Something changed meanwhile").wait_for()
        shot("Something was changed meanwhile", "table", wait=100)
    elif part == "templates":
        fresh()
        button("Clear").click()
        button("Save as a new template").click()
        shot("Nothing to save as a template", "table")
        fresh()
        save_as("")
        page.locator(".q-dialog").get_by_role("button", name="Save").click()
        shot("A template without a name", "table")
        page.locator(".q-dialog input").fill("Short list")
        page.locator(".q-dialog").get_by_role("button", name="Save").click()
        shot("A name that exists", "table")
        page.locator(".q-dialog input").fill("For the museum")
        page.locator(".q-dialog").get_by_role("button", name="Save").click()
        shot("A template saved", "table")
        button("Leave out sex").click()
        shot("A template that was changed", "table")
        button("Save the changes").click()
        shot("The changes saved", "table")
        button("Menu of For the museum").click()
        shot("The menu of a template", "table")
        page.get_by_text("Rename", exact=True).click()
        page.locator(".q-dialog").get_by_role("button", name="Cancel").wait_for()
        shot("Renaming a template", "table")
        page.locator(".q-dialog").get_by_role("button", name="Cancel").click()
        fresh()
        button("Menu of For the museum").click()
        page.get_by_text("Set as default").click()
        page.locator(".ex-fav-star:visible").wait_for()
        page.wait_for_timeout(600)
        button("Menu of For the museum").click()
        page.get_by_text("Unset default").wait_for()
        shot("The template it opens with", "table")
        fresh()
        with session() as s, s.begin():
            s.query(ExportTemplate).delete()
        page.locator(".ex-fav:visible", has_text="For the museum").click()
        shot("A template that is gone", "table")
    elif part == "saving":
        fresh(dialog="wait")
        button("Export").click()
        page.get_by_text("Choose here instead").wait_for()
        shot("While the system asks where to save", "table")
        fresh(dialog="cancel")
        button("Export").click()
        shot("Saving cancelled", "table")
        fresh(dialog="none")
        button("Export").click()
        shot("The app asks itself where to save", "table")
        name = page.locator(".q-dialog").get_by_label("File name")
        name.fill("a/b")
        page.locator(".q-dialog").get_by_role("button", name="Save", exact=True).click()
        shot("Not a file name", "table")
        (folder / "Documents" / "list.xlsx").write_bytes(b"x")
        name.fill("list.xlsx")
        page.locator(".q-dialog").get_by_role("button", name="Save", exact=True).click()
        shot("The file exists", "table")
    elif part == "files":
        files()
        shot("With media", "files")
        for kind in ("Associated organisms (1)", "Collecting events (1)"):
            page.get_by_text(kind).click()
        shot("Files of every kind", "files")
        page.get_by_label("Saved file names").click()
        shot("The saved file names", "files")
        page.keyboard.press("Escape")
        for name in ("separator", "separator if needed", "and … more", "increment", "if collection object",
                     "if associated organism", "if collecting event", "if field occurrence"):
            page.locator(".xa-f:visible").get_by_text(name, exact=True).click()
            page.wait_for_timeout(250)
        shot("All sorts of cells", "files")
        files()
        button("Clear").last.click()
        shot("No field in the file name", "files")
        page.locator(".xm-name .xa-f:visible").get_by_text("catalogNumber", exact=True).click()
        page.locator(".xa-f:visible").get_by_text("if collecting event", exact=True).click()
        shot("A text is missing", "files")
        page.get_by_label("Text of if collecting event").fill("a/b")
        shot("A forbidden character", "files")
        files()
        pick("For TaxonWorks")
        shot("Files for TaxonWorks", "files")
        menu("Save this file name")
        shot("Nothing to save for TaxonWorks", "files")
        files()
        button("Everything").first.click()
        shot("Files, privacy: everything", "files")
        files()
        choose("Collectors without a recorded consent to be named", "Not exported")
        shot("Files, privacy: a collector left out", "files")
        files(ids="1,2,3")
        page.get_by_text("Collection objects (", exact=False).last.click()
        shot("No file chosen", "files")
        fresh(ids="99")
        page.get_by_text("Export media", exact=True).click()
        shot("No files", "files")
        files()
        do(broken=1)
        choose("Confidential taxa", "Exported")
        shot("Files could not be counted", "files")
    elif part == "names":
        files()
        button("Export").click()
        page.get_by_text(re.compile(" saved (as|in) ")).wait_for()
        shot("Files exported", "files")
        files()
        button("CSV").click()
        shot("Media with a CSV", "files")
        files()
        menu("Save this file name")
        page.locator(".q-dialog input").fill("With place")
        shot("Saving a file name", "files")
        page.locator(".q-dialog").get_by_role("button", name="Save").click()
        shot("The file name saved", "files", wait=300)
        page.locator(".xm-name .xa-f:visible").get_by_text("locality", exact=True).click()
        page.wait_for_timeout(300)
        button("Menu of the file name").click()
        shot("The menu of a file name", "files")
        page.get_by_text("Rename", exact=True).click()
        shot("Renaming a file name", "files")
        page.locator(".q-dialog").get_by_role("button", name="Cancel").click()
        menu("Set as default")
        page.wait_for_timeout(300)
        button("Menu of the file name").click()
        page.get_by_text("Unset default").hover()
        shot("The default for file names", "files")
    elif part == "help":
        fresh()
        shot.help("table")
        files()
        page.locator(".xa-f:visible").get_by_text("separator", exact=True).click()
        shot.help("files")
        pick("For TaxonWorks")
        shot.help("files", only="For TaxonWorks")


AREAS = {"table": {_TAB, "app/services/table_export.py", "app/services/export_templates.py"},
         "files": {_MEDIA, "app/services/media_export.py", "app/services/file_names.py", "app/services/file_name_templates.py"}}
