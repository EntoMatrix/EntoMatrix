"""The specimen and event sheets of Records: every stored field is there, each fact with its
owner, and media and links can be added right on the page."""
import base64
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest
from alembic.command import upgrade
from alembic.config import Config
from sqlalchemy import Float, Integer, create_engine
from sqlalchemy.orm import Session

from app.models import (PrintQueue, BiologicalAssociation, CollectingEvent, CollectionObject, ExternalIdentifier,
                        FieldOccurrence, LabelCode, LifeStageRecord, Media, MediaAttachment, Repository, Taxon,
                        TaxonDetermination)
from app.services import annotations as ann
from app.services import biological, external_ids, life_stage, persons, print_queue, printed_labels

pytest.importorskip("playwright.sync_api")
from playwright.sync_api import expect, sync_playwright  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
NOW = "2026-01-01T00:00:00"
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")

_SERVER = """
import sys
from pathlib import Path
from nicegui import app as ng_app, ui
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from app import config
tmp = Path(sys.argv[3])
config._CONFIG_PATH = tmp / 'config.json'
from app.services import media as media_svc
media_svc.media_dir = lambda: tmp / 'media'
from app.ui import record_sheet, specimen_map, theme_tokens
ng_app.add_static_files('/static', 'app/static')
(tmp / 'media').mkdir(exist_ok=True)
ng_app.add_media_files('/media', tmp / 'media')      # or a picture vanishes with a 404
sf = sessionmaker(create_engine(sys.argv[2]))

@ui.page('/{kind}/{record}')
def page(kind: str, record: int):
    ui.add_head_html(f'<style>{theme_tokens.CSS}</style>')
    ui.add_head_html(specimen_map.HEAD_HTML)
    box = ui.column().classes('w-full')
    def load():
        box.clear()
        with box:
            if kind == 'specimen':
                record_sheet.build_specimen_sheet(sf, record, on_edit=lambda: None, on_changed=load, on_delete=lambda: None,
                                                  on_open_event=lambda i: ui.notify(f'event {i}'))
            else:
                record_sheet.build_event_sheet(sf, record, on_edit=lambda: None, on_changed=load, on_delete=lambda: None,
                                               on_open_specimen=lambda i: ui.notify(f'specimen {i}'))
    load()
ui.run(host='127.0.0.1', port=int(sys.argv[1]), show=False, reload=False)
"""

# Columns that say nothing to the reader, or that another test or the page's own logic covers.
_NOT_SHOWN = {
    "id", "created_at", "updated_at", "confidential",        # the padlock
    "is_current", "is_primary", "sort_order",
    "habitat_enriched", "habitat_ambiguous",                 # nothing writes them yet
    "occurrence_id", "sha256", "md5_fingerprint", "relative_path", "byte_size", "format",
}
# Numbers and texts that are shown in another form: column → what the page says.
_FORM = {"decimal_latitude": "47.12345", "decimal_longitude": "11.54321",
         "coordinate_uncertainty_in_meters": "±77 m", "minimum_elevation_in_meters": "811",
         "maximum_elevation_in_meters": "822", "coordinate_precision": "0.0125",
         "individual_count": "7×", "width": "4001×3002", "height": "4001×3002",
         "event_date": "2024-06-15", "date_identified": "2025-02-03", "capture_date": "2024-06-16",
         "georeferenced_date": "2024-06-20", "sex": "female", "life_stage": "adult",
         "basis_of_record": None, "identification_qualifier": "cf.", "license": "CC-BY-4.0",
         "category": "Image", "original_filename": None, "taxonworks_id": None}
_VALUE = {"decimal_latitude": 47.12345, "decimal_longitude": 11.54321,
          "coordinate_uncertainty_in_meters": 77, "minimum_elevation_in_meters": 811,
          "maximum_elevation_in_meters": 822, "coordinate_precision": 0.0125, "individual_count": 7,
          "width": 4001, "height": 3002}


