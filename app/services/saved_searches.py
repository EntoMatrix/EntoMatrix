"""Explore favorites — saved searches (#137).

A favorite is a named snapshot of the Explore search state: the stacked-group structure
``[{op, facets:[{kind,key,label,tag}]}]`` and which identifications are searched, stored as JSON on ``saved_search.payload``:
``{"groups", "id_scope"}`` like the filter of a permit; before 0.2.1 only the groups.
Because a facet key references a DB entity (taxon_id, geo-vocab id, repository_id, person
full_name), a favorite is re-*resolved* against the live DB on load — a key that no longer
resolves is flagged ``stale`` and shown greyed, never silently applied (CLAUDE.md §2).

Storage rule (same as person defaults / repository default): a configurable default that
references DB entities lives in the DB, not config.json.
"""
from __future__ import annotations

import json

from sqlalchemy.orm import Session

from app.models import (
    AnnotationTerm, SavedSearch, Taxon, Person, Repository, Disposition,
    Country, StateProvince, County, Island, AdministrativeRegion,
)
from app.models.base import _utcnow
from app.services import repositories
from app.services.taxa import format_scientific_name
from app.services.taxonomy import counted_tag

# facet kind → (vocab model) for the geography facets (label is the row's name).
_GEO_MODELS = {
    "country": Country, "state_province": StateProvince,
    "administrative_region": AdministrativeRegion, "county": County, "island": Island,
}


# ── CRUD ──────────────────────────────────────────────────────────────────────

def list_searches(session: Session) -> list[SavedSearch]:
    """All favorites, in user order (sort_order, then id)."""
    return (session.query(SavedSearch)
            .order_by(SavedSearch.sort_order, SavedSearch.id).all())


def get_default(session: Session) -> SavedSearch | None:
    """The favorite auto-applied when Explore opens, or None."""
    return session.query(SavedSearch).filter(SavedSearch.is_default == 1).first()


# REVIEW 0.2.1: A favorite must find the same records when it is opened again, or say that it cannot. Look for
# any state of Explore that is not stored, and for payloads from 0.2.0 (a plain list).
def create(session: Session, name: str, groups: list[dict], id_scope=("current",)) -> SavedSearch:
    """Save the current search ``groups`` under ``name`` (unique, non-empty)."""
    name = (name or "").strip()
    if not name:
        raise ValueError("A favorite needs a name.")
    if session.query(SavedSearch).filter(SavedSearch.name == name).first():
        raise ValueError(f"A favorite named “{name}” already exists.")
    if not any(g.get("facets") for g in groups):
        raise ValueError("Nothing to save — add at least one filter first.")
    refuse_what_is_not_found_again(session, groups, "it cannot be part of a favorite")
    last = (session.query(SavedSearch)
            .order_by(SavedSearch.sort_order.desc()).first())
    now = _utcnow()
    fav = SavedSearch(name=name, payload=json.dumps({"groups": groups, "id_scope": sorted(id_scope)}),
                      sort_order=((last.sort_order + 1) if last else 0),
                      created_at=now, updated_at=now)
    session.add(fav)
    session.flush()
    return fav


def refuse_what_is_not_found_again(session: Session, groups: list[dict], so: str) -> None:
    """It would be dropped later, and what was stored show everything. ``so``: what follows from it, in words."""
    for g in resolve_groups(session, groups)[0]:
        for f in g["facets"]:
            if f["stale"]:
                why = "is a fixed list of collection objects" if f["kind"] in ("co_ids", "catalog_numbers") else \
                    "cannot be found again later"
                raise ValueError(f"The filter “{f.get('label') or f['kind']}” {why}, so {so}.")


def in_words(groups: list[dict], id_scope=("current",)) -> str:
    """(Family: Carabidae or Family: Curculionidae) and Country: Germany"""
    parts = []
    for g in groups:
        names = [f"{f['tag']}: {f['label']}" if f.get("tag") else f["label"] for f in g["facets"]]
        if g.get("op") == "not":
            parts.append(f"not ({' or '.join(names)})")
        elif names:
            text = f" {g.get('op', 'and')} ".join(names)
            parts.append(f"({text})" if len(names) > 1 and len(groups) > 1 else text)
    if set(id_scope) != {"current"}:
        parts.append("identifications: " + " or ".join(sorted(id_scope)))
    return " and ".join(parts)


def rename(session: Session, search_id: int, name: str) -> None:
    name = (name or "").strip()
    if not name:
        raise ValueError("A favorite needs a name.")
    clash = (session.query(SavedSearch)
             .filter(SavedSearch.name == name, SavedSearch.id != search_id).first())
    if clash:
        raise ValueError(f"A favorite named “{name}” already exists.")
    fav = session.get(SavedSearch, search_id)
    if fav is None:
        raise ValueError(f"Saved search {search_id} not found")
    fav.name = name
    fav.updated_at = _utcnow()
    session.flush()


def delete(session: Session, search_id: int) -> None:
    fav = session.get(SavedSearch, search_id)
    if fav is not None:
        session.delete(fav)
        session.flush()


