"""Pictures and files under readable names (docs/export.md "Pictures and files")."""
from datetime import datetime
from itertools import count

import pytest
from openpyxl import load_workbook

from app import config
from app.models import BiologicalAssociation, BiologicalRelationship, CollectionObject, FieldOccurrence, Media, \
    Person, Repository, Taxon, TaxonDetermination
from app.services import media as media_svc, media_export as mx
from app.services.media_export import Item, Naming
from tests.test_explore import _fixture

ALL = set(mx.KINDS)
OWN = ("collection_object",)
RECORDS = mx.table_export.Privacy(records=True, collectors=mx.table_export.NAMED)


_paths = count(1)


def _item(co_id, number, taxon="Polydrusus formosus", path=None, kind="Image", size=1000, **more):
    path = path or f"{next(_paths)}/x.jpg"
    return Item(co_id, number, "Example", taxon, taxon, path, kind, size,
                **{"caption": "", "photographer": "", "licence": "", "source": "", "confidential": ""} | more)


def _names(items, how=Naming(), kinds=ALL):
    return [n for n, _ in mx.plan(mx.Found(tuple(items)), how, kinds).files]


def test_one_file_has_the_number_several_are_counted():
    items = [_item(2, "EXC-91"), _item(2, "EXC-91", path="bb/y.PNG"), _item(1, "EXC-90")]
    assert _names(items) == ["EXC-90.jpg", "EXC-91_1.jpg", "EXC-91_2.PNG"]
    assert _names(items, Naming(between="-")) == ["EXC-90.jpg", "EXC-91-1.jpg", "EXC-91-2.PNG"]
    assert _names(items, Naming(after="both")) == [
        "Polydrusus_formosus_EXC-90.jpg", "Polydrusus_formosus_EXC-91_1.jpg", "Polydrusus_formosus_EXC-91_2.PNG"]
    assert _names(items, Naming(after="both", between=" "))[0] == "Polydrusus formosus EXC-90.jpg"
    # after the taxon the number of the object comes first, then that of the picture
    assert _names(items, Naming(after="taxon")) == [
        f"Polydrusus_formosus_{i}" for i in ("1_1.jpg", "2_1.jpg", "2_2.PNG")]
    assert _names(items[:2], Naming(after="taxon")) == ["Polydrusus_formosus_1.jpg", "Polydrusus_formosus_2.PNG"]


def test_from_ten_on_the_names_sort_well():
    names = _names([_item(1, "A", path=f"{i}/x.jpg") for i in range(10)])
    assert names[0] == "A_01.jpg" and names[-1] == "A_10.jpg" and names == sorted(names)


def test_without_a_catalog_number():
    items = [_item(1, None), _item(2, "EXC-1"), _item(3, "  ", taxon="Curculio")]
    p = mx.plan(mx.Found(tuple(items)), Naming(), ALL)
    assert sorted(n for n, _ in p.files) == ["Curculio.jpg", "EXC-1.jpg", "Polydrusus_formosus.jpg"]
    assert (p.by_taxon, p.left) == (2, ())
    p = mx.plan(mx.Found(tuple(items)), Naming(without_number="leave_out"), ALL)
    assert [n for n, _ in p.files] == ["EXC-1.jpg"] and {i.co_id for i, _ in p.left} == {1, 3}


def test_no_name_stands_twice():
    """Two collections with one number, a number that looks like a counted one, capitals, the list."""
    items = [_item(1, "A"), _item(1, "A"), _item(2, "A_1"), _item(3, "a"), _item(4, "media", path="x.xlsx", kind="Other"),
             _item(5, "CON"), _item(6, "MNHN/12:3")]
    names = _names(items)
    assert len({n.casefold() for n in names}) == len(items)
    assert "A_1.jpg" in names and "media.xlsx" not in names
    assert "_CON.jpg" in names and "MNHN-12-3.jpg" in names


def test_only_the_kinds_that_are_ticked():
    items = [_item(1, "A"), _item(1, "A", path="b.wav", kind="Sound")]
    assert _names(items, kinds={"Image"}) == ["A.jpg"]


