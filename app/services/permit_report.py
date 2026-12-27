"""The report of a permit or project: an Excel file for whoever asked for it (#180).

One row per specimen with all fields, named in Darwin Core; the totals per species with the
limits; and, on their own sheet, the specimens nobody could decide on yet. Confidential
specimens are left out unless asked for, and the report says how many: a report that is
silently incomplete would be wrong.
"""
from __future__ import annotations

import re
from collections import defaultdict
from datetime import datetime
from io import BytesIO

from sqlalchemy.orm import Session

from app.models import CollectionObject, FieldOccurrence, Permit, Taxon
from app.services import biological, permits, taxa
from app.services.type_status import told_taxon_ids, type_status_text

INSTALL_HINT = ("The Excel report needs the package openpyxl. Install it in the program's "
                "environment: pip install \"openpyxl==3.*\"")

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
COLUMNS = (
    "catalogNumber", "otherCatalogNumbers", "institutionCode", "collectionCode", "collection",
    "basisOfRecord", "individualCount", "sex", "lifeStage", "typeStatus", "preparations",
    "disposition", "materialEntityRemarks",
    "scientificName", "scientificNameAuthorship", "taxonRank", "nomenclaturalCode",
    "acceptedNameUsage", *_LINEAGE,
    "verbatimIdentification", "identificationQualifier", "identifiedBy", "dateIdentified",
    "identificationRemarks",
    "recordedBy", "eventDate", "verbatimEventDate", "fieldNumber",
    "verbatimLabel", "continent", "country", "countryCode", "stateProvince", "administrative region", "county",
    "municipality", "island", "locality", "verbatimLocality", "locationRemarks",
    "decimalLatitude", "decimalLongitude", "geodeticDatum", "coordinateUncertaintyInMeters",
    "coordinatePrecision", "verbatimCoordinates", "verbatimCoordinateSystem",
    "minimumElevationInMeters", "maximumElevationInMeters", "verbatimElevation",
    "georeferencedBy", "georeferencedDate", "georeferenceProtocol", "georeferenceSources",
    "georeferenceRemarks", "georeferenceVerificationStatus",
    "habitat", "samplingProtocol", "eventRemarks", "associatedTaxa",
)
# Ours, not Darwin Core: written without the prefix.
_LOCAL = {"collection", "administrative region"}
_ONLY_OBJECTS = {"catalogNumber", "otherCatalogNumbers", "institutionCode", "collectionCode", "collection",
                 "typeStatus", "preparations", "disposition", "associatedTaxa"}


UNNAMED = "(a confidential taxon, not named)"
UNNAMED_HOST = "(a confidential field occurrence, not named)"


def _heading(column: str) -> str:
    return column if column in _LOCAL else f"dwc:{column}"


def is_confidential(co: CollectionObject | FieldOccurrence, hidden_taxa: dict[int, str]) -> bool:
    """The record, its event, one of its collectors or its taxon is confidential.
    ``hidden_taxa``: `taxa.confidential_taxa`."""
    ev = co.collecting_event
    return bool(co.confidential or told_taxon_ids(co.determinations) & hidden_taxa.keys() or (ev is not None and (
        ev.confidential or any(p.confidential for p in ev.collectors))))


def _lineage(taxon: Taxon | None, index: dict[int, Taxon]) -> dict[str, str]:
    out, seen = {}, set()
    while taxon is not None and taxon.id not in seen:
        seen.add(taxon.id)
        out.setdefault((taxon.taxon_rank or "").lower(), taxon.scientific_name)
        taxon = index.get(taxon.parent_name_usage_id)
    return out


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


