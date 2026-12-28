"""What the user saved under a name for an export: the same rules for the columns of a table and for file
names (docs/export.md "Templates"). ``payload`` is JSON, made and read by the caller."""
from __future__ import annotations

from collections.abc import Collection

from sqlalchemy.orm import Session

from app.models.base import _utcnow


class TemplateStore:
    def __init__(self, model, ready_made: Collection[str]):
        """``ready_made``: names the app has given away already."""
        self.model, self.ready_made = model, ready_made

    def list_templates(self, session: Session) -> list:
        return session.query(self.model).order_by(self.model.sort_order, self.model.id).all()

    def get_default(self, session: Session):
        return session.query(self.model).filter(self.model.is_default == 1).first()

    def get(self, session: Session, template_id: int):
        template = session.get(self.model, template_id)
        if template is None:
            raise ValueError("This template no longer exists.")
        return template

    def _free_name(self, session: Session, name: str, own_id: int | None = None) -> str:
        name = (name or "").strip()
        if not name:
            raise ValueError("A template needs a name.")
        taken = [t.name for t in self.list_templates(session) if t.id != own_id] + list(self.ready_made)
        if name.casefold() in {n.casefold() for n in taken}:
            raise ValueError(f"A template named “{name}” already exists.")
        return name

    def create(self, session: Session, name: str, payload: str):
        name, now = self._free_name(session, name), _utcnow()
        last = max((t.sort_order for t in self.list_templates(session)), default=-1)
        template = self.model(name=name, payload=payload, sort_order=last + 1, created_at=now, updated_at=now)
        session.add(template)
        session.flush()
        return template

    def update(self, session: Session, template_id: int, payload: str) -> None:
        template = self.get(session, template_id)
        template.payload, template.updated_at = payload, _utcnow()
        session.flush()

    def rename(self, session: Session, template_id: int, name: str) -> None:
        template = self.get(session, template_id)
        template.name, template.updated_at = self._free_name(session, name, template_id), _utcnow()
        session.flush()

    def delete(self, session: Session, template_id: int) -> None:
        if (template := session.get(self.model, template_id)) is not None:
            session.delete(template)
            session.flush()

    def set_default(self, session: Session, template_id: int | None) -> None:
        """The template Export opens with; None: none."""
        chosen = self.get(session, template_id) if template_id is not None else None
        if (old := self.get_default(session)) is not None:
            old.is_default, old.updated_at = 0, _utcnow()
            session.flush()                        # first, or two would be the default for a moment
        if chosen is not None:
            chosen.is_default, chosen.updated_at = 1, _utcnow()
            session.flush()
