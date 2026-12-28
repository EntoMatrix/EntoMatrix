"""What the user saved of an export: the columns and the media (docs/export.md, "Templates"), like Explore's favorites."""
from __future__ import annotations

import json
from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.models import ExportTemplate
from app.services import file_names
from app.services.table_export import HEADERS, READY_MADE, Column, still_there
from app.services.template_store import TemplateStore

_store = TemplateStore(ExportTemplate, READY_MADE)
list_templates, get_default, rename, delete, set_default = (
    _store.list_templates, _store.get_default, _store.rename, _store.delete, _store.set_default)


@dataclass(frozen=True)
class Media:
    """What a template says of the media. ``names`` None: for TaxonWorks. A copy of a saved file name, not a
    reference: whoever changes or deletes that changes no template."""
    on: bool = False
    sources: frozenset[str] = frozenset({"collection_object"})
    kinds_off: frozenset[str] = frozenset()
    names: file_names.Names | None = file_names.USUAL

    def as_json(self) -> dict:
        if not self.on:
            return {"on": False}
        return {"on": True, "sources": sorted(self.sources), "kinds_off": sorted(self.kinds_off),
                "names": None if self.names is None else json.loads(file_names.dumps(self.names))}

    @classmethod
    def from_json(cls, saved: dict) -> Media:
        if not saved["on"]:
            return cls()
        return cls(True, frozenset(saved["sources"]), frozenset(saved["kinds_off"]),
                   None if saved["names"] is None else file_names.loads(json.dumps(saved["names"])))


def _payload(columns: list[Column], header: str, media: Media) -> str:
    if not columns:
        raise ValueError("Nothing to save: add at least one field first.")
    if header not in HEADERS:
        raise ValueError(f"No such header: {header}")
    return json.dumps({"header": header, "media": media.as_json(), "columns": [
        {"field": c.field, "alias": c.alias.strip()} | ({"name": c.name} if c.name else {}) for c in columns]})


def create(session: Session, name: str, columns: list[Column], header: str, media: Media) -> ExportTemplate:
    return _store.create(session, name, _payload(columns, header, media))


def update(session: Session, template_id: int, columns: list[Column], header: str, media: Media) -> None:
    _store.update(session, template_id, _payload(columns, header, media))


def load(session: Session, template_id: int) -> tuple[list[Column], str, list[str], Media | None]:
    """(columns, header, what no longer exists, see `table_export.still_there`, media). A renamed attribute
    is gone too, and said to be. Media None: an older one, which says nothing of them."""
    saved = json.loads(_store.get(session, template_id).payload)
    columns, gone = still_there(session, [
        Column(c["field"], c.get("alias", ""), c.get("name", "")) for c in saved["columns"]])
    return columns, saved["header"], gone, Media.from_json(saved["media"]) if "media" in saved else None
