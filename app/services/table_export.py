"""The table export (docs/export.md): specimens, one row each, with the columns the user chose.

Not the TaxonWorks export (`dwc_export`), which serves its importer and changes values for it.
The values are those of the permit report (`permit_report.record_row`); here are the fields worked
out from them, who is left out, and the two kinds of file.
"""
from __future__ import annotations

import csv
import re
from collections import defaultdict
from dataclasses import dataclass, field
from io import BytesIO, StringIO

from sqlalchemy.orm import Session, joinedload

from app.config import get_config
from app.models import Annotation, AnnotationTerm, CollectionObject, ExternalIdentifier, FieldOccurrence, Taxon
from app.models.life_stage import LifeStageRecord
from app.services import permit_report, taxa
from app.services.permit_report import UNNAMED
from app.services.type_status import told_taxon_ids

SEPARATOR = " | "
ATTRIBUTE = "attribute:"                      # field "attribute:7" is the data attribute 7
CONFIDENTIAL = "confidential"                 # the extra last column

# Field names by the cards of the forms, in the order they are offered.
GROUPS: dict[str, tuple[str, ...]] = {
    "Specimen": (
        "catalogNumber", "otherCatalogNumbers", "institutionCode", "collectionCode", "collectionName",
        "basisOfRecord", "individualCount", "lifeStage", "lifeStageHistory", "preparations", "disposition",
        "materialEntityRemarks"),
    "Identification": (
        "scientificName", "scientificNameAuthorship", "identificationQualifier", "taxonRank", "genericName",
        "specificEpithet", "infraspecificEpithet", "acceptedNameUsage", "taxonomicStatus", "nomenclaturalCode",
        "higherClassification", "kingdom", "phylum", "class", "order", "superfamily", "family", "subfamily",
        "tribe", "genus", "subgenus", "sex", "typeStatus", "identifiedBy", "dateIdentified",
        "identificationRemarks", "verbatimIdentification", "previousIdentifications"),
    "Collecting event": (
        "eventDate", "year", "month", "day", "verbatimEventDate", "recordedBy", "fieldNumber", "habitat",
        "samplingProtocol", "eventRemarks", "verbatimLabel"),
    "Place": (
        "higherGeography", "continent", "country", "countryCode", "stateProvince", "administrativeRegion",
        "county", "municipality", "island", "locality", "verbatimLocality", "locationRemarks",
        "decimalLatitude", "decimalLongitude", "geodeticDatum", "coordinateUncertaintyInMeters",
        "coordinatePrecision", "verbatimCoordinates", "verbatimCoordinateSystem",
        "minimumElevationInMeters", "maximumElevationInMeters", "verbatimElevation", "georeferencedBy",
        "georeferencedDate", "georeferenceProtocol", "georeferenceSources", "georeferenceRemarks",
        "georeferenceVerificationStatus"),
    "Associations, links and tags": ("associatedTaxa", "externalLinks", "tags"),
}
FIELDS = tuple(f for names in GROUPS.values() for f in names)
# Not Darwin Core (checked against TDWG's term_versions.csv, 2026-12-27); neither are the attributes.
OWN = {"collectionName", "lifeStageHistory", "administrativeRegion", "externalLinks", "tags"}
# How permit_report calls them.
_REPORT_NAME = {"collectionName": "collection", "administrativeRegion": "administrative region"}
_SINGLE_RANKS = ("kingdom", "phylum", "class", "order", "superfamily", "family", "subfamily", "tribe", "genus")

HEADERS = {"alias": "Alias", "both": "Field name and alias", "field": "Field name (Darwin Core)"}
READY_MADE = {
    "Short list": ("catalogNumber", "scientificName", "scientificNameAuthorship", "sex", "individualCount",
                   "country", "locality", "eventDate", "recordedBy"),
    "Everything": FIELDS,
}


@dataclass(frozen=True)
class Column:
    field: str
    alias: str = ""
    name: str = ""                            # of a data attribute, as it was when it was chosen

    @property
    def title(self) -> str:
        """The field name as it is shown and written."""
        return f"attribute: {self.name}" if self.field.startswith(ATTRIBUTE) else self.field