def set_default(session: Session, search_id: int | None) -> None:
    """Make ``search_id`` the sole default (auto-applied on open), or clear the default
    entirely when ``None``. Clears the old default first so the partial-unique index
    never trips mid-statement (mirrors repository.set_default)."""
    now = _utcnow()
    session.query(SavedSearch).filter(SavedSearch.is_default == 1).update(
        {"is_default": 0, "updated_at": now})
    if search_id is not None:
        if session.get(SavedSearch, search_id) is None:
            raise ValueError(f"Saved search {search_id} not found")
        session.query(SavedSearch).filter(SavedSearch.id == search_id).update(
            {"is_default": 1, "updated_at": now})
    session.flush()


def reorder(session: Session, ordered_ids: list[int]) -> None:
    """Set sort_order to match the given id order."""
    now = _utcnow()
    for pos, sid in enumerate(ordered_ids):
        session.query(SavedSearch).filter(SavedSearch.id == sid).update(
            {"sort_order": pos, "updated_at": now})
    session.flush()


# ── resolution (staleness) ──────────────────────────────────────────────────────

def _resolve_facet(session: Session, kind: str, key) -> str | None:
    """Current display label for a facet, or None if its target no longer exists."""
    if kind == "taxon":
        t = session.get(Taxon, int(key))
        return format_scientific_name(t) if t else None
    if kind in _GEO_MODELS:
        v = session.get(_GEO_MODELS[kind], int(key))
        return v.name if v else None
    if kind in ("collector", "identified_by"):
        # key is a person full_name (UNIQUE); it is stale if no such person remains.
        p = session.query(Person).filter(Person.full_name == key).first()
        return p.full_name if p else None
    if kind == "annotation_term":
        t = session.get(AnnotationTerm, int(key))
        return t.name if t else None
    if kind == "annotation_value":
        t = session.get(AnnotationTerm, int(key[0]))
        return f"{t.name} = {key[1]}" if t else None
    if kind == "collection":
        r = session.get(Repository, int(key))
        if not r:
            return None
        return repositories.display_label(r)
    return None


def resolve(session: Session, fav: SavedSearch) -> dict:
    """Re-resolve a favorite's payload against the live DB.

    Returns ``{"groups": [...], "stale": int, "id_scope": [...]}`` where each facet carries a refreshed
    ``label`` and a ``stale`` flag; ``stale`` is the count of facets whose target is gone.
    The label is refreshed so a renamed taxon shows its current name, not the saved one.
    """
    kept = json.loads(fav.payload)
    if isinstance(kept, list):
        kept = {"groups": kept, "id_scope": ["current"]}
    groups, stale = resolve_groups(session, kept["groups"])
    return {"groups": groups, "stale": stale, "id_scope": kept["id_scope"]}


def resolve_groups(session: Session, groups: list[dict]) -> tuple[list[dict], int]:
    """A copy with the labels of today, and how many facets name what no longer exists."""
    groups, stale = json.loads(json.dumps(groups)), 0
    for g in groups:
        for f in g.get("facets", []):
            if f.get("null"):             # a "missing value" facet (#141): no entity → never stale
                f["stale"] = False
                continue
            if f["kind"] in ("date", "area"):  # a value filter, not a DB entity → never stale
                f["stale"] = False
                continue
            if f["kind"] == "disposition":   # compose the label incl. the exclude prefix
                d = session.get(Disposition, int(f["key"]))
                f["stale"] = d is None
                if d is None:
                    stale += 1
                else:
                    f["label"] = (f"≠ {d.name}" if f.get("exclude") else d.name)
                continue
            label = _resolve_facet(session, f["kind"], f["key"])
            if label is None:
                f["stale"] = True
                stale += 1
            else:
                f["stale"] = False
                f["label"] = label
                if f.get("counted"):
                    f["tag"] = counted_tag(session, session.get(Taxon, int(f["key"])), f["counted"])
    return groups, stale


def resolve_by_id(session: Session, search_id: int) -> dict | None:
    """`resolve()` for a favorite id, or None if it no longer exists."""
    fav = session.get(SavedSearch, search_id)
    return resolve(session, fav) if fav is not None else None


# REVIEW 0.2.1: Dropping a stale facet widens the search. Is the user always told, in every caller? What
# becomes of a NOT group that loses its only facet?
def apply_groups(resolved_groups: list[dict]) -> list[dict]:
    """Strip a resolved favorite down to what can actually be applied: drop stale facets,
    then drop any group left empty. Returns clean ``groups`` for the Explore state."""
    out = []
    for g in resolved_groups:
        # keep every field except the transient `stale` flag (so exclude / date from-to /
        # any future facet payload survive a favorite round-trip).
        facets = [{k: v for k, v in f.items() if k != "stale"}
                  for f in g.get("facets", []) if not f.get("stale")]
        if facets:
            out.append({"op": g.get("op", "and"), "facets": facets})
    return out
