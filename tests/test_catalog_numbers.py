"""Catalog numbers in their namespaces (migration 0091, docs/data_model.md "Catalog numbers")."""
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError

from app.models import CatalogNumber, CollectionObject, Namespace, Repository
from app.services import (batch_ops, catalog_numbers as cn, deleting, dwc_export, events, explore, record_find, repositories,
                          specimens)
from app.services.vocabularies import namespace_vocab

NOW = "2026-01-01T00:00:00Z"


@pytest.fixture
def repos(session):
    session.query(Repository).update({"is_default": 0})
    own = repositories.create_repository(session, collection_full_name="Num Own", collection_code="NOW", institution_code="NI")
    museum = repositories.create_repository(session, collection_full_name="Num Museum", collection_code="NMU", institution_code="NM")
    session.query(Repository).filter_by(id=own.id).update({"is_default": 1})
    return own, museum


def _object(session, repo, number=None):
    ev = events.create_collecting_event(session, event_date="2024-06-15", locality=f"Place of {number}")
    return specimens.create_collection_object(session, collecting_event_id=ev.id, catalog_number=number, repository_id=repo.id)


def _now(session, co):
    session.expire_all()
    return co.catalog_number, *cn.exported(co)


def test_every_collection_gets_a_namespace(session, repos):
    own, museum = repos
    names = [session.get(Namespace, cn.namespace_id(session, r.id)).name for r in repos]
    assert names == ["NOW", "NMU"] and own.namespace_id == cn.namespace_id(session, own.id)
    clash = repositories.create_repository(session, collection_full_name="NOW")           # called like the code of another
    assert session.get(Namespace, clash.namespace_id).name == "NOW (numbers)"
    with pytest.raises(IntegrityError, match="needs a namespace"), session.begin_nested():
        session.execute(text(f"UPDATE repository SET namespace_id = NULL WHERE id = {own.id}"))


def test_the_way_of_a_specimen(session, repos):
    """The table the user agreed to: own collection, museum, a number there, back again."""
    own, museum = repos
    co = _object(session, own, "NOW-00012")
    assert _now(session, co) == ("NOW-00012", "NOW-00012", None)

    batch_ops.apply_repository(session, source_repository_id=own.id, co_ids=[co.id], target_repository_id=museum.id)
    assert _now(session, co) == ("NOW-00012", None, "NOW-00012")
    specimens.update_collection_object(session, co.id, catalog_number="MU 0457", repository_id=museum.id)
    assert _now(session, co) == ("MU 0457", "MU 0457", "NOW-00012")
    with pytest.raises(ValueError, match="has the number MU 0457 in this collection already"):
        specimens.update_collection_object(session, co.id, catalog_number="MU 9")

    specimens.update_collection_object(session, co.id, repository_id=own.id)
    assert _now(session, co) == ("NOW-00012", "NOW-00012", "MU 0457")
    assert [r.number for r in cn.of(session, co.id)] == ["NOW-00012", "MU 0457"]                    # nothing twice


def test_moving_and_numbering_in_one_save(session, repos):
    own, museum = repos
    co = _object(session, own, "NOW-00020")
    specimens.update_collection_object(session, co.id, repository_id=museum.id, catalog_number="MU 20")
    assert _now(session, co) == ("MU 20", "MU 20", "NOW-00020")


def test_a_number_is_given_once_in_its_namespace(session, repos):
    own, museum = repos
    co = _object(session, own, "NOW-00030")
    specimens.update_collection_object(session, co.id, repository_id=museum.id)
    with pytest.raises(ValueError, match="NOW-00030 belongs to a collection object in Num Museum"):
        _object(session, own, "NOW-00030")
    with pytest.raises(IntegrityError, match="UNIQUE constraint failed: catalog_number"), session.begin_nested():     # nor past the app
        session.execute(text('INSERT INTO collection_object (collecting_event_id, repository_id, "dwc:catalogNumber", created_at, '
                             f"updated_at) VALUES ({co.collecting_event_id}, {own.id}, 'NOW-00030', '{NOW}', '{NOW}')"))
    deleting.delete(session, deleting.OBJECT, co.id)
    with pytest.raises(ValueError, match="NOW-00030 belonged to a collection object that was deleted"):
        _object(session, own, "NOW-00030")
    row = session.query(CatalogNumber).filter_by(number="NOW-00030").one()
    assert row.collection_object_id is None
    with pytest.raises(IntegrityError, match="stays used"), session.begin_nested():
        session.execute(text(f"DELETE FROM catalog_number WHERE id = {row.id}"))
    assert _object(session, museum, "NOW-00030")                              # the museum's own series is another one


