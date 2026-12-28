"""Pictures and files under readable names (docs/export.md "Pictures and files")."""
import csv
from dataclasses import replace
from itertools import count

import pytest
from openpyxl import load_workbook

from app import config
from app.models import BiologicalAssociation, BiologicalRelationship, CollectionObject, FieldOccurrence, Media, \
    Person, Repository, Taxon, TaxonDetermination
from app.services import file_name_templates, file_names, media as media_svc, media_export as mx, table_export
from app.services.file_names import READY_MADE, USUAL, Facts, Names, Piece
from app.services.media_export import Item
from tests.test_explore import _fixture

ALL = set(mx.KINDS)
OWN = ("collection_object",)
TAXON, BOTH = READY_MADE["Taxon name"], READY_MADE["Taxon name and catalog number"]
LEAVE_OUT = replace(USUAL, without_number="leave_out")
RECORDS = mx.table_export.Privacy(records=True, collectors=mx.table_export.NAMED)


_paths = count(1)


def _item(co_id, number, taxon="Polydrusus formosus", path=None, kind="Image", size=1000, **more):
    path = path or f"{next(_paths)}/x.jpg"
    return Item(co_id, number, "Example", taxon, taxon, path, kind, size,
                **{"caption": "", "photographer": "", "licence": "", "source": "", "confidential": ""} | more)


def _names(items, how=USUAL, kinds=ALL):
    return [n for n, _ in mx.plan(mx.Found(tuple(items)), how, kinds).files]


def test_from_ten_on_the_names_sort_well():
    names = _names([_item(1, "A", path=f"{i}/x.jpg") for i in range(10)])
    assert names[0] == "A_01.jpg" and names[-1] == "A_10.jpg" and names == sorted(names)


def test_without_a_catalog_number():
    items = [_item(1, None), _item(2, "EXC-1"), _item(3, "  ", taxon="Curculio")]
    p = mx.plan(mx.Found(tuple(items)), USUAL, ALL)
    assert sorted(n for n, _ in p.files) == ["Curculio.jpg", "EXC-1.jpg", "Polydrusus_formosus.jpg"]
    assert (p.by_taxon, p.left) == (2, ())
    p = mx.plan(mx.Found(tuple(items)), LEAVE_OUT, ALL)
    assert [n for n, _ in p.files] == ["EXC-1.jpg"] and {i.co_id for i, _ in p.left} == {1, 3}


def test_no_name_stands_twice():
    """Two collections with one number, a number that looks like a counted one, capitals, the list."""
    items = [_item(1, "A"), _item(1, "A"), _item(2, "A_1"), _item(3, "a"), _item(4, "media", path="x.csv", kind="Other"),
             _item(5, "CON"), _item(6, "MNHN/12:3")]
    names = _names(items)
    assert len({n.casefold() for n in names}) == len(items)
    assert "A_1.jpg" in names and "media.csv" not in names
    assert "_CON.jpg" in names and "MNHN-12-3.jpg" in names


def test_only_the_kinds_that_are_ticked():
    items = [_item(1, "A"), _item(1, "A", path="b.wav", kind="Sound")]
    assert _names(items, kinds={"Image"}) == ["A.jpg"]


def test_the_doubt_stays_in_the_name(session):
    ids = _fixture(session)
    d = session.query(TaxonDetermination).filter_by(is_current=1).first()
    d.taxon.scientific_name, d.taxon.taxon_rank = "Polydrusus (Eustolus) formosus", "species"
    for qualifier, words in ((None, "Polydrusus formosus"), ("cf.", "cf. Polydrusus formosus"),
                             ("?", "doubtful Polydrusus formosus")):
        d.identification_qualifier = qualifier
        assert mx.taxon_words(d) == words
    assert mx.taxon_words(None) == "unidentified"


