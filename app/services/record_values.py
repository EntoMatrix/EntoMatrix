"""The values of a specimen or field occurrence by Darwin Core term, for every export the user makes
(`table_export`, `media_export`); and what a file and its name need to be safe."""
from __future__ import annotations

import re
from datetime import datetime

from sqlalchemy.orm import Session

from app.models import CollectionObject, FieldOccurrence, Taxon
from app.services import biological, catalog_numbers, taxa
from app.services.type_status import type_status_text

_LINEAGE = ("kingdom", "phylum", "class", "order", "family", "subfamily", "tribe", "genus")
# dwc: term → the event's attribute; the vocabularies and people are resolved in event_values.
_EVENT = {
    "eventDate": "event_date", "verbatimEventDate": "verbatim_event_date",
    "fieldNumber": "field_number", "verbatimLabel": "verbatim_label", "eventRemarks": "event_remarks",
    "continent": "continent", "municipality": "municipality", "locality": "locality",
    "verbatimLocality": "verbatim_locality", "locationRemarks": "location_remarks",
    "decimalLatitude": "decimal_latitude", "decimalLongitude": "decimal_longitude",
    "geodeticDatum": "geodetic_datum",
    "coordinateUncertaintyInMeters": "coordinate_uncertainty_in_meters",
    "coordinatePrecision": "coordinate_precision", "verbatimCoordinates": "verbatim_coordinates",
    "verbatimCoordinateSystem": "verbatim_coordinate_system",
    "minimumElevationInMeters": "minimum_elevation_in_meters",
    "maximumElevationInMeters": "maximum_elevation_in_meters",
    "verbatimElevation": "verbatim_elevation", "georeferencedBy": "georeferenced_by",
    "georeferencedDate": "georeferenced_date", "georeferenceProtocol": "georeference_protocol",
    "georeferenceSources": "georeference_sources", "georeferenceRemarks": "georeference_remarks",
    "georeferenceVerificationStatus": "georeference_verification_status",
}
# Free text that may name the collector besides recordedBy (`still_named`): term → attribute.
_FREE = {t: _EVENT[t] for t in ("verbatimLabel", "georeferencedBy", "fieldNumber", "eventRemarks", "verbatimLocality", "locality",
                                "locationRemarks", "verbatimEventDate", "georeferenceRemarks", "georeferenceSources")}
UNNAMED = "(a confidential taxon, not named)"
UNNAMED_HOST = "(a confidential field occurrence, not named)"

_TITLE = {"dr", "prof", "mr", "mrs", "ms", "herr", "frau", "dipl", "biol"}
_SUFFIX = {"jun", "jr", "junior", "sen", "sr", "senior", "ii", "iii", "iv"}
_PARTICLE = set("""von van vom der den dem des del de du da di do dos das della la las le les lo los el al zu zum zur und ten ter af av
    y e i""".split())
_INITIALS = re.compile(r"(?<!\w)(?:[^\W\d_]\.[ -]?)+|(?<!\w)[^\W\d_](?![\w'’])")
_SEVERAL = re.compile(r"\s*[&+;/|]\s*|\s+(?:und|and|et|y)\s+")


def _last_names(full_name: str) -> set[str]:
    """The words a person may be called by on a label: all but titles, initials, "jun." and the first name, as "Maria Lopez
    Garcia" may be Lopez there. What could be either is taken for a name: a warning too many does less harm."""
    found: set[str] = set()
    for one in _SEVERAL.split(full_name):                               # "Müller & Schmidt" in one entry
        last, comma, _ = one.partition(",")
        words = _INITIALS.sub(" ", last).split() or last.split()
        while len(words) > 1 and words[0].strip(".").casefold() in _TITLE:
            words.pop(0)
        maybe: list[str] = []
        while len(words) > 1 and words[-1].strip(".").casefold() in _SUFFIX | _TITLE:
            if (end := words.pop()) in ("Jun", "Sen", "Ii", "JUN", "SEN", "Herr", "Frau", "HERR", "FRAU"):          # "Amartya Sen", or "Müller Sen"
                maybe.append(end)
        if not comma and len(words) > 1:
            words = words[1:]
        found.update(maybe + ([w for w in words if w.casefold() not in _PARTICLE] or words[-1:]))
    return found


def not_to_be_named(*events) -> re.Pattern | None:
    """Finds the last name of a collector of these events who is confidential or was not asked, None if there is none.
    Between letters only, so that "2019_Müller.jpg" is found."""
    words = {w for event in events if event is not None for p in event.collectors if p.confidential or not p.consent_approved
             for w in _last_names(p.full_name)}
    letter = r"[^\W\d_]"
    return re.compile(rf"(?<!{letter})(?:{'|'.join(map(re.escape, sorted(words)))})(?!{letter})", re.IGNORECASE) if words else None


def still_named(record, attributes=()) -> set[str]:
    """The terms whose text holds such a name. ``attributes``: more of them, (field, text). Only told, as a warning: without
    the name means an empty recordedBy (user, 2026-12-27), and "Berg" in a text may be the mountain."""
    if (name := not_to_be_named(event := record.collecting_event)) is None:
        return set()
    texts = [(term, getattr(event, attribute)) for term, attribute in _FREE.items()]
    texts.append(("materialEntityRemarks", record.occurrence_remarks))
    texts += [("identificationRemarks", d.identification_remarks) for d in record.determinations if d.is_current]
    return {term for term, value in (*texts, *attributes) if value and name.search(value)}


def _lineage(taxon: Taxon | None, index: dict[int, Taxon]) -> dict[str, str]:
    out, seen = {}, set()
    while taxon is not None and taxon.id not in seen:
        seen.add(taxon.id)
        out.setdefault((taxon.taxon_rank or "").lower(), taxon.scientific_name)
        taxon = index.get(taxon.parent_name_usage_id)
    return out


