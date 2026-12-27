"""Field observations: something recorded but not collected (DwC HumanObservation), a sighting or
the host of a specimen. See docs/field_occurrence.md.

The identifications are ``taxon_determination`` rows like a specimen's, so writing, correcting and
rendering them is that of ``specimens`` and ``identification_list``. A host is created through
``biological.save_association_as_field_occurrence``, which fills in all but its name.
"""
from __future__ import annotations

from sqlalchemy.orm import Session

from app.models import CollectingEvent, ExternalIdentifier, FieldOccurrence, Taxon, TaxonDetermination
from app.models.base import _utcnow
from app.services.taxa import compose_full_name, format_scientific_name

BASIS_OF_RECORD = "HumanObservation"        # always, so it is none of the fields that can be set
FIELDS = ("individual_count", "life_stage", "occurrence_remarks", "confidential")


def create_field_occurrence(
    session: Session,
    *,
    collecting_event_id: int,
    taxon_id: int,
    identification_qualifier: str | None = None,
    identified_by_id: int | None = None,
    date_identified: str | None = None,
    sex: str | None = None,
    verbatim_identification: str | None = None,
    identification_remarks: str | None = None,
    **fields,
) -> FieldOccurrence:
    """An observation with its current identification. ``fields``: any of ``FIELDS``. The name is
    frozen as composed today unless ``verbatim_identification`` gives it. Caller owns the
    transaction."""
    from app.services.specimens import create_determination
    now = _utcnow()
    fo = FieldOccurrence(collecting_event_id=collecting_event_id, basis_of_record=BASIS_OF_RECORD,
                         created_at=now, updated_at=now)
    _set_fields(fo, fields)
    session.add(fo)
    session.flush()
    if not verbatim_identification:
        taxon = session.get(Taxon, taxon_id)
        verbatim_identification = compose_full_name(session, taxon) if taxon else None
    create_determination(
        session, field_occurrence_id=fo.id, taxon_id=taxon_id, sex=sex,
        identified_by_id=identified_by_id, date_identified=date_identified,
        identification_qualifier=identification_qualifier,
        identification_remarks=identification_remarks,
        verbatim_identification=verbatim_identification)
    return fo


def save_observation_entry(session: Session, *, event_id: int | None, event_fields: dict,
                           observation_fields: dict, determinations: list[dict]) -> FieldOccurrence:
    """The observation of Digitize: its event (``event_id``, or a new one of ``event_fields``),
    itself and all its identifications. ``determinations``: arguments of
    ``specimens.create_determination``, the current one marked ``is_current``."""
    from app.services.events import create_collecting_event
    from app.services.specimens import create_determination
    current = [d for d in determinations if d["is_current"]]
    if len(current) != 1:
        raise ValueError("A field occurrence needs one current identification.")
    if event_id is None:
        event_id = create_collecting_event(session, **event_fields).id
    first = {k: v for k, v in current[0].items() if k != "is_current"}
    fo = create_field_occurrence(session, collecting_event_id=event_id, **first, **observation_fields)
    for d in determinations:
        if d is not current[0]:
            create_determination(session, field_occurrence_id=fo.id, **d)
    return fo


def _set_fields(fo: FieldOccurrence, fields: dict) -> None:
    unknown = set(fields) - set(FIELDS)
    if unknown:
        raise ValueError(f"A field occurrence has no {', '.join(sorted(unknown))}.")
    for key, value in fields.items():
        setattr(fo, key, value)


def update_field_occurrence(session: Session, fo_id: int, **fields) -> FieldOccurrence:
    """Change any of ``FIELDS``. The identifications are saved by the identification list."""
    fo = session.get(FieldOccurrence, fo_id)
    if fo is None:
        raise ValueError(f"field_occurrence {fo_id} not found")
    _set_fields(fo, fields)
    fo.updated_at = _utcnow()
    session.flush()
    return fo


def delete_field_occurrence(session: Session, fo_id: int) -> list[str]:
    """Delete a sighting with its identifications, links and media; its event stays. Refused for
    the host of a specimen: that one goes with its association. Returns the files no record uses
    any more, to delete after the commit."""
    import app.services.media as media_svc
    fo = session.get(FieldOccurrence, fo_id)
    if fo is None:
        raise ValueError(f"field_occurrence {fo_id} not found")
    if fo.object_associations:
        raise ValueError("This field occurrence is the host of a collection object. Remove the association "
                         "on the collection object instead.")
    orphans = [media_svc.delete_attachment(session, a.id) for a in media_svc.list_attachments(
        session, target_kind="field_occurrence", target_id=fo_id)]
    session.query(ExternalIdentifier).filter_by(field_occurrence_id=fo_id).delete()
    session.delete(fo)
    session.flush()
    return [path for path in orphans if path]


def current_determination(session: Session, fo: FieldOccurrence) -> TaxonDetermination | None:
    """The field occurrence's current determination (is_current=1), or None."""
    return next((d for d in fo.determinations if d.is_current), None)


def object_label(session: Session, fo: FieldOccurrence) -> str:
    """A display label for a field occurrence used as an association object — the
    composed scientific name of its current determination, or a fallback."""
    det = current_determination(session, fo)
    if det and det.taxon:
        return format_scientific_name(det.taxon)
    return f"field occurrence #{fo.id}"


def event_recorded_by_id(session: Session, collecting_event_id: int) -> int | None:
    """The event's recordedBy person id — the default identifiedBy for a field
    occurrence observed at that event."""
    ev = session.get(CollectingEvent, collecting_event_id)
    return ev.recorded_by_id if ev else None
