"""What a stored filter of Explore refers to (`saved_search.payload`, `permit.explore_filter`): JSON, so no foreign
key keeps it right. A merge or a new name of a person takes it along; what a permit or project finds its
records by cannot be deleted, as SQLite gives the id of a deleted row to the next new one: in a favorite, and in the filter that
is open in Explore now, a deleted one gets an id that no row ever has."""
from __future__ import annotations

import json
import weakref

from sqlalchemy import event
from sqlalchemy.orm import Session

from app.models import Permit, SavedSearch

# table → the facets that name its rows: by id, a person by the full name
# REVIEW 0.2.1: Is any facet kind missing that stores an id or a name (see _resolve_facet in saved_searches.py
# and _apply_filters in explore.py)? A missing one would silently point to another row once SQLite reuses the
# id.
_FACETS = {"taxon": ("taxon",), "person": ("collector", "identified_by"), "repository": ("collection",),
           "annotation_term": ("annotation_term", "annotation_value"),
           **{t: (t,) for t in ("country", "state_province", "administrative_region", "county", "island", "disposition")}}
NOBODY = -1                         # the id of what was deleted


# REVIEW 0.2.1: Filters live in four places: open in Explore, set aside behind a temporary filter, in
# favorites, in a permit or project. After a rename, merge or delete, does every one of them still mean the
# same rows? Try a second window, a rollback, and two renames in one transaction.
class OpenFilter(dict):
    """The filter set in Explore on one page, no matter what else is in it: "groups", and "before" with those that come back
    (None: none). It is known here as long as the page has it, and follows a new name like the stored ones. "changed" says that it did: then the page has to show it."""
    __hash__ = object.__hash__

    def __init__(self, *args, **values):
        super().__init__(*args, **values)
        _open.add(self)


_open: weakref.WeakSet[OpenFilter] = weakref.WeakSet()
_COLUMNS = ((Permit, "explore_filter"), (SavedSearch, "payload"))


def _name_anew(facets, new) -> bool:
    """Whether there were any."""
    found = list(facets)
    for f in found:
        f["key"] = [new, f["key"][1]] if f["kind"] == "annotation_value" else new
    return bool(found)


def _name_anew_in_open(session: Session, table: str, old, new) -> None:
    """Only once it is written: what is rolled back has not happened."""
    def written(_) -> None:
        for f in list(_open):
            for groups in (f["groups"], (f.get("before") or {}).get("groups", [])):
                if _name_anew(_facets(groups, table, old), new):
                    f["changed"] = True
    event.listen(session, "after_commit", written, once=True)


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
            if _name_anew(_facets(stored, table, old), new):
                setattr(row, column, json.dumps(stored))
    session.flush()
    _name_anew_in_open(session, table, old, new)


def used_by(session: Session, table: str, key) -> list[str]:
    """The permits and projects that find their records by it."""
    if table not in _FACETS:
        return []
    return [p.title for p in session.query(Permit).filter(Permit.explore_filter.isnot(None)).order_by(Permit.id)
            if any(_facets(json.loads(p.explore_filter), table, key))]


# REVIEW 0.2.1: Is every path that deletes or merges one of these rows covered, also bulk deletes and services
# that do not call this?
def before_delete(session: Session, table: str, key, name: str) -> None:
    """Refused if a permit or project finds its records by it."""
    if titles := used_by(session, table, key):
        raise ValueError(f"Cannot delete '{name}': it is in the filter of {', '.join(titles)} (Permits/Projects/Loans).")
    if table != "person":                      # filtered by the name, which is not given to somebody else
        repoint(session, table, key, NOBODY)
