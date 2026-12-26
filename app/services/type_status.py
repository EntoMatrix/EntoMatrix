"""What a specimen is the type of (#189).

``dwc:typeStatus`` stands on the identification it was given with, and is permanent: a holotype
that is identified as something else later is still the holotype of its old name. So whoever tells
the type status of a *specimen* asks here, not its current identification alone."""
from __future__ import annotations

from collections import defaultdict
from typing import Iterable

from sqlalchemy.orm import Session, joinedload

from app.models import TaxonDetermination
from app.services.taxa import format_scientific_name

SEPARATOR = " | "


def typed_determinations(session: Session, co_ids: Iterable[int] | None = None) -> dict[int, list]:
    """{specimen: its identifications with a type status}; types are few, so for a list ask once."""
    q = session.query(TaxonDetermination).options(joinedload(TaxonDetermination.taxon)).filter(
        TaxonDetermination.type_status.isnot(None), TaxonDetermination.collection_object_id.isnot(None))
    if co_ids is not None:
        q = q.filter(TaxonDetermination.collection_object_id.in_(list(co_ids)))
    out: dict[int, list] = defaultdict(list)
    for det in q:
        out[det.collection_object_id].append(det)
    return out


def type_status_text(determinations: Iterable, current=None, *, authorship: bool = True) -> str | None:
    """"Holotype" if it is the type of the name it has now, else "Holotype of <that name>".

    A type status on the current identification stands for itself. Otherwise all earlier ones
    count: a specimen can be the type of two names, joined with " | "."""
    if current is not None and current.type_status:
        return current.type_status
    out: list[str] = []
    for det in sorted((d for d in determinations if d.type_status and not d.is_current),
                      key=lambda d: d.id):
        text = det.type_status
        if current is None or det.taxon_id != current.taxon_id:
            t = det.taxon
            text += f" of {format_scientific_name(t) if authorship else t.scientific_name}"
        if text not in out:
            out.append(text)
    return SEPARATOR.join(out) or None
