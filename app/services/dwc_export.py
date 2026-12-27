"""Darwin Core export — eligibility policy and the occurrence projection (#149).

Two things live here, and the split matters:

* **`export_decision()`** — *may* this specimen leave the building, and with which fields
  blanked. Pure policy, on two independent grounds: **privacy** (the three `confidential`
  flags and person consent) and **certainty of the determination** (a qualifier expresses
  doubt; below species is not a determination worth publishing).
* **the occurrence projection** — *what* a specimen looks like as a DwC row.

Both the TaxonWorks sync comparison and the emitted CSV read the same two functions, so a
record the comparison calls "withheld" can never be the record the CSV writes, and a field
the CSV emits can never be a field the comparison forgot to diff.

Withholding is deliberately **loud in the report and silent in the file**: an ineligible
specimen is listed, with its reason, in the sync tab — it simply never reaches the CSV. A
blanked name is written as *no value at all*, never a placeholder (see AppConfig for why).
"""
from __future__ import annotations

import csv
import re
import io
from collections.abc import Iterable
from dataclasses import dataclass, field, replace

from sqlalchemy.orm import Session, object_session

from app.config import get_config
from app.models import CollectingEvent, CollectionObject, Person
from app.services import annotation_export, taxa
from app.services import taxonworks as tw_svc
from app.services.type_status import SEPARATOR as TYPE_SEPARATOR, named_taxa, type_status_text


# ── Eligibility ──────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class ExportDecision:
    """Whether a specimen may be exported, and what must be withheld from its row.

    `reasons` is populated only when `eligible` is False; `blank_fields` only when the
    record IS exported but a field must be emitted empty. The two are never both set —
    a record that is not exported has no fields to blank.
    """
    eligible: bool
    reasons: tuple[str, ...] = ()
    blank_fields: tuple[str, ...] = ()
    # Why each blanked field was blanked, for the report ("recordedBy: has not consented").
    blank_notes: tuple[str, ...] = ()
    # The subset of `reasons` that is privacy-driven (a confidential flag or a
    # non-consenting collector), as opposed to curatorial (the determination is not
    # certain enough to publish). Both withhold the record identically — the split
    # exists because finding such a record ALREADY on TaxonWorks means two very
    # different things: a privacy breach to correct now, or a record to tidy up.
    privacy_reasons: tuple[str, ...] = ()
    # The recordedBy person's export handling, one of "" / "confidential" / "blocked" /
    # "redacted" — the three sub-cases of rules 3–4 below, broken out as their own field
    # (rather than left for a caller to re-derive by string-matching `reasons`/
    # `blank_notes`) for #170's badge in `record_summary.py`: a specimen row needs to
    # show a distinct icon+colour per state, not just "withheld: yes/no".
    recorded_by_state: str = ""
    # The identification-doubt subset of `reasons` (rule 5) — split out the same way and
    # for the same reason: #170's badge names WHY the determination itself isn't
    # publishable (qualified / below species / no current ID), which privacy_reasons
    # cannot answer.
    determination_reasons: tuple[str, ...] = ()
    # The third ground (rule 6): the specimen has no catalog number. Neither privacy nor
    # doubt about the name — the record simply has no identity to publish under.
    identity_reasons: tuple[str, ...] = ()
    # Confidential collectors whose record goes out without their name: `take_out_names`.
    hidden_people: tuple[str, ...] = ()
    # The flagged name that withholds it (rule 3b), for the padlock's tooltip.
    confidential_taxon: str = ""

    @property
    def withheld(self) -> bool:
        return not self.eligible

    @property
    def withheld_for_privacy(self) -> bool:
        return bool(self.privacy_reasons)


# These can always tell who the collector was: the label by "leg. …", a link by its page.
_TELLS_THE_COLLECTOR = ("recordedBy", "verbatimLabel", "externalLinks")
# Where a family name is mostly somebody or something else ("Müller, 1821", the village of Berg):
# there only the full name counts. Everywhere else a single word of the name is enough.
_NAMES_OF_OTHERS = frozenset("""scientificName scientificNameAuthorship genericName specificEpithet
    infraspecificEpithet acceptedNameUsage higherClassification kingdom phylum class order superfamily family
    subfamily tribe genus subgenus typeStatus verbatimIdentification previousIdentifications associatedTaxa
    higherGeography continent country stateProvince administrativeRegion county municipality island locality
    verbatimLocality""".split())
_NO_NAME = frozenset("jr sen jun von van der den de del di da la le du dr prof and und".split())