@pytest.fixture
def filled(session, tmp_path, monkeypatch):
    monkeypatch.setattr(media_svc, "media_dir", lambda: tmp_path / "media")
    monkeypatch.setattr(config, "_instance", config.AppConfig())
    _fixture(session)
    specimens = session.query(CollectionObject).order_by(CollectionObject.id).limit(2).all()
    for n, co in enumerate(specimens):
        co.confidential = 0
        for i in range(2 - n):
            media_svc.add_attachment(session, target_kind="collection_object", target_id=co.id,
                                     data=f"{n}{i}".encode(), filename="IMG_1.JPG", caption=f"view {i}")
    session.flush()
    media_svc.set_primary(session, target_kind="collection_object", target_id=specimens[0].id,
                          attachment_id=media_svc.list_attachments(
                              session, target_kind="collection_object", target_id=specimens[0].id)[1].id)
    return specimens


def test_the_folder(session, tmp_path, filled):
    found = mx.gather(session)
    assert len(found.items) == 3 and found.items[0].caption == "view 1"            # the main picture first
    folder = _write(session, mx.plan(found, USUAL, ALL), tmp_path / "out")
    first, second = (co.catalog_number for co in filled)
    assert folder.name == "Museum 2026-12-27"
    assert sorted(p.name for p in folder.iterdir()) == sorted([f"{first}_1.jpg", f"{first}_2.jpg", f"{second}.jpg",
                                                              "Museum 2026-12-27.xlsx"])
    assert (folder / f"{first}_1.jpg").read_bytes() == b"01"
    table, rows = _sheets(folder)
    assert table[0] == ("catalogNumber", "Bilder") and {r[0]: r[1] for r in table[1:] if r[1]} == {
        first: f"{first}_1.jpg | {first}_2.jpg", second: f"{second}.jpg"}
    assert len(table) > 3                                                       # those without a file stay in it
    assert rows[0][:4] == ("file", "belongs to", "catalogNumber", "collection") and "confidential" not in rows[0]
    assert rows[1][0] == f"{first}_1.jpg" and rows[1][rows[0].index("caption")] == "view 1"
    # a second one does not touch the first; a file that is gone is told, not passed over
    media_svc.abs_path(found.items[0].path).unlink()
    folder = _write(session, mx.plan(found, USUAL, ALL), tmp_path / "out")
    assert folder.name == "Museum 2026-12-27 (2)" and not (folder / f"{first}_1.jpg").exists()
    table, rows = _sheets(folder)
    assert "missing" in rows[1][-1] and rows[1][0] is None
    assert dict(table[1:])[first] == f"{first}_2.jpg"                           # nor named as if it were there


def test_only_what_happens_to_a_file_is_told():
    """One photo of an object and of its confidential host is exported; one left out for want of a number is not."""
    items = (_item(1, "A", path="a/x.jpg"), _item(2, None, path="b/x.jpg"))
    found = mx.Found(items, left_files=frozenset({("association", "Image", "a/x.jpg"), ("association", "Image", "c/x.jpg")}),
                     unnamed=frozenset({("collection_object", "Image", "a/x.jpg"), ("collection_object", "Image", "b/x.jpg")}),
                     named_unasked=frozenset({("collection_object", "Image", "b/x.jpg")}))
    both = ("collection_object", "association")
    assert mx.told(found, mx.plan(found, LEAVE_OUT, ALL, both), both, ALL) == (1, 1, 0)
    assert mx.told(found, mx.plan(found, USUAL, ALL, both), both, ALL) == (1, 2, 1)
    assert mx.told(found, mx.plan(found, None, ALL), OWN, {"Image"}) == (0, 1, 0)


def test_names_too_long_for_a_cell_of_excel_are_refused(session, filled):
    """openpyxl would cut them in the middle of a name and say nothing."""
    co = filled[0]
    found = mx.Found(tuple(_item(co.id, "N" * 90, path=f"{i}/x.jpg", record=("collection_object", co.id)) for i in range(400)))
    files = mx.plan(found, USUAL, ALL).by_record()

    def build(kind):
        columns = [table_export.Column(table_export.MEDIA_FIELD, "Bilder")]
        return table_export.build(session, table_export.select(session), columns, "alias", kind, files=files)
    with pytest.raises(ValueError, match="Bilder.*Choose CSV"):
        build("xlsx")
    assert build("csv").count(b".jpg") == 400


