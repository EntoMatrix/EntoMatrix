"""Scans that belong to a permit, project or loan: one row in a link table, the file in the
media store. ``model`` is the link table's class, ``owner`` its column for the entry."""
from __future__ import annotations

from sqlalchemy.orm import Session

from app.models.base import _utcnow
from app.services import media as media_svc


def add(session: Session, model, owner: str, owner_id: int, data: bytes, filename: str):
    """Store a scan and link it (once)."""
    media, _ = media_svc._get_or_create_media(session, media_svc.store_bytes(data, filename))
    row = session.query(model).filter_by(**{owner: owner_id}, media_id=media.id).first()
    if row is None:
        now = _utcnow()
        row = model(**{owner: owner_id}, media_id=media.id, created_at=now, updated_at=now)
        session.add(row)
        session.flush()
    return row


def remove(session: Session, model, document_id: int) -> str | None:
    """Unlink a scan. Returns the file to delete AFTER the commit, if nothing else uses it
    (``media.delete_unused_files``; commit first, unlink second)."""
    row = session.get(model, document_id)
    if row is None:
        return None
    media_id = row.media_id
    session.delete(row)
    session.flush()
    return media_svc.drop_media_if_unused(session, media_id)