@pytest.mark.parametrize("value", ["NULL", "'NOW-00099'"])
def test_a_number_cannot_be_exchanged_past_the_app(session, repos, value):
    co = _object(session, repos[0], "NOW-00040")
    with pytest.raises(IntegrityError, match="cannot be removed or exchanged"), session.begin_nested():
        session.execute(text(f'UPDATE collection_object SET "dwc:catalogNumber" = {value} WHERE id = {co.id}'))


def test_a_move_that_would_give_a_number_twice_moves_nothing(session, repos):
    own, museum = repos
    a, b = _object(session, own, "NOW-77"), _object(session, own, "NOW-78")
    _object(session, museum, "NOW-77")
    with pytest.raises(ValueError, match="1 of these catalog numbers cannot be used there: NOW-77 already exists"):
        batch_ops.apply_repository(session, source_repository_id=own.id, co_ids=[b.id, a.id], target_repository_id=museum.id)
    session.expire_all()
    assert a.repository_id == b.repository_id == own.id


def test_other_numbers_by_hand(session, repos):
    own, museum = repos
    co, other = _object(session, own, "NOW-00050"), _object(session, own, "NOW-00051")
    old = namespace_vocab.get_or_create(session, "Old Museum")
    row = cn.add_other(session, co.id, old.id, " 123 ")
    co.other_catalog_numbers = "ex coll. Smith 7"
    session.flush()
    assert _now(session, co) == ("NOW-00050", "NOW-00050", "123 | ex coll. Smith 7")
    with pytest.raises(ValueError, match="123 is used in the namespace Old Museum already"):
        cn.add_other(session, other.id, old.id, "123")
    assert cn.first_given(co).number == "NOW-00050"
    cn.remove_other(session, row.id)
    assert _now(session, co)[2] == "ex coll. Smith 7"
    with pytest.raises(ValueError, match="stays used"):
        cn.remove_other(session, cn.of(session, co.id)[0].id)
    batch_ops.apply_repository(session, source_repository_id=own.id, co_ids=[other.id], target_repository_id=museum.id)
    with pytest.raises(ValueError, match="MU 51 is a number of the collection it is in. Enter it as catalogNumber"):
        cn.add_other(session, other.id, museum.namespace_id, "MU 51")
    # A number of the museum known before it moved there: it goes by that one there.
    cn.add_other(session, co.id, museum.namespace_id, "MU 50")
    specimens.update_collection_object(session, co.id, repository_id=museum.id)
    assert _now(session, co)[:2] == ("MU 50", "MU 50")


def test_merging_never_changes_what_it_goes_by(session, repos):
    own, museum = repos
    co = _object(session, own, "NOW-00055")
    specimens.update_collection_object(session, co.id, repository_id=museum.id)
    old = namespace_vocab.get_or_create(session, "Old ledger")
    cn.add_other(session, co.id, old.id, "L 9")
    namespace_vocab.merge(session, museum.namespace_id, old.id)
    specimens.update_collection_object(session, co.id, repository_id=museum.id, individual_count=3)
    assert _now(session, co)[0] == "NOW-00055"
    assert museum.namespace_id not in cn.number_there(co)                       # so the form offers the field
    specimens.update_collection_object(session, co.id, catalog_number="L 9")
    assert _now(session, co)[:2] == ("L 9", "L 9") and museum.namespace_id in cn.number_there(co)


