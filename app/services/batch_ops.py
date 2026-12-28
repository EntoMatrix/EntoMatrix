"""Batch tools — build a collection-scoped specimen set and apply a bulk operation
to it: reassign collection, set disposition (#78, parent #72) or confidentiality (#150).

The set is put together on the page and arrives here as specimen ids; ``by_collection`` says
which collections they are in, and only one of them, the *working collection*, is worked on.

Then one optional bulk op over the matched set: set ``disposition_id``, reassign
``repository_id`` (give specimens away), or set / remove the ``confidential`` flag of the
specimens or of their collecting events. An event is shared, also between collections, so
``event_reach`` says beforehand whom else its flag concerns. A moved one goes by the right number (`catalog_numbers.place`).

SAFETY (hard requirement, #78 discussion): every apply is scoped to a single *working collection*
(a ``repository_id``), and ``_load_in_scope`` asserts it before any write. So a specimen in another
collection can be listed, as not changed (user, 2026-12-28), but **never** modified — you only move /
re-dispose specimens you physically hold. Bad input is reported loudly, never silently skipped (project rule).
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass

from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload, selectinload

from app.models import CatalogNumber, CollectionObject, Repository, Taxon
from app.models.base import _utcnow
from app.services import catalog_numbers
from app.services.explore import id_list, value_list
from app.services.label_text import format_place
from app.services.type_status import told_taxon_ids
from app.services.taxa import taxon_links, confidential_taxa, expand_taxon_scope, format_scientific_name


# ── data shapes ─────────────────────────────────────────────────────────────

@dataclass
class SpecimenMatch:
    """An in-scope specimen, safe to operate on."""
    co_id: int
    catalog: str | None     # None — a foreign-collection specimen without a number
    taxon_label: str
    disposition: str        # current disposition name, or "" if none
    confidential: str = ""  # which flags withhold it: "collection object", "collecting event", "taxon", or ""
    repository_id: int | None = None
    place: str = ""
    date: str = ""


@dataclass(frozen=True)
class EventReach:
    """What a change to the collecting events of a set touches. An event is shared: its flag
    withholds every specimen collected there, also the ones outside the set."""
    events: int
    without_event: int      # specimens of the set that have no collecting event
    others_here: int        # further specimens of these events in the working collection
    others_elsewhere: int   # … and in other collections
    others_listed: int = 0  # … and in the list the user sees, but not to be changed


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
    return expand_taxon_scope(taxon_id, *taxon_links(session))


def _current_taxon_label(co: CollectionObject, idx: dict[int, Taxon]) -> str:
    for d in co.determinations:
        if d.is_current:
            t = idx.get(d.taxon_id)
            return format_scientific_name(t) if t else "— undetermined —"
    return "— undetermined —"


def _to_match(co: CollectionObject, idx: dict[int, Taxon], hidden: dict[int, str]) -> SpecimenMatch:
    return SpecimenMatch(
        co_id=co.id,
        catalog=co.catalog_number,
        taxon_label=_current_taxon_label(co, idx),
        disposition=(co.disposition.name if co.disposition else ""),
        confidential=", ".join(
            [label for label, record in (("collection object", co), ("collecting event", co.collecting_event))
            if record is not None and record.confidential]
            + ["taxon"] * bool(told_taxon_ids(co.determinations) & hidden.keys())),
        repository_id=co.repository_id,
        place=format_place(co.collecting_event),
        date=(co.collecting_event.event_date or "") if co.collecting_event else "",
    )


# ── build the specimen set ───────────────────────────────────────────────────

def split_catalog_numbers(session: Session, text: str,
                          repository_id: int | None = None) -> list[str]:
    """Typed or pasted catalog numbers, each once, in their order. The one rule for every field.

    Commas, semicolons, tabs and line breaks separate; so does a space, except inside a number
    that exists ("NM W 1") and after a word without a digit: "NHMW 99" is one number, found or
    not. Its second half alone could be somebody else's "99".
    """
    query = session.query(CatalogNumber.number).join(
        CollectionObject, CollectionObject.id == CatalogNumber.collection_object_id).filter(CatalogNumber.number.contains(" "))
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


def known_catalog_numbers(session: Session, text: str) -> tuple[list[str], list[str]]:
    """Typed or pasted catalog numbers: (those some specimen has, those none has)."""
    numbers = split_catalog_numbers(session, text)
    known = {n for (n,) in session.query(CatalogNumber.number)
             .filter(CatalogNumber.collection_object_id.is_not(None), CatalogNumber.number.in_(value_list(numbers)))}
    return [n for n in numbers if n in known], [n for n in numbers if n not in known]


def by_collection(session: Session, co_ids: list[int]) -> dict[int, int]:
    """repository_id → how many of the specimens are in that collection."""
    return dict(session.query(CollectionObject.repository_id, func.count())
                .filter(CollectionObject.id.in_(id_list(co_ids)))
                .group_by(CollectionObject.repository_id).tuples())


def fetch_by_ids(
    session: Session, *, co_ids: list[int], repository_id: int | None = None
) -> list[SpecimenMatch]:
    """Re-read a specimen set by id, only those in ``repository_id`` if it is given. The id —
    not the catalog number — is the handle: a specimen may have no number at all."""
    if not co_ids:
        return []
    idx = _taxon_index(session)
    cos = (
        session.query(CollectionObject)
        .filter(CollectionObject.id.in_(id_list(co_ids)),
                *([CollectionObject.repository_id == repository_id] if repository_id is not None else []))
        .options(selectinload(CollectionObject.determinations), joinedload(CollectionObject.disposition),
                 joinedload(CollectionObject.collecting_event))
        .order_by(CollectionObject.catalog_number)
        .all()
    )
    hidden = confidential_taxa(session)
    return [_to_match(co, idx, hidden) for co in cos]


# ── apply a bulk operation (in-scope only) ───────────────────────────────────

def _load_in_scope(
    session: Session, source_repository_id: int, co_ids: list[int]
) -> list[CollectionObject]:
    """Load the specimens and REFUSE if any is missing or not in the working collection.

    This is the last-line guarantee that a bulk op never touches a cross-collection
    specimen, independent of how the caller built the id list.
    """
    ids = list(dict.fromkeys(co_ids))  # de-dupe, keep order
    cos = session.query(CollectionObject).filter(CollectionObject.id.in_(id_list(ids))).all()
    found = {co.id for co in cos}
    missing = [i for i in ids if i not in found]
    if missing:
        raise ValueError(f"Collection object ids not found: {missing}")
    foreign = [co.id for co in cos if co.repository_id != source_repository_id]
    if foreign:
        raise ValueError(
            f"Refusing to modify {len(foreign)} collection object(s) that are not in the working "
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


def dispositions_now(session: Session, *, source_repository_id: int, co_ids: list[int]) -> Counter:
    """Which disposition they have now (id, None: none), to be told before another one takes its place."""
    return Counter(co.disposition_id for co in _load_in_scope(session, source_repository_id, co_ids))


# REVIEW 0.2.1: A collecting event can be shared by records outside the set and in other collections. Is the
# user told about every record that a change to the event reaches, with the right numbers?
def event_reach(
    session: Session, *, source_repository_id: int, co_ids: list[int], listed=()
) -> EventReach:
    """What `apply_event_confidential` would touch, to be shown before it is applied. ``listed``: the user sees
    these too, but they are not to be changed (excluded, or of another collection)."""
    cos = _load_in_scope(session, source_repository_id, co_ids)
    event_ids = {co.collecting_event_id for co in cos if co.collecting_event_id is not None}
    in_set = {co.id for co in cos}
    others = [
        (co_id, repo) for co_id, repo, event_id in session.query(
            CollectionObject.id, CollectionObject.repository_id,
            CollectionObject.collecting_event_id)
        if event_id in event_ids and co_id not in in_set]
    listed = set(listed)
    in_list = sum(co_id in listed for co_id, _ in others)
    others = [repo for co_id, repo in others if co_id not in listed]
    here = sum(1 for repo in others if repo == source_repository_id)
    return EventReach(
        events=len(event_ids),
        without_event=sum(1 for co in cos if co.collecting_event_id is None),
        others_here=here, others_elsewhere=len(others) - here, others_listed=in_list)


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


def numbers_after_move(session: Session, *, co_ids: list[int], target_repository_id: int) -> list[tuple[str, str]]:
    """(number now, number then) of those that go by another one there: the one they have from that collection already.
    What cannot be moved is not told here, `apply_repository` refuses it."""
    found = []
    for i in co_ids:
        co = session.get(CollectionObject, i)
        try:
            then = catalog_numbers.number_in(session, co, target_repository_id) if co is not None else None
        except ValueError:
            continue
        if co is not None and then != co.catalog_number:
            found.append((co.catalog_number or "no number", then))
    return found


def apply_repository(
    session: Session, *, source_repository_id: int, co_ids: list[int],
    target_repository_id: int,
) -> int:
    """Reassign every in-scope specimen to ``target_repository_id`` (give them away).

    It keeps its number until it is given one there, or goes by the one it has from there
    (`catalog_numbers.place`). Returns the count updated.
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
                f"{numberless} of these collection objects have no catalog number, and every "
                "collection object in your own collection must have one. Give them a number "
                "in Records first, or leave them out. Nothing was moved.")
    clash = []
    for co in cos:
        try:
            catalog_numbers.number_in(session, co, target_repository_id)
        except ValueError as exc:
            clash.append(str(exc).split(". ")[0])
    if clash:
        raise ValueError(f"{len(clash)} of these catalog numbers cannot be used there: {'; '.join(clash[:3])}"
                         f"{' …' if len(clash) > 3 else ''}. Nothing was moved.")
    now = _utcnow()
    for co in cos:
        catalog_numbers.place(session, co, target_repository_id)
        co.updated_at = now
    session.flush()
    return len(cos)
