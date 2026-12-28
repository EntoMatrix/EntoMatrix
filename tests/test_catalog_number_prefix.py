"""The prefix of the catalog numbers (migrations 0075, 0092, 0093), whether they are counted up (0076), and "+1"."""
import pytest
from alembic.command import downgrade, upgrade
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import app.services.repositories as repo_svc
from app.models import LabelCode, Namespace, CollectionObject
from app.services import bulk_import, catalog_numbers, events, identifiers, labels, specimens
from app.services.vocabularies import namespace_vocab


@pytest.fixture
def migrated(tmp_path):
    url = f"sqlite:///{tmp_path / 't.db'}"
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", url)
    upgrade(cfg, "head")
    return cfg, create_engine(url)


def test_service_keeps_a_separating_space_and_drops_a_blank(migrated):
    with Session(migrated[1]) as s:
        r = repo_svc.create_repository(s, collection_full_name="A", catalog_number_prefix=" NHMW ")
        assert repo_svc.catalog_number_settings(s, "A") == ("NHMW ", False)
        repo_svc.update_repository(s, r.id, collection_full_name="A", catalog_number_prefix="  ",
                                   catalog_number_incremental=True)
        assert catalog_numbers.prefix(s, r.namespace_id) == ""
        assert repo_svc.catalog_number_settings(s, "A") == ("", True)
        assert repo_svc.catalog_number_settings(s, "nobody") == ("", False)


def test_migration_keeps_the_table_and_its_rows(migrated):
    cfg, engine = migrated
    now = "2026-01-01T00:00:00"
    with engine.begin() as c:
        c.execute(text("INSERT INTO repository (collection_full_name, created_at, updated_at) "
                       "VALUES ('A', :n, :n)"), {"n": now})
        with pytest.raises(IntegrityError):
            c.execute(text("UPDATE namespace SET catalog_number_prefix = ' '"))
        with pytest.raises(IntegrityError):
            c.execute(text("UPDATE repository SET catalog_number_incremental = 2"))
    engine.dispose()

    def state():
        with engine.connect() as c:
            sql = c.execute(text("SELECT sql FROM sqlite_master WHERE name = 'repository'")).scalar()
            return (c.execute(text("SELECT count(*) FROM repository")).scalar(),
                    "STRICT" in sql, "catalog_number_incremental" in sql,
                    c.execute(text("SELECT count(*) FROM sqlite_master WHERE tbl_name = "
                                   "'repository'")).scalar())
    n, strict, has, objects = state()
    assert strict and has
    engine.dispose()
    downgrade(cfg, "0074")
    assert state() == (n, True, False, objects - 4)           # without the two triggers of 0091 and of 0093
    engine.dispose()
    upgrade(cfg, "head")
    assert state() == (n, True, True, objects)


@pytest.mark.parametrize("numbers, stem, expected", [
    (["MHC-0045"], "MHC-", "MHC-0046"),
    (["MHC-0099"], "MHC-", "MHC-0100"),
    (["MHC-99"], "MHC-", "MHC-100"),
    (["MHC-99999", "MHC-0045"], "MHC-", "MHC-0046"),       # the last one, not the highest
    (["MHC-0045", "alt 5", None, "MHC-x"], "MHC-", "MHC-0046"),
    (["mhc-7"], "MHC-", None),
    (["X2999"], "X2", "X21000"),                           # the prefix itself never counts
    (["alt 5"], "", "alt 6"),
    ([], "", None),
])
def test_next_catalog_number(migrated, numbers, stem, expected):
    from app.models import CollectionObject
    from app.services.catalog_numbers import why_not
    from app.services.specimens import next_catalog_number
    with Session(migrated[1]) as s:
        r, other = (repo_svc.create_repository(s, collection_full_name=n) for n in "AB")
        for repo, n in [(r, n) for n in numbers] + [(other, "MHC-7000")]:
            s.add(CollectionObject(repository_id=repo.id, catalog_number=n,
                                   basis_of_record="PreservedSpecimen"))
            s.flush()
        found = next_catalog_number(s, r.id, stem)
        assert (found and found[1]) == expected
        assert not why_not(s, r.id, "MHC-7000")
        assert why_not(s, other.id, "MHC-7000")


