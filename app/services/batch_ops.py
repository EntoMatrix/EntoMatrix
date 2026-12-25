"""Batch tools — build a collection-scoped specimen set and apply a bulk operation
to it: reassign collection, set disposition (#78, parent #72) or confidentiality (#150).

Two ways to build the set (both **collection-scoped**):
  * by taxon — every specimen of a taxon (and its descendants) *in the working
    collection*;
  * by a pasted catalog-number list — matched against the working collection.

Then one optional bulk op over the matched set: set ``disposition_id``, reassign
``repository_id`` (give specimens away), or set / remove the ``confidential`` flag of the
specimens or of their collecting events. An event is shared, also between collections, so
``event_reach`` says beforehand whom else its flag concerns. ``catalog_number`` is never touched — only the FK.

SAFETY (hard requirement, #78 discussion): every fetch and every apply is scoped to a
single *working collection* (a ``repository_id``). The taxon fetch and the paste matcher
both filter on ``repository_id``; ``_load_in_scope`` re-asserts it before any write. So a
specimen belonging to another collection can **never** be listed or modified — you only
move / re-dispose specimens you physically hold. Bad input is reported loudly, never
silently skipped (project rule).
"""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from app.models import CollectionObject, Repository, Taxon, TaxonDetermination
from app.models.base import _utcnow
from app.services.repositories import display_label
from app.services.taxa import format_scientific_name, expand_taxon_scope


# ── data shapes ─────────────────────────────────────────────────────────────

@dataclass
class SpecimenMatch:
    """An in-scope specimen, safe to operate on."""
    co_id: int
    catalog: str | None     # None — a foreign-collection specimen without a number
    taxon_label: str
    disposition: str        # current disposition name, or "" if none
    confidential: str = ""  # which flag withholds it: "specimen", "event", both, or ""


@dataclass(frozen=True)
class EventReach:
    """What a change to the collecting events of a set touches. An event is shared: its flag
    withholds every specimen collected there, also the ones outside the set."""
    events: int
    without_event: int      # specimens of the set that have no collecting event
    others_here: int        # further specimens of these events in the working collection
    others_elsewhere: int   # … and in other collections


@dataclass
class ForeignHit:
    """A pasted catalog number that exists, but in another collection → excluded."""
    catalog: str
    collection: str         # repositories.display_label of the collection holding it


@dataclass
class MatchResult:
    matched: list[SpecimenMatch] = field(default_factory=list)
    not_found: list[str] = field(default_factory=list)   # no specimen in any collection
    foreign: list[ForeignHit] = field(default_factory=list)  # in another collection


# ── helpers ─────────────────────────────────────────────────────────────────

def _taxon_index(session: Session) -> dict[int, Taxon]:
    return {t.id: t for t in session.query(Taxon).all()}


def descendant_taxon_ids(session: Session, taxon_id: int) -> set[int]:
    """``taxon_id`` plus every taxon under it in the parent-link tree, plus the synonym
    group of every taxon reached (#151).

    Picking a species returns just it (+ its subspecies) plus any synonyms of any of
    those; picking a genus returns all its species, their synonyms, etc. Mirrors
    Explore's descendant expansion (`taxa.expand_taxon_scope`), computed from the
    parent links plus `accepted_name_usage_id`.
    """
    children: dict[int, list[int]] = defaultdict(list)
    accepted_of: dict[int, int] = {}
    syn_map: dict[int, list[int]] = defaultdict(list)
    for tid, pid, aid in session.query(
        Taxon.id, Taxon.parent_name_usage_id, Taxon.accepted_name_usage_id
    ).all():
        if pid is not None:
            children[pid].append(tid)
        if aid is not None:
            accepted_of[tid] = aid
            syn_map[aid].append(tid)
    return expand_taxon_scope(taxon_id, children, accepted_of, syn_map)


def _current_taxon_label(co: CollectionObject, idx: dict[int, Taxon]) -> str:
    for d in co.determinations:
        if d.is_current:
            t = idx.get(d.taxon_id)
            return format_scientific_name(t) if t else "— undetermined —"
    return "— undetermined —"


