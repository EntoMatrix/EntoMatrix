"""Identifier (label code) management.

Codes are sequential per collection, e.g. "JJPC-03963" (reserve_sequential_codes).
Legacy random 4-char codes (e.g. "AB3C") may still exist in the table from before
the format change, but are no longer generated.

Workflow:
  reserve_sequential_codes(session, prefix, n) → create a batch of n sequential codes
  all_batches_with_reserved(session)→ batches with ≥1 reserved code, newest first (viewer)
  codes_for_batch(session, batch_id)→ reserved codes in a specific batch
  assign_code(session, code, co_id) → link a reserved code to a CollectionObject
  reserved_codes(session)           → flat list of all reserved codes (for digitize dropdown)
  codes_for_object(session, co_id)  → all codes assigned to a given specimen
"""
from __future__ import annotations

import itertools
from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.models import LabelBatch, LabelCode, CatalogNumber, CollectionObject
from app.models.base import _utcnow


@dataclass
class BatchInfo:
    batch_id: int
    created_at: str
    n_reserved: int
    n_total: int


@dataclass
class BatchStats:
    total_batches: int
    total_codes: int
    total_assigned: int
    total_reserved: int


def batch_stats(session: Session) -> BatchStats:
    from sqlalchemy import func
    total   = session.query(func.count(LabelCode.id)).scalar() or 0
    assigned = session.query(func.count(LabelCode.id)).filter(LabelCode.status == "assigned").scalar() or 0
    batches = session.query(func.count(LabelBatch.id)).scalar() or 0
    return BatchStats(
        total_batches=batches,
        total_codes=total,
        total_assigned=assigned,
        total_reserved=total - assigned,
    )


def all_batches_with_reserved(session: Session) -> list[BatchInfo]:
    """All batches that still have at least one reserved code, newest first —
    including batches where some codes are already assigned. Drives the reserved-
    codes viewer (each batch offers "Add to print queue")."""
    from sqlalchemy import func
    n_reserved = func.count(LabelCode.id).filter(LabelCode.status == "reserved")
    n_total    = func.count(LabelCode.id)
    rows = (
        session.query(
            LabelBatch.id,
            LabelBatch.created_at,
            n_reserved.label("n_reserved"),
            n_total.label("n_total"),
        )
        .join(LabelCode, LabelCode.batch_id == LabelBatch.id)
        .group_by(LabelBatch.id)
        .having(n_reserved > 0)
        .order_by(LabelBatch.created_at.desc())
        .all()
    )
    return [BatchInfo(r.id, r.created_at, r.n_reserved, r.n_total) for r in rows]


def codes_for_batch(session: Session, batch_id: int) -> list[str]:
    """Reserved codes belonging to a specific batch."""
    return [
        lc.code
        for lc in session.query(LabelCode)
        .filter(LabelCode.batch_id == batch_id, LabelCode.status == "reserved")
        .order_by(LabelCode.created_at)
        .all()
    ]


def assign_code(session: Session, code: str, collection_object_id: int) -> LabelCode:
    """Mark a reserved code as assigned and link it to a CollectionObject."""
    lc = session.query(LabelCode).filter(LabelCode.code == code).one()
    if lc.status == "assigned":
        raise ValueError(f"Code {code!r} is already assigned.")
    lc.collection_object_id = collection_object_id
    lc.status = "assigned"
    lc.updated_at = _utcnow()

    co = session.get(CollectionObject, collection_object_id)
    if co and not co.catalog_number:
        co.catalog_number = code
        co.updated_at = _utcnow()

    session.flush()
    return lc


_USUAL_DIGITS = 6


# REVIEW 0.2.1: Catalog numbers cannot be changed later: no number may be given out twice, and one odd number
# must not move all others up for good.
def _next_sequential_number(session: Session, prefix: str) -> int:
    """The number after the highest one behind this prefix: among the labels, which the app gave out itself,
    and among the catalog numbers, as what came with an import or was typed never was a label (#201).

    Of the catalog numbers those up to six digits count, longer ones only where they are the rule in the
    collection: a single one is a date or a mistake ("JJPC-20190512") and would move all further numbers
    up, for good. Compared as numbers: as text "99999" sorts after "100000", and "0005200" is 5200.
    """
    from sqlalchemy import Integer, String, cast, func, union

    def numbers(column):
        suffix = func.substr(column, len(prefix) + 1)
        return session.query(cast(suffix, Integer).label("n")).filter(
            column.startswith(prefix, autoescape=True), suffix != "", suffix.op("NOT GLOB")("*[^0-9]*"), func.length(suffix) < 16)
    labels = numbers(LabelCode.code)
    # A union: a label that was used is a catalog number, too, and counts once.
    each = union(labels, numbers(CatalogNumber.number)).subquery().c.n
    digits = func.length(cast(each, String))
    usual, long = [], []                    # (how many, the highest) for each length
    for size, n, top in session.query(digits, func.count(), func.max(each)).group_by(digits):
        (usual if size <= _USUAL_DIGITS else long).append((n, top))
    among_usual = sum(n for n, _ in usual)
    n, top = max(long, default=(0, 0))
    highest = top if n > among_usual and n >= (3 if usual else 2) else max((top for _, top in usual), default=0)
    return max(highest, max((n for (n,) in labels), default=0)) + 1