def _name_words(name: str) -> set[str]:
    """The words of a person's name that can tell the person; no initials, titles or "(Wien)"."""
    words = re.findall(r"[^\W\d_]{2,}(?!\w*\.)", re.sub(r"\(.*?\)", " ", name))
    return {w for w in words if w.casefold() not in _NO_NAME}


def names_to_hide(event: CollectingEvent | None) -> tuple[str, ...]:
    """All names of the event's confidential collectors, if Settings export their records without the name."""
    if get_config().export_confidential_collector != "name_removed":
        return ()
    return tuple(n for p in _recorded_by(event) if p.confidential for n in (p.full_name, p.abbreviated_name) if n)


def take_out_names(row: dict, names) -> dict:
    """``row`` without what tells a confidential collector (`names_to_hide`): each value that names
    one is emptied as a whole; of a tag column of TaxonWorks, the heading is the value. Initials
    alone are not found, which Settings says."""
    if not names:
        return row

    def pattern(texts):                     # the end of a word, but "Müller_2021" and "Müller12" name Müller
        return re.compile("|".join(rf"(?<![^\W\d_]){re.escape(x)}(?![^\W\d_])" for x in texts) or r"(?!)", re.I)
    full, words = pattern(names), pattern(set().union(*map(_name_words, names)))

    def tells(key: str, value) -> bool:
        text = f"{key} {value}" if key.startswith("TW:") else str(value or "")
        return bool(full.search(text) or (key not in _NAMES_OF_OTHERS and words.search(text)))
    return {key: "" if value and (key in _TELLS_THE_COLLECTOR or tells(key, value)) else value
            for key, value in row.items()}


def _recorded_by(event: CollectingEvent | None) -> list[Person]:
    return event.collectors if event is not None else []


# Ranks at or below species. Derived by indexing into `taxa.TAXON_RANKS` — the one
# high→low ordering — rather than listing them, so ICN's infraspecific tiers (variety,
# form, …) are covered and a rank added later cannot be forgotten here.
_SPECIES_RANK_INDEX = taxa.TAXON_RANKS.index("species")

# "Not supplied" for `_determination_reasons`/`export_decision`'s `determination` param
# — distinct from `None`, which is the legitimate "genuinely undetermined" value.
_UNSET = object()


def _determination_reasons(co: CollectionObject, *, determination=_UNSET) -> list[str]:
    """Why this specimen's *current* identification is not publishable — empty if it is.

    `determination`: the current `TaxonDetermination` (or `None` for genuinely
    undetermined), when the caller already holds it (code review fix — `explore.py`'s
    `query_specimens` already outer-joins it into `td`; without this, every row's
    `export_decision` call re-derived it via `_current_determination`, a lazy load of
    `co.determinations` per specimen — a real N+1 reproduced live: 20 specimens cost 21
    extra queries). `None` is a legitimate value here (undetermined), so the "not
    supplied at all" default is a distinct sentinel — a plain `None` default could not
    tell "caller says undetermined" from "caller didn't say", and would silently fall
    back to the lazy lookup for every undetermined specimen, the one case that most
    needed the fix.

    Two curatorial rules (decided 2026-07-26, #149), both about how sure the
    determination is. The mirror is a published statement of what this collection holds,
    and TaxonWorks' importer is CREATE-ONLY: a record published too early cannot be
    corrected or deleted through the API, while a record withheld today exports fine
    tomorrow. So doubt withholds.

    1. **A qualifier expresses doubt**, and every value in the closed set says so —
       `cf.` `aff.` `nr.` `agg.` `gr.` `?` `sp.` `spp.` `indet.` (app/vocab.py). None of
       them is a definite identification.

       TaxonWorks would not preserve the distinction anyway, which is worth recording
       because it looks like it should: its importer appends `identificationQualifier`
       to the OTU's *name* (`otu_names` → `otu_attributes[:name]`, TW @ 897f385
       `dataset_record/darwin_core/occurrence.rb:1573-1576`), so `cf.` arrives as an OTU
       literally named "cf." hanging on the protonym — verified on our own sandbox
       upload, OTU 1707966, `name: "cf."` on *Dodecastichus geniculatus*. And its
       `dwc_occurrences` projection never emits the term back at all: there is no
       `identificationQualifier` entry in `CollectionObject::DwcExtensions::
       DWC_OCCURRENCE_MAP` and no `dwc_identification_qualifier` method in
       `Shared::Dwc::TaxonDeterminationExtensions`, though the column does exist in
       `db/schema.rb`. So the doubt cannot survive the round trip in either direction.

    2. **Below species is not a determination worth publishing** — a specimen sitting at
       genus or tribe is work in progress. A rank the model does not know is treated the
       same way: unpublishable, never assumed to be fine (§2 — a silent wrong value is
       worse than a loud refusal).
    """
    det = determination if determination is not _UNSET else _current_determination(co)
    if det is None:
        return ["no current identification"]

    reasons: list[str] = []
    qualifier = (det.identification_qualifier or "").strip()
    if qualifier:
        reasons.append(
            f"identification is qualified ‘{qualifier}’ — expresses doubt"
        )

    tx = det.taxon
    rank = (tx.taxon_rank or "").strip() if tx is not None else ""
    name = (tx.scientific_name or "").strip() if tx is not None else ""
    named = f" ({name})" if name else ""
    if rank not in taxa.TAXON_RANKS:
        # Not "too high" — *unplaceable*. Saying "not to species" would claim we had
        # compared it to species, which we cannot do for a rank the ordering lacks.
        reasons.append(
            f"rank ‘{rank}’ is not one this catalogue knows{named} — cannot confirm "
            f"a species-level identification"
            if rank else f"the identification has no rank{named}"
        )
    elif taxa.TAXON_RANKS.index(rank) < _SPECIES_RANK_INDEX:
        reasons.append(f"identified only to {rank}{named} — not to species")
    return reasons