def _to_match(co: CollectionObject, idx: dict[int, Taxon]) -> SpecimenMatch:
    return SpecimenMatch(
        co_id=co.id,
        catalog=co.catalog_number,
        taxon_label=_current_taxon_label(co, idx),
        disposition=(co.disposition.name if co.disposition else ""),
        confidential=", ".join(
            label for label, record in (("specimen", co), ("event", co.collecting_event))
            if record is not None and record.confidential),
    )


# ── build the specimen set ───────────────────────────────────────────────────

def fetch_by_taxon(
    session: Session, *, repository_id: int, taxon_id: int
) -> list[SpecimenMatch]:
    """Every specimen of ``taxon_id`` (and descendants) **in the working collection**.

    Scoped to ``repository_id`` so specimens of the same taxon held in another
    collection are never returned.
    """
    ids = descendant_taxon_ids(session, taxon_id)
    idx = _taxon_index(session)
    q = (
        session.query(CollectionObject)
        .join(
            TaxonDetermination,
            (TaxonDetermination.collection_object_id == CollectionObject.id)
            & (TaxonDetermination.is_current == 1),
        )
        .filter(CollectionObject.repository_id == repository_id)
        .filter(TaxonDetermination.taxon_id.in_(ids))
        .order_by(CollectionObject.catalog_number)
    )
    return [_to_match(co, idx) for co in q.all()]


def split_catalog_numbers(session: Session, text: str,
                          repository_id: int | None = None) -> list[str]:
    """Typed or pasted catalog numbers, each once, in their order. The one rule for every field.

    Commas, semicolons, tabs and line breaks separate; so does a space, except inside a number
    that exists ("NM W 1") and after a word without a digit: "NHMW 99" is one number, found or
    not. Its second half alone could be somebody else's "99".
    """
    query = session.query(CollectionObject.catalog_number).filter(
        CollectionObject.catalog_number.contains(" "))
    if repository_id is not None:
        query = query.filter(CollectionObject.repository_id == repository_id)
    spaced = {n for (n,) in query}
    longest = max((len(n.split()) for n in spaced), default=1)
    out: list[str] = []
    for piece in re.split(r"[,;\t\r\n]+", text or ""):
        words = piece.split()
        while words:
            n = next((k for k in range(min(longest, len(words)), 1, -1)
                      if " ".join(words[:k]) in spaced), None)
            if n is None:
                first = next((k for k, w in enumerate(words) if re.search(r"\d", w)), None)
                n = 1 if first is None else first + 1
            out.append(" ".join(words[:n]))
            words = words[n:]
    return list(dict.fromkeys(out))


def fetch_by_ids(
    session: Session, *, repository_id: int, co_ids: list[int]
) -> list[SpecimenMatch]:
    """Re-read a specimen set by id, still scoped to the working collection. The id —
    not the catalog number — is the handle: a specimen may have no number at all."""
    if not co_ids:
        return []
    idx = _taxon_index(session)
    cos = (
        session.query(CollectionObject)
        .filter(CollectionObject.repository_id == repository_id,
                CollectionObject.id.in_(co_ids))
        .order_by(CollectionObject.catalog_number)
        .all()
    )
    return [_to_match(co, idx) for co in cos]


def match_catalog_numbers(
    session: Session, *, repository_id: int, numbers: list[str]
) -> MatchResult:
    """Classify each catalog number against the working collection.

    * **matched** — a specimen with this catalog number exists in the working
      collection (safe to operate on);
    * **foreign** — it exists only in another collection → excluded (never modified);
    * **not_found** — no specimen anywhere with this catalog number.
    """
    idx = _taxon_index(session)
    result = MatchResult()
    for cat in numbers:
        rows = (
            session.query(CollectionObject)
            .options()
            .filter(CollectionObject.catalog_number == cat)
            .all()
        )
        if not rows:
            result.not_found.append(cat)
            continue
        here = next((co for co in rows if co.repository_id == repository_id), None)
        if here is not None:
            result.matched.append(_to_match(here, idx))
        else:
            other = rows[0]
            result.foreign.append(
                ForeignHit(catalog=cat, collection=display_label(other.repository))
            )
    return result


# ── apply a bulk operation (in-scope only) ───────────────────────────────────