@pytest.mark.parametrize("numbers, stem, expected", [
    (["45", "46", "alt 5"], "", ("", "47")),
    (["EXM-12", "EXM-old-5"], "EXM-", ("EXM-", "EXM-13")),
    (["EXM-0500", "98"], "", ("", "99")),
    (["alt 5"], "", None),
])
def test_a_running_series_ignores_other_numbers(migrated, numbers, stem, expected):
    from app.models import CollectionObject
    from app.services.specimens import next_catalog_number
    with Session(migrated[1]) as s:
        r = repo_svc.create_repository(s, collection_full_name="A")
        for n in numbers:
            s.add(CollectionObject(repository_id=r.id, catalog_number=n,
                                   basis_of_record="PreservedSpecimen"))
            s.flush()
        assert next_catalog_number(s, r.id, stem, strict=True) == expected


@pytest.mark.parametrize("prefix, typed, number", [
    ("MHC-", "0457", "MHC-0457"), ("MHC-", " MHC-0457 ", "MHC-0457"), ("MHC-", "mhc-0457", "MHC-0457"),
    ("MHC-", "", ""), ("MHC-", "MHC-", ""), ("NHMW ", "NHMW", ""), ("NHMW ", "NHMW 12", "NHMW 12"), ("NHMW ", "12", "NHMW 12"),
    ("20", "2002", "202002"), ("M", "m12", "M12"), ("NHMW", "NHMW12345", "NHMW12345"), ("NHMW", "12345", "NHMW12345"), ("NHM", "NHMW 5", "NHMNHMW 5"), ("20", "", ""), ("ZFMK20", "ZFMK20123", "ZFMK20123"), ("ZFMK20", " zfmk20123", "ZFMK20123"), ("ZFMK20", "123", "ZFMK20123"),
    ("ZFMK20", "20123", "ZFMK2020123"), ("ZFMK20", "ZFMK20", ""), ("2024 ", "2024 12", "2024 12"), ("2024 ", "2024", "2024 2024"), ("2024 ", "2024 2024", "2024 2024"), ("2024 ", "", ""), ("", "abcd", "abcd"), ("", None, "")])
def test_the_prefix_stands_there_once(prefix, typed, number):
    assert catalog_numbers.full(prefix, typed) == number


@pytest.fixture
def museum(migrated):
    with Session(migrated[1]) as s:
        r = repo_svc.create_repository(s, collection_full_name="Museum", collection_code="MUS", catalog_number_prefix="MUS-")
        yield s, r, events.create_collecting_event(s, event_date="2024-06-15", locality="Here").id


def _new(s, r, ev, number):
    return specimens.create_collection_object(s, collecting_event_id=ev, catalog_number=number, repository_id=r.id)


def test_a_new_number_begins_with_the_prefix(museum):
    s, r, ev = museum
    assert _new(s, r, ev, "MUS-1") and _new(s, r, ev, None)
    with pytest.raises(ValueError, match="77 does not begin with MUS-, as every number of MUS does"):
        _new(s, r, ev, "77")
    with pytest.raises(ValueError, match="only the prefix"):
        _new(s, r, ev, "MUS-")
    with pytest.raises(IntegrityError, match="begins with the prefix"), s.begin_nested():            # nor past the app
        s.add(CollectionObject(collecting_event_id=ev, repository_id=r.id, catalog_number="77", created_at="x", updated_at="x"))
        s.flush()


def test_the_numbers_there_are_stay_and_a_moved_object_keeps_its_own(museum):
    s, r, ev = museum
    other = repo_svc.create_repository(s, collection_full_name="Other")
    old, moved = _new(s, other, ev, "77"), _new(s, other, ev, "78")
    repo_svc.update_repository(s, other.id, collection_full_name="Other", catalog_number_prefix="OT ")
    specimens.update_collection_object(s, old.id, individual_count=2)
    specimens.update_collection_object(s, moved.id, repository_id=r.id)
    assert (old.catalog_number, moved.catalog_number) == ("77", "78")
    with pytest.raises(ValueError, match="does not begin with MUS-"):
        specimens.update_collection_object(s, moved.id, catalog_number="5")
    specimens.update_collection_object(s, moved.id, catalog_number="MUS-5")
    assert moved.catalog_number == "MUS-5"