def export_decision(
    co: CollectionObject,
    *,
    event: CollectingEvent | None = None,
    determination=_UNSET,
    confidential_taxa: dict[int, str] | None = None,
    typed=None,
) -> ExportDecision:
    """Decide whether `co` may be exported to TaxonWorks, and what must be blanked.

    `event` defaults to the specimen's own collecting event; pass it explicitly only to
    avoid a lazy load when the caller already holds it. `determination` is the same idea
    for the current `TaxonDetermination` (or `None` for genuinely undetermined) — see
    `_determination_reasons` for why its default is a sentinel, not `None`.

    The rules, in the order the issue states them (#149 Step 1.2 / Step 3.2):

    1. the specimen is flagged confidential           → withheld
    2. its collecting event is flagged confidential    → withheld (the event withholds
       *all* of its specimens — you cannot keep the occurrence but blank the locality,
       that breaks the record)
    3. the event's recordedBy person is confidential   → withheld, or everything that tells
       the name taken out (`AppConfig.export_confidential_collector`; `take_out_names`)
    3b. the current identification is a confidential
       taxon: flagged itself, below a flagged one, or
       a synonym of either (`taxa.confidential_taxa`)  → withheld. Earlier identifications
       do not count: a corrected mistake must not hide a specimen for good. Except one the
       record still names: "Holotype of <name>" (`type_status.named_taxa`).
    4. the recordedBy person is neither confidential
       nor consent_approved                           → recordedBy blanked, or withheld
       (`AppConfig.tw_export_nonconsent`)
    5. the current identification carries a qualifier,
       is below species rank, or is absent            → withheld (`_determination_reasons`)

    Rule 5 is curatorial, not privacy — see `ExportDecision.privacy_reasons` for why the
    two are told apart. It has no setting: doubt is not exported.

    Rule 4 covers the genuinely undecided case: nobody asked the person yet.

    The two rules cannot overlap: `confidential` and `consent_approved` are mutually
    exclusive at the DB level, so a confidential person also reads as "not consented" —
    rule 4 therefore tests `not person.confidential` and rule 3 owns that case alone.

    `identifiedBy` never withholds a record, and is blanked only if it names a confidential
    collector of the same record (rule 3).

    `confidential_taxa`: `taxa.confidential_taxa`'s answer, for a caller that decides about many
    specimens. Without it it is read here, so no caller can forget the rule. `typed`: the
    specimen's identifications with a type status, if the caller has them (saves a lazy load).
    """
    cfg = get_config()
    event = event if event is not None else co.collecting_event

    reasons: list[str] = []
    blank_fields: list[str] = []
    blank_notes: list[str] = []
    recorded_by_state = ""

    if co.confidential:
        reasons.append("collection object is flagged confidential")
    if event is not None and event.confidential:
        reasons.append("collecting event is flagged confidential")

    # Several collectors: the strictest one decides for the record.
    people = _recorded_by(event)
    confidential = [p.full_name for p in people if p.confidential]
    unasked = [p.full_name for p in people if not p.confidential and not p.consent_approved]
    hidden_people: tuple[str, ...] = ()
    if confidential and cfg.export_confidential_collector != "name_removed":
        reasons.extend(f"recordedBy {name} is confidential" for name in confidential)
        recorded_by_state = "confidential"
    elif unasked and (cfg.tw_export_nonconsent or "name_removed") != "name_removed":
        reasons.extend(f"recordedBy {name} has not consented" for name in unasked)
        recorded_by_state = "blocked"
    elif confidential or unasked:                # "name_removed"
        # The whole field, not just this name: "A" alone would state that A collected it
        # without anybody else.
        blank_fields.append("recordedBy")
        blank_notes.extend(f"recordedBy: {name} is confidential" for name in confidential)
        blank_notes.extend(f"recordedBy: {name} has not consented" for name in unasked)
        hidden_people = names_to_hide(event)
        recorded_by_state = "redacted"

    det = determination if determination is not _UNSET else _current_determination(co)
    confidential_taxon = ""
    if det is not None:
        if confidential_taxa is None:
            session = object_session(co)
            if session is None:                 # never decide "public" without looking
                raise ValueError("the collection object belongs to no database session")
            confidential_taxa = taxa.confidential_taxa(session)
        confidential_taxon = confidential_taxa.get(det.taxon_id, "")
        if confidential_taxon:
            reasons.append(f"taxon {confidential_taxon} is flagged confidential")
        elif confidential_taxa:
            confidential_taxon = next((confidential_taxa[t.id] for t in named_taxa(
                co.determinations if typed is None else typed, det) if t.id in confidential_taxa), "")
            if confidential_taxon:
                reasons.append(f"it is a type in taxon {confidential_taxon}, which is flagged confidential")

    # Everything above is privacy; everything below is curatorial. Captured before the
    # determination rules run so the two can be told apart in the report.
    privacy_reasons = tuple(reasons)
    determination_reasons = tuple(
        _determination_reasons(co, determination=det))
    reasons.extend(determination_reasons)

    # 6. No catalog number (possible only in a foreign collection, migration 0072).
    # TaxonWorks itself would take the row — its importer creates the CatalogNumber
    # identifier only `if attributes.dig(:catalog_number, :identifier)`
    # (dataset_record/darwin_core/occurrence.rb:344 @ 897f385) — which is exactly the
    # problem: its "Is already in use" duplicate guard (:366) sits inside that branch,
    # and our own compare recognises "already on TaxonWorks" by catalog number alone.
    # A numberless specimen would therefore look not-yet-uploaded forever and be
    # created again by every export, in a CREATE-ONLY importer. No setting, like the
    # other absolute rules: give the specimen a number and it exports.
    identity_reasons: tuple[str, ...] = ()
    if not (co.catalog_number or "").strip():
        identity_reasons = (
            "no catalog number — it could not be recognised on TaxonWorks again, so "
            "every export would create it a second time",)
        reasons.extend(identity_reasons)

    if reasons:
        # A withheld record has no fields to blank — drop them so the report cannot show
        # a redaction for a row that is never written.
        return ExportDecision(eligible=False, reasons=tuple(reasons),
                              privacy_reasons=privacy_reasons,
                              recorded_by_state=recorded_by_state,
                              determination_reasons=determination_reasons,
                              identity_reasons=identity_reasons,
                              confidential_taxon=confidential_taxon)
    return ExportDecision(
        eligible=True,
        blank_fields=tuple(blank_fields),
        blank_notes=tuple(blank_notes),
        hidden_people=hidden_people,
        recorded_by_state=recorded_by_state,
        determination_reasons=determination_reasons,
    )