def attributes(session: Session) -> list[Column]:
    """The data attributes a specimen or an event can have, each a field of its own."""
    return [Column(f"{ATTRIBUTE}{t.id}", name=t.name)
            for t in session.query(AnnotationTerm).filter(AnnotationTerm.kind == "data_attribute")
            .order_by(AnnotationTerm.name) if t.allow_specimen or t.allow_event]


def is_darwin_core(field_name: str) -> bool:
    return field_name not in OWN and not field_name.startswith(ATTRIBUTE)


def ready_made(session: Session, name: str) -> list[Column]:
    extra = attributes(session) if name == "Everything" else []
    return [Column(f) for f in READY_MADE[name]] + extra


# ── the header ───────────────────────────────────────────────────────────────

def heading(column: Column, header: str) -> str:
    """What names the column in the file: the alias, or the field name where there is none."""
    return column.title if header == "field" else (column.alias.strip() or column.title)


def problem(columns: list[Column], header: str) -> str | None:
    """Why this table cannot be written, or None. A heading that stands twice makes one column pass
    for the other in every program that reads by heading."""
    if not columns:
        return "Add at least one field."
    seen: set[str] = set()
    for text in (heading(c, header) for c in columns):
        key = text.strip().casefold()
        if key == CONFIDENTIAL:
            return f"“{text}” is kept for the column that marks confidential records."
        if key in seen:
            return f"Two columns are called “{text}”."
        seen.add(key)
    return None


# ── which records ────────────────────────────────────────────────────────────

@dataclass
class Selection:
    """What an export would hold. ``records``: (specimen or field observation, reasons why it is
    confidential, whether its collector's name is taken out)."""
    records: list[tuple[object, tuple[str, ...], bool]] = field(default_factory=list)
    left_out: int = 0                          # confidential
    no_consent: int = 0                        # left out because a collector was not asked
    unnamed: frozenset[int] = frozenset()      # taxa that must not be named

    @property
    def confidential(self) -> int:
        return sum(bool(reasons) for _, reasons, _ in self.records)

    @property
    def nameless(self) -> int:
        return sum(blank for _, _, blank in self.records)


def _reasons(record, hidden: dict[int, str]) -> tuple[list[str], list[str]]:
    """(because of the specimen, event or collector; because of the taxon). The rules 1 to 3b of
    `dwc_export.export_decision`."""
    event, own = record.collecting_event, []
    if record.confidential:
        own.append("specimen" if isinstance(record, CollectionObject) else "field observation")
    if event is not None and event.confidential:
        own.append("collecting event")
    if event is not None and any(p.confidential for p in event.collectors):
        own.append("collector")
    return own, ["taxon"] if told_taxon_ids(record.determinations) & hidden.keys() else []


def select(session: Session, co_ids=None, *, observation_ids=(), leave_out_records: bool = True,
           leave_out_taxa: bool = True) -> Selection:
    """``co_ids`` None: every specimen. ``observation_ids`` None: every field observation."""
    hidden = taxa.confidential_taxa(session)
    out = Selection(unnamed=frozenset(hidden) if leave_out_taxa else frozenset())
    only_consented = (get_config().tw_export_nonconsent or "name_removed") != "name_removed"
    records: list = []
    for model, ids in ((CollectionObject, co_ids), (FieldOccurrence, observation_ids)):
        if ids is None or ids:
            wanted = None if ids is None else set(ids)
            records += [r for r in session.query(model).order_by(model.id) if wanted is None or r.id in wanted]
    for record in records:
        own, taxon = _reasons(record, hidden)
        if (own and leave_out_records) or (taxon and leave_out_taxa):
            out.left_out += 1
            continue
        people = record.collecting_event.collectors if record.collecting_event is not None else []
        unasked = any(not p.confidential and not p.consent_approved for p in people)
        if unasked and only_consented:
            out.no_consent += 1
            continue
        out.records.append((record, tuple(own + taxon), unasked))
    return out


# ── the values ───────────────────────────────────────────────────────────────

_DATE = re.compile(r"(\d{4})(?:-(\d\d)(?:-(\d\d))?)?")