def test_another_number_by_hand_has_it_too_and_the_form_is_told_before(museum):
    s, r, ev = museum
    other = repo_svc.create_repository(s, collection_full_name="Other")
    co, has = _new(s, other, ev, "77"), _new(s, r, ev, "MUS-1")
    ns = r.namespace_id
    def why(number, **k):
        return catalog_numbers.why_not_other(s, ns, number, co_id=co.id, repository_id=k.get("repo", other.id))
    assert why("MUS-2") is None
    assert "does not begin with MUS-" in why("2")
    assert why("MUS-1") == f"MUS-1 is used in the namespace MUS already, by collection object #{has.id}"
    assert "Enter it as catalogNumber" in why("MUS-2", repo=r.id)                                   # about to be moved there
    ledger = namespace_vocab.get_or_create(s, "Old ledger")
    catalog_numbers.add_other(s, co.id, ledger.id, "abc")
    assert "by this collection object" in catalog_numbers.why_not_other(s, ledger.id, "abc", co_id=co.id)
    assert catalog_numbers.collections_of(s)["MUS"] == "Museum"
    assert not {"Other", "Old ledger"} & set(catalog_numbers.collections_of(s))


def _own(s, prefix=None):
    own = repo_svc.create_repository(s, collection_full_name="Mine", collection_code="MINE", catalog_number_prefix=prefix)
    repo_svc.set_default(s, own.id)
    return own


def test_the_own_collection_follows_the_same_rule(museum):
    s, r, ev = museum
    own = _own(s)
    assert catalog_numbers.prefix(s, own.namespace_id) == "MINE-"               # it had none: from its code, once
    assert repo_svc.prefix_as_default(s, own.id) is repo_svc.prefix_as_default(s, r.id) is None
    assert identifiers.reserve_sequential_codes(s, "MINE-", 1)[1] == ["MINE-00001"]
    with pytest.raises(ValueError, match="does not begin with MINE-"):
        _new(s, own, ev, "77")
    with pytest.raises(IntegrityError, match="begins with the prefix"), s.begin_nested():
        s.execute(text("INSERT INTO catalog_number (namespace_id, \"dwc:catalogNumber\", created_at, updated_at) "
                       "VALUES (:n, '77', 'x', 'x')"), {"n": own.namespace_id})

    def change(**new):
        repo_svc.update_repository(s, own.id, **{"collection_full_name": "Mine", "collection_code": "MINE", **new})
    change(collection_code="OTHER", catalog_number_prefix="MINE-")              # the code no longer counts
    assert repo_svc.catalog_number_settings(s, "Mine")[0] == "MINE-"
    for wrong, why in ((None, "needs a catalog number prefix"), ("M2", "cannot end with a digit")):
        with pytest.raises(ValueError, match=why):
            change(catalog_number_prefix=wrong)
    with pytest.raises(IntegrityError, match="needs a prefix"), s.begin_nested():
        s.execute(text("UPDATE namespace SET catalog_number_prefix = NULL WHERE id = :n"), {"n": own.namespace_id})

    change(catalog_number_prefix="NEW ")                                        # what is reserved is perhaps printed
    assert _new(s, own, ev, "MINE-00001").catalog_number == "MINE-00001"
    with pytest.raises(ValueError, match="does not begin with NEW"):
        _new(s, own, ev, "MINE-00002")
    assert identifiers.reserve_sequential_codes(s, "NEW ", 1)[1] == ["NEW 00001"]
    s.add(LabelCode(code="MINE-00009"))
    s.flush()
    assert catalog_numbers.reserved_before(s, own.namespace_id) == {"MINE-00009", "MINE-00001"}
    assert catalog_numbers.reserved_before(s, r.namespace_id) == frozenset()    # not the own collection
    _new(s, own, ev, "NEW 00001")
    shown = [identifiers.format_catalog_display(row.collection_code, row.catalog_number, row.prefix)
             for row in specimens.recent_specimens(s, limit=1)]
    assert shown == ["NEW 00001"]                                               # not as if it came from elsewhere
    for begins, code in (("mine-", "MINE-00009"), ("MIN", "MINE-00009")):       # other letters, or a shorter one
        change(catalog_number_prefix=begins)
        assert code in catalog_numbers.reserved_before(s, own.namespace_id), begins
    change(catalog_number_prefix="NEW ")
    names = repo_svc.name_map(s)
    assert labels._collection_of("NEW 00001", names) == "Mine" and labels._collection_of("MUS-1", names) == "Museum"