def test_merging_gives_no_number_unasked(session, repos):
    own, museum = repos
    co, old = _object(session, museum), namespace_vocab.get_or_create(session, "Old box")
    cn.add_other(session, co.id, old.id, "B 9")
    wrong = cn.add_other(session, co.id, old.id, "B 8")
    namespace_vocab.merge(session, museum.namespace_id, old.id)
    session.expire_all()
    specimens.update_collection_object(session, co.id, repository_id=museum.id, individual_count=2)
    assert _now(session, co) == (None, None, "B 9 | B 8") and museum.namespace_id not in cn.number_there(co)
    cn.remove_other(session, wrong.id)                                         # still possible
    with pytest.raises(ValueError, match="It has the number B 9 in this collection already"):
        specimens.update_collection_object(session, co.id, catalog_number="B 10")
    specimens.update_collection_object(session, co.id, catalog_number="B 9")
    assert _now(session, co) == ("B 9", "B 9", None)
    before = dwc_export.occurrence_row(session, co)["occurrenceID"]
    specimens.update_collection_object(session, co.id, repository_id=own.id, catalog_number="NOW-9")
    session.expire_all()
    assert dwc_export.occurrence_row(session, co)["occurrenceID"] == before == "NM:NMU:B 9"


def test_one_of_several_numbers_there_can_be_chosen(session, repos):
    own, museum = repos
    co, old = _object(session, own, "NOW-00056"), namespace_vocab.get_or_create(session, "Old list")
    specimens.update_collection_object(session, co.id, repository_id=museum.id)
    for n in ("L 1", "L 2"):
        cn.add_other(session, co.id, old.id, n)
    namespace_vocab.merge(session, museum.namespace_id, old.id)
    session.expire_all()
    specimens.update_collection_object(session, co.id, catalog_number="L 2")
    assert _now(session, co) == ("L 2", "L 2", "NOW-00056 | L 1")
    sharing = repositories.create_repository(session, collection_full_name="Num Sharing", collection_code="NSH")
    namespace_vocab.merge(session, museum.namespace_id, sharing.namespace_id)
    session.expire_all()
    with pytest.raises(ValueError, match="never exchanged"):                   # nor on the way to one that shares it
        specimens.update_collection_object(session, co.id, repository_id=sharing.id, catalog_number="L 1")


def test_a_number_from_elsewhere_is_not_read_with_this_collections_code(session, repos):
    own, museum = repos
    old = namespace_vocab.get_or_create(session, "Old shelf")
    a, b = _object(session, museum, "0457"), _object(session, museum, "12")
    cn.add_other(session, a.id, old.id, "12")
    assert record_find.numbers(session)["NMU-12"] == [b.id]
    assert sorted(record_find.numbers(session)["12"]) == [a.id, b.id]
    cn.add_other(session, b.id, old.id, "NMU-12")
    assert record_find.numbers(session)["NMU-12"] == [b.id]


def test_it_is_found_by_any_number(session, repos):
    own, museum = repos
    co, plain = _object(session, own, "NOW-00060"), _object(session, own, "NOW-00061")
    specimens.update_collection_object(session, co.id, repository_id=museum.id, catalog_number="MU 60")
    for number in ("NOW-00060", "MU 60"):
        assert [r.co_id for r in record_find.find(session, number)] == [co.id]
        row = next(r for r in specimens.recent_specimens(session) if r.collection_object_id == co.id)
        assert number in (row.catalog_number, *row.other_numbers)
        groups = [{"op": "and", "facets": [{"kind": "catalog_numbers", "key": (number,)}]}]
        assert [r.co_id for r in explore.query_specimens(session, groups)] == [co.id]
        assert number in [f.label for f in explore.search_facets(session, number)]
        assert batch_ops.known_catalog_numbers(session, number) == ([number], [])
    assert plain.id not in [r.co_id for r in record_find.find(session, "NOW-00060")]


def test_a_collection_that_gave_numbers_stays(session, repos):
    own, museum = repos
    co = _object(session, museum, "NMU-1")
    specimens.update_collection_object(session, co.id, repository_id=own.id, catalog_number="NOW-1")
    with pytest.raises(ValueError, match="has given 1 catalog number"):
        repositories.delete_repository(session, museum.id)
    empty = repositories.create_repository(session, collection_full_name="Num Empty")
    repositories.delete_repository(session, empty.id)


