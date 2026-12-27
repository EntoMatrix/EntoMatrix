"""One new identification for many specimens (#189).

The old identifications stay as history with everything on them, the type status too: that is
permanent and belongs to the name it was given with (`type_status.py`). The sex is a property of
the animal and is carried over. All specimens or none: the caller owns the transaction."""
from __future__ import annotations

from sqlalchemy.orm import Session, selectinload

import app.services.print_queue as pq
from app.models import CollectionObject, Taxon
from app.models.base import _utcnow
from app.services import specimens, taxa
from app.services.dates import parse_dwc_date
from app.vocab import IDENTIFICATION_QUALIFIERS

MAX_SPECIMENS = pq.MAX_PLAIN_LABELS


def identify(session: Session, co_ids: list[int], *, taxon_id: int, identified_by_id: int | None = None,
             date_identified: str | None = None, qualifier: str | None = None,
             queue_labels: bool = False) -> int:
    """Add the identification to all of them, as the current one. Returns how many."""
    ids = list(dict.fromkeys(co_ids))
    if not ids:
        raise ValueError("No collection object is chosen.")
    if len(ids) > MAX_SPECIMENS:
        raise ValueError(f"At most {MAX_SPECIMENS} collection objects at once.")
    taxon = session.get(Taxon, taxon_id)
    if taxon is None:
        raise ValueError("This name no longer exists.")
    if qualifier and qualifier not in IDENTIFICATION_QUALIFIERS:
        raise ValueError(f"Unknown identification qualifier {qualifier!r}.")
    if date_identified:
        date_identified, problem = parse_dwc_date(date_identified, allow_interval=False, no_future=True)
        if problem:
            raise ValueError(f"dateIdentified: {problem}")
    found = {co.id: co for co in session.query(CollectionObject).options(
        selectinload(CollectionObject.determinations)).filter(CollectionObject.id.in_(ids))}
    if len(found) != len(ids):
        raise ValueError(f"{len(ids) - len(found)} of the collection objects no longer exist.")
    name = taxa.compose_full_name(session, taxon)
    group = pq.next_print_group_id(session) if queue_labels else None
    now = _utcnow()
    for co_id in ids:
        co = found[co_id]
        old = next((d for d in co.determinations if d.is_current), None)
        det = specimens.retire_and_add_determination(
            session, co_id, taxon_id, sex=old.sex if old else None, identified_by_id=identified_by_id,
            date_identified=date_identified, identification_qualifier=qualifier,
            verbatim_identification=name)
        co.updated_at = now
        if queue_labels:
            pq.enqueue_determination(session, co_id, taxon_determination_id=det.id,
                                     print_group_id=group, source=pq.SOURCE_NEW_IDENTIFICATIONS)
    session.flush()
    session.expire_all()        # the old ones were retired behind the loaded objects' back
    return len(ids)