# ── Occurrence projection (#149 Step 3) ─────────────────────────────────────────
#
# Column set verified against SpeciesFileGroup/taxonworks @ 897f385,
# app/models/dataset_record/darwin_core/occurrence.rb. We emit only columns TW's
# importer actually maps — a `[Not mapped]` column is silently dropped on import, so
# emitting it would make the file *look* like it carried data it did not. Confirmed
# `[Not mapped]` and therefore NEVER emitted: lifeStage (:912), disposition (:940),
# otherCatalogNumbers (:950), associatedTaxa (:743), municipality (:1097),
# locality (:1099), occurrenceStatus, verbatimIdentification (absent entirely).

# Header order = the column order TW's importer expects; also the file's write order.
DWC_COLUMNS: tuple[str, ...] = (
    "occurrenceID",
    "catalogNumber",
    "institutionCode",
    "collectionCode",
    "basisOfRecord",
    "individualCount",
    "sex",
    "preparations",
    "typeStatus",
    "occurrenceRemarks",
    "recordedBy",
    "eventDate",
    "verbatimEventDate",
    "country",
    "stateProvince",
    "county",
    "verbatimLocality",
    "decimalLatitude",
    "decimalLongitude",
    "geodeticDatum",
    "coordinateUncertaintyInMeters",
    "minimumElevationInMeters",
    "maximumElevationInMeters",
    "verbatimElevation",
    "habitat",
    "samplingProtocol",
    "eventRemarks",
    "fieldNumber",
    "scientificName",
    "scientificNameAuthorship",
    "taxonRank",
    "nomenclaturalCode",
    "identificationQualifier",
    "identifiedBy",
    "dateIdentified",
)

