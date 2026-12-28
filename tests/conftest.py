import os
import tempfile

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker
from alembic.config import Config
from alembic.command import upgrade

import app.config as config

# No test opens a dialog of the system, also not in a server it starts (app/services/save_dialog.py).
os.environ["ENTOMATRIX_SAVE_TO"] = os.path.join(tempfile.gettempdir(), "entomatrix-tests")

# The Windows machines of GitHub stand still for many seconds now and then (setups of 33 s, 2026-12-27).
# A click that is really lost fails after 20 s as it does after 5 s.
if os.environ.get("CI"):
    try:
        from playwright.sync_api import expect
        expect.set_options(timeout=20_000)
    except ImportError:
        pass


@event.listens_for(Session, "before_flush")
def _an_event_for_every_object(session, _context, _instances):
    """The database refuses a collection object without a collecting event (0091). Most tests that make one are not
    about events: they get a plain one. The app makes its objects in one place, with an event."""
    from app.models import CollectingEvent, CollectionObject
    for co in [x for x in session.new if isinstance(x, CollectionObject)]:
        if co.collecting_event_id is None and co.collecting_event is None:
            co.collecting_event = CollectingEvent(created_at=co.created_at, updated_at=co.updated_at)


@pytest.fixture(scope="session")
def engine(tmp_path_factory):
    """Session-scoped engine on a temp file, with migrations applied once."""
    db_file = tmp_path_factory.mktemp("db") / "test.db"
    engine = create_engine(f"sqlite:///{db_file}")

    @event.listens_for(engine, "connect")
    def _pragmas(dbapi_conn, _record):
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA foreign_keys = ON")
        cursor.close()

    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", str(engine.url))
    upgrade(cfg, "head")

    yield engine
    engine.dispose()


@pytest.fixture
def session(engine):
    """Function-scoped session; rolls back after each test for isolation."""
    SessionLocal = sessionmaker(engine)
    with SessionLocal() as sess:
        yield sess
        sess.rollback()


@pytest.fixture
def media_env(engine, tmp_path, monkeypatch):
    """Point the media store at a temp dir and yield a session bound to the migrated DB.
    Shared by every test module that stores/attaches media (#48, #149 step 1.6)."""
    monkeypatch.setattr(config, "_instance", config.AppConfig(media_dir=str(tmp_path / "media")))
    SessionLocal = sessionmaker(engine)
    with SessionLocal() as s:
        yield s, tmp_path / "media"