# REVIEW 0.2.1: Is the host hidden in every column and file name that could tell it?
def host_is_confidential(a) -> bool:
    """The field observation this host was recorded as is flagged itself."""
    return a.object_field_occurrence is not None and bool(a.object_field_occurrence.confidential)


def _associated(session: Session, co: CollectionObject, unnamed, hide_hosts: bool) -> str | None:
    """"feeds on: Quercus robur | …" (dwc:associatedTaxa). ``hide_hosts``: do not name a host whose
    field observation is confidential."""
    texts = []
    for a in co.subject_associations:
        host = biological.association_host(session, a)
        if host:
            relation, name, *rest = host
            qualifier = rest[1] if len(rest) > 1 else None
            if biological.host_taxon(session, a)[0].id in unnamed:
                name, qualifier = UNNAMED, None
            elif hide_hosts and host_is_confidential(a):
                name, qualifier = UNNAMED_HOST, None
            texts.append(f"{relation}: {taxa.compose_name_with_qualifier(name, qualifier)}")
    return " | ".join(texts) or None


def _name(obj) -> str | None:
    return obj.name if obj is not None else None


def identification_values(determinations, index: dict[int, Taxon]) -> dict:
    """The current identification, by Darwin Core term; empty if there is none."""
    det = next((d for d in determinations if d.is_current), None)
    if det is None:
        return {}
    tx = index[det.taxon_id]
    accepted = index.get(tx.accepted_name_usage_id)
    lineage = _lineage(accepted or tx, index)
    return {
        "sex": det.sex, "typeStatus": type_status_text(determinations, det),
        # As determined, never resolved to the accepted name (CLAUDE.md §2).
        "scientificName": tx.scientific_name,
        "scientificNameAuthorship": tx.scientific_name_authorship,
        "taxonRank": tx.taxon_rank, "nomenclaturalCode": tx.nomenclatural_code,
        "acceptedNameUsage": taxa.format_scientific_name(accepted) if accepted else None,
        "verbatimIdentification": det.verbatim_identification,
        "identificationQualifier": det.identification_qualifier,
        "identifiedBy": det.identified_by_person.full_name if det.identified_by_person else None,
        "dateIdentified": det.date_identified,
        "identificationRemarks": det.identification_remarks,
        **{rank: lineage.get(rank) for rank in _LINEAGE},
    }


def event_values(ev) -> dict:
    """The collecting event, by Darwin Core term; empty if there is none."""
    if ev is None:
        return {}
    return {term: getattr(ev, attr) for term, attr in _EVENT.items()} | {
        "recordedBy": ev.recorded_by, "habitat": _name(ev.habitat_obj),
        "samplingProtocol": _name(ev.sampling_protocol_obj), "country": _name(ev.country_obj),
        "countryCode": ev.country_obj.iso_code if ev.country_obj else None,
        "stateProvince": _name(ev.state_province_obj), "county": _name(ev.county_obj),
        "administrative region": _name(ev.administrative_region_obj), "island": _name(ev.island_obj),
    }


# REVIEW 0.2.1: Values must be right for records without an event, without an identification, and with several
# collectors.
def record_row(session: Session, co: CollectionObject, index: dict[int, Taxon], unnamed,
               hide_hosts: bool = False) -> dict:
    """Every value of a specimen by its term; also for the table export (`table_export`).
    ``unnamed``: taxa whose name must not be told."""
    number, others = catalog_numbers.exported(co)
    return {
        "catalogNumber": number, "otherCatalogNumbers": others,
        "institutionCode": co.repository.institution_code,
        "collectionCode": co.repository.collection_code,
        "collection": co.repository.collection_full_name, "basisOfRecord": co.basis_of_record,
        "individualCount": co.individual_count, "lifeStage": co.life_stage,
        "preparations": _name(co.preparation), "disposition": _name(co.disposition),
        "materialEntityRemarks": co.occurrence_remarks, "associatedTaxa": _associated(session, co, unnamed, hide_hosts),
        **identification_values(co.determinations, index), **event_values(co.collecting_event),
    }


def field_occurrence_row(fo: FieldOccurrence, index: dict[int, Taxon]) -> dict:
    """The same of a field occurrence, also for the table export."""
    return {"basisOfRecord": fo.basis_of_record, "individualCount": fo.individual_count,
            "lifeStage": fo.life_stage, "materialEntityRemarks": fo.occurrence_remarks,
            **identification_values(fo.determinations, index), **event_values(fo.collecting_event)}


# Control characters Excel files cannot hold.
_ILLEGAL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def append_row(sheet, values: list) -> None:
    """Text stays text: a remark that begins with "=" must not become a formula."""
    sheet.append([])                    # moves on by one row, empty ones included
    r = sheet._current_row
    for i, value in enumerate(values, start=1):
        cell = sheet.cell(r, i)
        if isinstance(value, str):
            cell.value = _ILLEGAL.sub(" ", value)
            cell.data_type = "s"
        elif value is not None:
            cell.value = value


# Names Windows keeps for devices, with any ending.
_DEVICES = re.compile(r"(con|prn|aux|nul|com\d|lpt\d)(\..*)?", re.I)


def reserved_name(stem: str) -> bool:
    return bool(_DEVICES.fullmatch(stem))


def file_name(title: str, now: datetime, suffix: str = ".xlsx") -> str:
    """"<title> 2026-12-25.xlsx", allowed on every system."""
    stem = " ".join(re.sub(r'[\\/:*?"<>|\x00-\x1f]', " ", title).split()).strip(". ")[:80].rstrip(". ") or "export"
    return f"{'_' if reserved_name(stem) else ''}{stem} {now:%Y-%m-%d}{suffix}"
