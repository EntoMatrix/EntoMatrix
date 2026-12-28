"""What a stored filter of Explore refers to (`saved_search.payload`, `permit.explore_filter`): JSON, so no foreign
key keeps it right. A merge or a new name of a person takes it along; what a permit or project finds its
records by cannot be deleted, as SQLite gives the id of a deleted row to the next new one."""
from __future__ import annotations

import json

from sqlalchemy.orm import Session

from app.models import Permit, SavedSearch

# table → the facets that name its rows: by id, a person by the full name
_FACETS = {"taxon": ("taxon",), "person": ("collector", "identified_by"), "repository": ("collection",),
           "annotation_term": ("annotation_term", "annotation_value"),
           **{t: (t,) for t in ("country", "state_province", "administrative_region", "county", "island", "disposition")}}
_COLUMNS = ((Permit, "explore_filter"), (SavedSearch, "payload"))


def _facets(stored, table: str, key):
    """Those that name this row."""
    for group in stored["groups"] if isinstance(stored, dict) else stored:
        for f in group.get("facets", []):
            if f["kind"] in _FACETS.get(table, ()) and not f.get("null") \
                    and (f["key"][0] if f["kind"] == "annotation_value" else f["key"]) == key:
                yield f


def repoint(session: Session, table: str, old, new) -> None:
    """``old`` is now ``new``: merged, or renamed."""
    for model, column in _COLUMNS:
        for row in session.query(model).filter(getattr(model, column).isnot(None)):
            stored = json.loads(getattr(row, column))
            found = list(_facets(stored, table, old))
            for f in found:
                f["key"] = [new, f["key"][1]] if f["kind"] == "annotation_value" else new
            if found:
                setattr(row, column, json.dumps(stored))
    session.flush()


def used_by(session: Session, table: str, key) -> list[str]:
    """The permits and projects that find their records by it."""
    if table not in _FACETS:
        return []
    return [p.title for p in session.query(Permit).filter(Permit.explore_filter.isnot(None)).order_by(Permit.id)
            if any(_facets(json.loads(p.explore_filter), table, key))]


def refuse_if_used(session: Session, table: str, key, name: str) -> None:
    if titles := used_by(session, table, key):
        raise ValueError(f"Cannot delete '{name}': it is in the filter of {', '.join(titles)} (Permits/Projects/Loans).")