def _write(session, p, parent, kind="xlsx", **which):
    title, missing = "Museum 2026-12-27", mx.gone(p)
    columns = [table_export.Column("catalogNumber"), table_export.Column(table_export.MEDIA_FIELD, "Bilder")]
    return mx.write(p, parent, title, mx.tables(session, table_export.select(session, **which), columns, "alias", kind, p,
                                                missing, title), missing)


def _sheets(folder):
    book = load_workbook(next(folder.glob("Museum*.xlsx")))
    assert book.sheetnames == ["Table", "Media"]
    return tuple(list(sheet.values) for sheet in book)


def test_the_folder_with_csv(session, tmp_path, filled):
    p = mx.plan(mx.gather(session), USUAL, ALL, taken=mx.table_names("Museum 2026-12-27", "csv"))
    folder = _write(session, p, tmp_path, "csv")
    assert len(list(folder.iterdir())) == 5 and {f.name for f in folder.glob("*.csv")} == {"Museum 2026-12-27.csv", "media.csv"}
    with (folder / "media.csv").open(encoding="utf-8-sig", newline="") as f:
        assert next(csv.reader(f))[:3] == ["file", "belongs to", "catalogNumber"]


def test_no_file_takes_the_name_of_the_table():
    named = Names((Piece("field", "locality"),), " ")
    taken = mx.table_names("Museum 2026-12-27", "xlsx")
    p = mx.plan(mx.Found((_item(1, "A", path="x.xlsx", kind="Other", locality="museum 2026-12-27"),)), named, ALL, taken=taken)
    assert p.files[0][0] == "museum 2026-12-27 1.xlsx"


def test_a_picture_of_an_event_stands_at_each_of_its_records(session, tmp_path, beside):
    co, host, _ = beside
    p = mx.plan(mx.gather(session, observation_ids=None), USUAL, ALL, mx.SOURCES)
    table, _ = _sheets(_write(session, p, tmp_path, observation_ids=None))
    of_event = [n for n, items in p.files if items[0].of == "collecting_event"]
    of_host = [n for n, items in p.files if items[0].of == "association"]
    mates = [c.catalog_number for c in co.collecting_event.collection_objects]
    named = {number: (names or "").split(" | ") for number, names in table[1:] if number}
    assert len(of_event) == 1 and len(of_host) == 2 and all(of_event[0] in named[n] for n in mates)
    assert set(of_host) <= set(named[co.catalog_number])
    # the row of the host itself has its own picture, called after the object it belongs to, and the event's
    [own] = [names.split(" | ") for number, names in table[1:] if number is None and names]
    assert len(own) == 2 and of_event[0] in own and set(own) - set(of_event) <= set(of_host)


def test_what_fails_leaves_no_half_folder(session, tmp_path, filled, monkeypatch):
    p = mx.plan(mx.gather(session), USUAL, ALL)
    media_svc.abs_path(p.files[1][1][0].path).unlink()                          # after it was looked for
    with pytest.raises(FileNotFoundError):
        mx.write(p, tmp_path / "out", "Museum", {}, ())
    assert list((tmp_path / "out").iterdir()) == []


def test_confidential_ones_stay_out(session, filled):
    filled[0].confidential = 1
    session.flush()
    found = mx.gather(session)
    assert ({i.co_id for i in found.items}, mx.count(found.left_files, OWN, ALL)) == ({filled[1].id}, 0)    # the table tells
    found = mx.gather(session, privacy=RECORDS)
    assert {i.confidential for i in found.items if i.co_id == filled[0].id} == {"collection object"}


def test_a_confidential_photographer(session, filled):
    who = Person(full_name="Bea Hidden", confidential=1, created_at="x", updated_at="x")
    session.add(who)
    session.flush()
    session.query(Media).filter_by(relative_path=mx.gather(session).items[0].path).one().rights_holder_id = who.id
    session.flush()
    found = mx.gather(session)
    assert (len(found.items), mx.count(found.left_files, OWN, ALL)) == (2, 1)
    assert mx.count(found.left_files, OWN, {"Sound"}) == mx.count(found.left_files, ["association"], ALL) == 0
    assert "photographer" in {i.confidential for i in mx.gather(session, privacy=RECORDS).items}


