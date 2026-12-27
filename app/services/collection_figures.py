"""The figures at the top of the Overview page, over all collections: specimens and what belongs
to them. A field observation is not in a collection, nor is an event with nothing else (#193)."""
from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.models import CollectingEvent, CollectionObject, FieldOccurrence, Taxon, TaxonDetermination
from app.services.taxa import TAXON_RANKS

_SPECIES_AND_BELOW = frozenset(TAXON_RANKS[TAXON_RANKS.index("species"):])


@dataclass
class Figures:
    specimens: int                  # records, as Explore counts them, not individuals
    species: int                    # a subspecies counts for its species, a synonym for its valid name
    not_to_species: list[int]       # specimen ids: no identification, a higher rank, or a qualifier (cf., sp. …)
    no_coordinates: list[int]       # specimen ids: their event has no latitude and longitude
    no_event: list[int]             # specimen ids
    events: int
    events_with_coordinates: int
    events_to_place: int            # those of no_coordinates; an event without specimens is not among them


def percent(part: int, whole: int) -> str:
    """Rounded, but "100 %" only for all and "0 %" only for none; "–" of nothing."""
    if not whole:
        return "–"
    p = round(100 * part / whole)
    return f"{min(max(p, 1), 99) if 0 < part < whole else p} %"


def collection_figures(session: Session) -> Figures:
    taxa = {i: (rank, parent, valid) for i, rank, parent, valid in session.query(
        Taxon.id, Taxon.taxon_rank, Taxon.parent_name_usage_id, Taxon.accepted_name_usage_id)}

    def species_of(taxon_id: int) -> int:
        start = here = taxa[taxon_id][2] or taxon_id
        while here in taxa and taxa[here][0] in _SPECIES_AND_BELOW:
            if taxa[here][0] == "species":
                return taxa[here][2] or here
            here = taxa[here][1]
        return start                # its species is not in the list: counts for itself

    located = {i for (i,) in session.query(CollectingEvent.id).filter(
        CollectingEvent.decimal_latitude.isnot(None), CollectingEvent.decimal_longitude.isnot(None))}
    named = {co: taxon for co, taxon in session.query(
        TaxonDetermination.collection_object_id, TaxonDetermination.taxon_id).filter(
            TaxonDetermination.is_current == 1, TaxonDetermination.collection_object_id.isnot(None),
            TaxonDetermination.identification_qualifier.is_(None))
        if taxon in taxa and taxa[taxon][0] in _SPECIES_AND_BELOW}
    specimens = session.query(CollectionObject.id, CollectionObject.collecting_event_id) \
        .order_by(CollectionObject.id).all()
    only_seen = {i for (i,) in session.query(FieldOccurrence.collecting_event_id)} \
        - {ev for _, ev in specimens}
    events = {i for (i,) in session.query(CollectingEvent.id)} - only_seen
    return Figures(
        specimens=len(specimens),
        species=len({species_of(t) for t in named.values()}),
        not_to_species=[co for co, _ in specimens if co not in named],
        no_coordinates=[co for co, ev in specimens if ev is not None and ev not in located],
        no_event=[co for co, ev in specimens if ev is None],
        events=len(events),
        events_with_coordinates=len(located & events),
        events_to_place=len({ev for _, ev in specimens if ev is not None and ev not in located}))
