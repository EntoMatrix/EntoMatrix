from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.media import Media
from app.models.person import Person
from app.models.base import _utcnow
from app.services import stored_filters
from app.services.recency import by_recency, last_used


def _check_consent_exclusive(confidential: bool, consent_approved: bool) -> None:
    """Confidential (obscure on export) and Consented (export with name) are
    opposite intents — never both (mirrors the DB CHECK; raises a friendly error)."""
    if confidential and consent_approved:
        raise ValueError(
            "A person cannot be both Confidential and Consented — these are "
            "opposite export choices."
        )

# Human-readable label for each FK column that references person(id).
_FK_LABELS: dict[tuple[str, str], str] = {
    ("collecting_event",   "recorded_by_id"):          "recorded-by on collecting events",
    ("collecting_event_collector", "person_id"):       "recorded-by on collecting events",
    ("permit_person",      "person_id"):                "person on permits and projects",
    ("loan",               "person_id"):                "person on loans",
    ("taxon_determination","identified_by_id"):         "identified-by on determinations",
    ("print_queue",        "identified_by_id"):         "determiner on identification labels in the print queue",
    ("person_defaults",    "default_identified_by_id"): "set as default identified-by",
    ("person_defaults",    "default_recorded_by_id"):   "set as default recorded-by",
}


def list_persons(session: Session) -> list[Person]:
    return session.query(Person).order_by(Person.full_name).all()


def person_options(session: Session) -> dict[str, str]:
    """Return {full_name: full_name} for use in ui.select.

    Key and label are both the full name — abbreviated name never appears in forms.
    Abbreviated name is accessible via Person.label_name for label printing only.
    """
    return {p.dwc_name: p.display_label for p in list_persons(session)}


# Where a person's use counts, per field (see recent_person_names).
USED_AS_RECORDED_BY = (("collecting_event", "recorded_by_id"),
                       ("collecting_event_collector", "person_id"))
USED_AS_IDENTIFIED_BY = (("taxon_determination", "identified_by_id"),
                         ("print_queue", "identified_by_id"))     # plain det. labels
USED_AS_RIGHTS_HOLDER = (("media", "rights_holder_id"),)
USED_AS_CONTACT = (("repository", "person_id"),)


def recent_person_names(session: Session, used_in) -> list[str]:
    """All full names, the ones most recently used in ``used_in`` first, the rest
    alphabetically — the list an empty person field opens with."""
    return [p.dwc_name for p in by_recency(list_persons(session),
                                           last_used(session, used_in))]


def get_or_create_person(
    session: Session,
    *,
    full_name: str,
) -> Person:
    """Return the existing Person with this name, or create a new one.

    Safe to call multiple times within the same transaction — session.flush()
    inside create_person makes the new row visible to subsequent queries in the
    same session, so a second call with the same name finds the already-flushed
    row instead of hitting the unique constraint.
    """
    existing = session.query(Person).filter_by(full_name=full_name.strip()).first()
    if existing:
        return existing
    return create_person(session, full_name=full_name)


def split_people(session: Session, value: str | None) -> list[str]:
    """The names in a recordedBy text ("A | B"), each once.

    A known person whose own name has a "|" in it stays whole, also beside others: splitting
    an entry the user already has would leave its confidential flag behind."""
    def pieces(text: str) -> tuple[str, ...]:
        return tuple(p for p in (p.strip() for p in text.split("|")) if p)

    value = (value or "").strip()
    if "|" not in value:
        return [value] if value else []
    if session.query(Person).filter_by(full_name=value).first():
        return [value]
    parts = pieces(value)
    with_bar: dict[tuple[str, ...], str] = {}
    for name in session.scalars(select(Person.full_name).where(Person.full_name.contains("|"))
                                .order_by(Person.id)):
        key = pieces(name)                      # "A | B" goes before an "A || B"
        if key not in with_bar or [p.strip() for p in name.split("|")] == list(key):
            with_bar[key] = name
    names, i = [], 0
    while i < len(parts):
        length = next((n for n in range(len(parts) - i, 1, -1)
                       if tuple(parts[i:i + n]) in with_bar), 1)
        names.append(with_bar[tuple(parts[i:i + length])] if length > 1 else parts[i])
        i += length
    return list(dict.fromkeys(names))


