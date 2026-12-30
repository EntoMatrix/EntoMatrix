"""Migration 0094 rebuilds the three loan tables: nothing of a loan may get lost on the way."""
import pytest
from alembic.command import downgrade, upgrade
from alembic.config import Config
from sqlalchemy import create_engine, event, text

_OBJECTS = ("SELECT type, name FROM sqlite_master WHERE tbl_name IN ('loan', 'loan_specimen', 'loan_document') "
            "AND name NOT LIKE 'sqlite_%' ORDER BY 1, 2")


def test_loans_keep_everything(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'm.db'}")

    @event.listens_for(engine, "connect")
    def _pragmas(dbapi_conn, _record):
        dbapi_conn.execute("PRAGMA foreign_keys = ON")

    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", str(engine.url))
    upgrade(cfg, "0093")

    stamps = "created_at, updated_at"
    with engine.begin() as c:
        for i, name in ((1, "Mine"), (2, "Museum")):
            c.execute(text(f"INSERT INTO repository (id, collection_full_name, is_default, {stamps}) "
                           "VALUES (:i, :n, 0, 'x', 'x')"), {"i": i, "n": name})
        c.execute(text(f"INSERT INTO collecting_event (id, {stamps}) VALUES (1, 'x', 'x')"))
        c.execute(text('INSERT INTO collection_object (id, repository_id, collecting_event_id, "dwc:individualCount", '
                       f'"dwc:basisOfRecord", {stamps}) VALUES (1, 2, 1, 1, \'PreservedSpecimen\', \'x\', \'x\')'))
        c.execute(text(f"INSERT INTO media (id, sha256, relative_path, category, {stamps}) VALUES (1, 'a', 'a.pdf', 'Document', 'x', 'x')"))
        for i, count, what, remarks in ((1, 86, "beetles", "keep"), (2, None, "1 box", "old"), (3, None, "2 boxes", None),
                                        (4, 5, None, None)):
            c.execute(text(f"INSERT INTO loan (id, direction, repository_id, specimen_count, description, remarks, {stamps}) "
                           "VALUES (:i, 'in', 2, :c, :d, :r, 'x', 'x')"), {"i": i, "c": count, "d": what, "r": remarks})
        c.execute(text(f"INSERT INTO loan_specimen (loan_id, collection_object_id, {stamps}) VALUES (1, 1, 'x', 'x')"))
        c.execute(text(f"INSERT INTO loan_document (loan_id, media_id, {stamps}) VALUES (1, 1, 'x', 'x')"))
        # Given to the user later: the past loan keeps it, though a new row like this is refused.
        c.execute(text("UPDATE collection_object SET repository_id = 1"))
        before = c.execute(text(_OBJECTS)).all()

    # Stopped on the way (here: a table is in the way at the very end): everything stays as it was.
    with engine.begin() as c:
        c.execute(text("CREATE TABLE loan_content (x)"))
    with pytest.raises(Exception, match="loan_content"):
        upgrade(cfg, "0094")
    with engine.begin() as c:
        assert c.execute(text(_OBJECTS)).all() == before
        assert c.execute(text("SELECT description FROM loan ORDER BY id")).scalars().all() == [
            "beetles", "1 box", "2 boxes", None]
        assert c.execute(text("SELECT COUNT(*) FROM loan_specimen")).scalar() == 1
        assert c.execute(text("SELECT version_num FROM alembic_version")).scalar() == "0093"
        c.execute(text("DROP TABLE loan_content"))

    upgrade(cfg, "0094")
    with engine.connect() as c:
        assert c.execute(text(_OBJECTS)).all() == before
        assert c.execute(text("SELECT loan_id, specimen_count, description FROM loan_content ORDER BY 1")).all() == [
            (1, 86, "beetles"), (4, 5, None)]
        assert c.execute(text("SELECT remarks FROM loan ORDER BY id")).scalars().all() == [
            "keep", "old\n1 box", "2 boxes", None]
        assert c.execute(text("SELECT loan_id, collection_object_id FROM loan_specimen")).all() == [(1, 1)]
        assert c.execute(text("SELECT loan_id, media_id FROM loan_document")).all() == [(1, 1)]
        assert c.execute(text("PRAGMA foreign_key_check")).all() == []
    with pytest.raises(RuntimeError, match="refused"):
        downgrade(cfg, "0093")
    engine.dispose()
