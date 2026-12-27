"""The saved columns of the table export (docs/export.md, "Templates"), like Explore's favorites."""
from __future__ import annotations

import json

from sqlalchemy.orm import Session

from app.models import AnnotationTerm, ExportTemplate
from app.models.base import _utcnow
from app.services.table_export import ATTRIBUTE, FIELDS, HEADERS, READY_MADE, Column


def list_templates(session: Session) -> list[ExportTemplate]:
    return session.query(ExportTemplate).order_by(ExportTemplate.sort_order, ExportTemplate.id).all()


def get_default(session: Session) -> ExportTemplate | None:
    return session.query(ExportTemplate).filter(ExportTemplate.is_default == 1).first()


def _get(session: Session, template_id: int) -> ExportTemplate:
    template = session.get(ExportTemplate, template_id)
    if template is None:
        raise ValueError("This template no longer exists.")
    return template


def _free_name(session: Session, name: str, own_id: int | None = None) -> str:
    name = (name or "").strip()
    if not name:
        raise ValueError("A template needs a name.")
    taken = [t.name for t in list_templates(session) if t.id != own_id] + list(READY_MADE)
    if name.casefold() in {n.casefold() for n in taken}:
        raise ValueError(f"A template named “{name}” already exists.")
    return name


def _payload(columns: list[Column], header: str) -> str:
    if not columns:
        raise ValueError("Nothing to save: add at least one field first.")
    if header not in HEADERS:
        raise ValueError(f"No such header: {header}")
    return json.dumps({"header": header, "columns": [
        {"field": c.field, "alias": c.alias.strip()} | ({"name": c.name} if c.name else {}) for c in columns]})


def create(session: Session, name: str, columns: list[Column], header: str) -> ExportTemplate:
    name, payload, now = _free_name(session, name), _payload(columns, header), _utcnow()
    last = max((t.sort_order for t in list_templates(session)), default=-1)
    template = ExportTemplate(name=name, payload=payload, sort_order=last + 1, created_at=now, updated_at=now)
    session.add(template)
    session.flush()
    return template


def update(session: Session, template_id: int, columns: list[Column], header: str) -> None:
    template = _get(session, template_id)
    template.payload, template.updated_at = _payload(columns, header), _utcnow()
    session.flush()


def rename(session: Session, template_id: int, name: str) -> None:
    template = _get(session, template_id)
    template.name, template.updated_at = _free_name(session, name, template_id), _utcnow()
    session.flush()


def delete(session: Session, template_id: int) -> None:
    if (template := session.get(ExportTemplate, template_id)) is not None:
        session.delete(template)
        session.flush()


def set_default(session: Session, template_id: int | None) -> None:
    """The template Export opens with; None: none."""
    chosen = _get(session, template_id) if template_id is not None else None
    if (old := get_default(session)) is not None:
        old.is_default, old.updated_at = 0, _utcnow()
        session.flush()                        # first, or two would be the default for a moment
    if chosen is not None:
        chosen.is_default, chosen.updated_at = 1, _utcnow()
        session.flush()


def load(session: Session, template_id: int) -> tuple[list[Column], str, list[str]]:
    """(columns, header, what no longer exists). A data attribute counts only if id AND name are the
    same: SQLite may give the id of a deleted one to the next. A renamed one is therefore gone too,
    and said to be."""
    saved = json.loads(_get(session, template_id).payload)
    names = {f"{ATTRIBUTE}{t.id}": t.name for t in session.query(AnnotationTerm).filter(
        AnnotationTerm.kind == "data_attribute")}
    columns, gone = [], []
    for c in saved["columns"]:
        column = Column(c["field"], c.get("alias", ""), c.get("name", ""))
        fits = names.get(column.field) == column.name if column.field.startswith(ATTRIBUTE) \
            else column.field in FIELDS
        columns.append(column) if fits else gone.append(column.title)
    return columns, saved["header"], gone
