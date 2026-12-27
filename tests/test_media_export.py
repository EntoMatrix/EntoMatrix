"""Pictures and files under readable names (docs/export.md "Pictures and files")."""
from datetime import datetime

import pytest
from openpyxl import load_workbook

from app import config
from app.models import CollectionObject, Media, Person, TaxonDetermination
from app.services import media as media_svc, media_export as mx
from app.services.media_export import Item, Naming
from tests.test_explore import _fixture

ALL = set(mx.KINDS)


def _item(co_id, number, taxon="Polydrusus formosus", path="aa/x.jpg", kind="Image", size=1000, **more):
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
    # after the taxon the numbers go on over its specimens
    assert _names(items, Naming(after="taxon")) == [f"Polydrusus_formosus_{i}" for i in ("1.jpg", "2.jpg", "3.PNG")]


def test_from_ten_on_the_names_sort_well():
    names = _names([_item(1, "A", path=f"{i}/x.jpg") for i in range(10)])
    assert names[0] == "A_01.jpg" and names[-1] == "A_10.jpg" and names == sorted(names)


def test_without_a_catalog_number():
    items = [_item(1, None), _item(2, "EXC-1"), _item(3, "  ", taxon="Curculio")]
    p = mx.plan(mx.Found(tuple(items)), Naming(), ALL)
    assert sorted(n for n, _ in p.files) == ["Curculio.jpg", "EXC-1.jpg", "Polydrusus_formosus.jpg"]
    assert (p.by_taxon, p.nameless) == (2, ())
    p = mx.plan(mx.Found(tuple(items)), Naming(without_number="leave_out"), ALL)
    assert [n for n, _ in p.files] == ["EXC-1.jpg"] and {i.co_id for i in p.nameless} == {1, 3}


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
    assert rows[0][:4] == ("file", "catalogNumber", "collection", "scientificName") and "confidential" not in rows[0]
    assert rows[1][0] == f"{first}_1.jpg" and rows[1][5] == "view 1"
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
    assert ({i.co_id for i in found.items}, found.left_out) == ({filled[1].id}, 1)
    found = mx.gather(session, leave_out_records=False)
    assert {i.confidential for i in found.items if i.co_id == filled[0].id} == {"specimen"}


def test_a_confidential_photographer(session, filled):
    who = Person(full_name="Bea Hidden", confidential=1, created_at="x", updated_at="x")
    session.add(who)
    session.flush()
    session.query(Media).filter_by(relative_path=mx.gather(session).items[0].path).one().rights_holder_id = who.id
    session.flush()
    found = mx.gather(session)
    assert (len(found.items), found.left_out) == (2, 1)
    assert "photographer" in {i.confidential for i in mx.gather(session, leave_out_records=False).items}


def test_a_confidential_photographer_known_by_name_only(session, filled):
    """As an iNaturalist photo has them, imported before they were added to People."""
    session.query(Media).filter_by(relative_path=mx.gather(session).items[0].path).one().creator = "Bea Hidden"
    session.add(Person(full_name="Bea Hidden", confidential=1, created_at="x", updated_at="x"))
    session.flush()
    assert (len(mx.gather(session).items), mx.gather(session).left_out) == (2, 1)


def test_a_collector_without_consent_is_not_named_as_photographer(session, filled):
    collector = Person(full_name="Ann Example", consent_approved=0, created_at="x", updated_at="x")
    filled[0].collecting_event.recorded_by_person = collector
    first, second = [m for m in session.query(Media).order_by(Media.id)][:2]
    first.creator, second.creator = collector.full_name, "Somebody Else"
    session.flush()
    found = mx.gather(session, [filled[0].id])
    assert ({i.photographer for i in found.items}, found.unnamed) == ({"", "Somebody Else"}, 1)
    collector.consent_approved = 1
    session.flush()
    assert mx.gather(session, [filled[0].id]).unnamed == 0


def test_only_those_chosen(session, filled):
    assert {i.co_id for i in mx.gather(session, [filled[1].id]).items} == {filled[1].id}
    assert mx.gather(session, []).items == ()


def test_copies_saved_by_hand(tmp_path, monkeypatch):
    monkeypatch.setattr(media_svc, "media_dir", lambda: tmp_path / "media")
    a, b = (media_svc.store_bytes(x, "a.jpg")["relative_path"] for x in (b"one", b"two"))
    out = tmp_path / "out"
    assert [p.name for p in mx.save_copies([(a, "A_1.jpg"), (b, "A_2.jpg")], out)] == ["A_1.jpg", "A_2.jpg"]
    assert mx.save_copies([(a, "A_1.jpg")], out) == [out / "A_1.jpg"]                # there already
    assert mx.save_copies([(b, "A_1.jpg")], out) == [out / "A_1 (2).jpg"]            # another one: both stay
    assert (out / "A_1.jpg").read_bytes() == b"one"
    # all of a sheet: a folder of its own each time, as two specimens may be called the same
    assert [p.parent.name for _ in range(2) for p in mx.save_together([(a, "A_1.jpg")], out, "A")] == ["A", "A (2)"]
    with pytest.raises(FileNotFoundError):
        mx.save_together([("zz/gone.jpg", "x.jpg")], out, "B")
    assert not (out / "B").exists()
    with pytest.raises(FileNotFoundError):
        mx.save_copies([("zz/gone.jpg", "x.jpg")], out)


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
