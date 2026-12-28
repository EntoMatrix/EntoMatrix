"""Shared test helpers."""
from contextlib import contextmanager

from sqlalchemy import text

import app.services.repositories as repo_svc


def ensure_repo(session, code="TEST", institution=None):
    """Get-or-create a repository for ``code`` and return its id.

    Specimens reference their owning collection by ``repository_id`` (FK, #75), so
    every test that creates a CollectionObject needs a repository to point at.
    """
    r = (session.query(repo_svc.Repository)
         .filter(repo_svc.Repository.collection_code == code).one_or_none())
    if r is None:
        r = repo_svc.create_repository(
            session, collection_full_name=code, collection_code=code,
            institution_code=institution)
    return r.id


@contextmanager
def without_trigger(session, name: str):
    """To make what only an older database can hold. The change is in the transaction before the trigger goes, so a
    rollback brings it back."""
    session.flush()
    session.execute(text("UPDATE collection_object SET updated_at = updated_at"))
    sql = session.execute(text("SELECT sql FROM sqlite_master WHERE name = :n"), {"n": name}).scalar()
    session.execute(text(f"DROP TRIGGER {name}"))
    yield
    session.flush()
    session.execute(text(sql))
    session.expire_all()


def take_event_away(session, co) -> None:
    """A collection object without an event."""
    with without_trigger(session, "trg_co_needs_event_upd"):
        co.collecting_event_id = None


def renumber(session, co, number: str) -> None:
    """Another number in the same namespace, which the app refuses."""
    from app.models import CatalogNumber
    with without_trigger(session, "trg_co_number_stays"), without_trigger(session, "trg_catalog_number_stays"), \
            without_trigger(session, "trg_catalog_number_prefix"):              # as numbers from before have none
        old, co.catalog_number = co.catalog_number, number
        session.flush()
        session.query(CatalogNumber).filter_by(collection_object_id=co.id, number=old).delete()
