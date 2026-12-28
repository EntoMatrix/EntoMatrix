"""Deleting a collection object or a collecting event, and what stands alone (user, 2026-12-28, docs/data_model.md).

Field occurrences are deleted in `field_occurrence.py`. ``plan`` says before what goes and what speaks against it, and the
question gives what it showed to ``delete``, which refuses if it is no longer so: nothing is deleted that was not shown. Each returns the files no record
uses any more, to delete after the commit. The catalog number stays used: triggers of migration 0091 see to it.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from sqlalchemy import event as sa_event, exists, func, or_, select
from sqlalchemy.orm import Session

import app.services.biological as bio_svc
import app.services.field_occurrence as fo_svc
import app.services.media as media_svc
from app.models import (Annotation, BiologicalAssociation, CollectingEvent, CollectionObject, ExternalIdentifier,
                        FieldOccurrence, LabelCode, LifeStageRecord, Loan, LoanSpecimen, MediaAttachment,
                        PermitFieldOccurrence, PermitSpecimen, PrintQueue, TaxonDetermination)
from app.services.events import format_event_summary
from app.services.identifiers import catalog_label

OBJECT, EVENT, OCCURRENCE = "collection_object", "collecting_event", "field_occurrence"


@dataclass(frozen=True)
class Plan:
    name: str                           # "JJPC-00012", "this field occurrence"
    goes: tuple[str, ...] = ()          # "2 identifications"
    refused: str = ""                   # why it cannot be deleted
    catalog_number: str | None = None
    numbers: tuple[str, ...] = ()       # all it has had: TaxonWorks may know it by an earlier one
    event_id: int | None = None         # its event, if nothing else uses that one
    event: str = ""
    event_goes: tuple[str, ...] = ()    # what would go with that event


def _n(n: int, one: str, many: str = "") -> str:
    return f"{n} {one if n == 1 else many or one + 's'}"


def _uses(session: Session, ev_id: int) -> tuple[int, int]:
    """(collection objects, field occurrences, hosts included) at the event."""
    return (session.query(CollectionObject.id).filter_by(collecting_event_id=ev_id).count(),
            session.query(FieldOccurrence.id).filter_by(collecting_event_id=ev_id).count())


def _alone(session: Session, ev_id: int | None, own: tuple[int, int]) -> dict:
    """The event, if ``own`` (objects, field occurrences) is all there is at it."""
    if ev_id is None or _uses(session, ev_id) != own:
        return {}
    return {"event_id": ev_id, "event": format_event_summary(session.get(CollectingEvent, ev_id)),
            "event_goes": tuple(_goes(session, collecting_event_id=[ev_id]))}


_GOES = (
    ((TaxonDetermination,), "identification", "identifications"),
    ((LifeStageRecord,), "life stage", "life stages"),
    ((ExternalIdentifier,), "link", "links"),
    ((Annotation,), "tag or attribute", "tags and attributes"),
    ((PermitSpecimen, PermitFieldOccurrence), "decision in a permit or project", "decisions in permits and projects"),
    ((LoanSpecimen,), "entry in a returned loan", "entries in returned loans"),
    ((PrintQueue,), "label in the print queue", "labels in the print queue"),
    ((MediaAttachment,), "picture or file", "pictures and files"))


def _goes(session: Session, **ids) -> list[str]:
    """What hangs on these records: ``collection_object_id=[1], field_occurrence_id=[4, 5]``."""
    found = []
    for models, one, many in _GOES:
        n = 0
        for model in models:
            on = [getattr(model, column).in_(values) for column, values in ids.items() if values and hasattr(model, column)]
            if model is PrintQueue and "collection_object_id" in ids:
                on.append(PrintQueue.id.in_(_label_jobs(ids["collection_object_id"][0])))
            n += session.query(model.id).filter(or_(*on)).count() if on else 0
        if n:
            found.append(_n(n, one, many))
    return found


def _label_jobs(co_id: int):
    """Its number labels in the print queue: they hang on the label code, which outlives the object."""
    return select(PrintQueue.id).join(LabelCode, LabelCode.id == PrintQueue.label_code_id).where(
        LabelCode.collection_object_id == co_id)


def plan(session: Session, kind: str, record_id: int) -> Plan:
    row = session.get(_MODEL[kind], record_id)
    if row is None:
        raise ValueError("This record no longer exists.")
    return {OBJECT: _plan_object, EVENT: _plan_event, OCCURRENCE: _plan_occurrence}[kind](session, row)


def _plan_event(session: Session, ev: CollectingEvent) -> Plan:
    objects, occurrences = _uses(session, ev.id)
    used = [_n(n, what) for n, what in ((objects, "collection object"), (occurrences, "field occurrence")) if n]
    if used:
        return Plan("this collecting event", refused=f"It is used by {' and '.join(used)}. Only an event without records "
                                                     "can be deleted.")
    return Plan("this collecting event", tuple(_goes(session, collecting_event_id=[ev.id])), event=format_event_summary(ev))


def _plan_occurrence(session: Session, fo: FieldOccurrence) -> Plan:
    refused = ("It is the host of a collection object. Remove the association on the collection object instead."
               if fo.object_associations else "")
    return Plan("this field occurrence", tuple(_goes(session, field_occurrence_id=[fo.id])), refused,
                **_alone(session, fo.collecting_event_id, (0, 1)))


def _plan_object(session: Session, co: CollectionObject) -> Plan:
    refused = ""
    lent = session.query(Loan).join(LoanSpecimen).filter(
        LoanSpecimen.collection_object_id == co.id, LoanSpecimen.date_returned.is_(None)).first()
    if lent is not None:
        refused = "It is in a loan that is not returned yet. Enter the return, or remove it from the loan first."
    elif session.query(BiologicalAssociation.id).filter_by(object_collection_object_id=co.id).count():
        refused = "Another collection object names it in an association. Remove that association first."
    associations = session.query(BiologicalAssociation).filter_by(subject_collection_object_id=co.id).all()
    hosts = {a.object_field_occurrence_id for a in associations} - {None}
    goes = _goes(session, collection_object_id=[co.id], biological_association_id=[a.id for a in associations])
    if associations:
        goes.insert(0, _n(len(associations), "association with its host", "associations with their hosts"))
        goes += [f"{what} of the host{'s' * (len(hosts) > 1)}" for what in _goes(session, field_occurrence_id=list(hosts))]
    return Plan(catalog_label(co.catalog_number) if co.catalog_number else "this collection object",
                tuple(goes), refused, co.catalog_number, tuple(r.number for r in co.catalog_numbers),
                **_alone(session, co.collecting_event_id, (1, len(hosts))))


def goes_with_host(session: Session, ba_id: int) -> tuple[list[str], list[str]] | None:
    """(what stays if the field occurrence of an association stays, beside its identification; what goes in any case: the
    tags of the association, which a field occurrence cannot have). None: there is no field occurrence, or another
    association names it too, so nothing is asked and it stays."""
    ba = session.get(BiologicalAssociation, ba_id)
    host = ba.object_field_occurrence if ba is not None else None
    if host is None or len(host.object_associations) > 1:
        return None
    n = session.query(Annotation.id).filter_by(biological_association_id=ba_id).count()
    tags = [_n(n, "tag or attribute", "tags and attributes")] if n else []
    return [x for x in _goes(session, field_occurrence_id=[host.id], biological_association_id=[ba_id])
            if x not in tags and not x.endswith(("identification", "identifications"))], tags


def delete(session: Session, kind: str, record_id: int, *, with_event: bool = False, shown: Plan | None = None) -> list[str]:
    """``with_event``: its event, too, if nothing else uses it by now. ``shown``: what the question said."""
    found = plan(session, kind, record_id)
    if found.refused:
        raise ValueError(found.refused)
    if shown is not None and found != shown:
        raise ValueError("the record was changed meanwhile. Press Delete again to see what goes with it now.")
    _remember(session.connection(), _MODEL[kind], record_id)          # deleted by a query, which no listener hears of
    if kind == OCCURRENCE:
        orphans = fo_svc.delete_field_occurrence(session, record_id)
    else:
        orphans = []
        if kind == OBJECT:
            for (ba_id,) in session.query(BiologicalAssociation.id).filter_by(
                    subject_collection_object_id=record_id).all():
                orphans += bio_svc.remove_biological_association(session, ba_id)
            session.query(PrintQueue).filter(PrintQueue.id.in_(_label_jobs(record_id))).delete(synchronize_session=False)
        orphans += [media_svc.delete_attachment(session, a.id) for a in media_svc.list_attachments(
            session, target_kind=kind, target_id=record_id)]
        # By the database: it takes along what hangs on the record (ON DELETE CASCADE).
        session.query(_MODEL[kind]).filter_by(id=record_id).delete(synchronize_session=False)
        session.expire_all()
    if with_event and found.event_id is not None:
        orphans += delete(session, EVENT, found.event_id)
    return [path for path in orphans if path]


# SQLite gives the highest id again after its row was deleted. A list that is still open (the filter from another page in
# Explore, the set in Batch tools, Undo in Labels) would then hold the new record in place of the deleted one. So, while the
# app runs, a new record gets an id above every deleted one. After a restart no such list is left.
_MODEL = {OBJECT: CollectionObject, EVENT: CollectingEvent, OCCURRENCE: FieldOccurrence}
_highest_deleted: dict[tuple[str, type], int] = defaultdict(int)


def _remember(connection, model: type, record_id: int) -> None:
    key = str(connection.engine.url), model
    _highest_deleted[key] = max(_highest_deleted[key], record_id)


def _never_a_deleted_id(mapper, connection, row) -> None:
    key = str(connection.engine.url), mapper.class_
    if row.id is None and (floor := _highest_deleted.get(key)):
        if (connection.scalar(select(func.max(mapper.class_.id))) or 0) < floor:
            row.id = _highest_deleted[key] = floor + 1       # the next one of the same flush goes above it


for _model in _MODEL.values():
    sa_event.listen(_model, "before_insert", _never_a_deleted_id)
    # Also what goes along elsewhere: the host with its association (`biological.remove_biological_association`).
    sa_event.listen(_model, "after_delete", lambda mapper, connection, row: _remember(connection, mapper.class_, row.id))


@dataclass(frozen=True)
class Orphans:
    events: tuple[tuple[int, str], ...]     # without any record: (id, what it says)
    objects: tuple[tuple[int, str], ...]    # without an event: only if something is wrong (0091 refuses it)


def orphans(session: Session) -> Orphans:
    events = session.query(CollectingEvent).filter(
        ~exists().where(CollectionObject.collecting_event_id == CollectingEvent.id),
        ~exists().where(FieldOccurrence.collecting_event_id == CollectingEvent.id)).order_by(CollectingEvent.id.desc())
    objects = session.query(CollectionObject.id, CollectionObject.catalog_number).filter(
        CollectionObject.collecting_event_id.is_(None)).order_by(CollectionObject.id)
    return Orphans(tuple((ev.id, format_event_summary(ev)) for ev in events),
                   tuple((i, catalog_label(number)) for i, number in objects))