def record_row(session: Session, co: CollectionObject, index: dict[int, Taxon], unnamed,
               hide_hosts: bool = False) -> dict:
    """Every value of a specimen by its term; also for the table export (`table_export`).
    ``unnamed``: taxa whose name must not be told."""
    return {
        "catalogNumber": co.catalog_number, "otherCatalogNumbers": co.other_catalog_numbers,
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


def _field_occurrences(session: Session, permit_id: int) -> list[FieldOccurrence]:
    return [session.get(FieldOccurrence, i) for i in reversed(permits.field_occurrence_ids(session, permit_id))]


def confidential_count(session: Session, permit_id: int) -> int:
    """How many records of the permit (rows) are confidential, its field occurrences among them."""
    view, cos = _load(session, permit_id)
    hidden = taxa.confidential_taxa(session)
    return sum(is_confidential(cos[e.facts.co_id], hidden) for e in view.entries
               if e.group != permits.EXCLUDED) + sum(
        is_confidential(fo, hidden) for fo in _field_occurrences(session, permit_id))


def confidential_people(session: Session, permit_id: int) -> int:
    permit = session.get(Permit, permit_id)
    return sum(bool(p.person.confidential) for p in permit.people) if permit else 0


def confidential_hosts(session: Session, cos, hidden_taxa: dict[int, str]) -> set[int]:
    """The confidential taxa told only as a host, of specimens that are not confidential."""
    hosts = {t.id for co in cos if not is_confidential(co, hidden_taxa)
             for a in co.subject_associations if (t := biological.host_taxon(session, a)[0])}
    return hosts & hidden_taxa.keys()


def confidential_taxa_named(session: Session, permit_id: int) -> int:
    """How many confidential taxa the report would name beside its confidential specimens."""
    hidden = taxa.confidential_taxa(session)
    if not hidden:
        return 0
    view, cos = _load(session, permit_id)
    c = view.conditions
    shown = [cos[e.facts.co_id] for e in view.entries if e.group != permits.EXCLUDED]
    return len({*c.taxa, *c.excepted} & hidden.keys() | confidential_hosts(session, shown, hidden))


def confidential_text(included: bool, records: int, *, people: int = 0, taxa: int = 0) -> str:
    """What the export dialogs say about the confidential part of the file."""
    names = " and ".join(f"{n} confidential {one if n == 1 else many}" for n, one, many in
                         ((people, "person", "people"), (taxa, "taxon", "taxa")) if n)
    out = []
    if records:
        n = f"{records} confidential record{'s' * (records != 1)}"
        out.append(f"{n} will be in the file, with place and collector." if included else f"{n} left out.")
    if names:
        out.append(f"{names} {'will be' if included else 'not'} named.")
    if not out:
        return "Nothing confidential here."
    return " ".join(out if included else [*out, "The file says so."])


def _load(session: Session, permit_id: int, unnamed=frozenset()):
    permit = session.get(Permit, permit_id)
    if permit is None:
        raise ValueError("This permit no longer exists.")
    tree = _tree(session, unnamed)
    view = permits.view(permits.conditions(permit), permits._decisions(session, permit_id),
                        permits.load_facts(session), tree)
    wanted = {e.facts.co_id for e in view.entries}
    cos = {co.id: co for co in session.query(CollectionObject) if co.id in wanted} if wanted else {}
    return view, cos


def _tree(session: Session, unnamed) -> permits.TaxonTree:
    """Its names end up in the limits and in the reasons to check."""
    tree = permits.TaxonTree(session)
    tree.name.update({i: UNNAMED for i in unnamed if i in tree.name})
    return tree


def build(session: Session, permit_id: int, *, specimens: bool = True, totals: bool = True,
          to_check: bool = True, include_confidential: bool = False) -> bytes:
    """The .xlsx file. The switches are the sheets to include; the first sheet always is."""
    try:
        from openpyxl import Workbook
    except ImportError as exc:
        raise RuntimeError(INSTALL_HINT) from exc

    permit = session.get(Permit, permit_id)
    taxa_hidden = taxa.confidential_taxa(session)
    unnamed = frozenset() if include_confidential else frozenset(taxa_hidden)
    view, cos = _load(session, permit_id, unnamed)
    entries = [e for e in view.entries if e.group != permits.EXCLUDED]
    hidden = [e for e in entries if is_confidential(cos[e.facts.co_id], taxa_hidden)]
    if not include_confidential:
        skip = {e.facts.co_id for e in hidden}
        entries = [e for e in entries if e.facts.co_id not in skip]
    # The limits as this report shows them, so that its rows add up to its totals.
    limits = permits._limits(view.conditions, entries, _tree(session, unnamed))
    index = {t.id: t for t in session.query(Taxon)}
    counted = [e for e in entries if e.group in (permits.COVERED, permits.ADDED)]
    unclear = [e for e in entries if e.group == permits.CHECK]

    seen = _field_occurrences(session, permit_id)
    seen_hidden = [fo for fo in seen if is_confidential(fo, taxa_hidden)]
    if not include_confidential:
        seen = [fo for fo in seen if fo not in seen_hidden]

    wb = Workbook()
    sheet = wb.active
    sheet.title = "Overview"
    _overview(sheet, session, permit, view.conditions, index, counted, unclear, hidden,
              include_confidential, shows_unclear=to_check, unnamed=unnamed,
              seen=len(seen), seen_hidden=len(seen_hidden))
    if specimens:
        _table(wb.create_sheet("Collection objects"), [*map(_heading, COLUMNS), "belongs because"],
               [[*_values(session, cos, e, index, unnamed),
                 "added by hand" if e.group == permits.ADDED else "meets the conditions"]
                for e in counted])
        if seen:
            columns = [c for c in COLUMNS if c not in _ONLY_OBJECTS]
            rows = [field_occurrence_row(fo, index) for fo in seen]
            _table(wb.create_sheet("Field occurrences"), [*map(_heading, columns)],
                   [[row.get(c) for c in columns] for row in rows])
    if totals:
        _table(wb.create_sheet("Totals"), ["dwc:family", "dwc:scientificName",
                                           "dwc:scientificNameAuthorship", "dwc:taxonRank",
                                           "collection objects (rows)", "dwc:individualCount"],
               _totals(counted, index))
        if limits:
            _table(wb.create_sheet("Limits"),
                   ["taxon, with everything in it", "at most", "counted", "to check", "over the limit"],
                   [[lim.label, lim.maximum, lim.sure, lim.unsure, lim.over or None] for lim in limits])
    if to_check:
        _table(wb.create_sheet("To check"), ["to check because", *map(_heading, COLUMNS)],
               [["; ".join(e.reasons), *_values(session, cos, e, index, unnamed)] for e in unclear])
    out = BytesIO()
    wb.save(out)
    return out.getvalue()


def _values(session, cos, entry, index, unnamed) -> list:
    row = record_row(session, cos[entry.facts.co_id], index, unnamed)
    return [row.get(c) for c in COLUMNS]


def _totals(counted, index) -> list[list]:
    """Per accepted name: a species determined under two names is one species."""
    groups: dict[int | None, list] = defaultdict(list)
    for e in counted:
        tx = index.get(e.facts.taxon_id)
        groups[(tx.accepted_name_usage_id or tx.id) if tx else None].append(e.facts.count)
    rows = []
    for tid, counts in groups.items():
        tx = index.get(tid)
        family = _lineage(tx, index).get("family") if tx else None
        rows.append([family, tx.scientific_name if tx else "(no identification)",
                     tx.scientific_name_authorship if tx else None, tx.taxon_rank if tx else None,
                     len(counts), sum(counts)])
    rows.sort(key=lambda r: (r[0] is None, r[0] or "", r[1]))
    if rows:
        rows.append(["Total", None, None, None, sum(r[4] for r in rows), sum(r[5] for r in rows)])
    return rows


def _overview(sheet, session, permit, c, index, counted, unclear, hidden, with_hidden, *,
              shows_unclear, unnamed, seen: int, seen_hidden: int) -> None:
    def names(ids):
        return ", ".join(UNNAMED if i in unnamed else index[i].scientific_name for i in ids) or None

    people = [p.person.full_name for p in permit.people if with_hidden or not p.person.confidential]
    if kept_back := len(permit.people) - len(people):
        people.append(f"({kept_back} confidential, not named)")
    n = lambda es: f"{sum(e.facts.count for e in es)} in {len(es)} row{'s' * (len(es) != 1)}"  # noqa: E731
    if not hidden:
        private = "no confidential collection objects"
    elif with_hidden:
        private = f"INCLUDED in this file: {n(hidden)}"
    else:
        private = f"left out of every sheet and total: {n(hidden)}"
    if seen_hidden:
        private += f"; field occurrences {'included' if with_hidden else 'left out'}: {seen_hidden}"
    rows = [
        ("title", permit.title), ("permit or project", permit.kind), ("kind of permit", permit.type),
        ("reference no.", permit.reference_number),
        ("issued by", permit.issued_by), ("from", permit.date_from), ("to", permit.date_to),
        ("people", " | ".join(people) or None), ("area", permit.area_name),
        ("area source", permit.area_source),
        ("taxa", names(c.taxa)), ("except", names(c.excepted)), ("remarks", permit.remarks),
        ("contents", "found by the conditions above" if c.mode == permits.AUTO
         else "added by hand"),
        (None, None),
        ("collection objects", n(counted)),
        ("to check, not counted", n(unclear) + ("" if shows_unclear else ", not listed in this file")
         if unclear else None),
        ("field occurrences", f"{seen}, not in the limits and totals" if seen else None),
        ("confidential", private), ("report made", f"{datetime.now():%Y-%m-%d %H:%M}"),
    ]
    from openpyxl.styles import Font
    for label, value in rows:
        if value is not None or label is None:
            append_row(sheet, [label, value])
            sheet.cell(sheet.max_row, 1).font = Font(bold=True)
    sheet.column_dimensions["A"].width, sheet.column_dimensions["B"].width = 26, 80


def _table(sheet, headings: list[str], rows: list[list]) -> None:
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter
    append_row(sheet, headings)
    for row in rows:
        append_row(sheet, row)
    for i, heading in enumerate(headings, start=1):
        sheet.cell(1, i).font = Font(bold=True)
        longest = max([len(heading), *(len(str(r[i - 1])) for r in rows[:200] if r[i - 1] is not None)])
        sheet.column_dimensions[get_column_letter(i)].width = min(longest + 2, 45)
    sheet.freeze_panes = "A2"
    if rows:
        sheet.auto_filter.ref = sheet.dimensions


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
    stem = " ".join(re.sub(r'[\\/:*?"<>|\x00-\x1f]', " ", title).split()).strip(". ")[:80].rstrip(". ") or "report"
    return f"{'_' if reserved_name(stem) else ''}{stem} {now:%Y-%m-%d}{suffix}"