# How a specimen WITHOUT a catalog number is named wherever a number would stand. Such
# a specimen is only ever one held in a foreign collection (migration 0072).
NO_CATALOG_NUMBER = "no number"


def catalog_label(catalog_number: str | None) -> str:
    """The catalog number for display, or the one shared "no number" wording."""
    return (catalog_number or "").strip() or NO_CATALOG_NUMBER


def format_catalog_display(collection_code: str | None, catalog_number: str | None, prefix: str = "") -> str:
    """Render a specimen identifier for display without doubling the collection code.

    ``catalog_number`` embeds the collection-code prefix (``JJPRC-00001``) and is
    immutable — it travels with the specimen, so after a transfer the current
    holder (``collection_code``) can differ from that prefix. Display rule:

      * still in its home collection (catalog starts with collection_code) →
        show the catalog number alone (``JJPRC-00001``); the prefix already names
        the origin, so repeating it as ``JJPRC JJPRC-00001`` is redundant.
      * transferred (foreign collection_code) → show both, current holder first
        (``ABC  JJPRC-00001``), which is genuinely informative.

      * no catalog number (a specimen in a foreign collection may have none) →
        ``ABC · no number``, or just ``no number`` for a collection without a code.

    ``prefix``: that of the collection's namespace, which need not be its code; a number with it is at home, too.

    Display-only; never mutates the stored fields (catalog_number must keep its
    prefix for TaxonWorks matching).
    """
    cc = (collection_code or "").strip()
    cn = (catalog_number or "").strip()
    if not cn:
        return f"{cc} · {NO_CATALOG_NUMBER}" if cc else NO_CATALOG_NUMBER
    if prefix and cn.startswith(prefix):
        return cn
    if cc and (cn == cc or cn.startswith(f"{cc}-") or cn.startswith(f"{cc} ")):
        return cn
    return f"{cc} {cn}".strip()


def reserve_sequential_codes(
    session: Session, prefix: str, count: int
) -> tuple[int, list[str]]:
    """Generate `count` sequential codes like 'JJPC-03963' and reserve them in a new batch. ``prefix``: that of the own
    collection's namespace, separator included ("JJPC-").

    Returns (batch_id, codes).
    Codes are reserved; call assign_code() per specimen after creating CollectionObjects.
    """
    if not prefix:
        raise ValueError("Your own collection has no catalog number prefix. Enter it in Controlled Vocabularies first.")
    start = _next_sequential_number(session, prefix)
    taken = {n for column in (CatalogNumber.number, LabelCode.code)
             for (n,) in session.query(column).filter(column.startswith(prefix, autoescape=True))}
    free = (code for n in itertools.count(start) if (code := f"{prefix}{n:05d}") not in taken)
    codes = list(itertools.islice(free, count))

    now = _utcnow()
    batch = LabelBatch(created_at=now, updated_at=now)
    session.add(batch)
    session.flush()

    for code in codes:
        session.add(LabelCode(
            code=code, status="reserved",
            batch_id=batch.id,
            created_at=now, updated_at=now,
        ))
    session.flush()
    return batch.id, codes


def reserved_codes(session: Session) -> list[str]:
    """Flat list of all reserved codes across all batches (for the digitize dropdown)."""
    return [
        lc.code
        for lc in session.query(LabelCode)
        .filter(LabelCode.status == "reserved")
        .order_by(LabelCode.created_at)
        .all()
    ]


def codes_for_object(session: Session, collection_object_id: int) -> list[str]:
    return [
        lc.code
        for lc in session.query(LabelCode)
        .filter(LabelCode.collection_object_id == collection_object_id)
        .all()
    ]