@pytest.mark.parametrize("bad", [{"after": "x"}, {"between": "/"}, {"without_number": ""}])
def test_an_unknown_choice_is_refused_and_a_wrong_setting_is_the_usual_one(bad, monkeypatch):
    with pytest.raises(ValueError):
        Naming(**bad)
    c = config.AppConfig()
    c.media_between = "/"
    monkeypatch.setattr(config, "_instance", c)
    assert mx.naming() == Naming()


def test_the_doubt_stays_in_the_name(session):
    ids = _fixture(session)
    d = session.query(TaxonDetermination).filter_by(is_current=1).first()
    d.taxon.scientific_name, d.taxon.taxon_rank = "Polydrusus (Eustolus) formosus", "species"
    for qualifier, words in ((None, "Polydrusus formosus"), ("cf.", "cf. Polydrusus formosus"),
                             ("?", "doubtful Polydrusus formosus")):
        d.identification_qualifier = qualifier
        assert mx.taxon_words(d) == words
    assert mx.stem(Naming(), None, "cf. Polydrusus formosus") == "cf_Polydrusus_formosus"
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
    folder, missing = mx.write(mx.plan(found, Naming(), ALL), tmp_path / "out", now=datetime(2026, 12, 27))
    first, second = (co.catalog_number for co in filled)
    assert (folder.name, missing) == ("Pictures and files 2026-12-27", 0)
    assert sorted(p.name for p in folder.iterdir()) == sorted([f"{first}_1.jpg", f"{first}_2.jpg", f"{second}.jpg",
                                                              "media.xlsx"])
    assert (folder / f"{first}_1.jpg").read_bytes() == b"01"
    rows = list(load_workbook(folder / "media.xlsx").active.values)
    assert rows[0][:4] == ("file", "belongs to", "catalogNumber", "collection") and "confidential" not in rows[0]
    assert rows[1][0] == f"{first}_1.jpg" and rows[1][rows[0].index("caption")] == "view 1"
    # a second one does not touch the first; a file that is gone is told, not passed over
    media_svc.abs_path(found.items[0].path).unlink()
    folder, missing = mx.write(mx.plan(found, Naming(), ALL), tmp_path / "out", now=datetime(2026, 12, 27))
    assert (folder.name, missing) == ("Pictures and files 2026-12-27 (2)", 1)
    assert "missing" in list(load_workbook(folder / "media.xlsx").active.values)[1][-1]