def test_a_confidential_photographer_known_by_name_only(session, filled):
    """As an iNaturalist photo has them, imported before they were added to People."""
    session.query(Media).filter_by(relative_path=mx.gather(session).items[0].path).one().creator = "Bea Hidden"
    session.add(Person(full_name="Bea Hidden", confidential=1, created_at="x", updated_at="x"))
    session.flush()
    assert (len(mx.gather(session).items), mx.count(mx.gather(session).left_files, OWN, ALL)) == (2, 1)


def test_a_collector_without_consent_is_not_named_as_photographer(session, filled):
    collector = Person(full_name="Ann Example", consent_approved=0, created_at="x", updated_at="x")
    filled[0].collecting_event.recorded_by_person = collector
    first, second = [m for m in session.query(Media).order_by(Media.id)][:2]
    first.creator, second.creator = collector.full_name, "Somebody Else"
    session.flush()
    found = mx.gather(session, [filled[0].id])
    assert ({i.photographer for i in found.items}, len(found.unnamed)) == ({"", "Somebody Else"}, 1)
    collector.consent_approved = 1
    session.flush()
    assert mx.gather(session, [filled[0].id]).unnamed == frozenset()


def test_only_those_chosen(session, filled):
    assert {i.co_id for i in mx.gather(session, [filled[1].id]).items} == {filled[1].id}
    assert mx.gather(session, []).items == ()


def test_copies_saved_by_hand(tmp_path, monkeypatch):
    monkeypatch.setattr(media_svc, "media_dir", lambda: tmp_path / "media")
    a, b = (media_svc.store_bytes(x, "a.jpg")["relative_path"] for x in (b"one", b"two"))
    out = tmp_path / "out"
    out.mkdir()
    mx.save_copy(a, out / "A.jpg")
    mx.save_copy(b, out / "A.jpg")                      # the user has agreed to replace it
    assert (out / "A.jpg").read_bytes() == b"two"
    # all of a sheet: a folder of its own each time, as two specimens may be called the same
    assert [p.parent.name for _ in range(2) for p in mx.save_together([(a, "A_1.jpg")], out, "A")] == ["A", "A (2)"]
    with pytest.raises(FileNotFoundError):
        mx.save_together([("zz/gone.jpg", "x.jpg")], out, "B")
    assert not (out / "B").exists()
    with pytest.raises(FileNotFoundError):
        mx.save_copy("zz/gone.jpg", out / "A.jpg")
    assert (out / "A.jpg").read_bytes() == b"two" and len(list(out.iterdir())) == 3


def test_sizes():
    assert [mx.size_text(x) for x in (0, 10, 412_000_000, 1_500_000, 2_300_000_000)] \
        == ["0 kB", "1 kB", "412 MB", "1.5 MB", "2.3 GB"]


def test_a_file_of_several_records_is_copied_once():
    items = [_item(n, f"EXC-{n}", path="aa/x.jpg") for n in range(1, 5)] + [
        _item(None, None, path="aa/x.jpg", of="collecting_event", record=("collecting_event", 7), locality="Watzmann")]
    p = mx.plan(mx.Found(tuple(items)), USUAL, ALL, mx.SOURCES)
    assert [(n, len(i)) for n, i in p.files] == [("EXC-1_and_3_more.jpg", 5)]
    assert (p.size, p.records) == (1000, 5)
    assert _names(items[:2], TAXON) == ["Polydrusus_formosus_and_1_more.jpg"]
    # the first may be without a number
    p = mx.plan(mx.Found((_item(1, None, path="b/x.jpg"), _item(2, "A", path="b/x.jpg"))), LEAVE_OUT, ALL)
    assert [n for n, _ in p.files] == ["A_and_1_more.jpg"] and not p.left