# import_dataset/darwin_core/occurrences.rb:8-11 — a dataset with no occurrenceID/
# scientificName/basisOfRecord column fails validation outright, so these three are
# always written (even empty) rather than only-when-present like the rest.
_REQUIRED_HEADER_COLUMNS = ("occurrenceID", "scientificName", "basisOfRecord")
assert set(_REQUIRED_HEADER_COLUMNS) <= set(DWC_COLUMNS)


@dataclass(frozen=True)
class RowProblem:
    """A specimen that is eligible for export but whose row TW would reject.

    Never written to the file — TW's DwC importer is CREATE-ONLY, so a bad row that
    half-imports cannot be corrected via the API afterwards. `message` says both what
    is wrong and what to fix, so the report is actionable without opening this file.
    """
    catalog_number: str
    column: str
    message: str


@dataclass(frozen=True)
class ExportResult:
    """The outcome of exporting a batch of specimens.

    `withheld` (policy: `export_decision` says no) and `refused` (eligible, but the
    row would be invalid for TW) are deliberately separate — the former is a privacy
    decision, the latter a data-quality one, and they are fixed in different places
    (Controlled Vocabularies / person consent vs. Records).
    """
    tsv: str
    written: tuple[str, ...]
    withheld: tuple[tuple[str, tuple[str, ...]], ...]
    redacted: tuple[tuple[str, tuple[str, ...]], ...]
    refused: tuple[RowProblem, ...]
    preparations_used: tuple[str, ...]
    row_count: int
    # Annotation columns (spec 2026-10-14 "Export"): the TW:Tag / TW:DataAttribute
    # columns this batch emits, the linked terms that BLOCK it (unconfirmed link — the
    # file is then empty: a linked term means "this should reach TaxonWorks", and a link
    # that cannot be confirmed is a blocker, never a silent omission), and the local-only
    # terms the rows carry (information only, never exported).
    annotation_columns: tuple = ()
    annotation_blocked: tuple[tuple[str, str], ...] = ()
    annotation_local_only: tuple[tuple[str, int], ...] = ()


def _s(value: object) -> str:
    """Stringify a raw column value for the TSV: None -> "", else str().strip()."""
    if value is None:
        return ""
    return str(value).strip()


def _current_determination(co: CollectionObject):
    """The determination with is_current == 1, or None. A specimen may have none
    (never identified) or, transiently, more than the DB partial-unique index
    should allow — the first match is taken, same as the rest of the app."""
    for det in co.determinations:
        if det.is_current == 1:
            return det
    return None


def _format_uncertainty(raw: float | None) -> str:
    """coordinateUncertaintyInMeters as a bare integer string.

    occurrence.rb:1138-1140 requires ``/\\A[+-]?\\d+\\z/`` — a float like "10.0"
    errors the row, so a present value is rounded to the nearest metre. When `raw`
    cannot be coerced (NaN/Infinity — malformed data, not a normal export value) the
    raw string form is returned instead so the row-validation step below can catch
    and refuse it rather than silently writing something TW would reject.
    """
    if raw is None:
        return ""
    try:
        return str(int(round(float(raw))))
    except (ValueError, OverflowError):
        return _s(raw)


def _verbatim_locality(ev: CollectingEvent | None) -> str:
    """TW drops both `locality` and `municipality` (occurrence.rb:1097/1099) but
    keeps `verbatimLocality` verbatim, so any free-text place detail must fold into
    it or it is lost on import.

    1. `ev.verbatim_locality`, if set, wins outright — it is what was on the
       physical label, the ground truth.
    2. Otherwise the non-empty of municipality/locality, joined with ", " — our own
       reading of the place, used only when there is no verbatim string to prefer.

    The two forms are never concatenated together.
    """
    if ev is None:
        return ""
    if ev.verbatim_locality:
        return _s(ev.verbatim_locality)
    parts = [_s(p) for p in (ev.municipality, ev.locality) if p]
    return ", ".join(parts)