def test_a_collection_that_becomes_the_own_one_keeps_its_prefix(museum):
    s, r, ev = museum
    repo_svc.update_repository(s, r.id, collection_full_name="Museum", collection_code="MUS", catalog_number_prefix="OLD-")
    repo_svc.set_default(s, r.id)
    assert catalog_numbers.prefix(s, r.namespace_id) == "OLD-"
    assert _new(s, r, ev, "OLD-00001").catalog_number == "OLD-00001"
    plain = repo_svc.create_repository(s, collection_full_name="Plain", collection_code="PL")
    repo_svc.create_repository(s, collection_full_name="Wet", namespace_id=plain.namespace_id)
    with pytest.raises(ValueError, match="also be that of Wet"):                # none is given to another unasked
        repo_svc.set_default(s, plain.id)
    assert repo_svc.get_default(s).id == r.id


def test_a_prefix_with_a_wildcard_finds_only_its_own_numbers(museum):
    s, r, ev = museum
    s.add(LabelCode(code="MUSX00077"))
    s.flush()
    assert identifiers.reserve_sequential_codes(s, "MUS_", 1)[1] == ["MUS_00001"]


def test_codes_that_differ_only_in_case_and_prefixes_that_are_the_same(museum):
    s, r, _ = museum
    with pytest.raises(ValueError, match="differs only in upper and lower case from 'MUS' of 'Museum'"):
        repo_svc.create_repository(s, collection_full_name="Second", collection_code="mus")
    second = repo_svc.create_repository(s, collection_full_name="Second", catalog_number_prefix="mus-")
    assert repo_svc.same_prefix(s, "MUS-", r.id) == ["Second"] and repo_svc.same_prefix(s, "MUS-", None) == ["Museum", "Second"]
    assert repo_svc.same_prefix(s, "", None) == []
    with pytest.raises(ValueError, match="different prefixes: “MUS-” and “mus-”"):
        namespace_vocab.merge(s, r.namespace_id, second.namespace_id)
    repo_svc.update_repository(s, second.id, collection_full_name="Second", catalog_number_prefix="MUS-")
    namespace_vocab.merge(s, r.namespace_id, second.namespace_id)
    s.expire_all()
    assert repo_svc.same_prefix(s, "MUS-", r.id) == []                                              # one series now
    s.execute(text("UPDATE repository SET \"dwc:collectionCode\" = 'mus' WHERE id = :i"), {"i": second.id})      # from before
    s.expire_all()
    repo_svc.update_repository(s, second.id, collection_full_name="Second again", collection_code="mus")


def test_a_merge_keeps_the_prefix_and_changes_none_unasked(museum):
    s, r, ev = museum
    plain = repo_svc.create_repository(s, collection_full_name="Plain")
    with pytest.raises(ValueError, match="“MUS-” and none"):
        namespace_vocab.merge(s, plain.namespace_id, r.namespace_id)
    ledger = namespace_vocab.get_or_create(s, "Old ledger")                     # no collection: it has no say
    namespace_vocab.merge(s, ledger.id, r.namespace_id)
    s.expire_all()
    assert r.namespace_id == ledger.id and catalog_numbers.prefix(s, ledger.id) == "MUS-"


def test_sharing_with_the_own_collection_is_sharing_its_prefix(museum):
    s, r, ev = museum
    own = _own(s)
    with pytest.raises(ValueError, match="“MINE-” and “MUS-”"):
        namespace_vocab.merge(s, own.namespace_id, r.namespace_id)
    repo_svc.update_repository(s, r.id, collection_full_name="Museum", collection_code="MUS", catalog_number_prefix="MINE-")
    namespace_vocab.merge(s, own.namespace_id, r.namespace_id)
    s.expire_all()
    assert repo_svc.catalog_number_settings(s, "Museum")[0] == repo_svc.catalog_number_settings(s, "Mine")[0] == "MINE-"
    assert catalog_numbers.overview(s)[own.namespace_id] == {"collections": "Mine | Museum", "prefix": "MINE-"}


