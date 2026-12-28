"""The saved columns of the table export (docs/export.md, "Templates"), like Explore's favorites."""
from __future__ import annotations

import json

from sqlalchemy.orm import Session

from app.models import ExportTemplate
from app.services.table_export import HEADERS, READY_MADE, Column, still_there
from app.services.template_store import TemplateStore

_store = TemplateStore(ExportTemplate, READY_MADE)
list_templates, get_default, rename, delete, set_default = (
    _store.list_templates, _store.get_default, _store.rename, _store.delete, _store.set_default)


def _payload(columns: list[Column], header: str) -> str:
    if not columns:
        raise ValueError("Nothing to save: add at least one field first.")
    if header not in HEADERS:
        raise ValueError(f"No such header: {header}")
    return json.dumps({"header": header, "columns": [
        {"field": c.field, "alias": c.alias.strip()} | ({"name": c.name} if c.name else {}) for c in columns]})


def create(session: Session, name: str, columns: list[Column], header: str) -> ExportTemplate:
    return _store.create(session, name, _payload(columns, header))


def update(session: Session, template_id: int, columns: list[Column], header: str) -> None:
    _store.update(session, template_id, _payload(columns, header))


def load(session: Session, template_id: int) -> tuple[list[Column], str, list[str]]:
    """(columns, header, what no longer exists, see `table_export.still_there`). A renamed attribute
    is gone too, and said to be."""
    saved = json.loads(_store.get(session, template_id).payload)
    columns, gone = still_there(session, [
        Column(c["field"], c.get("alias", ""), c.get("name", "")) for c in saved["columns"]])
    return columns, saved["header"], gone
