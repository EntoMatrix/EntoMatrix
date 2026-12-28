"""repository.catalog_number_prefix / _incremental (migrations 0075, 0076) and "+1"."""
import pytest
from alembic.command import downgrade, upgrade
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import app.services.repositories as repo_svc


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
        assert r.catalog_number_prefix is None
        assert repo_svc.catalog_number_settings(s, "A") == ("", True)
        assert repo_svc.catalog_number_settings(s, "nobody") == ("", False)


def test_migration_keeps_the_table_and_its_rows(migrated):
    cfg, engine = migrated
    now = "2026-01-01T00:00:00"
    with engine.begin() as c:
        c.execute(text("INSERT INTO repository (collection_full_name, created_at, updated_at) "
                       "VALUES ('A', :n, :n)"), {"n": now})
        with pytest.raises(IntegrityError):
            c.execute(text("UPDATE repository SET catalog_number_prefix = ' '"))
        with pytest.raises(IntegrityError):
            c.execute(text("UPDATE repository SET catalog_number_incremental = 2"))
    engine.dispose()

    def state():
        with engine.connect() as c:
            sql = c.execute(text("SELECT sql FROM sqlite_master WHERE name = 'repository'")).scalar()
            return (c.execute(text("SELECT count(*) FROM repository")).scalar(),
                    "STRICT" in sql, "catalog_number_prefix" in sql,
                    c.execute(text("SELECT count(*) FROM sqlite_master WHERE tbl_name = "
                                   "'repository'")).scalar())
    n, strict, has, objects = state()
    assert strict and has
    engine.dispose()
    downgrade(cfg, "0074")
    assert state() == (n, True, False, objects - 2)           # without the two triggers of 0091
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