def test_an_import_row_without_the_prefix_is_refused(museum):
    s, r, _ = museum
    def row(number):
        return bulk_import.stage_occurrence_row(
            s, {"catalogNumber": number, "collection": "Museum", "scientificName": "Carabus auratus", "family": "Carabidae"}, "ICZN")
    assert "does not begin with MUS-" in row("12").error_message and row("12").status == "errored"
    assert "MUS-" not in (row("MUS-12").error_message or "")


def test_the_prefix_moves_to_the_namespace(tmp_path):
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{tmp_path / 'old.db'}")
    upgrade(cfg, "0091")
    engine = create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    now = "2026-01-01T00:00:00Z"
    with engine.begin() as c:
        for i, prefix in ((901, "A-"), (902, "B-"), (903, "B-"), (904, "C-"), (905, "D-"), (906, None), (907, "E-"), (908, None)):
            c.execute(text("INSERT INTO repository (id, collection_full_name, catalog_number_prefix, created_at, updated_at) "
                           "VALUES (:i, :n, :p, :t, :t)"), {"i": i, "n": f"R{i}", "p": prefix, "t": now})
        for keep, absorbed in ((902, 903), (904, 905), (907, 908)):            # they share a namespace
            c.execute(text("UPDATE repository SET namespace_id = (SELECT namespace_id FROM repository WHERE id = :k) "
                           "WHERE id = :a"), {"k": keep, "a": absorbed})
    engine.dispose()
    upgrade(cfg, "head")
    with engine.connect() as c:
        assert [tuple(r) for r in c.execute(text(
            "SELECT r.id, n.catalog_number_prefix FROM repository r JOIN namespace n ON n.id = r.namespace_id "
            "WHERE r.id > 900 ORDER BY r.id"))] == [
                (901, "A-"), (902, "B-"), (903, "B-"), (904, None), (905, None), (906, None), (907, None), (908, None)]
    engine.dispose()
    downgrade(cfg, "0091")
    with engine.connect() as c:
        assert c.execute(text("SELECT catalog_number_prefix FROM repository WHERE id = 903")).scalar() == "B-"


def test_the_own_collection_is_written_down_from_its_code(tmp_path):
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{tmp_path / 'old.db'}")
    upgrade(cfg, "0092")
    engine = create_engine(f"sqlite:///{tmp_path / 'old.db'}")

    def begins():
        with engine.connect() as c:
            found = c.execute(text("SELECT n.catalog_number_prefix FROM repository r JOIN namespace n ON n.id = r.namespace_id "
                                   "WHERE r.id = 901")).scalar()
        engine.dispose()
        return found
    with engine.begin() as c:
        c.execute(text("UPDATE repository SET is_default = 0"))
        c.execute(text("INSERT INTO repository (id, collection_full_name, \"dwc:collectionCode\", is_default, created_at, "
                       "updated_at) VALUES (901, 'Mine', 'MINE', 1, 'x', 'x')"))
        c.execute(text("INSERT INTO catalog_number (namespace_id, \"dwc:catalogNumber\", created_at, updated_at) "
                       "SELECT namespace_id, 'old 5', 'x', 'x' FROM repository WHERE id = 901"))
    engine.dispose()
    upgrade(cfg, "head")
    assert begins() == "MINE-"
    with engine.connect() as c:                                                 # what is there stays
        assert c.execute(text("SELECT count(*) FROM catalog_number WHERE \"dwc:catalogNumber\" = 'old 5'")).scalar() == 1
    engine.dispose()
    downgrade(cfg, "0092")
    assert begins() is None


def test_deleting_a_collection_takes_its_empty_namespace_along(museum):
    s, r, ev = museum
    new = repo_svc.create_repository(s, collection_full_name="Typo", catalog_number_prefix="TY-")
    s.refresh(new)
    space = new.namespace_id
    assert catalog_numbers.overview(s)[space] == {"collections": "Typo", "prefix": "TY-"}
    repo_svc.delete_repository(s, new.id)
    assert space not in catalog_numbers.overview(s)
    sharing = repo_svc.create_repository(s, collection_full_name="Second", catalog_number_prefix="MUS-")
    s.refresh(sharing)
    namespace_vocab.merge(s, r.namespace_id, sharing.namespace_id)
    s.expire_all()
    repo_svc.delete_repository(s, sharing.id)
    assert catalog_numbers.overview(s)[r.namespace_id] == {"collections": "Museum", "prefix": "MUS-"}