def _full(row) -> list[str]:
    """Fill every column of ``row`` that is not a key and still empty or a default, and say
    which texts the page must show for it. A column added later is asked for by itself."""
    texts = []
    for attr in type(row).__mapper__.column_attrs:
        name, col = attr.key, attr.columns[0]
        if col.foreign_keys or name in _NOT_SHOWN:
            continue
        if name in _FORM:
            value = _VALUE.get(name, _FORM[name])
            if value is not None:
                setattr(row, name, value)
            if _FORM[name]:
                texts.append(_FORM[name])
            continue
        assert not isinstance(col.type, (Integer, Float)), f"say in this test how {name} is shown"
        value = getattr(row, name)
        if name not in ("catalog_number", "value"):
            value = f"{type(row).__name__} {name}"
            setattr(row, name, value)
        texts.append(value)
    return texts


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("sheet")
    db_url = f"sqlite:///{tmp / 'test.db'}"
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", db_url)
    upgrade(cfg, "head")
    engine = create_engine(db_url)
    wanted: dict[str, list[str]] = {}
    with Session(engine) as s, s.begin():
        for r in s.query(Repository):
            r.is_default = 0
        s.flush()
        repo = Repository(collection_full_name="Test collection", collection_code="TST", is_default=1,
                          created_at=NOW, updated_at=NOW)
        beetle = Taxon(scientific_name="Liparus germanus", name_element="germanus", taxon_rank="species",
                       scientific_name_authorship="(Linnaeus, 1758)", nomenclatural_code="ICZN",
                       created_at=NOW, updated_at=NOW)
        plant = Taxon(scientific_name="Petasites hybridus", name_element="hybridus", taxon_rank="species",
                      scientific_name_authorship="(L.) Gaertn.", nomenclatural_code="ICN",
                      created_at=NOW, updated_at=NOW)
        s.add_all([repo, beetle, plant])
        s.flush()
        ann_holder = persons.get_or_create_person(s, full_name="Ann Holder").id

        ev = CollectingEvent(created_at=NOW, updated_at=NOW, recorded_by_id=ann_holder)
        wanted["event"] = _full(ev)
        for rel, value in (("country_obj", "Austria"), ("state_province_obj", "Tyrol"),
                           ("administrative_region_obj", "Some region"), ("county_obj", "Some county"),
                           ("island_obj", "Some island"), ("habitat_obj", "Some habitat"),
                           ("sampling_protocol_obj", "Some protocol")):
            setattr(ev, rel, getattr(CollectingEvent, rel).property.mapper.class_(
                name=value, created_at=NOW, updated_at=NOW))
            wanted["event"].append(value)
        wanted["event"].append("Ann Holder")
        s.add(ev)
        s.flush()

        co = CollectionObject(catalog_number="TST-00001", repository_id=repo.id, collecting_event_id=ev.id,
                              created_at=NOW, updated_at=NOW)
        wanted["specimen"] = _full(co) + ["PreservedSpecimen", "Test collection"]
        for rel, value in (("preparation", "Some preparation"), ("disposition", "Some disposition")):
            setattr(co, rel, getattr(CollectionObject, rel).property.mapper.class_(
                name=value, created_at=NOW, updated_at=NOW))
            wanted["specimen"].append(value)
        bare = CollectionObject(catalog_number="TST-00002", repository_id=repo.id, individual_count=1,
                                basis_of_record="PreservedSpecimen", collecting_event_id=ev.id,
                                created_at=NOW, updated_at=NOW)
        s.add_all([co, bare])
        s.flush()
        assert (co.id, bare.id) == (1, 2)
        det = TaxonDetermination(collection_object_id=1, taxon_id=beetle.id, is_current=1,
                                 identified_by_id=ann_holder, created_at=NOW, updated_at=NOW)
        wanted["identification"] = _full(det) + ["Ann Holder"]
        s.add(det)
        stage = life_stage.add_life_stage(s, collection_object_id=1, life_stage="larva")
        wanted["stage"] = _full(stage)
        stage.life_stage = "larva"
        wanted["stage"] = [*(t for t in wanted["stage"] if t != "adult"), "larva", "HumanObservation"]
        link = external_ids.add_identifier(s, target_kind="collection_object", target_id=1,
                                           value="https://example.org/beetle")
        wanted["link"] = [t for t in _full(link) if t != "https://example.org/beetle"]

        rel = biological.create_relationship(s, "feeds on")
        s.flush()
        assoc = biological.save_association_as_field_occurrence(
            s, collection_object_id=1, biological_relationship_id=rel.id, taxon_id=plant.id)
        wanted["host"] = _full(assoc) + _full(s.get(FieldOccurrence, assoc.object_field_occurrence_id))
        wanted["host"] += ["feeds on", "Petasites hybridus"]
        external_ids.add_identifier(s, target_kind="field_occurrence",
                                    target_id=assoc.object_field_occurrence_id,
                                    value="https://example.org/plant", label="The plant")
        tag = ann.create_term(s, kind="tag", name="Voucher", allow_specimen=True)
        ann.add_annotations(s, "specimen", 1, [ann.AnnotationItem(tag.id, None)])

        m = Media(sha256="0" * 64, relative_path="none.png", rights_holder_id=ann_holder,
                  created_at=NOW, updated_at=NOW)
        wanted["media"] = _full(m)
        s.add(m)
        s.flush()
        a = MediaAttachment(media_id=m.id, field_occurrence_id=assoc.object_field_occurrence_id,
                            created_at=NOW, updated_at=NOW)
        wanted["media"] += _full(a)
        s.add(a)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    log = tmp / "server.log"
    with log.open("w") as out:
        proc = subprocess.Popen([sys.executable, "-c", _SERVER, str(port), db_url, str(tmp)],
                                cwd=REPO, stdout=out, stderr=subprocess.STDOUT)
    try:
        for _ in range(300):
            with socket.socket() as sock:
                if sock.connect_ex(("127.0.0.1", port)) == 0:
                    break
            assert proc.poll() is None, log.read_text()
            time.sleep(0.1)
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="chromium")
            yield browser, f"http://127.0.0.1:{port}", engine, wanted
            browser.close()
        assert "Traceback" not in log.read_text(), log.read_text()[-3000:]
    finally:
        proc.terminate()
        proc.wait(timeout=10)