def date_parts(event_date: str | None) -> tuple[int | None, int | None, int | None]:
    """(year, month, day): only what the date says, and what an interval has in common."""
    parts = [_DATE.fullmatch(p.strip()) for p in (event_date or "").split("/")]
    if len(parts) > 2 or not all(parts):
        return None, None, None
    same: list[int | None] = []
    for level in range(1, 4):
        values = {m.group(level) for m in parts}
        value = values.pop() if len(values) == 1 else None
        if value is None:                      # a day without its month would say nothing
            break
        same.append(int(value))
    return tuple(same + [None] * (3 - len(same)))


def _previous(determinations, unnamed) -> str | None:
    texts = []
    for d in sorted((d for d in determinations if not d.is_current),
                    key=lambda d: (d.date_identified or "", d.id), reverse=True):
        name = UNNAMED if d.taxon_id in unnamed else taxa.compose_name_with_qualifier(
            taxa.format_scientific_name(d.taxon), d.identification_qualifier)
        by = " ".join(filter(None, (d.identified_by_person.full_name if d.identified_by_person else "",
                                    d.date_identified)))
        texts.append(", ".join(filter(None, (name, by))))
    return SEPARATOR.join(texts) or None


def _classification(taxon: Taxon, index: dict[int, Taxon]) -> dict:
    """The names above the (accepted) taxon, and the parts of the name as determined."""
    accepted = index.get(taxon.accepted_name_usage_id)
    chain, at = [], accepted or taxon
    while at is not None and at not in chain:
        chain.append(at)
        at = index.get(at.parent_name_usage_id)
    by_rank = {(t.taxon_rank or "").lower(): t for t in reversed(chain)}
    genus, _, specific, infra = taxa.parse_scientific_name(taxon.scientific_name or "")
    below = (taxon.taxon_rank or "").lower() in taxa.TAXON_RANKS[taxa.TAXON_RANKS.index("genus"):]
    is_name = below and specific and not specific.startswith("(")
    if infra and infra.endswith("."):          # "Quercus robur var. pilosa"
        infra = (taxon.scientific_name or "").split()[-1]
    return {
        "higherClassification": SEPARATOR.join(t.scientific_name for t in reversed(chain[1:])) or None,
        **{rank: by_rank[rank].scientific_name if rank in by_rank else None for rank in _SINGLE_RANKS},
        "subgenus": taxa.element_from_name(by_rank["subgenus"].scientific_name, "subgenus")
        if "subgenus" in by_rank else None,
        "genericName": genus if below else None, "specificEpithet": specific if is_name else None,
        "infraspecificEpithet": infra if is_name else None,
        "taxonomicStatus": "synonym" if accepted is not None else "accepted",
    }


