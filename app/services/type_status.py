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


def _earlier(determinations: Iterable, current) -> list:
    """The identifications whose type status is told: none if the current one has its own."""
    if current is not None and current.type_status:
        return []
    return sorted((d for d in determinations if d.type_status and not d.is_current), key=lambda d: d.id)


def named_taxa(determinations: Iterable, current=None) -> list:
    """The taxa `type_status_text` names beside the current one ("Holotype of <taxon>"). Whoever
    lets a type status out of the house has to ask about these names as well."""
    return list({d.taxon_id: d.taxon for d in _earlier(determinations, current)
                 if current is None or d.taxon_id != current.taxon_id}.values())


def told_taxon_ids(determinations: Iterable) -> set[int]:
    """Every taxon a specimen's record names as its own: the current one and those of its types."""
    determinations = list(determinations)
    current = next((d for d in determinations if d.is_current), None)
    return {t.id for t in named_taxa(determinations, current)} | ({current.taxon_id} if current else set())


def type_status_text(determinations: Iterable, current=None, *, authorship: bool = True) -> str | None:
    """"Holotype" if it is the type of the name it has now, else "Holotype of <that name>".

    A type status on the current identification stands for itself. Otherwise all earlier ones
    count: a specimen can be the type of two names, joined with " | "."""
    if current is not None and current.type_status:
        return current.type_status
    out: list[str] = []
    for det in _earlier(determinations, current):
        text = det.type_status
        if current is None or det.taxon_id != current.taxon_id:
            t = det.taxon
            text += f" of {format_scientific_name(t) if authorship else t.scientific_name}"
        if text not in out:
            out.append(text)
    return SEPARATOR.join(out) or None