def test_the_next_number_passes_over_what_was_used(session, repos):
    _, museum = repos
    for n in ("NMU-0045", "NMU-0046"):
        co = _object(session, museum, n)
    deleting.delete(session, deleting.OBJECT, co.id)
    assert specimens.next_catalog_number(session, museum.id, "NMU-") == ("NMU-", "NMU-0047")


def test_two_collections_share_a_namespace_after_merging(session, repos):
    own, museum = repos
    _object(session, own, "NOW-5")
    mine = _object(session, museum, "NOW-5")
    ids = own.namespace_id, museum.namespace_id
    with pytest.raises(ValueError, match="1 number is in both: NOW-5"):
        namespace_vocab.merge(session, *ids)
    third = repositories.create_repository(session, collection_full_name="Num Third", collection_code="NTH")
    _object(session, third, "6")
    namespace_vocab.merge(session, ids[1], third.namespace_id)
    session.expire_all()
    assert third.namespace_id == museum.namespace_id == mine.catalog_numbers[0].namespace_id
    with pytest.raises(ValueError, match="6 belongs to a collection object in Num Third"):
        _object(session, museum, "6")
    with pytest.raises(ValueError, match="still used"):
        namespace_vocab.delete(session, own.namespace_id)


def test_the_row_for_taxonworks_keeps_its_identity(session, repos):
    own, museum = repos
    co = _object(session, own, "NOW-00070")
    session.expire_all()
    row = dwc_export.occurrence_row(session, co)
    assert (row["occurrenceID"], row[dwc_export.NUMBER_NAMESPACE]) == ("NI:NOW:NOW-00070", "")
    specimens.update_collection_object(session, co.id, repository_id=museum.id)
    session.expire_all()
    row = dwc_export.occurrence_row(session, co)                              # not numbered there yet: in its own namespace
    assert (row["occurrenceID"], row["catalogNumber"], row[dwc_export.NUMBER_NAMESPACE], row["collectionCode"]) == (
        "NI:NOW:NOW-00070", "NOW-00070", "NOW", "NMU")
    specimens.update_collection_object(session, co.id, catalog_number="NMU-70")
    session.expire_all()
    row = dwc_export.occurrence_row(session, co)
    assert (row["occurrenceID"], row["catalogNumber"], row[dwc_export.NUMBER_NAMESPACE]) == ("NI:NOW:NOW-00070", "NMU-70", "")


def test_the_first_collection_has_no_codes(session, repos):
    from app.services import dwc_export as dw
    plain = repositories.create_repository(session, collection_full_name="Num Plain")
    co = _object(session, plain, "P-1")
    specimens.update_collection_object(session, co.id, repository_id=repos[1].id, catalog_number="NMU-90")
    session.expire_all()
    said = [p.message for p in dw._validate_row(dw.occurrence_row(session, co)) if p.column == "occurrenceID"]
    assert len(said) == 1 and "because the collection that gave its first number has no" in said[0]


def test_it_keeps_its_occurrence_id_in_a_collection_without_codes(session, repos):
    plain = repositories.create_repository(session, collection_full_name="Num Bare", collection_code="NBA")
    co = _object(session, repos[0], "NOW-00075")
    specimens.update_collection_object(session, co.id, repository_id=plain.id)
    session.expire_all()
    row = dwc_export.occurrence_row(session, co)
    assert row["occurrenceID"] == "NI:NOW:NOW-00075"
    said = [p.message for p in dwc_export._validate_row(row) if p.column == "institutionCode"]      # not uploaded like that
    assert len(said) == 1 and "the collection it is in has no institutionCode" in said[0]


def test_taxonworks_knows_it_by_an_earlier_number(session, repos):
    from app.services import tw_compare
    own, museum = repos
    co = _object(session, own, "NOW-00080")
    specimens.update_collection_object(session, co.id, repository_id=museum.id, catalog_number="NMU-80")
    session.expire_all()
    entry = tw_compare.TwCatalogEntry(catalog_number="NOW-00080", identifier="00080", tw_object_id=9, namespace_id=1, namespace_short_name="NOW")
    index = tw_compare.CatalogIndex(entries=(entry,), by_catalog_number={"NOW-00080": (entry,)})
    assert tw_compare.number_there(co, index) == "NOW-00080"
    found = tw_compare.compare_repository(session, {}, repository_id=museum.id, index=index)
    assert not found.not_on_tw and not found.collection_mismatch                 # never uploaded a second time
    ours = tw_compare.compare_repository(session, {}, repository_id=own.id, index=index)
    assert [(r.catalog_number, r.local_collection) for r in ours.moved] == [("NOW-00080", "NMU")] and not ours.orphaned


