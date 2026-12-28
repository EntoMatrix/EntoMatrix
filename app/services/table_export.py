"""The table export (docs/export.md): specimens, one row each, with the columns the user chose.

Not the TaxonWorks export (`dwc_export`), which serves its importer and changes values for it.
The values are those of `record_values`; here are the fields worked
out from them, who is left out, and the two kinds of file.
"""
from __future__ import annotations

import csv
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from io import BytesIO, StringIO

from sqlalchemy import or_
from sqlalchemy.orm import Session, joinedload, selectinload

from app.config import get_config
from app.models import (
    Annotation, AnnotationTerm, BiologicalAssociation, CollectingEvent, CollectionObject, ExternalIdentifier,
    FieldOccurrence, Taxon,
)
from app.models.life_stage import LifeStageRecord
from app.services import biological, loans, record_values, permits, taxa
from app.services.record_values import UNNAMED
from app.services.type_status import told_taxon_ids

SEPARATOR = " | "
ATTRIBUTE = "attribute:"                      # field "attribute:7" is the data attribute 7
CONFIDENTIAL = "confidential"                 # the extra last column

# Field names by the cards of the forms, in the order they are offered.
GROUPS: dict[str, tuple[str, ...]] = {
    "Collection object": (
        "catalogNumber", "otherCatalogNumbers", "institutionCode", "collectionCode", "collectionName",
        "occurrenceID", "basisOfRecord", "individualCount", "lifeStage", "lifeStageHistory", "preparations", "disposition",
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
MEDIA_FIELD = "associatedMedia"               # only while media are exported: the names their files get
# Not Darwin Core (checked against TDWG's term_versions.csv, 2026-12-27); neither are the attributes.
OWN = {"collectionName", "lifeStageHistory", "administrativeRegion", "externalLinks", "tags"}
# How `record_values` calls them.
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
    """The data attributes a specimen or an event can have, or has although it is no longer offered
    in the forms; each a field of its own."""
    used = {i for (i,) in session.query(Annotation.term_id).filter(or_(
        Annotation.collection_object_id.is_not(None), Annotation.collecting_event_id.is_not(None))).distinct()}
    return [Column(f"{ATTRIBUTE}{t.id}", name=t.name)
            for t in session.query(AnnotationTerm).filter(AnnotationTerm.kind == "data_attribute")
            .order_by(AnnotationTerm.name) if t.allow_specimen or t.allow_event or t.id in used]


def still_there(session: Session, columns: list[Column]) -> tuple[list[Column], list[str]]:
    """(the columns that still exist, the titles of the others). A data attribute counts only if id
    AND name are the same: SQLite may give the id of a deleted one to the next."""
    names = {f"{ATTRIBUTE}{t.id}": t.name for t in session.query(AnnotationTerm).filter(
        AnnotationTerm.kind == "data_attribute")}
    there, gone = [], []
    for c in columns:
        fits = names.get(c.field) == c.name if c.field.startswith(ATTRIBUTE) else c.field in (*FIELDS, MEDIA_FIELD)
        there.append(c) if fits else gone.append(c.title)
    return there, gone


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
    hidden: list[object] = field(default_factory=list)       # left out: confidential
    unasked: list[object] = field(default_factory=list)      # left out: a collector was not asked
    unnamed: frozenset[int] = frozenset()      # taxa that must not be named
    hide_hosts: bool = False                   # nor hosts whose field observation is confidential
    named_unasked: int = 0                     # in it with a collector's name who has not agreed to be named
    to_check: int = 0                          # of a permit or project: collection objects still to check
    not_taken: int = 0                         # … and its field occurrences, when these are switched off
    still_named: Counter = field(default_factory=Counter)      # term → records whose text there names a collector taken out

    @property
    def left_out(self) -> int:
        return len(self.hidden)

    @property
    def no_consent(self) -> int:
        return len(self.unasked)

    @property
    def confidential(self) -> int:
        return sum(bool(reasons) for _, reasons, _ in self.records)

    @property
    def nameless(self) -> int:
        return sum(blank for _, _, blank in self.records)


LEFT_OUT, NAME_REMOVED, NAMED = "left_out", "name_removed", "named"


# REVIEW 0.2.1: PRIVACY. The choice is made for each export and begins as in Settings. Can a confidential
# record, taxon, host or collector get into a file by any way that was not chosen: hosts, synonyms, taxa below
# a confidential one, file names, a permit or loan as the source? "Without the name" empties recordedBy only;
# identifiedBy is never withheld, on purpose.
@dataclass(frozen=True)
class Privacy:
    """What one export may hold; the user chooses it for each (docs/export.md "Privacy"). As it stands
    here: nothing confidential, and nobody named who has not agreed."""
    records: bool = False               # confidential collection objects, field occurrences, events
    taxa: bool = False                  # confidential taxa
    collectors: str = LEFT_OUT          # records of a confidential collector: LEFT_OUT | NAME_REMOVED | NAMED
    unasked: str = NAME_REMOVED         # of one who has not agreed to be named: the same three

    @classmethod
    def from_settings(cls) -> Privacy:
        """What an export begins with."""
        cfg = get_config()
        return cls(collectors=NAME_REMOVED if cfg.export_confidential_collector == "name_removed" else LEFT_OUT,
                   unasked=NAME_REMOVED if (cfg.tw_export_nonconsent or "name_removed") == "name_removed" else LEFT_OUT)

    def judge(self, own: list[str], taxon: list[str]) -> tuple[bool, tuple[str, ...], bool]:
        """(is it left out, the reasons that stay confidential in the file, is recordedBy emptied),
        for the reasons of `confidential_reasons`."""
        blank = "collector" in own and self.collectors == NAME_REMOVED
        if blank:
            own = [r for r in own if r != "collector"]
        out = (bool(taxon) and not self.taxa) or any(
            self.collectors == LEFT_OUT if r == "collector" else not self.records for r in own)
        return out, (*own, *taxon), blank


EVERYTHING = Privacy(records=True, taxa=True, collectors=NAMED, unasked=NAMED)


def confidential_reasons(record, hidden: dict[int, str]) -> tuple[list[str], list[str]]:
    """(because of the specimen, event or collector; because of the taxon). The rules 1 to 3b of
    `dwc_export.export_decision`."""
    event, own = record.collecting_event, []
    if record.confidential:
        own.append("collection object" if isinstance(record, CollectionObject) else "field occurrence")
    if event is not None and event.confidential:
        own.append("collecting event")
    if event is not None and any(p.confidential for p in event.collectors):
        own.append("collector")
    return own, ["taxon"] if told_taxon_ids(record.determinations) & hidden.keys() else []


def unasked_collector(record) -> bool:
    """A collector who is not confidential, but has not agreed to be named either."""
    event = record.collecting_event
    return event is not None and any(not p.confidential and not p.consent_approved for p in event.collectors)


def judge_beside(record, hidden: dict[int, str], privacy: Privacy) -> tuple[bool, tuple[str, ...], bool]:
    """Like `Privacy.judge`, with the consent, for a record whose pictures go along with another one: a host, or the other
    collection object of an association."""
    out, reasons, blank = privacy.judge(*confidential_reasons(record, hidden))
    if unasked_collector(record):
        out, blank = out or privacy.unasked == LEFT_OUT, blank or privacy.unasked == NAME_REMOVED
    return out, tuple("associated field occurrence" if r == "field occurrence" else r for r in reasons), blank


def privacy_steps(session: Session) -> dict[str, int]:
    """For the overview in Settings: every collection object once, at the step that decides about it
    (`confidential_reasons`, consent, `_named_besides`); "full" is the rest."""
    hidden, privacy = taxa.confidential_taxa(session), Privacy.from_settings()
    out = dict.fromkeys(("collection object", "collecting event", "collector", "taxon", "unasked", "besides", "full"), 0)
    for record in _load(session, CollectionObject, None):
        own, taxon = confidential_reasons(record, hidden)
        if own == ["collector"] and privacy.collectors == NAME_REMOVED and (
                taxon or (privacy.unasked == LEFT_OUT and unasked_collector(record))):
            own = []                                    # a later step keeps it out all the same
        first = next(iter(own + taxon), None) or ("unasked" if unasked_collector(record) else None)
        out[first or ("besides" if any(_named_besides(session, record, hidden)) else "full")] += 1
    return out


def _named_besides(session: Session, record, hidden: dict[int, str]) -> tuple[bool, bool]:
    """Whether an earlier identification or a host names a confidential taxon; whether a host's
    field observation is confidential."""
    hosts = record.subject_associations if isinstance(record, CollectionObject) else []
    taxon = any(d.taxon_id in hidden for d in record.determinations) or (bool(hidden) and any(
        host is not None and host.id in hidden for host, _ in (biological.host_taxon(session, a) for a in hosts)))
    return taxon, any(record_values.host_is_confidential(a) for a in hosts)


def _load(session: Session, model, ids):
    """The records with what `select` reads of them, in few queries. ``ids`` None: all."""
    event = selectinload(model.collecting_event)
    query = session.query(model).order_by(model.id).options(
        selectinload(model.determinations), event.joinedload(CollectingEvent.recorded_by_person),
        event.selectinload(CollectingEvent.further_collectors))
    if model is CollectionObject:
        query = query.options(selectinload(CollectionObject.catalog_numbers), selectinload(CollectionObject.subject_associations)
                              .joinedload(BiologicalAssociation.object_field_occurrence)
                              .selectinload(FieldOccurrence.determinations))
    if ids is None:
        return query.all()
    ids = sorted(set(ids))
    return [r for i in range(0, len(ids), 500) for r in query.filter(model.id.in_(ids[i:i + 500]))]


def not_included(n: int, seen: int) -> list[str]:
    """What belongs, or may belong, to the chosen permit or project and is not in the export, in words:
    collection objects still to check, field occurrences."""
    return ([f"{n:,} still to check, not included."] if n else []) + (
        [f"{seen:,} field occurrence{'' if seen == 1 else 's'} not included."] if seen else [])


def sources(session: Session) -> dict[str, str]:
    """The permits, projects and loans whose records can be exported: key → name, for a choice field."""
    names = {f"permit:{i}": name for i, name in permits.option_names(session).items()}
    return names | {f"loan:{i}": f"Loan: {name}" for i, name in loans.option_names(loans.views(session)).items()}


def source_ids(session: Session, source: str) -> tuple[list[int], list[int], list[int]]:
    """(collection objects, field occurrences, objects still to check) of one of `sources`, as they are now."""
    kind, _, key = source.partition(":")
    return {"permit": permits, "loan": loans}[kind].record_ids(session, int(key))


# REVIEW 0.2.1: Whatever is left out must be counted and told. Compare the numbers on the page with what is
# written.
def select(session: Session, co_ids=None, *, observation_ids=(), source: str | None = None,
           privacy: Privacy | None = None) -> Selection:
    """``co_ids`` None: every specimen. ``observation_ids`` None: every field observation.
    ``source``: only those of a permit, project or loan (`source_ids`). ``privacy`` None: as in Settings."""
    privacy = privacy or Privacy.from_settings()
    to_check = not_taken = 0
    if source is not None:
        co_ids, seen, unsure = source_ids(session, source)
        to_check = len(unsure)
        not_taken = 0 if observation_ids is None else len(seen)
        observation_ids = seen if observation_ids is None else ()
    hidden = taxa.confidential_taxa(session)
    out = Selection(unnamed=frozenset() if privacy.taxa else frozenset(hidden),
                    hide_hosts=not privacy.records, to_check=to_check, not_taken=not_taken)
    records: list = []
    for model, ids in ((CollectionObject, co_ids), (FieldOccurrence, observation_ids)):
        records += _load(session, model, ids)
    for record in records:
        own, taxon = confidential_reasons(record, hidden)
        if privacy.judge(own, taxon)[0]:
            out.hidden.append(record)
            continue
        if privacy.records or privacy.taxa:       # then the file may name what it hides otherwise
            named, host = _named_besides(session, record, hidden)
            if named and privacy.taxa and not taxon:
                taxon = ["taxon"]
            if host and privacy.records:
                own.append("associated field occurrence")
        _, reasons, blank = privacy.judge(own, taxon)
        if unasked_collector(record):
            if privacy.unasked == LEFT_OUT:
                out.unasked.append(record)
                continue
            blank = blank or privacy.unasked == NAME_REMOVED
            out.named_unasked += not blank
        out.records.append((record, reasons, blank))
    if out.nameless:
        texts: dict = defaultdict(list)                # read once for all, and only if it is needed
        for a in session.query(Annotation).options(joinedload(Annotation.term)):
            own_text = ("tags", a.term.name) if a.term_kind == "tag" else (f"{ATTRIBUTE}{a.term_id}", a.value)
            for on in (("co", a.collection_object_id), ("ev", a.collecting_event_id)):
                texts[on].append(own_text)
        for record, _, blank in out.records:
            if blank:
                own = texts.get(("co", record.id), []) if isinstance(record, CollectionObject) else []
                out.still_named.update(record_values.still_named(record, own + texts.get(("ev", record.collecting_event_id), [])))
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
            d.verbatim_identification or taxa.format_scientific_name(d.taxon), d.identification_qualifier)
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
    rank, order = (taxon.taxon_rank or "").lower(), taxa.TAXON_RANKS
    below = rank in order[order.index("genus"):]
    is_name = rank in order[order.index("species"):]           # not "Taraxacum sect. Ruderalia"
    subgenus = by_rank["subgenus"].scientific_name.split("subg. ")[-1] if "subgenus" in by_rank else None
    if infra and infra.endswith("."):          # "Quercus robur var. pilosa"
        infra = (taxon.scientific_name or "").split()[-1]
    return {
        "higherClassification": SEPARATOR.join(t.scientific_name for t in reversed(chain[1:])) or None,
        **{rank: by_rank[rank].scientific_name if rank in by_rank else None for rank in _SINGLE_RANKS},
        "subgenus": taxa.element_from_name(subgenus, "subgenus") if subgenus else None,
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
            row = record_values.record_row(self.session, record, self.index, self.selection.unnamed,
                                           self.selection.hide_hosts)
        else:
            row = record_values.field_occurrence_row(record, self.index)
            row["occurrenceID"] = record.occurrence_id          # it has no catalog number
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


def media_keys(record) -> tuple[tuple[str, int], ...]:
    """Under what the files of a record stand (`media_export.Plan.by_record`): its own and those of its event."""
    own = ("collection_object" if isinstance(record, CollectionObject) else "field_occurrence", record.id)
    return (own, ("collecting_event", record.collecting_event_id))


def media_names(files: dict, keys) -> str | None:
    """The value of `MEDIA_FIELD`."""
    return SEPARATOR.join(dict.fromkeys(name for key in keys for name in files.get(key, ()))) or None


def rows(session: Session, selection: Selection, columns: list[Column], files: dict | None = None) -> list[list]:
    """One row per record; with a last value telling why it is confidential, if any of them is.
    ``files``: the names of the exported files (`media_export.Plan.by_record`)."""
    if files is None and any(c.field == MEDIA_FIELD for c in columns):
        raise ValueError(f"{MEDIA_FIELD} is only there with an export of media.")
    values, mark = _Values(session, selection), bool(selection.confidential)
    out = []
    for record, reasons, blank_name in selection.records:
        row = values.of(record, blank_name)
        if files is not None:
            row[MEDIA_FIELD] = media_names(files, media_keys(record))
        out.append([row.get(c.field) for c in columns] + ([", ".join(reasons) or None] if mark else []))
    return out


def head_rows(columns: list[Column], header: str, *, mark: bool) -> list[list[str]]:
    extra = [CONFIDENTIAL] if mark else []
    if header == "both":
        return [[c.title for c in columns] + extra, [c.alias.strip() for c in columns] + ([""] if mark else [])]
    return [[heading(c, header) for c in columns] + extra]


# ── the file ─────────────────────────────────────────────────────────────────

def build(session: Session, selection: Selection, columns: list[Column], header: str, kind: str, *,
          files: dict | None = None, media: list[list] | None = None) -> bytes:
    """The file: "xlsx" or "csv". ``files``: see `rows`. ``media``: the rows of a second sheet, the first its header."""
    if reason := problem(columns, header):
        raise ValueError(reason)
    if header not in HEADERS or kind not in ("xlsx", "csv"):
        raise ValueError(f"No such header or file: {header}, {kind}")
    head = head_rows(columns, header, mark=bool(selection.confidential))
    table = rows(session, selection, columns, files)
    if kind == "csv":
        return csv_bytes([*head, *table])
    from openpyxl import Workbook
    book = Workbook()
    _fill(book.active, "Table", head, table)
    if media is not None:
        _fill(book.create_sheet(), "Media", media[:1], media[1:])
    data = BytesIO()
    book.save(data)
    return data.getvalue()


def csv_bytes(rows: list[list]) -> bytes:
    out = StringIO(newline="")
    csv.writer(out).writerows(rows)
    return out.getvalue().encode("utf-8-sig")


EXCEL_CELL = 32_767             # characters; openpyxl cuts what is longer and says nothing (cell.py, `check_string`)


def _fill(sheet, title: str, head: list[list], table: list[list]) -> None:
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter
    sheet.title = title
    for row in table:
        for name, value in zip(head[-1], row):
            if isinstance(value, str) and len(value) > EXCEL_CELL:
                raise ValueError(f"A value in “{name}” is too long for Excel. Choose CSV instead.")
    for row in [*head, *table]:
        record_values.append_row(sheet, row)
    for i in range(len(head[0])):
        for r in range(1, len(head) + 1):
            sheet.cell(r, i + 1).font = Font(bold=True)
        longest = max(len(str(r[i])) for r in [*head, *table[:200]] if r[i] is not None)
        sheet.column_dimensions[get_column_letter(i + 1)].width = min(longest + 2, 45)
    sheet.freeze_panes = f"A{len(head) + 1}"
    if table:
        sheet.auto_filter.ref = f"A{len(head)}:{get_column_letter(len(head[0]))}{len(head) + len(table)}"