class _Values:
    """Reads the records of one export; what is stored in other tables is read once for all."""

    def __init__(self, session: Session, selection: Selection):
        self.session, self.selection = session, selection
        self.index = {t.id: t for t in session.query(Taxon)}
        self.stages: dict = defaultdict(list)
        for r in session.query(LifeStageRecord).order_by(LifeStageRecord.sort_order, LifeStageRecord.id):
            self.stages[r.collection_object_id].append(" ".join(filter(None, (r.life_stage, r.event_date))))
        self.links: dict = defaultdict(list)
        for x in session.query(ExternalIdentifier).order_by(ExternalIdentifier.id):
            self.links["co", x.collection_object_id].append(x.value)
            self.links["fo", x.field_occurrence_id].append(x.value)
        self.notes: dict = defaultdict(list)
        for a in session.query(Annotation).options(joinedload(Annotation.term)).order_by(Annotation.id):
            self.notes["co", a.collection_object_id].append(a)
            self.notes["ev", a.collecting_event_id].append(a)

    def of(self, record, blank_name: bool) -> dict:
        specimen = isinstance(record, CollectionObject)
        event = record.collecting_event
        if specimen:
            row = permit_report.record_row(self.session, record, self.index, self.selection.unnamed)
        else:
            row = {"basisOfRecord": record.basis_of_record, "individualCount": record.individual_count,
                   "lifeStage": record.life_stage, "materialEntityRemarks": record.occurrence_remarks,
                   **permit_report.identification_values(record.determinations, self.index),
                   **permit_report.event_values(event)}
        for ours, theirs in _REPORT_NAME.items():
            row[ours] = row.get(theirs)
        current = next((d for d in record.determinations if d.is_current), None)
        if current is not None:
            row |= _classification(self.index[current.taxon_id], self.index)
        row["previousIdentifications"] = _previous(record.determinations, self.selection.unnamed)
        if event is not None:
            row["year"], row["month"], row["day"] = date_parts(event.event_date)
            row["higherGeography"] = SEPARATOR.join(filter(None, (row.get(k) for k in (
                "continent", "country", "stateProvince", "administrativeRegion", "county", "municipality",
                "island")))) or None
        if blank_name:                         # the whole field: "A" alone would say A was alone
            row["recordedBy"] = None
        if specimen:
            row["lifeStageHistory"] = SEPARATOR.join(self.stages.get(record.id, ())) or None
        row["externalLinks"] = SEPARATOR.join(self.links.get(("co" if specimen else "fo", record.id), ())) or None
        notes = (self.notes.get(("co", record.id), []) if specimen else []) + (
            self.notes.get(("ev", event.id), []) if event is not None else [])
        texts: dict[str, list[str]] = defaultdict(list)
        for a in notes:
            key, text = ("tags", a.term.name) if a.term_kind == "tag" else (f"{ATTRIBUTE}{a.term_id}", a.value)
            if text and text not in texts[key]:
                texts[key].append(text)
        row |= {key: SEPARATOR.join(found) for key, found in texts.items()}
        return {key: int(v) if isinstance(v, float) and v.is_integer() else v for key, v in row.items()}   # 50, not 50.0


def example(session: Session, selection: Selection) -> dict:
    """The values of the first record, to show what each field holds."""
    if not selection.records:
        return {}
    record, _, blank_name = selection.records[0]
    return _Values(session, selection).of(record, blank_name)


def rows(session: Session, selection: Selection, columns: list[Column]) -> list[list]:
    """One row per record; with a last value telling why it is confidential, if any of them is."""
    values, mark = _Values(session, selection), bool(selection.confidential)
    out = []
    for record, reasons, blank_name in selection.records:
        row = values.of(record, blank_name)
        out.append([row.get(c.field) for c in columns] + ([", ".join(reasons) or None] if mark else []))
    return out


def head_rows(columns: list[Column], header: str, *, mark: bool) -> list[list[str]]:
    extra = [CONFIDENTIAL] if mark else []
    if header == "both":
        return [[c.title for c in columns] + extra, [c.alias.strip() for c in columns] + ([""] if mark else [])]
    return [[heading(c, header) for c in columns] + extra]


# ── the file ─────────────────────────────────────────────────────────────────

def build(session: Session, selection: Selection, columns: list[Column], header: str, kind: str) -> bytes:
    """The file: "xlsx" or "csv"."""
    if reason := problem(columns, header):
        raise ValueError(reason)
    if header not in HEADERS or kind not in ("xlsx", "csv"):
        raise ValueError(f"No such header or file: {header}, {kind}")
    head = head_rows(columns, header, mark=bool(selection.confidential))
    table = rows(session, selection, columns)
    if kind == "csv":
        out = StringIO(newline="")
        csv.writer(out).writerows([*head, *table])
        return out.getvalue().encode("utf-8-sig")
    from openpyxl import Workbook
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter
    book = Workbook()
    sheet = book.active
    sheet.title = "Export"
    for row in [*head, *table]:
        permit_report.append_row(sheet, row)
    for i in range(len(head[0])):
        for r in range(1, len(head) + 1):
            sheet.cell(r, i + 1).font = Font(bold=True)
        longest = max(len(str(r[i])) for r in [*head, *table[:200]] if r[i] is not None)
        sheet.column_dimensions[get_column_letter(i + 1)].width = min(longest + 2, 45)
    sheet.freeze_panes = f"A{len(head) + 1}"
    if table:
        sheet.auto_filter.ref = f"A{len(head)}:{get_column_letter(len(head[0]))}{len(head) + len(table)}"
    data = BytesIO()
    book.save(data)
    return data.getvalue()