@pytest.mark.parametrize("code, name, called", [
    (None, "New one", "New one"), ("NEW", "New one", "NEW"), (None, "Ledger", "Ledger (numbers)"),
    (None, "MUSEUM X", "MUSEUM X (numbers 2)")])
def test_the_namespace_said_beforehand_is_the_one_that_is_made(museum, code, name, called):
    s, r, ev = museum
    namespace_vocab.get_or_create(s, "Ledger")
    namespace_vocab.get_or_create(s, "MUSEUM X (numbers)")
    namespace_vocab.update(s, r.namespace_id, name="MUSEUM X")
    assert catalog_numbers.name_of_new(s, code, name) == called
    new = repo_svc.create_repository(s, collection_full_name=name, collection_code=code)
    assert s.get(Namespace, new.namespace_id).name == called


def test_a_new_collection_can_take_its_numbers_from_a_series_that_is_there(museum):
    s, r, ev = museum
    for wrong in ("", "OTHER-"):
        with pytest.raises(ValueError, match="have the prefix “MUS-”, so this one has to have the same"):
            repo_svc.create_repository(s, collection_full_name="Wet", catalog_number_prefix=wrong, namespace_id=r.namespace_id)
    wet = repo_svc.create_repository(s, collection_full_name="Wet", catalog_number_prefix="MUS-", namespace_id=r.namespace_id)
    assert wet.namespace_id == r.namespace_id and repo_svc.same_prefix(s, "MUS-", None, r.namespace_id) == []
    _new(s, r, ev, "MUS-77")
    with pytest.raises(ValueError):
        _new(s, wet, ev, "MUS-77")
    ledger = namespace_vocab.get_or_create(s, "Ledger")
    repo_svc.create_repository(s, collection_full_name="Heir", catalog_number_prefix="L-", namespace_id=ledger.id)
    assert catalog_numbers.overview(s)[ledger.id] == {"collections": "Heir", "prefix": "L-"}
    with pytest.raises(ValueError, match="no longer there"):
        repo_svc.create_repository(s, collection_full_name="Late", namespace_id=9999)
    namespace_vocab.get_or_create(s, "Kept").created_at = "2020-01-01T00:00:00Z"
    repo_svc.delete_repository(s, repo_svc.create_repository(
        s, collection_full_name="Mistake", namespace_id=namespace_vocab.get_or_create(s, "Kept").id).id)
    assert "Kept" in {n.name for n in s.query(Namespace)} - {"Mistake"}        # it was there before the collection


def test_nobody_uses_up_the_reserved_identifiers_of_the_own_collection(museum):
    s, r, ev = museum
    own = _own(s, "MUS-")
    s.add(LabelCode(code="MUS-00501"))
    s.flush()
    assert catalog_numbers.why_not(s, r.id, "MUS-00501") is None                # another series
    with pytest.raises(ValueError, match="come from its reserved identifiers"):
        repo_svc.create_repository(s, collection_full_name="Wet", namespace_id=own.namespace_id)
    namespace_vocab.merge(s, own.namespace_id, r.namespace_id)
    s.expire_all()
    assert catalog_numbers.why_not(s, r.id, "MUS-00501") == "MUS-00501 is a reserved identifier of Mine"
    assert catalog_numbers.why_not(s, own.id, "MUS-00501") is None
    co = _new(s, own, ev, "MUS-00501")                                          # as an import does: the code stays reserved
    assert catalog_numbers.why_not(s, r.id, "MUS-00501", co.id) is None         # its own number moves with it


def test_the_empty_namespace_of_an_older_collection_goes_with_it(museum):
    s, r, ev = museum
    old = repo_svc.create_repository(s, collection_full_name="Old Museum")
    old.created_at = "2025-01-01T00:00:00Z"                                     # its namespace: when 0091 ran
    repo_svc.delete_repository(s, old.id)
    assert "Old Museum" not in {n.name for n in s.query(Namespace)}
    mine = namespace_vocab.get_or_create(s, "NHMW")                             # made by hand, and chosen
    mine.created_at = "2025-01-01T00:00:00Z"
    repo_svc.delete_repository(s, repo_svc.create_repository(
        s, collection_full_name="Natural History", collection_code="NHMW", namespace_id=mine.id).id)
    assert "NHMW" in {n.name for n in s.query(Namespace)}