def test_what_fails_leaves_no_half_folder(session, tmp_path, filled, monkeypatch):
    p = mx.plan(mx.gather(session), Naming(), ALL)
    monkeypatch.setattr(mx, "_list", lambda *a: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        mx.write(p, tmp_path / "out", now=datetime(2026, 12, 27))
    assert list((tmp_path / "out").iterdir()) == []


def test_confidential_ones_stay_out(session, filled):
    filled[0].confidential = 1
    session.flush()
    found = mx.gather(session)
    assert ({i.co_id for i in found.items}, mx.count(found.left_out, OWN)) == ({filled[1].id}, 1)
    found = mx.gather(session, privacy=RECORDS)
    assert {i.confidential for i in found.items if i.co_id == filled[0].id} == {"collection object"}


def test_a_confidential_photographer(session, filled):
    who = Person(full_name="Bea Hidden", confidential=1, created_at="x", updated_at="x")
    session.add(who)
    session.flush()
    session.query(Media).filter_by(relative_path=mx.gather(session).items[0].path).one().rights_holder_id = who.id
    session.flush()
    found = mx.gather(session)
    assert (len(found.items), mx.count(found.left_out, OWN)) == (2, 1)
    assert "photographer" in {i.confidential for i in mx.gather(session, privacy=RECORDS).items}


def test_a_confidential_photographer_known_by_name_only(session, filled):
    """As an iNaturalist photo has them, imported before they were added to People."""
    session.query(Media).filter_by(relative_path=mx.gather(session).items[0].path).one().creator = "Bea Hidden"
    session.add(Person(full_name="Bea Hidden", confidential=1, created_at="x", updated_at="x"))
    session.flush()
    assert (len(mx.gather(session).items), mx.count(mx.gather(session).left_out, OWN)) == (2, 1)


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


def test_names_on_a_sheet():
    files = [("collection_object", ".jpg"), ("collection_object", ".jpg"), ("collecting_event", ".jpg")]
    assert mx.sheet_names(files, "collection_object", "EXC-1", Naming()) == [
        "EXC-1_1.jpg", "EXC-1_2.jpg", "EXC-1_event.jpg"]
    assert mx.own_stem(Naming(without_number="leave_out"), None, "Curculio nucum") == "Curculio_nucum"
    assert mx.event_stem(Naming(), "event", "2024-05-11/2024-05-12", "Mittenwald, W 3") \
        == "event_2024-05-11-2024-05-12_Mittenwald,_W_3"


def test_sizes():
    assert [mx.size_text(x) for x in (0, 10, 412_000_000, 1_500_000, 2_300_000_000)] \
        == ["0 kB", "1 kB", "412 MB", "1.5 MB", "2.3 GB"]


def test_a_file_of_several_records_is_copied_once():
    items = [_item(n, f"EXC-{n}", path="aa/x.jpg") for n in range(1, 5)] + [
        _item(None, None, path="aa/x.jpg", of="collecting_event", record=("collecting_event", 7), words="Watzmann")]
    p = mx.plan(mx.Found(tuple(items)), Naming(), ALL, mx.SOURCES)
    assert [(n, len(i)) for n, i in p.files] == [("EXC-1_and_3_more.jpg", 5)]
    assert (p.size, p.records) == (1000, 5)
    assert _names(items[:2], Naming(after="taxon")) == ["Polydrusus_formosus_and_1_more.jpg"]
    # the first may be without a number
    p = mx.plan(mx.Found((_item(1, None, path="b/x.jpg"), _item(2, "A", path="b/x.jpg"))), Naming(without_number="leave_out"), ALL)
    assert [n for n, _ in p.files] == ["A_and_1_more.jpg"] and not p.left


def test_names_of_what_belongs_to_the_object():
    host = dict(of="association", record=("field_occurrence", 9), relationship="feeds on", words="cf. Quercus robur")
    event = dict(of="collecting_event", date="2024-05-11", words="Mittenwald, Kranzberg", taxon="")
    items = (_item(1, "EXC 1.2", path="h/x.jpg", **host), _item(1, "EXC 1.2"),
             _item(None, None, path="h/x.jpg", of="field_occurrence", record=("field_occurrence", 9)),
             _item(None, None, taxon="Quercus robur", of="field_occurrence", record=("field_occurrence", 8), date="2024-05"),
             _item(None, None, record=("collecting_event", 1), **event), _item(None, None, record=("collecting_event", 1), **event),
             _item(None, None, record=("collecting_event", 2), **event))
    p = mx.plan(mx.Found(items), Naming(), ALL, mx.SOURCES)
    assert [n for n, _ in p.files] == [
        "EXC 1.2.jpg", "EXC 1.2_feeds_on_cf_Quercus_robur.jpg", "event_2024-05-11_Mittenwald,_Kranzberg_1_1.jpg",
        "event_2024-05-11_Mittenwald,_Kranzberg_1_2.jpg", "event_2024-05-11_Mittenwald,_Kranzberg_2_1.jpg",
        "Quercus_robur_2024-05.jpg"]
    assert len(p.files[1][1]) == 1                  # the host's field occurrence is the same record
    assert len(mx.plan(mx.Found(items), Naming(), ALL).files) == 1


def test_names_for_taxonworks(tmp_path, monkeypatch):
    monkeypatch.setattr(media_svc, "media_dir", lambda: tmp_path)
    paths = [media_svc.store_bytes(x, "a.jpg")["relative_path"] for x in (b"1", b"2", b"3")]
    items = (_item(1, "EXC-1", path=paths[0]), _item(1, "EXC-1", path=paths[1]), _item(2, "EXC-2", path=paths[1]),
             _item(2, "EXC-2", path=paths[2]), _item(3, None), _item(4, "A/1"), _item(5, "B"), _item(6, "B"),
             _item(7, "C", confidential="specimen"), _item(8, "D", path="d.wav", kind="Sound"),
             _item(None, None, of="collecting_event", record=("collecting_event", 1)))
    p = mx.plan(mx.Found(items), Naming(after="taxonworks"), ALL, mx.SOURCES)
    assert [n for n, _ in p.files] == ["EXC-1.jpg", "2/EXC-1.jpg", "EXC-2.jpg"]
    assert sorted((i.co_id, why.split(": ")[1][:11]) for i, why in p.left) == [
        (3, "no catalog "), (4, "this number"), (5, "this number"), (6, "this number"), (7, "confidentia")]
    folder, missing = mx.write(p, tmp_path / "out", now=datetime(2026, 12, 27), after="taxonworks")
    assert folder.name == "Pictures for TaxonWorks 2026-12-27" and not missing
    assert (folder / "2" / "EXC-1.jpg").read_bytes() == b"2"
    rows = list(load_workbook(folder / "media.xlsx").active.values)
    assert [r[:3] + r[14:15] for r in rows[2:4]] == [
        ("2/EXC-1.jpg", "collection object", "EXC-1", None),
        ("2/EXC-1.jpg", "collection object", "EXC-2",
         "TaxonWorks shows it with EXC-1 only: add it to this one there by hand")]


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
    assert event.number == co.catalog_number and event.words == "Watzmann"
    assert _of(mx.gather(session, [], observation_ids=None)) == ["collecting_event", "field_occurrence"]


def test_confidential_ones_beside_the_object_stay_out(session, beside):
    co, host, oak = beside
    host.confidential = 1
    session.flush()
    found = mx.gather(session, [co.id], observation_ids=None)
    assert _of(found) == ["collecting_event"]
    assert mx.count(found.left_out, ["association"]) == mx.count(found.left_out, ["field_occurrence"]) == 1
    assert mx.count(found.left_out, OWN) == 0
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
    assert _of(found) == [] and mx.count(found.left_out, ["collecting_event"]) == 1


def test_a_number_of_several_collections_never_goes_to_taxonworks(session, filled):
    """Also where the other one has no picture, or is not chosen: TaxonWorks takes the first it finds."""
    co = next(c for c in filled if mx.gather(session, [c.id]).items)
    how = Naming(after="taxonworks")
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
    p = mx.plan(mx.Found(items), Naming(without_number="leave_out"), ALL, both)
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


def test_a_long_name_in_another_script_is_still_a_file_name(tmp_path):
    name = mx.event_stem(Naming(), "event", "2024-05-11/2024-05-12", "მცხეთა-მთიანეთი " * 12)
    assert len(name.encode()) <= 120
    (tmp_path / f"{'EXC-1_' * 5}{name}_and_12_more_01.jpg").touch()


def test_a_permit_says_what_is_not_among_the_files(session, beside, monkeypatch):
    """Objects still to check and field occurrences, but only those with files."""
    monkeypatch.setattr(mx.table_export, "source_ids", lambda s, _: (
        [], [i for i, in s.query(FieldOccurrence.id)], [i for i, in s.query(CollectionObject.id)]))
    found, everything = mx.gather(session, source="permit:1"), mx.gather(session, None)
    with_files = {i.co_id for i in everything.items if i.co_id}
    assert found.items == () and 0 < len(with_files) <= found.to_check < session.query(CollectionObject).count()
    assert mx.not_included(found.to_check, found.not_taken, " with files")[1] == \
        "1 field occurrence with files not included."


def test_what_settings_keep_from_taxonworks_stays_out_however_it_is_exported(session, filled, monkeypatch):
    """The pictures for TaxonWorks are never looser than Settings; the count names only ticked files."""
    from app.config import get_config
    from app.models import MediaAttachment
    monkeypatch.setattr(get_config(), "tw_export_nonconsent", "consented_only")
    monkeypatch.setattr(get_config(), "export_confidential_collector", "left_out")
    co = next(c for c in filled if any(i.of == "collection_object" for i in mx.gather(session, [c.id]).items))
    collector = Person(full_name="Ann Example", consent_approved=0, created_at="x", updated_at="x")
    session.add(collector)
    session.flush()
    co.collecting_event.recorded_by_id = collector.id
    for link in session.query(MediaAttachment).filter_by(collection_object_id=co.id):
        link.media.creator = "Ann Example"
    session.flush()
    session.expire_all()
    named = mx.table_export.Privacy(unasked=mx.table_export.NAMED)
    found = mx.gather(session, [co.id], privacy=named)
    assert mx.count(found.named_unasked, OWN) and not mx.count(found.named_unasked, ("field_occurrence",))
    assert mx.plan(found, Naming(), ALL).files
    p = mx.plan(found, Naming(after="taxonworks"), ALL)
    assert not p.files and {why for _, why in p.left} == {"left out: not for TaxonWorks (Settings)"}