def spellings(session: Session, name: str) -> list[str]:
    """How People write this name, whatever its capitals and spaces: just as asked, if that is there; else each one."""
    if session.query(Person).filter_by(full_name=name).first():
        return [name]
    def plain(text: str) -> str:
        return " ".join(text.split()).casefold()
    return [n for n in session.scalars(select(Person.full_name).order_by(Person.id)) if plain(n) == plain(name)]


def resolve_people(session: Session, value: str | None) -> list[Person]:
    """The persons named in a recordedBy text, created where unknown."""
    return [get_or_create_person(session, full_name=n) for n in split_people(session, value)]


def recorded_by_ids(session: Session, value: str | None) -> dict:
    """``resolve_people`` as the two event keys that store it (``events.py`` write paths)."""
    ids = [p.id for p in resolve_people(session, value)]
    return {"recorded_by_id": ids[0] if ids else None, "further_recorded_by_ids": ids[1:]}


def create_person(
    session: Session,
    *,
    full_name: str,
    abbreviated_name: str | None = None,
    orcid: str | None = None,
    confidential: bool = False,
    consent_approved: bool = False,
) -> Person:
    _check_consent_exclusive(confidential, consent_approved)
    p = Person(
        full_name=full_name.strip(),
        abbreviated_name=abbreviated_name.strip() if abbreviated_name else None,
        orcid=orcid.strip() if orcid else None,
        confidential=1 if confidential else 0,
        consent_approved=1 if consent_approved else 0,
        created_at=_utcnow(),
        updated_at=_utcnow(),
    )
    session.add(p)
    session.flush()
    return p


def update_person(
    session: Session,
    person_id: int,
    *,
    full_name: str,
    abbreviated_name: str | None = None,
    orcid: str | None = None,
    confidential: bool = False,
    consent_approved: bool = False,
) -> Person:
    _check_consent_exclusive(confidential, consent_approved)
    p = session.get(Person, person_id)
    if p is None:
        raise ValueError(f"Person {person_id} not found")
    old, p.full_name = p.full_name, full_name.strip()
    p.abbreviated_name = abbreviated_name.strip() if abbreviated_name else None
    p.orcid            = orcid.strip() if orcid else None
    p.confidential     = 1 if confidential else 0
    p.consent_approved = 1 if consent_approved else 0
    p.updated_at       = _utcnow()
    session.flush()
    if old != p.full_name:
        stored_filters.repoint(session, "person", old, p.full_name)
        _credit_anew(session, old, p.full_name)
    return p


def _credit_anew(session: Session, old: str, new: str) -> None:
    """The pictures that name the photographer only as text: they are withheld by this name (`media_export.gather`)."""
    session.query(Media).filter(Media.creator == old).update({"creator": new})


def delete_person(session: Session, person_id: int) -> None:
    p = session.get(Person, person_id)
    if p is None:
        return
    blocking = _blocking_description(session, person_id)
    if blocking:
        raise ValueError(f"Cannot delete '{p.full_name}': still used as {blocking}.")
    stored_filters.before_delete(session, "person", p.full_name, p.full_name)
    session.delete(p)
    session.flush()


@dataclass(frozen=True)
class MergePreview:
    keep_id: int
    keep_name: str
    absorb_id: int
    absorb_name: str
    reference_count: int   # total rows that will be re-pointed
    note: str = ""         # what else the merge changes


def merge_preview(session: Session, keep_id: int, absorb_id: int) -> MergePreview:
    """Return a preview of what a merge would do without committing anything."""
    keep   = session.get(Person, keep_id)
    absorb = session.get(Person, absorb_id)
    if keep is None or absorb is None:
        raise ValueError("One or both persons not found")

    count = _count_references(session, absorb_id)
    return MergePreview(
        keep_id=keep_id,
        keep_name=keep.full_name,
        absorb_id=absorb_id,
        absorb_name=absorb.full_name,
        reference_count=count,
        note=f"{absorb.full_name} is confidential, so {keep.full_name} becomes confidential, too"
             f"{', and the consent to be named is taken back' if keep.consent_approved else ''}."
             if absorb.confidential and not keep.confidential else "",
    )