def _load_in_scope(
    session: Session, source_repository_id: int, co_ids: list[int]
) -> list[CollectionObject]:
    """Load the specimens and REFUSE if any is missing or not in the working collection.

    This is the last-line guarantee that a bulk op never touches a cross-collection
    specimen, independent of how the caller built the id list.
    """
    ids = list(dict.fromkeys(co_ids))  # de-dupe, keep order
    cos = session.query(CollectionObject).filter(CollectionObject.id.in_(ids)).all()
    found = {co.id for co in cos}
    missing = [i for i in ids if i not in found]
    if missing:
        raise ValueError(f"Specimen ids not found: {missing}")
    foreign = [co.id for co in cos if co.repository_id != source_repository_id]
    if foreign:
        raise ValueError(
            f"Refusing to modify {len(foreign)} specimen(s) that are not in the working "
            f"collection (cross-collection safety): {foreign}"
        )
    return cos


def apply_disposition(
    session: Session, *, source_repository_id: int, co_ids: list[int],
    disposition_id: int | None,
) -> int:
    """Set ``disposition_id`` on every in-scope specimen. Returns the count updated."""
    cos = _load_in_scope(session, source_repository_id, co_ids)
    now = _utcnow()
    for co in cos:
        co.disposition_id = disposition_id
        co.updated_at = now
    session.flush()
    return len(cos)


def apply_confidential(
    session: Session, *, source_repository_id: int, co_ids: list[int], confidential: bool,
) -> int:
    """Set or remove the specimens' own ``confidential`` flag (#150). Returns the count."""
    cos = _load_in_scope(session, source_repository_id, co_ids)
    now = _utcnow()
    for co in cos:
        co.confidential = int(confidential)
        co.updated_at = now
    session.flush()
    return len(cos)


def event_reach(
    session: Session, *, source_repository_id: int, co_ids: list[int]
) -> EventReach:
    """What `apply_event_confidential` would touch, to be shown before it is applied."""
    cos = _load_in_scope(session, source_repository_id, co_ids)
    event_ids = {co.collecting_event_id for co in cos if co.collecting_event_id is not None}
    in_set = {co.id for co in cos}
    others = [
        repo for co_id, repo, event_id in session.query(
            CollectionObject.id, CollectionObject.repository_id,
            CollectionObject.collecting_event_id)
        if event_id in event_ids and co_id not in in_set]
    here = sum(1 for repo in others if repo == source_repository_id)
    return EventReach(
        events=len(event_ids),
        without_event=sum(1 for co in cos if co.collecting_event_id is None),
        others_here=here, others_elsewhere=len(others) - here)


def apply_event_confidential(
    session: Session, *, source_repository_id: int, co_ids: list[int], confidential: bool,
) -> int:
    """Set or remove the ``confidential`` flag of the specimens' collecting events (#150).
    Returns the number of events. The specimens' own flags are not touched."""
    cos = _load_in_scope(session, source_repository_id, co_ids)
    events = {co.collecting_event for co in cos if co.collecting_event is not None}
    now = _utcnow()
    for ev in events:
        ev.confidential = int(confidential)
        ev.updated_at = now
    session.flush()
    return len(events)


def apply_repository(
    session: Session, *, source_repository_id: int, co_ids: list[int],
    target_repository_id: int,
) -> int:
    """Reassign every in-scope specimen to ``target_repository_id`` (give them away).

    ``catalog_number`` is unchanged (it stays the immutable identifier, prefix and all);
    only the owning-collection FK moves. Returns the count updated.
    """
    if not target_repository_id:
        raise ValueError("A target collection is required.")
    if target_repository_id == source_repository_id:
        raise ValueError("Target collection is the same as the working collection.")
    cos = _load_in_scope(session, source_repository_id, co_ids)
    target = session.get(Repository, target_repository_id)
    if target is None:
        raise ValueError("The target collection does not exist.")
    if target.is_default:
        numberless = sum(1 for co in cos if co.catalog_number is None)
        if numberless:
            raise ValueError(
                f"{numberless} of these specimens have no catalog number, and every "
                "specimen in your own collection must have one. Give them a number "
                "in Records first, or leave them out. Nothing was moved.")
    now = _utcnow()
    for co in cos:
        co.repository_id = target_repository_id
        co.updated_at = now
    session.flush()
    return len(cos)
