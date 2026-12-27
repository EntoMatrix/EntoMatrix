"""The setup assistant's part of the database (UI: app/ui/setup_assistant.py)."""
from __future__ import annotations

from sqlalchemy.orm import Session

from app.models import CollectionObject, Repository
from app.services import person_defaults, repositories
from app.services.persons import get_or_create_person


def needed(session: Session) -> bool:
    """A new, empty database: no collection is the user's own yet, and nothing is in it."""
    return repositories.get_default(session) is None \
        and session.query(CollectionObject.id).first() is None


def save(session: Session, *, person: str, collection: str, code: str) -> None:
    """The user's name becomes every default name, their collection the default collection. Call
    inside a transaction."""
    if not needed(session):
        raise ValueError("This collection has been set up already, in another window. Load the page again.")
    person, collection, code = person.strip(), collection.strip(), code.strip()
    if not person:
        raise ValueError("Your name is missing.")
    if not code:
        raise ValueError("The abbreviation is missing.")
    repo = session.query(Repository).filter_by(collection_full_name=collection, collection_code=code).first() \
        or repositories.create_repository(session, collection_full_name=collection, collection_code=code)
    repositories.set_default(session, repo.id)
    who = get_or_create_person(session, full_name=person).id
    person_defaults.change_defaults(session, identified_by_id=who, recorded_by_id=who, rights_holder_id=who)