def occurrence_row(
    session: Session,
    co: CollectionObject,
    *,
    decision: ExportDecision | None = None,
) -> dict[str, str]:
    """Project one specimen to a DwC occurrence row.

    Returns every key in `DWC_COLUMNS` (missing data -> ""), all values already
    stringified and stripped. Applies `decision.blank_fields` (computing the
    decision itself when not supplied — callers iterating many specimens should
    pass it in, since `export_occurrences` already computed it once per row).
    """
    if decision is None:
        decision = export_decision(co)

    ev = co.collecting_event
    det = _current_determination(co)
    tx = det.taxon if det is not None else None
    repo = co.repository

    row: dict[str, str] = {c: "" for c in DWC_COLUMNS}

    inst_code = _s(repo.institution_code) if repo is not None else ""
    coll_code = _s(repo.collection_code) if repo is not None else ""
    cat_num = _s(co.catalog_number)

    # Deterministic on purpose: re-exporting the same specimen must produce the
    # same occurrenceID, or a re-import would create a second TW record. Left
    # empty when the triplet cannot be formed (repository not fully set up) —
    # and `_validate_row` then refuses the row rather than writing it.
    if inst_code and coll_code:
        row["occurrenceID"] = f"{inst_code}:{coll_code}:{cat_num}"
    row["catalogNumber"] = cat_num
    row["institutionCode"] = inst_code
    row["collectionCode"] = coll_code

    row["basisOfRecord"] = _s(co.basis_of_record)
    # occurrence.rb:883 + :310 — total == '1' is what makes TW create a Specimen
    # rather than a Lot. An empty value would default to 1 anyway; write it
    # explicitly so the file states the count rather than relying on TW's default.
    row["individualCount"] = str(co.individual_count) if co.individual_count else "1"

    # sex/typeStatus live on the determination, not the specimen.
    row["sex"] = _s(det.sex) if det is not None else ""
    row["preparations"] = _s(co.preparation.name) if co.preparation is not None else ""
    # The type of an earlier name: "Holotype of <name>", which attaches it to that name
    # (occurrence.rb:1210 parse_typestatus @ 897f385; an unknown name fails the row). Without the
    # author: TW takes the CURRENT name if its parser is not sure of the text (:1240-1247).
    row["typeStatus"] = _s(type_status_text(co.determinations, det, authorship=False)) \
        if det is not None else ""
    row["occurrenceRemarks"] = _s(co.occurrence_remarks)

    if "recordedBy" in decision.blank_fields:
        row["recordedBy"] = ""
    elif ev is not None:
        # "A | B": DwcAgent splits on "|" (occurrence.rb parse_people @ 897f385).
        row["recordedBy"] = _s(ev.recorded_by)

    if ev is not None:
        row["eventDate"] = _s(ev.event_date)
        row["verbatimEventDate"] = _s(ev.verbatim_event_date)
        row["country"] = _s(ev.country_obj.name) if ev.country_obj is not None else ""
        row["stateProvince"] = (
            _s(ev.state_province_obj.name) if ev.state_province_obj is not None else ""
        )
        row["county"] = _s(ev.county_obj.name) if ev.county_obj is not None else ""
        row["verbatimLocality"] = _verbatim_locality(ev)
        row["decimalLatitude"] = _s(ev.decimal_latitude)
        row["decimalLongitude"] = _s(ev.decimal_longitude)
        row["geodeticDatum"] = _s(ev.geodetic_datum)
        row["coordinateUncertaintyInMeters"] = _format_uncertainty(
            ev.coordinate_uncertainty_in_meters
        )
        row["minimumElevationInMeters"] = _s(ev.minimum_elevation_in_meters)
        row["maximumElevationInMeters"] = _s(ev.maximum_elevation_in_meters)
        row["verbatimElevation"] = _s(ev.verbatim_elevation)
        # habitat/samplingProtocol resolve to TW's verbatim_habitat (:1047) /
        # verbatim_method (:1050) — not a controlled field on TW's side.
        row["habitat"] = _s(ev.habitat_obj.name) if ev.habitat_obj is not None else ""
        row["samplingProtocol"] = (
            _s(ev.sampling_protocol_obj.name) if ev.sampling_protocol_obj is not None else ""
        )
        row["eventRemarks"] = _s(ev.event_remarks)
        row["fieldNumber"] = _s(ev.field_number)

    # scientificName is the name AS DETERMINED, not resolved to the accepted name.
    # `verbatimIdentification` has no TW import path at all (absent from
    # occurrence.rb), so resolving a synonym determination to its accepted name here
    # would delete the determination-as-made from the record with nothing left to
    # preserve it. TW models synonymy itself and matches the protonym, so exporting
    # the synonym name — det.taxon, composed WITH authorship via
    # taxa.compose_full_name — imports correctly even when it is a synonym.
    if tx is not None:
        row["scientificName"] = _s(taxa.compose_full_name(session, tx))
        row["scientificNameAuthorship"] = _s(tx.scientific_name_authorship)
        row["taxonRank"] = _s(tx.taxon_rank)
        # occurrence.rb:1454-1459 accepts only iczn/icn/icnp/icvcn (lowercase).
        row["nomenclaturalCode"] = _s(tx.nomenclatural_code).lower()

    if det is not None:
        row["identificationQualifier"] = _s(det.identification_qualifier)
        # Blanked only by take_out_names below — see export_decision.
        if det.identified_by_person is not None:
            row["identifiedBy"] = _s(det.identified_by_person.full_name)
        row["dateIdentified"] = _s(det.date_identified)

    return take_out_names(row, decision.hidden_people)


