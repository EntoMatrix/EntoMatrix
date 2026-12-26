"""Specimens whose current identification is a name that is invalid today (#185).

That is no mistake by itself: an identification keeps the name it was given. So each one can be
kept as it is and is then no longer counted. It is listed again when the reason has changed:
another identification, or another valid name for the synonym."""
from __future__ import annotations

from sqlalchemy import and_
from sqlalchemy.orm import Session

from app.models import CollectionObject, IdentificationKept, Taxon, TaxonDetermination


def specimens_under_invalid_names(session: Session, *, kept: bool = False) -> list[tuple[int, list[int]]]:
    """(taxon, its specimens) for every synonym that is a current identification: those still
    to look at, or with ``kept`` those to stay as they are."""
    mark = and_(IdentificationKept.collection_object_id == CollectionObject.id,
                IdentificationKept.taxon_id == Taxon.id,
                IdentificationKept.valid_taxon_id == Taxon.accepted_name_usage_id)
    rows = session.query(TaxonDetermination.taxon_id, CollectionObject.id).join(
        CollectionObject, CollectionObject.id == TaxonDetermination.collection_object_id).join(
        Taxon, Taxon.id == TaxonDetermination.taxon_id).outerjoin(IdentificationKept, mark).filter(
        TaxonDetermination.is_current == 1, Taxon.accepted_name_usage_id.isnot(None),
        IdentificationKept.collection_object_id.isnot(None) if kept
        else IdentificationKept.collection_object_id.is_(None)).order_by(
        Taxon.scientific_name, Taxon.id, CollectionObject.catalog_number, CollectionObject.id)
    groups: dict[int, list[int]] = {}
    for tid, co in rows:
        groups.setdefault(tid, []).append(co)
    return list(groups.items())


def keep_as_identified(session: Session, taxon_id: int, co_ids: list[int]) -> int:
    """Leave these specimens under this name. Only those still identified so; returns how many."""
    t = session.get(Taxon, taxon_id)
    if t is None or t.accepted_name_usage_id is None:
        return 0
    now = [i for (i,) in session.query(TaxonDetermination.collection_object_id).filter(
        TaxonDetermination.is_current == 1, TaxonDetermination.taxon_id == taxon_id,
        TaxonDetermination.collection_object_id.in_(co_ids))]
    for co in now:
        session.merge(IdentificationKept(collection_object_id=co, taxon_id=taxon_id,
                                         valid_taxon_id=t.accepted_name_usage_id))
    session.flush()
    return len(now)


def list_again(session: Session, co_ids: list[int]) -> None:
    session.query(IdentificationKept).filter(
        IdentificationKept.collection_object_id.in_(co_ids)).delete()
    session.flush()