def test_names_of_what_belongs_to_the_object():
    host = dict(of="association", record=("field_occurrence", 9), relationship="feeds on", words="cf. Quercus robur")
    event = dict(of="collecting_event", date="2024-05-11", locality="Mittenwald, Kranzberg", taxon="")
    items = (_item(1, "EXC 1.2", path="h/x.jpg", **host), _item(1, "EXC 1.2"),
             _item(None, None, path="h/x.jpg", of="field_occurrence", record=("field_occurrence", 9)),
             _item(None, None, taxon="Quercus robur", of="field_occurrence", record=("field_occurrence", 8), date="2024-05"),
             _item(None, None, record=("collecting_event", 1), **event), _item(None, None, record=("collecting_event", 1), **event),
             _item(None, None, record=("collecting_event", 2), **event))
    p = mx.plan(mx.Found(items), USUAL, ALL, mx.SOURCES)
    assert [n for n, _ in p.files] == [
        "EXC 1.2.jpg", "EXC 1.2_feeds_on_cf_Quercus_robur.jpg", "2024-05-11_Mittenwald,_Kranzberg_event_1.jpg",
        "2024-05-11_Mittenwald,_Kranzberg_event_2.jpg", "2024-05-11_Mittenwald,_Kranzberg_event_3.jpg",
        "Quercus_robur_2024-05.jpg"]
    assert len(p.files[1][1]) == 1                  # the host's field occurrence is the same record
    assert len(mx.plan(mx.Found(items), USUAL, ALL).files) == 1


def test_names_for_taxonworks(tmp_path, monkeypatch):
    monkeypatch.setattr(media_svc, "media_dir", lambda: tmp_path)
    paths = [media_svc.store_bytes(x, "a.jpg")["relative_path"] for x in (b"1", b"2", b"3")]
    items = (_item(1, "EXC-1", path=paths[0]), _item(1, "EXC-1", path=paths[1]), _item(2, "EXC-2", path=paths[1]),
             _item(2, "EXC-2", path=paths[2]), _item(3, None), _item(4, "A/1"), _item(5, "B"), _item(6, "B"),
             _item(7, "C", confidential="specimen"), _item(8, "D", path="d.wav", kind="Sound"),
             _item(None, None, of="collecting_event", record=("collecting_event", 1)))
    p = mx.plan(mx.Found(items), None, ALL, mx.SOURCES)
    assert [n for n, _ in p.files] == ["EXC-1.jpg", "2/EXC-1.jpg", "EXC-2.jpg"]
    assert sorted((i.co_id, why.split(": ")[1][:11]) for i, why in p.left) == [
        (3, "no catalog "), (4, "this number"), (5, "this number"), (6, "this number"), (7, "confidentia")]
    folder = mx.write(p, tmp_path / "out", "Museum", {})
    assert (folder / "2" / "EXC-1.jpg").read_bytes() == b"2"
    assert [r[:3] + r[14:15] for r in mx.list_rows(p)[2:4]] == [
        ["2/EXC-1.jpg", "collection object", "EXC-1", None],
        ["2/EXC-1.jpg", "collection object", "EXC-2",
         "TaxonWorks shows it with EXC-1 only: add it to this one there by hand"]]
    assert p.by_record()["collection_object", 2] == ["2/EXC-1.jpg", "EXC-2.jpg"]


@pytest.fixture
def beside(session, filled):
    """A picture of the event, one of the host's field occurrence, and one of the association."""
    co = filled[0]
    relation = BiologicalRelationship(name="feeds on", created_at="x", updated_at="x")
    host = FieldOccurrence(occurrence_id="x", collecting_event_id=co.collecting_event_id,
                           basis_of_record="HumanObservation", created_at="x", updated_at="x")
    session.add_all([relation, host])
    session.flush()
    oak = session.query(Taxon).filter_by(scientific_name="Otiorhynchus iratus").one()
    session.add(TaxonDetermination(field_occurrence_id=host.id, taxon_id=oak.id, is_current=1, created_at="x", updated_at="x"))
    link = BiologicalAssociation(biological_relationship_id=relation.id, subject_collection_object_id=co.id,
                                 object_field_occurrence_id=host.id, created_at="x", updated_at="x")
    session.add(link)
    session.flush()
    for kind, i in (("collecting_event", co.collecting_event_id), ("field_occurrence", host.id),
                    ("biological_association", link.id)):
        media_svc.add_attachment(session, target_kind=kind, target_id=i, data=kind.encode(), filename="x.jpg")
    session.flush()
    session.expire_all()
    return co, host, oak


