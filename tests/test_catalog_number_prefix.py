"""repository.catalog_number_prefix (migration 0075)."""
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
        assert repo_svc.catalog_number_prefix(s, "A") == "NHMW "
        repo_svc.update_repository(s, r.id, collection_full_name="A", catalog_number_prefix="  ")
        assert r.catalog_number_prefix is None
        assert repo_svc.catalog_number_prefix(s, "A") == ""
        assert repo_svc.catalog_number_prefix(s, "nobody") == ""


def test_migration_keeps_the_table_and_its_rows(migrated):
    cfg, engine = migrated
    now = "2026-01-01T00:00:00"
    with engine.begin() as c:
        c.execute(text("INSERT INTO repository (collection_full_name, created_at, updated_at) "
                       "VALUES ('A', :n, :n)"), {"n": now})
        with pytest.raises(IntegrityError):
            c.execute(text("UPDATE repository SET catalog_number_prefix = ' '"))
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
    assert state() == (n, True, False, objects)
    engine.dispose()
    upgrade(cfg, "head")
    assert state() == (n, True, True, objects)