@pytest.fixture
def open_page(world):
    browser, url, *_ = world
    pages = []

    def go(path: str, width: int = 1800):
        page = browser.new_page(viewport={"width": width, "height": 1000})
        page.route("**/*", lambda r: r.continue_() if r.request.url.startswith(url) else r.abort())
        page.goto(url + path)
        page.wait_for_function("window.did_handshake")
        pages.append(page)
        return page
    yield go
    for page in pages:
        page.close()


def _panel(page, title: str):
    return page.locator(".q-card").filter(has=page.locator(".rsheet-hd", has_text=title))


def _missing(text: str, wanted: list[str]) -> list[str]:
    return [w for w in wanted if w.casefold() not in text.casefold()]      # some are set in capitals


def test_every_stored_field_is_on_the_page(world, open_page):
    wanted = world[3]
    page = open_page("/specimen/1")
    ecology = _panel(page, "Life & ecology").inner_text()
    assert _missing(page.locator("body").inner_text(), wanted["specimen"]) == []
    assert _missing(_panel(page, "Identifications").inner_text(), wanted["identification"]) == []
    assert _missing(ecology, wanted["stage"] + wanted["link"] + wanted["host"]) == []
    assert _missing(_panel(page, "Media").inner_text(), wanted["media"]) == []
    page = open_page("/event/1")
    assert _missing(page.locator("body").inner_text(), wanted["event"]) == []


def test_each_link_stands_with_its_owner(open_page):
    page = open_page("/specimen/1")
    own, host = page.locator(".rsheet-of").all()
    expect(own.locator("a")).to_have_attribute("href", "https://example.org/beetle")
    expect(host.locator("a")).to_have_attribute("href", "https://example.org/plant")
    # The picture hangs on the plant's observation, and says so.
    expect(_panel(page, "Media")).to_contain_text("Petasites hybridus · Image")
    # Only the name of the host is italic, not its author.
    expect(page.locator(".rsheet-owner i, .rsheet-owner em")).to_have_text("Petasites hybridus")


