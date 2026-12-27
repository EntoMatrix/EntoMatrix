"""What was printed, and what of it is in the print queue: per specimen and per event.

``record`` is called by the print, in the transaction that takes the labels out of the queue.
A printed label no longer matches when both its text and its fields differ from what the record
gives today. Two tests, because the app may come to write the same record differently (then only
the text differs), and because a record may change in what no label shows (then only the fields do).
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

import app.services.labels as lbl
import app.services.print_queue as pq
from app.models import CollectingEvent, CollectionObject, LabelCode, PrintedLabel, PrintQueue
from app.models.base import _utcnow
from app.services import taxa as taxa_svc

QUEUED, PRINTED, CHANGED, UNKNOWN = "queued", "printed", "changed", "unknown"

_NAME = ("genus", "subgenus", "specific_epithet", "infraspecific_epithet", "qualifier")
_WORDS = {"country_code": "country", "state_province": "province", "state_province_code": "province",
          "verbatim_locality": "locality", "latitude": "coordinates", "longitude": "coordinates",
          "coordinate_uncertainty_m": "coordinates", "elevation_min": "elevation",
          "elevation_max": "elevation", "event_date": "date", "recorded_by": "collector",
          "sampling_protocol": "sampling protocol", "associated_species": "host",
          "type_status": "type status"}


@dataclass(frozen=True)
class LabelState:
    kind: str               # data, determination, identifier
    state: str              # QUEUED, PRINTED, CHANGED (printed, but the record says something else), UNKNOWN
    html: str               # what is on the label, printed or to be printed
    printed_at: str | None = None
    pdf_name: str | None = None
    edited: bool = False    # the text was changed by hand in the queue
    note: str = ""          # CHANGED: what is different today
    count: int = 1          # events: this many alike
    with_specimens: bool = False    # events: printed for its specimens, not for the event alone
    override: str | None = None     # printing it again takes this text; None = what the record gives
    co_ids: tuple[int, ...] = ()    # events: the specimens it was printed for


def _fields(label) -> str:
    data = asdict(label)
    data.pop("text_override", None)
    return json.dumps(data, sort_keys=True)


def record(session: Session, queue_ids, printed_at: str, pdf_name: str | None = None) -> int:
    """Note that these labels of the queue were printed. A loose identification label has no
    record to note it with."""
    n = 0
    for row in session.scalars(select(PrintQueue).where(PrintQueue.id.in_(list(queue_ids)))
                               .order_by(PrintQueue.id)):
        new = PrintedLabel(label_type=row.label_type, printed_at=printed_at, pdf_name=pdf_name,
                           edited=0, created_at=_utcnow(), updated_at=_utcnow())
        if row.label_type == "identifier":
            if row.label_code is None:
                continue
            new.label_code_id, new.html = row.label_code_id, row.label_code.code
        else:
            if pq._is_data_row(row):
                label = pq._row_data_label(session, row)
                new.collecting_event_id = row.collecting_event_id
            elif pq._is_det_row(row) and row.taxon_id is None:
                label = pq._row_det_label(row, override=True)
            else:
                continue
            new.html = pq.row_current_html(session, row.id)
            if label is None or not new.html:
                continue                                    # nothing was on the paper
            new.collection_object_id = row.collection_object_id
            new.edited = int(lbl.canonical_override(row.text_override) is not None)
            new.auto_text, new.fields = lbl.label_plaintext(_auto(label)), _fields(label)
        session.add(new)
        n += 1
    session.flush()
    return n


def _auto(label):
    from dataclasses import replace
    return replace(label, text_override=None)


def _matches(printed: PrintedLabel, label) -> bool:
    if printed.auto_text == lbl.label_plaintext(label):
        return True
    then, now = json.loads(printed.fields or "{}"), json.loads(_fields(label))
    return bool(then) and all(now[k] == v for k, v in then.items() if k in now)


def _note(printed: PrintedLabel, label) -> str:
    then, now = json.loads(printed.fields or "{}"), json.loads(_fields(label))
    changed = [k for k, v in then.items() if k in now and now[k] != v]
    if any(k in _NAME for k in changed):
        name = " ".join(filter(None, (label.genus, label.specific_epithet, label.infraspecific_epithet)))
        return f"Now {taxa_svc.compose_name_with_qualifier(name, label.qualifier)}"
    words = dict.fromkeys(_WORDS.get(k, k) for k in changed)
    return "Changed since: " + ", ".join(words) if words else "The record has changed since"


def _state(session: Session, kind: str, label, queued, printed) -> LabelState:
    """``queued`` and ``printed``: this label's rows, printed ones newest first. Only the last
    print counts: an earlier one that fits today's data again is no longer on the pin."""
    printed = [p for p in printed if p.printed_at == printed[0].printed_at]
    if queued:
        row = queued[0]
        return LabelState(kind, QUEUED, pq.row_current_html(session, row.id),
                          edited=lbl.canonical_override(row.text_override) is not None)
    same = next((p for p in printed if _matches(p, label)), None)
    p = same or next(iter(printed), None)
    if p is None:
        return LabelState(kind, UNKNOWN, lbl.label_auto_html(label))
    return LabelState(kind, PRINTED if same else CHANGED, p.html, p.printed_at, p.pdf_name,
                      bool(p.edited), "" if same else _note(p, label),
                      override=p.html if same and p.edited else None)


def _printed(session: Session, *where) -> list[PrintedLabel]:
    return list(session.scalars(select(PrintedLabel).where(*where).order_by(
        PrintedLabel.printed_at.desc(), PrintedLabel.id.desc())))