# REVIEW 0.2.1: PRIVACY. After a merge nothing may be exported that was withheld before. Look at collectors,
# photographers by id and by name, stored filters, and the consent of either person.
def merge_persons(session: Session, keep_id: int, absorb_id: int) -> None:
    """Re-point every FK reference from absorb → keep, then delete absorb.

    Uses PRAGMA foreign_key_list to discover referencing columns dynamically —
    no hardcoded table/column list needed.
    """
    if keep_id == absorb_id:
        raise ValueError("Cannot merge a person with themselves")

    keep   = session.get(Person, keep_id)
    absorb = session.get(Person, absorb_id)
    if keep is None or absorb is None:
        raise ValueError("One or both persons not found")

    # Both on one event: the absorbed one's place is dropped, or the event would name the
    # same person twice (refused by the DB).
    for first, further in ((keep_id, absorb_id), (absorb_id, keep_id)):
        session.execute(
            text("DELETE FROM collecting_event_collector WHERE person_id = :further AND "
                 "collecting_event_id IN "
                 "(SELECT id FROM collecting_event WHERE recorded_by_id = :first)"),
            {"first": first, "further": further})
    session.execute(
        text("DELETE FROM collecting_event_collector WHERE person_id = :absorb AND "
             "collecting_event_id IN (SELECT collecting_event_id FROM "
             "collecting_event_collector WHERE person_id = :keep)"),
        {"keep": keep_id, "absorb": absorb_id})
    session.execute(
        text("DELETE FROM permit_person WHERE person_id = :absorb AND permit_id IN "
             "(SELECT permit_id FROM permit_person WHERE person_id = :keep)"),
        {"keep": keep_id, "absorb": absorb_id})

    for table, col in _fk_references_to_person(session):
        session.execute(
            text(f'UPDATE "{table}" SET "{col}" = :keep WHERE "{col}" = :absorb'),
            {"keep": keep_id, "absorb": absorb_id},
        )

    stored_filters.repoint(session, "person", absorb.full_name, keep.full_name)
    _credit_anew(session, absorb.full_name, keep.full_name)
    # The records of a confidential person stay so (#201), like those of a merged taxon.
    if absorb.confidential and not keep.confidential:
        keep.confidential, keep.consent_approved, keep.updated_at = 1, 0, _utcnow()

    # Close the gaps the dropped places left: the identical-event match counts 2, 3, …
    last, position = None, 0
    for row_id, event_id, old in session.execute(text(
            "SELECT id, collecting_event_id, position FROM collecting_event_collector "
            "ORDER BY collecting_event_id, position")).fetchall():
        position = position + 1 if event_id == last else 2
        last = event_id
        if position != old:
            session.execute(text("UPDATE collecting_event_collector SET position = :p "
                                 "WHERE id = :id"), {"p": position, "id": row_id})

    session.flush()
    session.expire_all()      # written past the ORM: a loaded event would keep the old names
    session.delete(absorb)
    session.flush()


# ── internal helpers ─────────────────────────────────────────────────────────

def _all_user_tables(session: Session) -> list[str]:
    rows = session.execute(
        text("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' AND name != 'alembic_version'")
    ).fetchall()
    return [r[0] for r in rows]


def _fk_references_to_person(session: Session) -> list[tuple[str, str]]:
    """Return [(table, column), …] for every FK column that references person(id)."""
    refs = []
    for table in _all_user_tables(session):
        fk_rows = session.execute(
            text(f"PRAGMA foreign_key_list(\"{table}\")")
        ).fetchall()
        for fk in fk_rows:
            # PRAGMA columns: id, seq, table, from, to, on_update, on_delete, match
            ref_table = fk[2]
            from_col  = fk[3]
            to_col    = fk[4]
            if ref_table == "person" and to_col == "id":
                refs.append((table, from_col))
    return refs


def _blocking_description(session: Session, person_id: int) -> str:
    """Return a human-readable string describing what still references this person.

    Returns empty string when no references exist (delete is safe).
    """
    parts: list[str] = []
    for table, col in _fk_references_to_person(session):
        count = session.execute(
            text(f'SELECT COUNT(*) FROM "{table}" WHERE "{col}" = :id'),
            {"id": person_id},
        ).scalar()
        if count:
            label = _FK_LABELS.get((table, col), f"{col} in {table}")
            parts.append(f"{label} ({count})" if count > 1 else label)
    return ", ".join(parts)


def _count_references(session: Session, person_id: int) -> int:
    total = 0
    for table, col in _fk_references_to_person(session):
        row = session.execute(
            text(f'SELECT COUNT(*) FROM "{table}" WHERE "{col}" = :id'),
            {"id": person_id},
        ).fetchone()
        total += row[0]
    return total