def test_a_bare_specimen_says_what_can_be_added(open_page):
    page = open_page("/specimen/2")
    expect(page.locator(".rsheet-hd")).to_have_text(["Identifications", "Collecting event", "Life & ecology", "In the collection"])
    expect(_panel(page, "Identifications").get_by_role("button")).to_have_text("addAdd identification")
    expect(_panel(page, "Life & ecology").get_by_role("button")).to_have_text("addAdd biological association")


def test_add_a_link_and_a_photo_on_the_page(world, open_page):
    engine = world[2]
    page = open_page("/specimen/2")
    page.get_by_role("button", name="Add link").click()
    page.get_by_label("Resource identifier (URI)").fill("https://www.inaturalist.org/observations/12345")
    page.get_by_role("button", name="Save & close").click()
    expect(_panel(page, "Life & ecology").locator("a")).to_have_attribute(
        "href", "https://www.inaturalist.org/observations/12345")
    page.get_by_role("button", name="Add media").click()
    page.locator("input[type=file]").set_input_files({"name": "a.png", "mimeType": "image/png", "buffer": PNG})
    expect(page.get_by_role("dialog").locator("img")).to_be_visible(timeout=20000)
    page.get_by_role("button", name="Close").click()
    expect(_panel(page, "Media")).to_contain_text("Collection object · Image")
    with Session(engine) as s:
        assert s.query(ExternalIdentifier).filter_by(collection_object_id=2).count() == 1
    page.get_by_role("button", name="Add link").click()     # deleting saves at once, so it asks
    page.get_by_role("dialog").locator(".q-btn").filter(has_text="delete").click()
    page.get_by_role("button", name="Cancel").click()
    expect(page.get_by_text("Delete this link?")).to_have_count(0)
    with Session(engine) as s:
        assert s.query(ExternalIdentifier).filter_by(collection_object_id=2).count() == 1
    page.get_by_role("dialog").locator(".q-btn").filter(has_text="delete").click()
    page.get_by_role("dialog").get_by_role("button", name="Delete", exact=True).click()
    expect(page.get_by_text("https://www.inaturalist.org/observations/12345").nth(1)).to_have_count(0)
    with Session(engine) as s:
        assert s.query(ExternalIdentifier).filter_by(collection_object_id=2).count() == 0
        assert s.query(MediaAttachment).filter_by(collection_object_id=2).count() == 1


def test_add_a_link_to_the_host(world, open_page):
    engine = world[2]
    page = open_page("/specimen/1")
    _panel(page, "Life & ecology").locator(".q-btn").filter(has_text="link").click()
    expect(page.get_by_role("dialog")).to_contain_text("Links of Petasites hybridus")
    page.get_by_label("Resource identifier (URI)").fill("https://example.org/second")
    page.get_by_role("button", name="Save & close").click()
    expect(page.locator(".rsheet-of").nth(1).locator("a")).to_have_count(2)
    with Session(engine) as s:
        row = s.query(ExternalIdentifier).filter_by(value="https://example.org/second").one()
        assert row.field_occurrence_id and not row.collection_object_id


def test_labels_go_into_the_queue_and_out_again(world, open_page):
    engine = world[2]
    page = open_page("/specimen/2")
    row = page.locator(".plab").filter(has_text="Locality label")
    expect(row).to_contain_text("no print recorded")
    row.get_by_role("button", name="Print").click()
    expect(row).to_contain_text("in the print queue")
    expect(page.get_by_role("button", name="Reprint")).to_be_disabled()
    with Session(engine) as s, s.begin():           # printed on the Labels page
        ids = print_queue.queue_ids(s)
        printed_labels.record(s, ids, "2026-10-23 12:00", "labels.pdf")
        print_queue.remove_items(s, ids)
    expect(row).to_contain_text("printed 2026-10-23")
    expect(page.get_by_role("button", name="Reprint")).to_be_enabled()
    row.get_by_role("button", name="Print again").click()
    row.get_by_role("button", name="Take the locality label out").click()
    expect(row).to_contain_text("printed 2026-10-23")

    page = open_page("/event/1")
    row = page.locator(".plab")
    expect(row).to_contain_text("1 label, with collection objects")
    row.get_by_role("button", name="Print again").click()
    expect(row.first).to_contain_text("in the print queue")     # through the specimen
    with Session(engine) as s, s.begin():
        assert s.query(PrintQueue).one().collection_object_id == 2
        s.query(PrintQueue).delete()
    page.get_by_role("button", name="Print labels").click()
    page.get_by_label("Number of labels").fill("4")
    page.get_by_role("button", name="Add to print queue").click()
    expect(row.first).to_contain_text("4 labels, without a collection object")
    expect(row.first).to_contain_text("in the print queue")