def test_a_shared_namespace_is_no_wrong_collection(session, repos):
    from app.services import tw_compare
    own, museum = repos
    here, there = _object(session, own, "NOW-1"), _object(session, museum, "NOW-2")
    repositories.update_repository(session, museum.id, collection_full_name="Num Museum", collection_code="NMU",
                                   institution_code="NM", catalog_number_prefix="NOW-")
    namespace_vocab.merge(session, own.namespace_id, museum.namespace_id)
    session.expire_all()
    entries = tuple(tw_compare.TwCatalogEntry(catalog_number=f"NOW-{i}", identifier=str(i), tw_object_id=i, namespace_id=1,
                                              namespace_short_name="NOW") for i in (1, 2, 3))
    index = tw_compare.CatalogIndex(entries=entries, by_catalog_number={e.catalog_number: (e,) for e in entries})
    for repo in repos:
        found = tw_compare.compare_repository(session, {}, repository_id=repo.id, index=index)
        assert not found.collection_mismatch and not found.moved
        assert [r.catalog_number for r in found.orphaned] == ["NOW-3"]


def test_the_numbers_there_were_before(tmp_path):
    from alembic.command import downgrade, upgrade
    from alembic.config import Config
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{tmp_path / 'old.db'}")
    upgrade(cfg, "0090")
    engine = create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    with engine.begin() as c:
        for repo in ((901, "A", "AB"), (902, "B", None), (903, "AB", None), (904, "C", None)):
            c.execute(text('INSERT INTO repository (id, collection_full_name, "dwc:collectionCode", created_at, updated_at) '
                           f"VALUES (:i, :n, :c, '{NOW}', '{NOW}')"), dict(zip("inc", repo)))
        c.execute(text("UPDATE repository SET catalog_number_prefix = 'AB-' WHERE id = 903"))
        c.execute(text("UPDATE repository SET is_default = (id = 901)"))
        for code in ("AB-1", "AB-2", "AB-9"):                                   # the app gave them out for A
            c.execute(text("INSERT INTO label_code (code, status, created_at, updated_at) VALUES (:c, 'assigned', :t, :t)"),
                      {"c": code, "t": NOW})
        for i, (repo, number) in enumerate(((902, "AB-1"), (902, "AB-2"), (901, "AB-2"), (902, "ABC-3"), (902, None),
                                            (902, "AB-9"), (904, "AB-9"), (904, "X-1"), (903, "AB-7")), 1):
            c.execute(text('INSERT INTO collection_object (id, repository_id, "dwc:catalogNumber", created_at, updated_at) '
                           "VALUES (:i, :r, :n, :t, :t)"), {"i": i, "r": repo, "n": number, "t": NOW})
    engine.dispose()
    upgrade(cfg, "head")
    with engine.begin() as c:
        rows = c.execute(text('SELECT c."dwc:catalogNumber", collection_object_id, n.name, repository_id FROM catalog_number c '
                              "JOIN namespace n ON n.id = c.namespace_id ORDER BY collection_object_id")).fetchall()
        assert [tuple(r) for r in rows] == [
            ("AB-1", 1, "AB", 901),                 # given away
            ("AB-2", 2, "B", 902),                  # A has given this one to another object
            ("AB-2", 3, "AB", 901), ("ABC-3", 4, "B", 902),
            ("AB-9", 6, "AB", 901), ("AB-9", 7, "C", 904),              # both given away: only one can be A's
            ("X-1", 8, "C", 904), ("AB-7", 9, "AB (numbers)", 903)]     # numbered like this itself
        assert c.execute(text("SELECT n.name FROM repository r JOIN namespace n ON n.id = r.namespace_id WHERE r.id > 900 "
                              "ORDER BY r.id")).scalars().all() == ["AB", "B", "AB (numbers)", "C"]
    engine.dispose()
    downgrade(cfg, "0090")
