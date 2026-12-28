"""Find records by what is written on them: the search behind "Add" in permits, projects and loans.

Every word must be found somewhere in the record: catalog number, name (its own or a host's),
place, date, collector or determiner. The whole database is searched, unlike the list in Records,
which holds the 1000 changed last.
"""
from __future__ import annotations

import re

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from app.models import (AdministrativeRegion, BiologicalAssociation, CatalogNumber, CollectingEvent, CollectingEventCollector,
                        CollectionObject, Country, County, FieldOccurrence, Island, Person, Repository,
                        StateProvince, Taxon, TaxonDetermination)
from app.services import catalog_numbers, explore

LIMIT = 30
MAX_WORDS = 12          # more is no description of a record, and every word is searched in all columns


def _contains(column, word: str):
    # LIKE ignores the case of A to Z only.
    spellings = {word} if word.isascii() else {word, word.lower(), word.upper(), word[:1].upper() + word[1:].lower()}
    return or_(*(column.contains(w, autoescape=True) for w in spellings))


def _event_ids(word: str):
    e = CollectingEvent
    people = select(Person.id).where(_contains(Person.full_name, word))
    return select(e.id).where(or_(
        *(_contains(c, word) for c in (e.locality, e.verbatim_locality, e.municipality, e.event_date,
                                       e.verbatim_event_date, e.field_number)),
        *(column.in_(select(place.id).where(_contains(place.name, word))) for column, place in (
            (e.country_id, Country), (e.state_province_id, StateProvince), (e.county_id, County),
            (e.island_id, Island), (e.administrative_region_id, AdministrativeRegion))),
        e.recorded_by_id.in_(people),
        e.id.in_(select(CollectingEventCollector.collecting_event_id).where(
            CollectingEventCollector.person_id.in_(people)))))


def _identified(column, word: str):
    """The records, by ``column`` of the determination, whose current one has the word."""
    d = TaxonDetermination
    return select(column).where(column.is_not(None), d.is_current == 1, or_(
        d.taxon_id.in_(select(Taxon.id).where(or_(_contains(Taxon.scientific_name, word),
                                                 _contains(Taxon.scientific_name_authorship, word)))),
        d.identified_by_id.in_(select(Person.id).where(_contains(Person.full_name, word)))))


def _numbered(word: str):
    """"EXC-12" is found, also where the code of the collection is not part of the number."""
    shown = Repository.collection_code + "-" + CollectionObject.catalog_number
    return or_(catalog_numbers.having(_contains(CatalogNumber.number, word)),
               CollectionObject.id.in_(select(CollectionObject.id).join(Repository).where(_contains(shown, word))))


def numbers(session: Session, *, repository_id: int | None = None) -> dict[str, list[int]]:
    """Every catalog number with the collection objects it can mean: as stored, and with the code of its
    collection ("EXC 12" as `identifiers.format_catalog_display` shows it, "EXC-12"). Read once for a
    whole list: one search per number held up the app."""
    co = CollectionObject
    wanted = select(co.id, CatalogNumber.number, Repository.collection_code, or_(
            CatalogNumber.namespace_id == Repository.namespace_id, CatalogNumber.number == co.catalog_number)) \
        .join(CatalogNumber, CatalogNumber.collection_object_id == co.id) \
        .join(Repository, co.repository_id == Repository.id).order_by(co.id)
    if repository_id is not None:
        wanted = wanted.where(co.repository_id == repository_id)
    out: dict[str, list[int]] = {}
    for id_, number, code, here in session.execute(wanted):         # not "MHC-12" for a 12 from elsewhere
        for text in (number, f"{code} {number}", f"{code}-{number}") if code and here else (number,):
            if id_ not in (meant := out.setdefault(text, [])):
                meant.append(id_)
    return out


def words_of(text: str) -> list[str]:
    return list(dict.fromkeys(w for w in re.split(r"[\s,;|]+", text or "") if w))


def find(session: Session, text: str, *, repository_id: int | None = None, observations: bool = False,
         first: int | None = None, limit: int = LIMIT) -> list[explore.SpecimenRow]:
    """Rows as Explore shows them: the collection object ``first`` and exact catalog numbers, then
    what was changed last;    with ``observations`` also field occurrences, after the collection objects."""
    words = words_of(text)
    if not words or len(words) > MAX_WORDS:
        return []
    co, fo, a, d = CollectionObject, FieldOccurrence, BiologicalAssociation, TaxonDetermination
    exact = catalog_numbers.having(CatalogNumber.number == text.strip())
    wanted = select(co.id).where(or_(exact, co.id == (first or 0), and_(*(or_(
        _numbered(w), co.collecting_event_id.in_(_event_ids(w)), co.id.in_(_identified(d.collection_object_id, w)),
        co.id.in_(select(a.subject_collection_object_id).where(or_(
            a.object_field_occurrence_id.in_(_identified(d.field_occurrence_id, w)),
            a.object_taxon_id.in_(select(Taxon.id).where(_contains(Taxon.scientific_name, w)))))))
        for w in words))))
    if repository_id is not None:
        wanted = wanted.where(co.repository_id == repository_id)
    ids = list(session.scalars(wanted.order_by((co.id == (first or 0)).desc(), exact.desc(), co.updated_at.desc(), co.id.desc()).limit(limit)))
    by_id = explore.specimen_rows_by_id(session, ids) if ids else {}
    rows = [by_id[i] for i in ids]
    if observations:
        rows += explore.query_observations(session, limit=limit, where=[and_(*(or_(
            fo.collecting_event_id.in_(_event_ids(w)), fo.id.in_(_identified(d.field_occurrence_id, w))) for w in words))])
    return rows