def test_an_event_without_labels_has_no_panel_for_them(open_page, world):
    with Session(world[2]) as s, s.begin():
        s.add(CollectingEvent(id=9, locality="Bare", created_at=NOW, updated_at=NOW))
    page = open_page("/event/9")
    expect(page.locator(".rsheet-hd", has_text="Collection objects (0)")).to_be_visible()
    expect(page.locator(".rsheet-hd", has_text="Locality labels")).to_be_hidden()


@pytest.mark.parametrize("path", ["/specimen/1", "/event/1"])
@pytest.mark.parametrize("width", [1800, 1200, 700])
def test_nothing_sticks_out_sideways(open_page, path, width):
    page = open_page(path, width)
    assert page.evaluate("document.documentElement.scrollWidth - innerWidth") <= 0


def test_the_labels_look_as_they_print(world, open_page):
    """The print's own markup and measures: the identifier label with its QR code, 18 x 7 mm."""
    with Session(world[2]) as s, s.begin():
        s.add(LabelCode(code="TST-00001", status="assigned", collection_object_id=1,
                        created_at=NOW, updated_at=NOW))
    paper = open_page("/specimen/1").locator(".plab").filter(has_text="Identifier label").locator(".lbl-id")
    expect(paper.locator("img.id-qr")).to_be_visible()
    assert paper.locator(".id-text > div").all_inner_texts() == ["Test collection", "TST-", "00001"]
    size = paper.evaluate("e => [e.offsetWidth, e.offsetHeight, e.querySelector('.id-text').scrollWidth"
                          " - e.querySelector('.id-text').clientWidth]")
    assert abs(size[0] / size[1] - 18 / 7) < 0.06 and size[2] <= 0
    before, page = paper.bounding_box(), paper.page
    row = page.locator(".plab").filter(has_text="Identifier label")
    row.locator(".plab-paper").hover()
    page.wait_for_timeout(400)
    box, state = paper.bounding_box(), row.locator(".plab-state").bounding_box()
    assert box["width"] > 2 * before["width"]
    assert box["y"] + box["height"] <= state["y"]           # what is said of the label stays readable
    page.mouse.move(before["x"] + 20, before["y"] - 30, steps=8)            # up, over the large label
    page.wait_for_timeout(500)
    assert paper.bounding_box()["width"] == before["width"]
    row.locator(".plab-paper").hover()
    page.wait_for_timeout(400)
    # All of it can be seen: no panel cuts it off, and it lies on top.
    page.add_style_tag(content=".plab-paper > .single-label { pointer-events: auto !important }")
    for x, y in ((3, 3), (box["width"] - 3, 3), (box["width"] - 3, box["height"] - 3)):
        assert paper.evaluate("(e, [x, y]) => e.contains(document.elementFromPoint(x, y))",
                              [box["x"] + x, box["y"] + y])


@pytest.mark.parametrize("path", ["/specimen/1", "/event/1"])
def test_the_zoom_buttons_are_right_above_the_map(open_page, path):
    page = open_page(path)
    sheet_map = page.locator(".leaflet-container")
    zooms = page.get_by_role("group", name="Zoom")
    copy = page.locator("button", has_text="content_copy").first
    expect(sheet_map).to_be_visible()
    above, below, coordinates = zooms.bounding_box(), sheet_map.bounding_box(), copy.bounding_box()
    assert 0 <= below["y"] - above["y"] - above["height"] < 20
    assert coordinates["y"] < above["y"] + above["height"] and above["y"] < coordinates["y"] + coordinates["height"]
    zooms.get_by_role("button", name="Region").click()
    expect(zooms.get_by_role("button", name="Region")).to_have_attribute("aria-pressed", "true")
