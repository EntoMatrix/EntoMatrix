"""Loans (#186): what you lent to others (``OUT``) and what others lent to you (``IN``).

Computed, never stored: whether a loan is open, overdue or returned, and where a specimen is
now. Stored is when each specimen came back, and for an incoming loan when all of it went back.
Numbers are individuals (``individualCount``), as with permits. Docs: docs/loans.md.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from app.models import (CollectionObject, Loan, LoanContent, LoanDocument, LoanSpecimen, Person,
                        Repository)
from app.models.base import _utcnow
from app.services import documents

OUT, IN = "out", "in"
OPEN, OVERDUE, RETURNED = "open", "overdue", "returned"


@dataclass(frozen=True)
class LoanView:
    """One loan as the list and its page show it."""
    id: int
    direction: str
    name: str                           # the other side
    repository_id: int | None
    collection: str | None
    person: str | None
    reference_number: str | None
    status: str
    date_start: str | None
    date_due: str | None
    returned_on: str | None             # the last day, once everything is back
    expected: int | None                # IN: how many arrived: the sum of its lines
    entered: int                        # specimens in the database (individuals)
    back: int                           # of these, returned

    @property
    def away(self) -> int:
        return self.entered - self.back

    @property
    def title(self) -> str:
        return ", ".join(filter(None, (self.name, self.reference_number)))


def option_names(found: list[LoanView]) -> dict[int, str]:
    """For a choice field: loans that would read the same get their dates, then their id."""
    names = {v.id: v.title for v in found}
    for more in (lambda v: v.date_start and f"from {v.date_start}",
                 lambda v: v.date_due and f"due {v.date_due}", lambda v: f"#{v.id}"):
        seen = list(names.values())
        names = {v.id: ", ".join(filter(None, (
            names[v.id], more(v) if seen.count(names[v.id]) > 1 else None))) for v in found}
    return names


@dataclass
class LoanInput:
    """What the form holds."""
    direction: str
    repository_id: int | None = None
    person_id: int | None = None
    reference_number: str | None = None
    purpose: str | None = None
    date_start: str | None = None
    date_due: str | None = None
    contents: list[tuple[float | str | None, str | None]] = field(default_factory=list)   # IN: (number, what)
    remarks: str | None = None


# ── reading ──────────────────────────────────────────────────────────────────

def _views(session: Session, loans: list[Loan]) -> list[LoanView]:
    today = date.today().isoformat()
    rows: dict[int, list] = {}
    for loan_id, count, back in session.query(
            LoanSpecimen.loan_id, CollectionObject.individual_count, LoanSpecimen.date_returned) \
            .join(CollectionObject, CollectionObject.id == LoanSpecimen.collection_object_id) \
            .filter(LoanSpecimen.loan_id.in_([loan.id for loan in loans])):
        rows.setdefault(loan_id, []).append((count, back))
    out = []
    for loan in loans:
        mine = rows.get(loan.id, [])
        if loan.direction == IN:
            returned = loan.date_returned
        else:
            returned = max(b for _, b in mine) if mine and all(b for _, b in mine) else None
        status = RETURNED if returned else \
            OVERDUE if loan.date_due and loan.date_due < today else OPEN
        collection = loan.repository.collection_full_name if loan.repository else None
        person = loan.person.full_name if loan.person else None
        out.append(LoanView(
            id=loan.id, direction=loan.direction, name=collection or person,
            repository_id=loan.repository_id, collection=collection,
            person=person, reference_number=loan.reference_number, status=status,
            date_start=loan.date_start, date_due=loan.date_due, returned_on=returned,
            expected=sum(c.specimen_count for c in loan.contents) or None, entered=sum(n for n, _ in mine),
            back=sum(n for n, b in mine if b)))
    return out


_ORDER = {OVERDUE: 0, OPEN: 1, RETURNED: 2}


def views(session: Session) -> list[LoanView]:
    """All loans: outgoing first; overdue before open before returned, then by due date."""
    found = _views(session, session.query(Loan).order_by(Loan.id.desc()).all())
    return sorted(found, key=lambda v: (v.direction == IN, _ORDER[v.status],
                                        v.date_due is None, v.date_due or ""))


def view(session: Session, loan_id: int) -> LoanView | None:
    loan = session.get(Loan, loan_id)
    return _views(session, [loan])[0] if loan is not None else None


def open_incoming(session: Session) -> list[LoanView]:
    """What can be digitized."""
    return [v for v in views(session) if v.direction == IN and v.status != RETURNED]


def loans_of(session: Session, co_id: int) -> list[tuple[LoanView, str | None]]:
    """The loans of a specimen, the current ones first, each with the day it came back."""
    rows = session.query(Loan, LoanSpecimen.date_returned).join(
        LoanSpecimen, LoanSpecimen.loan_id == Loan.id) \
        .filter(LoanSpecimen.collection_object_id == co_id).all()
    found = zip(_views(session, [loan for loan, _ in rows]), (back for _, back in rows))
    return sorted(found, key=lambda x: (x[1] is not None, -x[0].id))


def contents(session: Session, loan_id: int) -> list[tuple[int, str | None]]:
    """(number, what) of each line, in the order entered."""
    return [(c.specimen_count, c.description) for c in _get(session, loan_id).contents]


def specimens(session: Session, loan_id: int) -> list[tuple[int, int, str | None]]:
    """(specimen id, individuals, returned on) in the order they were added."""
    return [tuple(r) for r in session.query(
        LoanSpecimen.collection_object_id, CollectionObject.individual_count,
        LoanSpecimen.date_returned).join(
        CollectionObject, CollectionObject.id == LoanSpecimen.collection_object_id)
        .filter(LoanSpecimen.loan_id == loan_id).order_by(LoanSpecimen.id)]


def record_ids(session: Session, loan_id: int) -> tuple[list[int], list[int], list[int]]:
    """As `permits.record_ids`: its collection objects, returned ones too; it has nothing else."""
    _get(session, loan_id)
    return [co_id for co_id, _, _ in specimens(session, loan_id)], [], []


# ── writing ──────────────────────────────────────────────────────────────────

def _get(session: Session, loan_id: int) -> Loan:
    loan = session.get(Loan, loan_id)
    if loan is None:
        raise ValueError("This loan no longer exists.")
    return loan


def day(value: str | None, what: str) -> str | None:
    """A full date or None; anything else is refused."""
    value = (value or "").strip()
    if not value:
        return None
    try:
        if len(value) == 10:
            return date.fromisoformat(value).isoformat()
    except ValueError:
        pass
    raise ValueError(f"{what}: a full date is needed, e.g. 2026-04-01.")


def check_lines(entered: list[tuple[float | str | None, str | None]]) -> list[tuple[int, str | None]]:
    """The lines to store: an empty one is left out, one that cannot be counted is refused."""
    lines = []
    for count, what in entered:
        what = (what or "").strip() or None
        if isinstance(count, str):             # as typed
            typed = count.strip()
            if typed and not re.fullmatch(r"-?\d+(\.\d+)?", typed):
                raise ValueError(f"Contents: “{typed}” is not a number of collection objects.")
            count = float(typed) if typed else None
        if count is None:
            if what:
                raise ValueError(f"Contents: “{what}” has no number of collection objects.")
            continue
        if count < 1:
            raise ValueError("Contents: a number of collection objects must be at least 1.")
        if count != int(count):
            raise ValueError("Contents: a number of collection objects is a whole number.")
        lines.append((int(count), what))
    return lines


def save_loan(session: Session, loan_id: int | None, data: LoanInput) -> Loan:
    """Create or change a loan. Its specimens and documents stay as they are."""
    if data.direction not in (OUT, IN):
        raise ValueError("Outgoing or incoming? Choose one.")
    incoming = data.direction == IN
    if incoming and data.repository_id is None:
        raise ValueError("The collection they belong to is missing.")
    if data.repository_id is None and data.person_id is None:
        raise ValueError("To whom? Enter a person or a collection.")
    if data.repository_id is not None:
        repo = session.get(Repository, data.repository_id)
        if repo is None:
            raise ValueError("This collection no longer exists.")
        if repo.is_default:
            raise ValueError("This is your own collection. Choose the other side of the loan.")
    if data.person_id is not None and session.get(Person, data.person_id) is None:
        raise ValueError("This person no longer exists.")
    start, due = day(data.date_start, "received" if incoming else "sent"), day(data.date_due, "due back")
    if start and due and start > due:
        raise ValueError("The loan is due before it begins.")
    if loan_id is not None and start:
        back = _get(session, loan_id)
        first = min(filter(None, [back.date_returned, *(r.date_returned for r in back.specimens)]),
                    default=None)
        if first and start > first:
            raise ValueError(f"A return on {first} is recorded, before the loan would begin.")
    lines = check_lines(data.contents) if incoming else []
    now = _utcnow()
    if loan_id is None:
        loan = Loan(direction=data.direction, created_at=now)
    else:
        loan = _get(session, loan_id)
        if loan.direction != data.direction:
            raise ValueError("A loan does not change its direction. Delete it and make a new one.")
        if incoming and loan.repository_id != data.repository_id and loan.specimens:
            raise ValueError("The collection objects of this loan belong to "
                             f"{loan.repository.collection_full_name}, so its collection cannot change.")

    def _text(value: str | None) -> str | None:
        return (value or "").strip() or None

    loan.repository_id, loan.person_id = data.repository_id, data.person_id
    loan.reference_number = _text(data.reference_number)
    loan.purpose = None if incoming else _text(data.purpose)     # not in the incoming form
    loan.date_start, loan.date_due, loan.remarks = start, due, _text(data.remarks)
    loan.contents = [LoanContent(specimen_count=n, description=what, created_at=now, updated_at=now)
                     for n, what in lines]
    loan.updated_at = now
    session.add(loan)
    session.flush()
    session.expire(loan, ["repository", "person"])
    return loan


def _label(co: CollectionObject) -> str:
    return co.catalog_number or f"collection object #{co.id}"


def refusal(session: Session, loan: Loan, co: CollectionObject) -> str | None:
    """Why this specimen cannot be put into this loan (triggers of 0080 refuse the same)."""
    if loan.direction == IN and co.repository_id != loan.repository_id:
        return (f"{_label(co)} belongs to {co.repository.collection_full_name}, not to "
                f"{loan.repository.collection_full_name}")
    return _lent_elsewhere(session, loan, co)


def _lent_elsewhere(session: Session, loan: Loan, co: CollectionObject) -> str | None:
    """Out on another loan. The only thing that matters when a return is taken back: whose the
    specimen is by now does not."""
    if loan.direction == IN:
        return None
    other = session.query(Loan).join(LoanSpecimen).filter(
        LoanSpecimen.collection_object_id == co.id, LoanSpecimen.date_returned.is_(None),
        Loan.direction == OUT, Loan.id != loan.id).first()
    if other is None:
        return None
    name = other.repository.collection_full_name if other.repository else other.person.full_name
    return f"{_label(co)} is still out to {name}, so it cannot be lent again"


def add_specimens(session: Session, loan_id: int, co_ids) -> tuple[int, list[str]]:
    """Put specimens into an open loan. Returns (how many are new, what was refused and why)."""
    loan = _get(session, loan_id)
    if view(session, loan_id).status == RETURNED:
        raise ValueError("This loan is already returned. Undo that first.")
    known = {r.collection_object_id: r for r in loan.specimens}
    now, added, problems = _utcnow(), 0, []
    for co_id in dict.fromkeys(co_ids):
        co = session.get(CollectionObject, co_id)
        if co is None:
            raise ValueError("This collection object no longer exists.")
        if co_id in known:
            problems.append(f"{_label(co)} is already in this loan"
                            + (", returned" if known[co_id].date_returned else ""))
        elif why := refusal(session, loan, co):
            problems.append(why)
        else:
            loan.specimens.append(LoanSpecimen(collection_object_id=co_id, created_at=now,
                                               updated_at=now))
            added += 1
    session.flush()
    return added, problems


def remove_specimen(session: Session, loan_id: int, co_id: int) -> None:
    """Added by mistake: as if it had never been in the loan."""
    session.query(LoanSpecimen).filter_by(loan_id=loan_id, collection_object_id=co_id).delete()
    session.expire_all()


def set_returned(session: Session, loan_id: int, co_id: int, on: str | None) -> None:
    """One specimen came back ``on`` this day; None takes that back."""
    loan = _get(session, loan_id)
    row = next((r for r in loan.specimens if r.collection_object_id == co_id), None)
    if row is None:
        raise ValueError("This collection object is no longer in the loan.")
    if on is None:
        if loan.date_returned:
            raise ValueError("The whole loan is returned. Undo that first.")
        if why := _lent_elsewhere(session, loan, session.get(CollectionObject, co_id)):
            raise ValueError(why + ".")
    else:
        on = _return_day(loan, on)
    # Another day for the same return is not a new one: ``reopen`` goes by the stamp.
    if row.date_returned is None or on is None:
        row.updated_at = _utcnow()
    else:
        flag_modified(row, "updated_at")        # written as it is, or onupdate renews it
    row.date_returned = on
    session.flush()


def _return_day(loan: Loan, on: str) -> str:
    on = day(on, "returned")
    if on is None:
        raise ValueError("The day of the return is missing.")
    if loan.date_start and on < loan.date_start:
        raise ValueError(f"The loan only began on {loan.date_start}.")
    return on


def return_all(session: Session, loan_id: int, on: str) -> None:
    """Everything still away came back (or went back) on this day."""
    loan = _get(session, loan_id)
    on, now = _return_day(loan, on), _utcnow()
    away = [r for r in loan.specimens if r.date_returned is None]
    if loan.direction == IN:
        loan.date_returned = on
    elif not away:
        raise ValueError("Nothing of this loan is away.")
    for row in away:
        row.date_returned, row.updated_at = on, now
    loan.updated_at = now
    session.flush()


def reopen(session: Session, loan_id: int) -> None:
    """Take the last return back: of an outgoing loan what was marked as returned last, one
    specimen or many at once; of an incoming one the loan and what went back that day."""
    loan, v = _get(session, loan_id), view(session, loan_id)
    if v.status != RETURNED:
        return
    if loan.direction == IN:
        rows = [r for r in loan.specimens if r.date_returned == loan.date_returned]
        loan.date_returned = None
    else:                                   # "All returned" stamps its rows alike
        last = max(r.updated_at for r in loan.specimens)
        rows = [r for r in loan.specimens if r.updated_at == last]
    for row in rows:
        if why := _lent_elsewhere(session, loan,
                                  session.get(CollectionObject, row.collection_object_id)):
            raise ValueError(why + ".")
        row.date_returned, row.updated_at = None, _utcnow()
    session.flush()


def add_document(session: Session, loan_id: int, data: bytes, filename: str) -> LoanDocument:
    return documents.add(session, LoanDocument, "loan_id", loan_id, data, filename)


def remove_document(session: Session, document_id: int) -> str | None:
    return documents.remove(session, LoanDocument, document_id)


def delete_loan(session: Session, loan_id: int) -> list[str]:
    """Delete a loan; no specimen is touched. Returns the files to delete after the commit."""
    loan = session.get(Loan, loan_id)
    if loan is None:
        return []
    files = [remove_document(session, d.id) for d in list(loan.documents)]
    session.expire(loan)
    session.delete(loan)
    session.flush()
    return [f for f in files if f]