def _emptied_notes(keys) -> tuple[str, ...]:
    return tuple(f"{key}: names the confidential collector, not exported" for key in keys)


def _validate_row(row: dict[str, str]) -> list[RowProblem]:
    """Every reason a would-be-eligible row must not reach the file.

    Refuse loudly, never silently rewrite: a value TW will reject is reported and
    the row is dropped, not "fixed" — TW's importer is CREATE-ONLY, so a half-wrong
    row cannot be corrected afterwards via the API. All violations are collected (not
    just the first) so one look at `refused` shows everything that needs fixing.
    """
    cat_num = row["catalogNumber"]
    problems: list[RowProblem] = []

    # 6. Backstop only: `export_decision` already withholds a specimen with no catalog
    # number (rule 6 there), so an eligible row never arrives here without one.
    if not cat_num:
        problems.append(RowProblem(
            catalog_number=cat_num,
            column="catalogNumber",
            message="catalogNumber is empty; a collection object without a catalog number is "
                    "never exported (it could not be matched on TaxonWorks again).",
        ))

    # 1. occurrence.rb:849-850 — only these two values are accepted.
    basis = row["basisOfRecord"]
    if basis and basis.strip().lower() not in {"preservedspecimen", "fossilspecimen"}:
        problems.append(RowProblem(
            catalog_number=cat_num,
            column="basisOfRecord",
            message=f"basisOfRecord '{basis}' is not PreservedSpecimen or "
                    f"FossilSpecimen (TW rejects anything else); change it on the "
                    f"collection object in Records before exporting.",
        ))

    # 2. occurrence.rb:892 — sex must be a single word.
    sex = row["sex"]
    if sex and any(ch.isspace() for ch in sex):
        problems.append(RowProblem(
            catalog_number=cat_num,
            column="sex",
            message=f"sex '{sex}' contains whitespace (TW accepts only a single "
                    f"word); fix it on the determination in Records before exporting.",
        ))

    # 8. occurrence.rb:1212 takes one type per specimen.
    if TYPE_SEPARATOR in row["typeStatus"]:
        problems.append(RowProblem(
            catalog_number=cat_num,
            column="typeStatus",
            message=f"typeStatus '{row['typeStatus']}' names several types; TaxonWorks takes "
                    f"one per collection object on import. Enter this collection object there by hand.",
        ))

    # 3. occurrence.rb:1394-1403 — unlike eventDate, dateIdentified rejects a range.
    date_identified = row["dateIdentified"]
    if "/" in date_identified:
        problems.append(RowProblem(
            catalog_number=cat_num,
            column="dateIdentified",
            message=f"dateIdentified '{date_identified}' is a date interval (TW "
                    f"rejects a '/' range here, unlike eventDate); set a single date "
                    f"on the determination in Records before exporting.",
        ))

    # 4. occurrence.rb:1138-1140 — must be a bare integer. A correctly formatted
    # value is always digits-only (the CHECK constraint forbids negative metres);
    # anything else means _format_uncertainty could not coerce the source value.
    uncertainty = row["coordinateUncertaintyInMeters"]
    if uncertainty and not uncertainty.isdigit():
        problems.append(RowProblem(
            catalog_number=cat_num,
            column="coordinateUncertaintyInMeters",
            message=f"coordinateUncertaintyInMeters '{uncertainty}' is not a whole "
                    f"number of metres (TW requires a bare integer); fix the "
                    f"collecting event in Records before exporting.",
        ))

    # 7. occurrenceID is the deterministic DwC triplet institutionCode:collectionCode:
    # catalogNumber, and it is the only thing stopping a re-export from minting a second
    # TaxonWorks record for one specimen (TW keeps it as
    # Identifier::Local::Import::Dwc). It comes out empty exactly when the repository is
    # missing a code — `dwc:institutionCode` is nullable, so this is reachable, not
    # theoretical. TW also needs the (institutionCode, collectionCode) pair to resolve
    # the Namespace that binds the catalogNumber (occurrence.rb:497-509), so a row
    # without it imports with no catalog number to diff against, and the next export
    # uploads the specimen again.
    if not row["occurrenceID"]:
        missing = " and ".join(
            name for name in ("institutionCode", "collectionCode") if not row[name]
        )
        problems.append(RowProblem(
            catalog_number=cat_num,
            column="occurrenceID",
            message=f"occurrenceID cannot be formed because the collection has no "
                    f"{missing or 'institutionCode/collectionCode'}; set it on the "
                    f"collection in Controlled Vocabularies before exporting. Without "
                    f"it TaxonWorks cannot resolve the catalog-number namespace, and a "
                    f"later export would upload this collection object a second time.",
        ))

    # 5. No current determination (or its taxon) means no name at all.
    if not row["scientificName"]:
        problems.append(RowProblem(
            catalog_number=cat_num,
            column="scientificName",
            message="no current determination; identify it in Records before "
                    "exporting.",
        ))

    return problems