def _of(found):
    return sorted(i.of for i in found.items if i.of != "collection_object")


def test_what_belongs_to_the_object_is_found(session, beside):
    co, host, _ = beside
    found = mx.gather(session, [co.id])
    assert _of(found) == ["association", "association", "collecting_event"]
    link, event = (next(i for i in found.items if i.of == of) for of in ("association", "collecting_event"))
    assert (link.relationship, link.organism.split(",")[0], link.co_id) == ("feeds on", "Otiorhynchus iratus", co.id)
    assert event.number == co.catalog_number and event.locality == "Watzmann"
    assert _of(mx.gather(session, [], observation_ids=None)) == ["collecting_event", "field_occurrence"]


def test_confidential_ones_beside_the_object_stay_out(session, beside):
    co, host, oak = beside
    host.confidential = 1
    session.flush()
    found = mx.gather(session, [co.id], observation_ids=None)
    assert _of(found) == ["collecting_event"]
    assert mx.count(found.left_files, ["association"], ALL) == 2                # its object is in the table, so said here
    assert mx.count(found.left_files, ["field_occurrence", *OWN], ALL) == 0
    marked = [i.confidential for i in mx.gather(session, [co.id], privacy=RECORDS).items if i.of == "association"]
    assert all("associated field occurrence" in why for why in marked) and len(marked) == 2
    host.confidential, oak.confidential = 0, 1
    session.flush()
    session.expire_all()
    assert "association" not in _of(mx.gather(session, [co.id]))
    # an event is only told of through a record that may be told
    for r in co.collecting_event.collection_objects:
        r.confidential = 1
    host.confidential = 1
    session.flush()
    found = mx.gather(session, observation_ids=None)
    assert _of(found) == []


def test_a_number_of_several_collections_never_goes_to_taxonworks(session, filled):
    """Also where the other one has no picture, or is not chosen: TaxonWorks takes the first it finds."""
    co = next(c for c in filled if mx.gather(session, [c.id]).items)
    how = None
    assert mx.plan(mx.gather(session, [co.id]), how, ALL).files
    other = Repository(collection_full_name="Another", created_at="x", updated_at="x")
    session.add(other)
    session.flush()
    session.add(CollectionObject(catalog_number=co.catalog_number, repository_id=other.id, individual_count=1,
                                 basis_of_record="PreservedSpecimen", created_at="x", updated_at="x"))
    session.flush()
    p = mx.plan(mx.gather(session, [co.id]), how, ALL)
    assert not p.files and {why for _, why in p.left} == {"left out: this number stands in several collections"}


def test_the_field_occurrence_gives_a_name_where_its_object_has_none():
    record, both = ("field_occurrence", 9), ("association", "field_occurrence")
    items = (_item(1, None, path="q.jpg", of="association", record=record, relationship="feeds on", words="Quercus"),
             _item(None, None, taxon="Quercus robur", path="q.jpg", of="field_occurrence", record=record, date="2024-05"))
    p = mx.plan(mx.Found(items), LEAVE_OUT, ALL, both)
    assert [n for n, _ in p.files] == ["Quercus_robur_2024-05.jpg"] and not p.left


def test_an_event_does_not_tell_of_its_confidential_objects(session, beside):
    co, *_ = beside
    co.confidential = 1
    session.flush()
    found = mx.gather(session, [co.id], privacy=RECORDS)
    event = next(i for i in found.items if i.of == "collecting_event")
    assert (event.number, event.confidential) == (None, "")