def _code_of(session: Session, co_id: int) -> LabelCode | None:
    return session.scalars(select(LabelCode).where(LabelCode.collection_object_id == co_id)
                           .order_by(LabelCode.created_at)).first()


def _current_determination(co: CollectionObject):
    return next((d for d in co.determinations if d.is_current), None)


def _queued(session: Session, co: CollectionObject, kind: str) -> list[PrintQueue]:
    """The queue's rows for one label of a specimen. A row for an earlier identification is
    another label."""
    if kind == "identifier":
        code = _code_of(session, co.id)
        return list(session.scalars(select(PrintQueue).where(PrintQueue.label_code_id == code.id))) \
            if code else []
    rows = session.scalars(select(PrintQueue).where(
        PrintQueue.collection_object_id == co.id, PrintQueue.label_type == kind)).all()
    if kind == "data":
        return list(rows)
    det = _current_determination(co)
    return [r for r in rows if r.taxon_determination_id in (None, det.id if det else None)]


def specimen_labels(session: Session, co_id: int) -> list[LabelState]:
    """The locality, identification and identifier label this specimen should carry, as far as it
    has the data for them, and what is known of each."""
    co = session.get(CollectionObject, co_id)
    if co is None:
        raise ValueError(f"Collection object #{co_id} not found.")
    labels = {"data": pq._co_to_data_label(session, co) if co.collecting_event_id else None,
              "determination": pq._co_to_det_label(co)}
    out = [_state(session, kind, label, _queued(session, co, kind),
                  _printed(session, PrintedLabel.collection_object_id == co_id,
                           PrintedLabel.label_type == kind))
           for kind, label in labels.items() if label is not None and lbl.label_plaintext(label)]
    code = _code_of(session, co_id)
    if code is not None:
        p = next(iter(_printed(session, PrintedLabel.label_code_id == code.id)), None)
        state = QUEUED if _queued(session, co, "identifier") else PRINTED if p else UNKNOWN
        out.append(LabelState("identifier", state, code.code, p and p.printed_at, p and p.pdf_name))
    return out


_AS_LAST = object()


def print_label(session: Session, co_id: int, kind: str, override=_AS_LAST) -> bool:
    """Queue one label of a specimen: again as it was printed, edits by hand included, or with
    today's data where the record has changed. False: it is in the queue already.
    ``override``: the text of an earlier print instead of the last one's, None for today's data."""
    state = next((x for x in specimen_labels(session, co_id) if x.kind == kind), None)
    if state is None:
        raise ValueError("This collection object no longer has the data for this label.")
    if state.state == QUEUED:
        return False
    row = {"label_code_id": _code_of(session, co_id).id} if kind == "identifier" \
        else {"collection_object_id": co_id, "text_override": lbl.canonical_override(
            state.override if override is _AS_LAST else override)}
    if kind == "determination":
        row["taxon_determination_id"] = _current_determination(session.get(CollectionObject, co_id)).id
    session.add(PrintQueue(label_type=kind, print_group_id=pq.reprint_group(session),
                           source=pq.SOURCE_REPRINT, created_at=_utcnow(), updated_at=_utcnow(), **row))
    session.flush()
    return True


def unqueue_label(session: Session, co_id: int, kind: str) -> int:
    """Take one label of a specimen out of the queue."""
    co = session.get(CollectionObject, co_id)
    rows = _queued(session, co, kind) if co else []
    for row in rows:
        session.delete(row)
    session.flush()
    return len(rows)


def event_labels(session: Session, event_id: int) -> list[LabelState]:
    """The locality labels of one event, alike ones counted: first the queued ones, then the
    printed ones, newest first."""
    ev = session.get(CollectingEvent, event_id)
    if ev is None:
        raise ValueError(f"Collecting event #{event_id} not found.")
    now = {None: pq._ev_to_data_label(ev)} | {co.id: pq._co_to_data_label(session, co) for co in ev.collection_objects}
    found: dict[tuple, list] = {}
    of_event = lambda T: (T.label_type == "data",  # noqa: E731
                          or_(T.collecting_event_id == event_id, T.collection_object_id.in_(
                              select(CollectionObject.id).where(
                                  CollectionObject.collecting_event_id == event_id))))
    for row in session.scalars(select(PrintQueue).where(*of_event(PrintQueue)).order_by(PrintQueue.id)):
        edited = lbl.canonical_override(row.text_override) is not None
        key = (QUEUED, pq.row_current_html(session, row.id), None, None, edited, "",
               row.collection_object_id is not None)
        found.setdefault(key, []).append(row)
    for p in _printed(session, *of_event(PrintedLabel)):
        label = now[p.collection_object_id]
        same = _matches(p, label)
        key = (PRINTED if same else CHANGED, p.html, p.printed_at, p.pdf_name, bool(p.edited),
               "" if same else _note(p, label), p.collection_object_id is not None)
        found.setdefault(key, []).append(p)
    return [LabelState("data", state, html, at, pdf, edited, note, len(rows), with_specimens,
                       html if state == PRINTED and edited else None,
                       tuple(sorted({r.collection_object_id for r in rows})) if with_specimens else ())
            for (state, html, at, pdf, edited, note, with_specimens), rows in found.items()]


def signature(session: Session) -> tuple:
    """Changes whenever the queue or the history does; cheap enough to ask every two seconds."""
    return tuple(tuple(session.execute(select(func.count(T.id), func.max(T.id), func.max(T.updated_at))).one())
                 for T in (PrintQueue, PrintedLabel))