def _write_tsv(rows: list[dict[str, str]],
               headers: tuple[str, ...] = DWC_COLUMNS) -> str:
    """Serialise rows to the complete TSV file content.

    import_dataset/darwin_core.rb:315-317 — TW's default `col_sep` for a flat
    upload is TAB, not comma; a comma CSV parses as one column with Import Settings
    left at their default, so every row looks like it imported but is garbage.
    QUOTE_MINIMAL matches TW's `quote_char='"'` reader, so this round-trips.
    """
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter="\t", quoting=csv.QUOTE_MINIMAL, lineterminator="\n")
    writer.writerow(headers)
    for row in rows:
        writer.writerow([row[c] for c in headers])
    return buf.getvalue()


def export_occurrences(session: Session, cos: Iterable[CollectionObject], *,
                       host: str | None = None) -> ExportResult:
    """Run `export_decision` per specimen, validate the eligible rows, and write
    the TSV. Withheld specimens (policy) never reach validation; refused rows
    (eligible but invalid for TW) never reach the file — both are reported so
    nothing is silently dropped."""
    written: list[str] = []
    withheld: list[tuple[str, tuple[str, ...]]] = []
    redacted: list[tuple[CollectionObject, tuple[str, ...]]] = []
    refused: list[RowProblem] = []
    preparations_used: set[str] = set()
    rows: list[dict[str, str]] = []
    written_cos: list[CollectionObject] = []
    hidden_people: dict[int, tuple[str, ...]] = {}

    hidden = taxa.confidential_taxa(session)        # once, not for every specimen
    for co in cos:
        decision = export_decision(co, confidential_taxa=hidden)
        if not decision.eligible:
            withheld.append((co.catalog_number, decision.reasons))
            continue

        full = occurrence_row(session, co, decision=replace(decision, hidden_people=()))
        row = take_out_names(full, decision.hidden_people)
        emptied = [key for key in row if row[key] != full[key]]
        problems = _validate_row(row)
        if problems:
            refused.extend(problems)
            continue

        if decision.blank_notes:
            redacted.append((co, decision.blank_notes + _emptied_notes(emptied)))
        if row["preparations"]:
            preparations_used.add(row["preparations"])
        rows.append(row)
        written_cos.append(co)
        hidden_people[co.id] = decision.hidden_people
        written.append(row["catalogNumber"])

    plan = annotation_export.annotation_columns(
        session, written_cos,
        host=tw_svc.configured_host() if host is None else host)
    cells = {co.id: take_out_names(plan.cells.get(co.id, {}), hidden_people[co.id]) for co in written_cos}
    # A heading can name the person too, so a column nobody has any more is not written.
    columns = tuple(c for c in plan.columns if any(row.get(c.header) for row in cells.values()))
    headers = DWC_COLUMNS + tuple(c.header for c in columns)
    for co, row in zip(written_cos, rows):
        row.update({c.header: cells[co.id].get(c.header, "") for c in columns})
    redacted = [(co.catalog_number, notes + _emptied_notes(
        k for k, v in cells[co.id].items() if v != plan.cells[co.id][k])) for co, notes in redacted]

    return ExportResult(
        tsv="" if plan.blocked else _write_tsv(rows, headers),
        written=tuple(written),
        withheld=tuple(withheld),
        redacted=tuple(redacted),
        refused=tuple(refused),
        preparations_used=tuple(sorted(preparations_used)),
        row_count=len(written),
        annotation_columns=columns,
        annotation_blocked=plan.blocked,
        annotation_local_only=plan.local_only,
    )