def test_a_confidential_object_as_the_associated_one(session, beside):
    co, host, _ = beside
    other = next(c for c in session.query(CollectionObject) if c.id != co.id)
    link = next(a for a in co.subject_associations)
    link.object_field_occurrence_id, link.object_collection_object_id = None, other.id
    session.flush()
    session.expire_all()
    assert "association" in _of(mx.gather(session, [co.id]))
    other.confidential = 1
    session.flush()
    assert "association" not in _of(mx.gather(session, [co.id]))
    marked = [i.confidential for i in mx.gather(session, [co.id], privacy=RECORDS).items if i.of == "association"]
    assert marked and all("collection object" in why for why in marked)


def test_one_file_has_the_number_several_are_counted():
    items = [_item(2, "EXC-91"), _item(2, "EXC-91", path="bb/y.PNG"), _item(1, "EXC-90")]
    assert _names(items) == ["EXC-90.jpg", "EXC-91_1.jpg", "EXC-91_2.PNG"]
    assert _names(items, BOTH) == [
        "Polydrusus_formosus_EXC-90.jpg", "Polydrusus_formosus_EXC-91_1.jpg", "Polydrusus_formosus_EXC-91_2.PNG"]
    assert _names(items, replace(BOTH, spaces=" "))[0] == "Polydrusus formosus_EXC-90.jpg"
    assert _names(items, TAXON) == [f"Polydrusus_formosus_{i}" for i in ("1.jpg", "2.jpg", "3.PNG")]


# ── put together from pieces (#200) ──────────────────────────────────────────

NUMBER, GAP, UP = Piece("field", "catalogNumber"), Piece("between", "_"), Piece("increment")
HABITAT = Piece("only", "Habitat", "collecting_event")


def _called(files, *pieces, **more):
    return file_names.all_names([(f, ".jpg") for f in files], Names(pieces, **more))


def test_the_example_of_the_issue():
    own, event = Facts("collection_object", number="JJPC-23344"), Facts("collecting_event", number="JJPC-23344")
    names = (NUMBER, Piece("text", "_"), HABITAT, UP)
    assert _called([own, own, event, event], *names) == [
        "JJPC-23344_1.jpg", "JJPC-23344_2.jpg", "JJPC-23344_Habitat1.jpg", "JJPC-23344_Habitat2.jpg"]
    assert _called([own], *names) == ["JJPC-23344_.jpg"]                    # always there …
    assert _called([own], NUMBER, GAP, HABITAT, UP) == ["JJPC-23344.jpg"]   # … or only where it is needed


def test_a_separator_if_needed_stands_between_two_parts_only():
    f = Facts("collection_object", number="A", date="2024")
    day, place, text = Piece("field", "eventDate"), Piece("field", "locality"), Piece("text", "-")
    assert _called([f], GAP, NUMBER, GAP, place, GAP, day, GAP) == ["A_2024.jpg"]           # nothing twice, nor at the ends
    assert _called([f], NUMBER, GAP, text, GAP, day) == ["A-2024.jpg"]                      # not beside a separator
    assert _called([f], NUMBER, Piece("between", "+"), place, GAP, day) == ["A+2024.jpg"]   # the first one counts


def test_no_two_files_get_one_name_without_an_increment():
    f = Facts("collection_object", number="A")
    assert _called([f, f, Facts("collection_object", number="a_1")], NUMBER) == ["A_2.jpg", "A_3.jpg", "a_1.jpg"]
    assert _called([f, f], UP, GAP, NUMBER) == ["1_A.jpg", "2_A.jpg"]


def test_a_file_with_none_of_the_fields_still_says_what_it_is():
    place = Piece("field", "locality")
    assert _called([Facts("collection_object", number="A", taxon="Curculio nucum"),
                    Facts("collecting_event", record="#7")], place) == ["Curculio_nucum.jpg", "#7.jpg"]


def test_what_cannot_be_a_file_name_is_said():
    assert "Add at least one field" in file_names.problem(Names((UP,)))
    assert "“/” cannot stand" in file_names.problem(Names((NUMBER, Piece("text", "/"))))
    assert "missing" in file_names.problem(Names((NUMBER, replace(HABITAT, value=" "))))
    assert not any(map(file_names.problem, READY_MADE.values()))
    for bad in (("field", "x"), ("only", "x"), ("nothing",), ("text", "x", "collecting_event")):
        with pytest.raises(ValueError):
            Piece(*bad)
    long = Facts("collection_object", number="A-1", taxon="ა" * 200, locality="ა" * 200)
    assert all(len(n.encode()) < 250 for n in _called([long, long], *BOTH.pieces, GAP, Piece("field", "locality")))


def test_a_template_of_file_names(session):
    names = Names((NUMBER, GAP, HABITAT, UP), "-", "leave_out")
    assert file_name_templates.usual(session) == USUAL
    one = file_name_templates.create(session, "Habitat", names)
    assert file_name_templates.load(session, one.id) == names
    for name, how, why in (("habitat", names, "already exists"), ("for taxonworks", names, "already exists"),
                           ("New", Names((UP,)), "at least one field")):
        with pytest.raises(ValueError, match=why):
            file_name_templates.create(session, name, how)
    file_name_templates.set_default(session, one.id)
    assert file_name_templates.usual(session) == names


def test_names_on_a_sheet():
    host = {"relationship": "feeds on", "organism": "cf. Quercus robur"}
    files = [("collection_object", ".jpg", {}), ("collection_object", ".jpg", {}), ("collecting_event", ".jpg", {}),
             ("field_occurrence", ".jpg", host)]
    own = Facts("collection_object", number="EXC-1", taxon="Curculio nucum")
    assert mx.sheet_names(files, own, USUAL) == (
        "EXC-1", ["EXC-1_1.jpg", "EXC-1_2.jpg", "EXC-1_event.jpg", "EXC-1_feeds_on_cf_Quercus_robur.jpg"])
    assert mx.sheet_names([], replace(own, number=""), LEAVE_OUT)[0] == "Curculio_nucum"
    plant = Facts("field_occurrence", taxon="Quercus robur")                   # the sheet of the host itself
    assert mx.sheet_names([("field_occurrence", ".jpg", {}), ("biological_association", ".jpg", {"relationship": "feeds on"})],
                          plant, file_names.READY_MADE["Taxon name"])[1] == ["Quercus_robur.jpg", "Quercus_robur_feeds_on.jpg"]
    event = Facts("collecting_event", date="2024-05-11/2024-05-12", locality="Mittenwald, W 3")
    assert mx.sheet_names([], event, USUAL)[0] == "2024-05-11-2024-05-12_Mittenwald,_W_3_event"


def test_a_number_is_never_cut_and_a_sheet_opens_whatever_the_template():
    number = "http://coll.mfn-berlin.de/u/ZMB_Coleoptera_12345"
    fields = tuple(Piece("field", f) for f in file_names.FIELDS if f != "catalogNumber")
    f = Facts("collection_object", number=number, taxon="Otiorhynchus " * 9, locality="ა" * 90, collection="Museum " * 20)
    [name] = _called([f], NUMBER, *fields)
    assert name.startswith("http-coll.mfn-berlin.de-u-ZMB_Coleoptera_12345Otio") and len(name.encode()) < 250
    [name] = _called([replace(f, number="n" * 120, organism="Quercus " * 9, date="2024-05-11/2024-05-12")], NUMBER, *(
        x for p in fields for x in (GAP, p)))                                   # the others give way
    assert name.startswith("n" * 120 + "_Otio") and "_2024-05-11-2024-05-12_" in name and len(name.encode()) <= 240
    texts = [Piece("text", "x" * 40)] * 6
    with pytest.raises(ValueError, match="too long"):
        _called([f], NUMBER, *texts)
    folder, names = mx.sheet_names([("collection_object", ".jpg", {})], f, Names((NUMBER, *texts)))
    assert names == [f"{folder}.jpg"] == ["http-coll.mfn-berlin.de-u-ZMB_Coleoptera_12345.jpg"]
    assert mx.sheet_names([], replace(f, number="9" * 300), USUAL)[0].startswith("Otiorhynchus_")
