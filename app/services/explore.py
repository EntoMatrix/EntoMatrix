"""Explore service — dataset querying for the reworked Records tab (#40).

Two browse axes over one filtered set:
  * by taxon  — a drawer-order checklist (family → genus → species) with the
                material (specimen lots) under each species, mirroring the user's
                Käfersammlung spreadsheet;
  * by event  — collecting events, each expandable to the specimens collected there.

Both are driven by one faceted search bar: `search_facets` returns suggestions
tagged by source (taxon / country / state / region / county / island / collector);
the chosen facets become AND-combined filters consumed by every query here.
"""
from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass, field

from sqlalchemy import func, and_, or_, not_, false, true, exists, select
from sqlalchemy.orm import Session, joinedload, selectinload, aliased

from app.services.type_status import type_status_text, typed_determinations
from app.models import (
    CatalogNumber,
    CollectionObject, CollectingEvent, TaxonDetermination, Taxon, Person,
    Country, StateProvince, County, Island, AdministrativeRegion, Repository, Disposition,
    Annotation, AnnotationTerm, BiologicalAssociation, BiologicalRelationship, FieldOccurrence,
)
from app.services import catalog_numbers, dwc_export, permit_area, regions, repositories
from app.services.taxa import (
    confidential_taxa,
    format_scientific_name, parse_scientific_name, rank_order, TAXON_RANKS,
    counted_taxon_scope, expand_taxon_scope, synonym_group_ids,
)
from app.services.events import collected_by
from app.services.taxonomy import order_key, top_key
from app.services.label_text import format_locality_label, format_place
from app.services.biological import association_host as _assoc_host

# Geography facet kind → (vocab model, collecting_event FK attr).
_GEO_FACETS = {
    "country":               (Country, "country_id"),
    "state_province":        (StateProvince, "state_province_id"),
    "administrative_region": (AdministrativeRegion, "administrative_region_id"),
    "county":                (County, "county_id"),
    "island":                (Island, "island_id"),
}
_GEO_LABEL = {
    "country": "Country", "state_province": "State/province",
    "administrative_region": "Region", "county": "County", "island": "Island",
}

# The species group (species and everything below it) — a determination "to species" has
# one of these ranks; "genus and above" is everything else. Drives the "species: NULL"
# facet (#141): records identified only to genus-or-higher.
_SPECIES_GROUP_RANKS = frozenset(TAXON_RANKS[TAXON_RANKS.index("species"):])

# Ranks shown as their own stacked headers above the species rows (like a published
# catalogue: superfamily / family / subfamily / tribe / subtribe / genus / subgenus).
# Subgenus IS its own header level; the species below it then show the bare epithet.
_HEADER_RANKS = ("superfamily", "family", "subfamily", "tribe", "subtribe",
                 "genus", "subgenus")


def _header_label(t: Taxon) -> tuple[str, str]:
    """(name, authorship) for a rank header — its own epithet (not the composed path).
    Subgenus → just the subgenus name, not 'Genus (Subgenus)'. Author kept separate so
    the UI can mute it without guessing where the name ends."""
    if t.taxon_rank == "subgenus":
        _g, sg, _sp, _i = parse_scientific_name(t.scientific_name or "")
        name = sg or t.name_element or (t.scientific_name or "")
    else:
        name = t.scientific_name or t.name_element or ""
    return name, (t.scientific_name_authorship or "")


def _species_epithet(t: Taxon) -> tuple[str, str]:
    """(name, authorship) for a species row: **Genus species** — the genus is printed
    before the epithet for readability (#139); the SUBGENUS is dropped (it's a header in
    the checklist). Falls back to the full name for genus-or-higher determinations."""
    g, _sg, sp, infra = parse_scientific_name(t.scientific_name or "")
    base = " ".join(p for p in (g, sp, infra) if p)
    if not base:
        return format_scientific_name(t), ""
    return base, (t.scientific_name_authorship or "")


# ── facet search ──────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Facet:
    kind: str          # taxon | country | state_province | … | collector | species_null
    label: str         # display text (the value)
    key: object        # taxon_id / vocab_id / person full_name (None for a NULL facet)
    tag: str           # category tag shown in the dropdown, e.g. "Genus", "Country"
    null: bool = False # a "missing value" facet — matches records where this field IS NULL (#141)
    # Annotation facets only (display): the term's colour and whether it is local-only
    # (no TaxonWorks link). Ignored by the filter; plain JSON values for saved searches.
    css_color: str | None = None
    local: bool = False


_ANN_TAG = {"tag": "Tag", "data_attribute": "Data attribute"}
_VALUES_PER_TERM = 5   # value facets offered per data-attribute term


def chip_dict(f: Facet) -> dict:
    """The JSON-serialisable chip a facet becomes in a search group / saved search.
    ``key`` of an ``annotation_value`` facet is a ``[term_id, value]`` list so it survives
    a JSON round trip unchanged."""
    chip = {"kind": f.kind, "label": f.label, "key": f.key, "tag": f.tag}
    if f.null:
        chip["null"] = True
    if f.kind in ("annotation_term", "annotation_value"):
        chip["css_color"] = f.css_color
        chip["local"] = f.local
    return chip


def search_facets(session: Session, term: str, limit: int = 25) -> list[Facet]:
    """Suggestions across taxa + geography vocabs + collectors for the search bar.
    Each multi-token term must match (so 'ber bav' matches 'Bavaria … Bergen')."""
    term = (term or "").strip()
    if not term:
        return []
    toks = term.split()
    out: list[Facet] = []

    # "NULL" → missing-value facets for every searchable non-taxonomy field, plus a
    # "species: NULL" for records identified only to genus-and-above (#141). Offered
    # whenever a token is exactly "null" (case-insensitive), first in the list.
    if any(tok.lower() == "null" for tok in toks):
        for kind in _GEO_FACETS:
            out.append(Facet(kind, "NULL", None, _GEO_LABEL[kind], null=True))
        out.append(Facet("collector", "NULL", None, "Collector", null=True))
        out.append(Facet("identified_by", "NULL", None, "identified by", null=True))
        out.append(Facet("collection", "NULL", None, "Collection", null=True))
        out.append(Facet("disposition", "NULL", None, "Disposition", null=True))
        out.append(Facet("species_null", "NULL", None, "Species", null=True))
        out.append(Facet("annotations", "NULL", None, "Annotations", null=True))
        return out

    # Catalog numbers, first: with a digit in it, the text is hardly anything else. The one
    # typed in full comes before longer ones.
    if any(c.isdigit() for c in term):
        nq = session.query(CatalogNumber.number).filter(CatalogNumber.collection_object_id.is_not(None)).distinct()
        for tok in toks:
            nq = nq.filter(CatalogNumber.number.ilike(f"%{tok}%"))
        for (number,) in nq.order_by(func.length(CatalogNumber.number), CatalogNumber.number).limit(limit):
            out.append(Facet("catalog_numbers", number, [number], "Catalog number"))

    # Taxa (accepted + synonyms) — tag with the rank.
    tq = session.query(Taxon)
    for tok in toks:
        tq = tq.filter(Taxon.scientific_name.ilike(f"%{tok}%"))
    for t in tq.order_by(*rank_order(term), Taxon.scientific_name).limit(limit).all():
        out.append(Facet("taxon", format_scientific_name(t), t.id,
                         (t.taxon_rank or "taxon").capitalize()))

    # Geography vocabs.
    for kind, (model, _attr) in _GEO_FACETS.items():
        gq = session.query(model)
        for tok in toks:
            gq = gq.filter(model.name.ilike(f"%{tok}%"))
        for v in gq.order_by(model.name).limit(limit).all():
            out.append(Facet(kind, v.name, v.id, _GEO_LABEL[kind]))

    # People, in BOTH roles (#135): a person can be filtered as the Collector
    # (recordedBy on the event) or as who "identified by" (identifiedBy on the
    # determination). The identifier role is deliberately labelled "identified by",
    # not "Identifier" — the latter collides with the specimen's catalog identifier.
    pq = session.query(Person)
    for tok in toks:
        pq = pq.filter(Person.full_name.ilike(f"%{tok}%"))
    for p in pq.order_by(Person.full_name).limit(limit).all():
        out.append(Facet("collector", p.full_name, p.full_name, "Collector"))
        out.append(Facet("identified_by", p.full_name, p.full_name, "identified by"))

    # Collections (repositories) — match on the code or either full name, so typing
    # "JJPC" brings up the collection (#135). Label shows the code + full name.
    rq = session.query(Repository)
    for tok in toks:
        rq = rq.filter(
            Repository.collection_code.ilike(f"%{tok}%")
            | Repository.collection_full_name.ilike(f"%{tok}%")
            | Repository.institution_code.ilike(f"%{tok}%")
            | Repository.institution_full_name.ilike(f"%{tok}%"))
    for r in rq.order_by(Repository.collection_full_name).limit(limit).all():
        out.append(Facet("collection", repositories.display_label(r), r.id, "Collection"))

    dq = session.query(Disposition)
    for tok in toks:
        dq = dq.filter(Disposition.name.ilike(f"%{tok}%"))
    for d in dq.order_by(Disposition.name).limit(limit).all():
        out.append(Facet("disposition", d.name, d.id, "Disposition"))

    # Annotation terms (tags, data attributes = "has this attribute, any value") and the
    # distinct STORED data-attribute values ("Altitude = 350 m") — never free text.
    aq = session.query(AnnotationTerm)
    for tok in toks:
        aq = aq.filter(AnnotationTerm.name.ilike(f"%{tok}%"))
    for t in aq.order_by(AnnotationTerm.name, AnnotationTerm.kind).limit(limit).all():
        out.append(Facet("annotation_term", t.name, t.id, _ANN_TAG[t.kind],
                         css_color=t.css_color, local=t.tw_id is None))
    hay = AnnotationTerm.name + " " + Annotation.value
    vq = (session.query(AnnotationTerm, Annotation.value)
          .join(Annotation, Annotation.term_id == AnnotationTerm.id)
          .filter(AnnotationTerm.kind == "data_attribute")
          .distinct())
    for tok in toks:
        vq = vq.filter(hay.ilike(f"%{tok}%"))
    # At most _VALUES_PER_TERM values per term, so typing just a term's name does not push
    # every other suggestion out of the dropdown; typing part of a value narrows further.
    per_term: dict[int, int] = defaultdict(int)
    n_values = 0
    for t, value in vq.order_by(AnnotationTerm.name, Annotation.value).all():
        if n_values >= limit:
            break
        if per_term[t.id] >= _VALUES_PER_TERM:
            continue
        per_term[t.id] += 1
        n_values += 1
        out.append(Facet("annotation_value", f"{t.name} = {value}", [t.id, value],
                         "Data attribute", css_color=t.css_color, local=t.tw_id is None))

    return out


# ── taxon subtree ─────────────────────────────────────────────────────────────

def _taxon_index(session: Session) -> dict[int, Taxon]:
    return {t.id: t for t in session.query(Taxon).all()}


def _taxon_ids(f: dict, *links) -> set[int]:
    """The names a taxon filter finds; ``counted``: see `taxonomy.specimens_facet`."""
    if f.get("counted") == "name":
        return {int(f["key"])}
    return (counted_taxon_scope if f.get("counted") else expand_taxon_scope)(int(f["key"]), *links)


def _own_names(f: dict, accepted_of: dict, syn_map: dict) -> set[int]:
    """The taxon itself with its synonyms, or this very name only."""
    return {int(f["key"])} if f.get("counted") == "name" else synonym_group_ids(int(f["key"]), accepted_of, syn_map)


def _descendant_ids(taxon_id: int, children: dict[int, list[int]],
                     accepted_of: dict[int, int], syn_map: dict[int, list[int]]) -> set[int]:
    """``taxon_id`` plus its descendants, plus the synonym group of every taxon reached
    (#151) — see `taxa.expand_taxon_scope`, which this wraps."""
    return expand_taxon_scope(taxon_id, children, accepted_of, syn_map)


# ── specimen query ────────────────────────────────────────────────────────────

@dataclass
class SpecimenRow:
    """A specimen, or with ``fo_id`` a field observation: the same facts, but nothing that only
    something in a collection has (number, collection, type status)."""
    co_id: int | None
    catalog: str
    collection_code: str
    taxon_id: int | None
    taxon_label: str           # composed name WITH authorship (legacy plain-text callers)
    # The parts a renderer needs to italicise correctly (only the genus group and below) and to
    # keep the authorship roman — see taxa.scientific_name_html.
    taxon_name: str = ""       # composed name WITHOUT authorship
    taxon_rank: str | None = None
    authorship: str | None = None
    identification_qualifier: str | None = None   # open-nomenclature qualifier of the current det.
    # Biological associations (the host plant, usually) as (relationship, name, rank,
    # qualifier) — "collected from Quercus robur". The RELATIONSHIP is what the association
    # means; a plant name beside a beetle says nothing about how they met. `qualifier` is the
    # host determination's open-nomenclature qualifier (None for a bare object_taxon host).
    hosts: list[tuple[str, str, str | None, str | None]] = field(default_factory=list)
    # Withheld from public export: the specimen's own flag, or INHERITED from a confidential
    # event (which drops all of its specimens). Shown as one amber padlock; the reason is the
    # tooltip. See CLAUDE.md "Confidential / privacy flag".
    confidential: bool = False
    event_confidential: bool = False
    confidential_taxon: str = ""        # …or the flagged taxon it belongs to
    # The other two grounds `export_decision` withholds a specimen on (#170), broken out
    # onto the row the same way `confidential` is — see `record_summary.consent_badge_html`
    # / `identification_doubt_badge_html`, the two badges these feed.
    recorded_by_state: str = ""
    determination_reasons: tuple[str, ...] = ()
    needs_attention: bool = False   # not determined to species (indet.)
    sex: str | None = None
    count: int = 1
    type_status: str | None = None     # of an earlier name: "Holotype of …" (type_status.py)
    event_id: int | None = None
    locality: str = ""         # composed one-line label (incl. associations, date, collector)
    locality_place: str = ""   # place only (locality + country) — for the specimen summary
    event_date: str | None = None
    date_identified: str | None = None   # dwc:dateIdentified of the current determination
    identified_by: str | None = None     # the determiner (person) of the current determination
    recorded_by: str | None = None
    lat: float | None = None
    lon: float | None = None
    uncertainty_m: float | None = None
    # The composed data-label content (locality + date + collector + associated
    # species). Specimens with the same content are the same "data" and collapse into
    # one checklist row by default — the print-queue "identical labels" notion (#37),
    # by CONTENT not by event-row id (duplicate event rows still collapse).
    data_key: str = ""
    fo_id: int | None = None
    occurrence_id: str = ""
    basis_of_record: str = ""
    # An observation that is the host of a specimen: (relationship, the specimen's name, rank,
    # catalog number).
    host_of: list[tuple[str, str, str | None, str]] = field(default_factory=list)

    @property
    def key(self) -> int:
        """One number for both kinds, for the map and other lists: an observation's is negative."""
        return self.co_id if self.co_id is not None else -self.fo_id


_ONLY_SPECIMENS = frozenset({"collection", "catalog_numbers", "co_ids", "disposition"})


def _as_groups(filters: list[dict] | None, combine: str) -> list[dict]:
    """Normalise the two accepted ``filters`` shapes to a list of groups (#135):

    * **Grouped** — ``[{"op": "and"|"or", "facets": [facet, …]}, …]`` (the UI's stacked
      searches). Passed through unchanged.
    * **Flat** — ``[facet, …]`` (a single implicit group). Wrapped into one group whose
      op is ``combine``. This is what the tests and any legacy caller pass.

    A facet is ``{"kind", "key", …}``.
    """
    filters = filters or []
    if filters and isinstance(filters[0], dict) and "facets" in filters[0]:
        return filters
    return [{"op": combine, "facets": list(filters)}]


# REVIEW 0.2.1: Dates are ISO 8601, may be partial (2024, 2024-06) and may be intervals. Are the bounds right
# for every mix of partial filter and partial or interval date? Is the NOT of a filter exactly its opposite,
# also for records without a date?
def _start(col):
    """An interval counts by its start: "2024-06/2024-08" as "2024-06". As a whole it sorts after "2024-06-30"."""
    return func.substr(col + "/", 1, func.instr(col + "/", "/") - 1)


def _apply_filters(session: Session, q, filters: list[dict], idx: dict[int, Taxon],
                   *, combine: str = "and", id_scope=("current",), record=CollectionObject):
    """Apply facet filters to a query over (``record`` join det/event), CollectionObject or
    FieldOccurrence. What an observation cannot have (``_ONLY_SPECIMENS``) it does not match:
    neither "in collection X" nor "collection missing", but it does match their NOT.

    Filters are a list of **groups**; each facet is its own clause. Within a group the
    facets combine by the group's ``op`` (AND/OR); the groups themselves combine by AND
    — the stacked-search model (#135). A flat facet list is treated as one group whose
    op is ``combine`` (see ``_as_groups``).

    * within-group ``"and"`` — a specimen must match every facet. Two families →
      ``taxon_id in Carabidae`` AND ``taxon_id in Curculionidae`` → **0** (a
      determination has one taxon, so disjoint subtrees can't both hold).
    * within-group ``"or"``  — a specimen matching *any* facet: all Carabidae *plus*
      all Curculionidae.
    * across groups (always AND) — ``(Carabidae OR Curculionidae) AND (Jakob AND JJPC)``.

    (Historically same-kind facets were hard-wired to OR — "a specimen has one
    country" (#66) — but with an explicit AND/OR toggle the toggle must govern the
    same-kind case too, or "Carabidae AND Curculionidae" wrongly returns the union.)
    """
    children: dict[int, list[int]] = defaultdict(list)
    accepted_of: dict[int, int] = {}
    syn_map: dict[int, list[int]] = defaultdict(list)
    for t in idx.values():
        if t.parent_name_usage_id:
            children[t.parent_name_usage_id].append(t.id)
        if t.accepted_name_usage_id:
            accepted_of[t.id] = t.accepted_name_usage_id
            syn_map[t.accepted_name_usage_id].append(t.id)

    observed = record is FieldOccurrence

    def _its(det):
        return (det.field_occurrence_id if observed else det.collection_object_id) == record.id

    def _rank_ids(*, in_species_group: bool):
        return [t.id for t in idx.values()
                if ((t.taxon_rank or "") in _SPECIES_GROUP_RANKS) == in_species_group]

    def _annotated(cond=lambda a: true()):
        """An annotation satisfying ``cond`` sits on the specimen, on its collecting
        event, or on one of its biological associations (specimen = subject, observation =
        object) — the one meaning of an annotation facet in every view (spec "Explore facets")."""
        a1, a2, a3 = aliased(Annotation), aliased(Annotation), aliased(Annotation)
        ba = aliased(BiologicalAssociation)
        on_event = exists().where(and_(a2.collecting_event_id == record.collecting_event_id, cond(a2)))
        on_association = exists().where(and_(
            a3.biological_association_id == ba.id, cond(a3),
            (ba.object_field_occurrence_id if observed else ba.subject_collection_object_id)
            == record.id))
        if observed:                               # it has no annotations of its own
            return or_(on_event, on_association)
        return or_(exists().where(and_(a1.collection_object_id == record.id, cond(a1))),
                   on_event, on_association)

    def _events_inside(f):
        """Collecting events whose point lies in the drawn area; the uncertainty does not count."""
        places = session.query(CollectingEvent.id, CollectingEvent.decimal_latitude, CollectingEvent.decimal_longitude) \
            .filter(CollectingEvent.decimal_latitude.isnot(None), CollectingEvent.decimal_longitude.isnot(None)).all()
        inside = permit_area.count_inside(f["key"], [(lat, lon) for _, lat, lon in places])
        return id_list(p[0] for p, hit in zip(places, inside) if hit)

    def _annotation_cond(f):
        """The per-annotation condition of an annotation facet, or None if not one."""
        if f["kind"] == "annotation_term":
            tid = int(f["key"])
            return lambda a: a.term_id == tid
        if f["kind"] == "annotation_value":
            tid, value = f["key"]
            tid = int(tid)
            return lambda a: and_(a.term_id == tid, a.value == value)
        return None

    def _clause(f):
        kind = f["kind"]
        key = f.get("key")
        if observed and kind in _ONLY_SPECIMENS:
            return false()
        if f.get("null"):                          # a "missing value" facet (#141): field IS NULL
            if kind in _GEO_FACETS:
                _m, attr = _GEO_FACETS[kind]
                return getattr(CollectingEvent, attr).is_(None)
            if kind == "collector":
                return CollectingEvent.recorded_by_id.is_(None)
            if kind == "identified_by":
                return TaxonDetermination.identified_by_id.is_(None)
            if kind == "collection":
                return CollectionObject.repository_id.is_(None)
            if kind == "disposition":
                return CollectionObject.disposition_id.is_(None)
            if kind == "species_null":             # identified only to genus-and-above
                return TaxonDetermination.taxon_id.in_(_rank_ids(in_species_group=False))
            if kind == "annotations":              # no annotation anywhere
                return ~_annotated()
            return None
        if (cond := _annotation_cond(f)) is not None:
            return _annotated(cond)
        if kind == "taxon":
            ids = _taxon_ids(f, children, accepted_of, syn_map)
            # Which determinations the taxon filter searches (#137): the CURRENT one
            # (default), ANY past determination, and/or the frozen verbatim text.
            conds = []
            if "current" in id_scope:                 # the joined current determination
                conds.append(TaxonDetermination.taxon_id.in_(ids))
            if "past" in id_scope:                    # any determination, not just current
                td = aliased(TaxonDetermination)
                conds.append(exists().where(and_(
                    _its(td), td.taxon_id.in_(ids))))
            if "verbatim" in id_scope:                # the frozen verbatimIdentification text
                # Matched against every name in the picked taxon's OWN synonym group
                # (#151) — not the full descendant expansion above, mirroring how this
                # scope has always searched one node's name, never its children's.
                names = [n for i in _own_names(f, accepted_of, syn_map)
                         if (t := idx.get(i)) and (n := t.scientific_name)]
                if names:
                    tdv = aliased(TaxonDetermination)
                    conds.append(exists().where(and_(
                        _its(tdv),
                        or_(*[tdv.verbatim_identification.ilike(f"%{n}%") for n in names]))))
            return or_(*conds) if conds else false()
        if kind in _GEO_FACETS:
            _model, attr = _GEO_FACETS[kind]
            return getattr(CollectingEvent, attr) == int(key)
        if kind == "collector":
            return collected_by(Person.full_name == key)
        if kind == "identified_by":
            # key is a person full_name (UNIQUE); resolve to the id and match the
            # determination's identifiedBy. A name that resolves to nothing is an
            # impossible clause, never "IS NULL" (which would match un-identified rows).
            pid = session.query(Person.id).filter(Person.full_name == key).scalar()
            return TaxonDetermination.identified_by_id == pid if pid is not None else false()
        if kind == "collection":
            return CollectionObject.repository_id == int(key)
        if kind == "catalog_numbers":
            # An explicit, pre-resolved specimen set handed in from elsewhere in the
            # app (e.g. the TaxonWorks sync tab's "examine these in Explore", #149
            # follow-up) rather than something typed into the search bar — `key` is a
            # tuple of catalog numbers, never a single scalar like every other kind
            # here. `search_facets` offers single numbers, Explore's window takes a list.
            return catalog_numbers.having(CatalogNumber.number.in_(value_list(key)))
        if kind == "co_ids":                       # the same, by id; code only (Permits)
            return CollectionObject.id.in_(id_list(key))
        if kind == "area":                         # drawn on the map (#194); key: WKT in WGS 84
            return CollectingEvent.id.in_(_events_inside(f))
        if kind == "disposition":
            col = CollectionObject.disposition_id
            # exclude also keeps specimens with NO disposition (they aren't "loaned" either).
            return or_(col.is_(None), col != int(key)) if f.get("exclude") else col == int(key)
        if kind == "date":
            # A date range on the collecting date (event_date) or the identification date.
            # ISO date strings sort lexicographically, so >= from / <= to work directly. Of an
            # eventDate interval "start/end" the start counts (`_start`). A blank bound is open-ended. `from` must be the value AS TYPED ("2026", not
            # "2026-01-01"): a stored partial date is a prefix and sorts first, so an
            # expanded lower bound drops it (`app/ui/explore.py::date_filter_bounds`).
            col = _start(CollectingEvent.event_date if f.get("field") == "collected"
                         else TaxonDetermination.date_identified)
            conds = []
            if f.get("from"):
                conds.append(col >= f["from"])
            if f.get("to"):
                conds.append(col <= f["to"])
            return and_(*conds) if conds else None
        return None

    def _neg_clause(f):
        """NULL-safe negation of a facet, for a NOT group (#140). A specimen matches iff it
        does NOT positively match — a record MISSING the field counts as "not it" (no
        collector *is* "not collected by Jakob"; an undetermined specimen *is* "not
        Carabidae"). SQLite ``IS NOT`` (``is_distinct_from``) delivers that for the plain
        column facets; the EXISTS-based taxon/verbatim clauses negate NULL-safely via
        ``NOT EXISTS``."""
        kind = f["kind"]
        key = f.get("key")
        if observed and kind in _ONLY_SPECIMENS:
            return true()
        if f.get("null"):                          # NOT missing → the field HAS a value
            if kind in _GEO_FACETS:
                _m, attr = _GEO_FACETS[kind]
                return getattr(CollectingEvent, attr).isnot(None)
            if kind == "collector":
                return CollectingEvent.recorded_by_id.isnot(None)
            if kind == "identified_by":
                return TaxonDetermination.identified_by_id.isnot(None)
            if kind == "collection":
                return CollectionObject.repository_id.isnot(None)
            if kind == "disposition":
                return CollectionObject.disposition_id.isnot(None)
            if kind == "species_null":             # has a species-level determination
                return TaxonDetermination.taxon_id.in_(_rank_ids(in_species_group=True))
            if kind == "annotations":              # at least one annotation anywhere
                return _annotated()
            return None
        if (cond := _annotation_cond(f)) is not None:
            return ~_annotated(cond)               # NOT EXISTS in all three places
        if kind == "taxon":
            ids = _taxon_ids(f, children, accepted_of, syn_map)
            negs = []                              # NOT(current OR past OR verbatim)
            if "current" in id_scope:
                col = TaxonDetermination.taxon_id
                negs.append(or_(col.is_(None), col.notin_(ids)))
            if "past" in id_scope:
                td = aliased(TaxonDetermination)
                negs.append(~exists().where(and_(
                    _its(td), td.taxon_id.in_(ids))))
            if "verbatim" in id_scope:
                names = [n for i in _own_names(f, accepted_of, syn_map)
                         if (t := idx.get(i)) and (n := t.scientific_name)]
                if names:
                    tdv = aliased(TaxonDetermination)
                    negs.append(~exists().where(and_(
                        _its(tdv),
                        or_(*[tdv.verbatim_identification.ilike(f"%{n}%") for n in names]))))
            return and_(*negs) if negs else None
        if kind in _GEO_FACETS:
            _model, attr = _GEO_FACETS[kind]
            return getattr(CollectingEvent, attr).is_distinct_from(int(key))
        if kind == "collector":
            return not_(collected_by(Person.full_name == key))
        if kind == "identified_by":
            pid = session.query(Person.id).filter(Person.full_name == key).scalar()
            # negation of an impossible clause (unresolvable name) is "everything" → no restriction
            return (TaxonDetermination.identified_by_id.is_distinct_from(pid)
                    if pid is not None else None)
        if kind == "collection":
            return CollectionObject.repository_id.is_distinct_from(int(key))
        if kind == "catalog_numbers":
            return ~catalog_numbers.having(CatalogNumber.number.in_(value_list(key)))
        if kind == "co_ids":
            return CollectionObject.id.notin_(id_list(key))
        if kind == "area":                         # one without coordinates is in no area
            return or_(CollectingEvent.id.is_(None), CollectingEvent.id.notin_(_events_inside(f)))
        if kind == "disposition":
            return CollectionObject.disposition_id.is_distinct_from(int(key))
        if kind == "date":
            col = _start(CollectingEvent.event_date if f.get("field") == "collected"
                         else TaxonDetermination.date_identified)
            conds = []                             # outside the range …
            if f.get("from"):
                conds.append(col < f["from"])
            if f.get("to"):
                conds.append(col > f["to"])
            return or_(col.is_(None), *conds) if conds else None   # … or no date at all
        return None

    group_clauses = []
    for g in _as_groups(filters, combine):
        op = g.get("op", "and")
        facets = g.get("facets", [])
        if op == "not":                            # match NONE of the group's facets
            negs = [c for f in facets if (c := _neg_clause(f)) is not None]
            if negs:
                group_clauses.append(and_(*negs))  # NOT A AND NOT B  (= NOT(A OR B))
            continue
        facet_clauses = [c for f in facets if (c := _clause(f)) is not None]
        if not facet_clauses:
            continue
        group_clauses.append(or_(*facet_clauses) if op == "or"
                             else and_(*facet_clauses))
    if not group_clauses:
        return q
    return q.filter(and_(*group_clauses))


def specimen_rows_by_id(session: Session, co_ids) -> dict[int, SpecimenRow]:
    """The full Explore row of each given specimen, keyed by ``co_id``.

    By id, not by catalog number: numbers repeat across collections, and a specimen of a foreign
    collection may have none."""
    ids = set(co_ids)
    if not ids:
        return {}
    rows = query_specimens(session, [{"op": "and", "facets": [
        {"kind": "co_ids", "key": tuple(sorted(ids))}]}])
    return {r.co_id: r for r in rows}


def _matching(session: Session, record, filters, idx, *, combine: str, id_scope):
    """(record, current determination, event) of every specimen or observation that matches."""
    det_of = lambda det: (det.field_occurrence_id if record is FieldOccurrence  # noqa: E731
                          else det.collection_object_id) == record.id
    q = (
        session.query(record, TaxonDetermination, CollectingEvent)
        .outerjoin(TaxonDetermination, det_of(TaxonDetermination) & (TaxonDetermination.is_current == 1))
        .outerjoin(CollectingEvent, CollectingEvent.id == record.collecting_event_id)
    )
    if record is CollectionObject:
        q = q.options(joinedload(CollectionObject.repository))
    q = _apply_filters(session, q, filters, idx, combine=combine, id_scope=id_scope, record=record)
    # Identification-scope requirement (#137): with 'current' unselected, restrict to records
    # that actually HAVE an identification of the chosen kind(s) — "only past" → only
    # re-identified records. 'current' is permissive (imposes nothing), so the default still
    # shows every specimen, undetermined ones included.
    if "current" not in id_scope:
        reqs = []
        if "past" in id_scope:
            tdp = aliased(TaxonDetermination)
            reqs.append(exists().where(and_(det_of(tdp), tdp.is_current == 0)))
        if "verbatim" in id_scope:
            tdv = aliased(TaxonDetermination)
            reqs.append(exists().where(and_(det_of(tdv), tdv.verbatim_identification.isnot(None))))
        if reqs:
            q = q.filter(or_(*reqs))
    return q


# REVIEW 0.2.1: Must find exactly the collection objects that Explore shows for the same filter.
def specimen_ids(session: Session, filters: list[dict], *, id_scope=("current",)) -> set[int]:
    """Only which ones, for a stored filter."""
    return {co.id for co, *_ in _matching(session, CollectionObject, filters, _taxon_index(session), combine="and",
                                          id_scope=id_scope)}


def query_records(session: Session, filters: list[dict] | None = None, *, observations: bool = False,
                  combine: str = "and", id_scope=("current",)) -> list[SpecimenRow]:
    """What Explore shows: the specimens and, if switched on, the field observations (#193)."""
    rows = query_specimens(session, filters, combine=combine, id_scope=id_scope)
    if observations:
        rows += query_observations(session, filters, combine=combine, id_scope=id_scope)
    return rows


def query_observations(session: Session, filters: list[dict] | None = None, *, combine: str = "and",
                       id_scope=("current",), limit: int | None = None, where=()) -> list[SpecimenRow]:
    """Field observations matching the filters, the hosts of specimens included; the one changed
    last comes first. ``where``: conditions on ``FieldOccurrence`` besides the filters."""
    from app.services.biological import specimen_name
    idx = _taxon_index(session)
    q = _matching(session, FieldOccurrence, filters or [], idx, combine=combine, id_scope=id_scope) \
        .filter(*where)
    A = BiologicalAssociation
    specimen = selectinload(FieldOccurrence.object_associations).joinedload(A.subject_collection_object)
    q = q.options(selectinload(FieldOccurrence.object_associations).joinedload(A.biological_relationship),
                  specimen.selectinload(CollectionObject.determinations).joinedload(TaxonDetermination.taxon))
    hidden = confidential_taxa(session)
    rows = []
    for fo, td, ev in q.order_by(FieldOccurrence.updated_at.desc(), FieldOccurrence.id.desc()).limit(limit):
        t = idx.get(td.taxon_id) if td else None
        host_of = [(a.biological_relationship.name, *specimen_name(a.subject_collection_object),
                    a.subject_collection_object.catalog_number or "")
                   for a in fo.object_associations if a.subject_collection_object is not None]
        rows.append(SpecimenRow(
            co_id=None, fo_id=fo.id, catalog="", collection_code="",
            occurrence_id=fo.occurrence_id, basis_of_record=fo.basis_of_record, host_of=host_of,
            confidential=bool(fo.confidential), confidential_taxon=hidden.get(t.id, "") if t else "",
            count=fo.individual_count, **_shared_fields(t, td, ev, []),
        ))
    return rows


def recent_observations(session: Session, *, limit: int, also: int | None = None) -> list[SpecimenRow]:
    """The sightings and the hosts changed last, up to ``limit`` of each, so that many hosts do not
    push the sightings out. ``also``: one that is listed however old it is."""
    F = FieldOccurrence
    is_host = F.object_associations.any()
    newest = [select(F.id).where(kind).order_by(F.updated_at.desc(), F.id.desc()).limit(limit).subquery()
              for kind in (is_host, ~is_host)]
    return query_observations(session, where=[or_(F.id == also, *(F.id.in_(select(n.c.id)) for n in newest))])


def observations_signature(session: Session) -> tuple:
    """Changes whenever a row of ``recent_observations`` may look different; cheap to ask. The
    vocabularies are in it: merging two leaves the records that use them untouched."""
    return tuple(tuple(session.execute(select(func.count(), func.max(T.updated_at)).select_from(T)).one())
                 for T in (FieldOccurrence, TaxonDetermination, BiologicalAssociation, CollectingEvent,
                           CollectionObject, Taxon, Person, BiologicalRelationship, Country, StateProvince,
                           County, Island, AdministrativeRegion))


def _shared_fields(t: Taxon | None, td, ev, assoc_names: list[str]) -> dict:
    """The fields of a row that come from its name, its identification and its event."""
    loc = format_locality_label(ev, assoc_names or None) if ev else ""
    rank = t.taxon_rank if t else None
    return {
        "taxon_id": t.id if t else None,
        "taxon_label": format_scientific_name(t) if t else "— undetermined —",
        "taxon_name": (t.scientific_name or "") if t else "",
        "taxon_rank": rank,
        "authorship": (t.scientific_name_authorship or None) if t else None,
        "identification_qualifier": td.identification_qualifier if td else None,
        "event_confidential": bool(ev.confidential) if ev else False,
        "needs_attention": t is None or rank not in ("species", "subspecies", "variety", "form"),
        "sex": td.sex if td else None,
        "event_id": ev.id if ev else None,
        "locality": loc,
        # A place-only locality for the summary — `loc` bundles associations/coords/habitat/
        # date/collector, which the summary shows separately.
        "locality_place": format_place(ev) if ev else "",
        "event_date": ev.event_date if ev else None,
        "date_identified": td.date_identified if td else None,
        "identified_by": td.identified_by_person.full_name if td and td.identified_by_person else None,
        "recorded_by": ev.recorded_by if ev else None,
        "lat": ev.decimal_latitude if ev else None,
        "lon": ev.decimal_longitude if ev else None,
        "uncertainty_m": ev.coordinate_uncertainty_in_meters if ev else None,
        "data_key": loc,
    }


def query_specimens(session: Session, filters: list[dict] | None = None,
                    *, combine: str = "and", id_scope=("current",)) -> list[SpecimenRow]:
    """Specimens matching the facet filters, with display fields for list and map.
    ``combine`` ("and"/"or") is how facets of different kinds combine (#135); ``id_scope``
    is which determinations the taxon filter searches (current / past / verbatim, #137).
    The DISPLAYED determination is always the current one regardless of scope."""
    idx = _taxon_index(session)
    q = _matching(session, CollectionObject, filters or [], idx, combine=combine, id_scope=id_scope) \
        .order_by(CollectionObject.id.desc())

    rows: list[SpecimenRow] = []
    seen: set[int] = set()
    hidden = confidential_taxa(session)
    typed = typed_determinations(session)
    for co, td, ev in q.all():
        # A specimen should have one current determination, but is_current
        # uniqueness isn't DB-enforced — guard against a stray second current row
        # joining the specimen twice (double-counting it across two taxa) (#66).
        if co.id in seen:
            continue
        seen.add(co.id)
        t = idx.get(td.taxon_id) if td else None
        # Biological associations of this specimen (subject role). `hosts` (relationship +
        # host taxon) drives the summary's "collected from …"; `assoc_names` feeds the
        # composed locality label + collapse key. A host may be a taxon or a field
        # occurrence — _assoc_host resolves both; an association to another *specimen*
        # contributes its catalog id, and one that resolves to nothing is skipped (never
        # the old "specimen #None").
        assocs = co.subject_associations
        hosts = [h for a in assocs if (h := _assoc_host(session, a))]
        assoc_names = [h[1] for h in hosts] + [
            f"collection object #{a.object_collection_object_id}"
            for a in assocs if a.object_collection_object_id]
        shared = _shared_fields(t, td, ev, assoc_names)
        # Single source of truth (#170) — reusing `export_decision` here, rather than
        # re-deriving "why not eligible" from `td`/`ev` locally, is the same discipline
        # the TaxonWorks sync comparison itself follows (CLAUDE.md §5c module docstring):
        # a specimen the badge calls withheld can never be one the sync tool disagrees on.
        # `determination=td` (code review fix) passes the current determination this
        # query already outer-joined — without it, `export_decision` re-derived it via
        # a lazy load of `co.determinations` on every single row (confirmed N+1: 20
        # specimens cost 21 extra queries).
        decision = dwc_export.export_decision(co, event=ev, determination=td, confidential_taxa=hidden,
                                               typed=typed.get(co.id, ()))
        rows.append(SpecimenRow(
            co_id=co.id,
            catalog=co.catalog_number,
            collection_code=co.repository.collection_code,
            basis_of_record=co.basis_of_record or "",
            hosts=hosts,
            confidential=bool(co.confidential),
            confidential_taxon=decision.confidential_taxon,
            recorded_by_state=decision.recorded_by_state,
            determination_reasons=decision.determination_reasons,
            count=co.individual_count,
            type_status=type_status_text(typed.get(co.id, ()), td),
            **shared | {"data_key": shared["data_key"] or f"co-{co.id}"},
        ))
    return rows


# ── drawer-order checklist (taxa axis) ────────────────────────────────────────

@dataclass
class LotGroup:
    """Specimens of one species sharing the same collecting event + biological
    associations — the same 'data'. Collapsed to one row by default; expand for the
    individual specimens."""
    count: int                 # number of specimens in the group
    locality: str              # shared one-line locality (incl. associated species)
    specimens: list[SpecimenRow] = field(default_factory=list)


@dataclass
class ChecklistSpecies:
    taxon_id: int | None
    label: str                 # composed species name (full)
    short_label: str           # bare epithet (genus/subgenus are headers)
    short_auth: str            # authorship (rendered muted, separate from the name)
    count: int                 # total specimens (matching)
    n_observations: int        # field observations, when they are shown
    needs_attention: bool
    lot_groups: list[LotGroup] = field(default_factory=list)


@dataclass
class ChecklistGroup:
    """One (sub)genus block, under family/subfamily/tribe headers, in drawer order."""
    headers: list[tuple[str, str, str]]   # [(rank, name, authorship), …] family … (sub)genus
                                          # — stacked rank headers, printed only when changed
    species: list[ChecklistSpecies] = field(default_factory=list)


def value_list(values):
    """Values as one SQL value: "show 40000" must not meet SQLite's limit of variables."""
    return select(func.json_each(json.dumps(list(values))).table_valued("value").c.value)


def id_list(ids):
    return value_list(int(i) for i in ids)


def catalog_number_chip(numbers: list[str]) -> dict:
    """The filter for these catalog numbers, in whatever collection they are."""
    return {"kind": "catalog_numbers", "key": list(numbers), "tag": "Catalog number",
            "label": numbers[0] if len(numbers) == 1 else f"{len(numbers)} numbers"}


def add_area(groups: list[dict], polygon) -> dict:
    """Limit the search to a polygon drawn on the map (#194) and return the filter. A second one
    widens the area that is there, for a place cannot be in two at once. A new area joins a search
    whose filters all have to match, or an empty one, or gets its own: in an OR it would add, not limit."""
    old = area_facet(groups)
    before = permit_area.stored(old["key"], "Drawn on the map", "drawn on the map") if old else None
    area = regions.change(before, polygon, cut=False)
    new = {"kind": "area", "key": area.wkt, "tag": "Area", "label": area.summary}
    if old:
        old.update(new)
        return old
    group = next((g for g in groups if g["op"] == "and" or not g["facets"]), None)
    if group is None:
        group = {"op": "and", "facets": []}
        groups.append(group)
    group["op"] = "and"                            # an emptied search keeps its OR or NOT
    group["facets"].append(new)
    return new


def area_facet(groups: list[dict]) -> dict | None:
    """The drawn area the search is limited to; not one that is excluded or only one of several
    possibilities (OR)."""
    return next((f for g in groups if g["op"] == "and" or (g["op"] == "or" and len(g["facets"]) == 1)
                 for f in g["facets"] if f["kind"] == "area"), None)


def _ancestor_chain(t: Taxon, idx: dict[int, Taxon]) -> list[Taxon]:
    """[root … t] following parent links (excludes kingdom scaffolding)."""
    chain, cur = [], t
    seen = set()
    while cur and cur.id not in seen:
        seen.add(cur.id)
        if cur.taxon_rank != "kingdom":
            chain.append(cur)
        cur = idx.get(cur.parent_name_usage_id) if cur.parent_name_usage_id else None
    return list(reversed(chain))


def _n_specimens(rows: list[SpecimenRow]) -> int:
    return sum(r.co_id is not None for r in rows)


def _group_lots(lots: list[SpecimenRow]) -> list[LotGroup]:
    """Collapse lots sharing the same collecting event + biological associations. Each
    observation stays alone: it may be of several individuals or have its own link."""
    by_key: dict[tuple, list[SpecimenRow]] = {}
    for l in lots:
        by_key.setdefault((l.data_key, l.fo_id), []).append(l)
    groups = [LotGroup(count=len(v), locality=v[0].locality, specimens=v)
              for v in by_key.values()]
    groups.sort(key=lambda g: g.locality or "")
    return groups


def checklist(session: Session, filters: list[dict] | None = None,
              *, combine: str = "and", id_scope=("current",), observations: bool = False) -> list[ChecklistGroup]:
    """Matching specimens grouped under their taxonomy in drawer order: a list of
    genus groups (each carrying the family→genus header path) with species rows +
    their lots. Mirrors the Käfersammlung layout."""
    rows = query_records(session, filters, observations=observations, combine=combine, id_scope=id_scope)
    idx = _taxon_index(session)

    # Group lots by the taxon they were determined as.
    by_taxon: dict[int | None, list[SpecimenRow]] = defaultdict(list)
    for r in rows:
        by_taxon[r.taxon_id].append(r)

    # For each determined taxon, find its species-or-higher node + ancestor chain.
    # Build a sort key from the ancestor scientific names so siblings sort A→Z and
    # the whole list follows the taxonomic (drawer) order.
    species_entries: list[tuple[tuple, list[str], ChecklistSpecies]] = []
    undetermined: list[SpecimenRow] = by_taxon.pop(None, [])
    for taxon_id, lots in by_taxon.items():
        t = idx.get(taxon_id)
        if t is None:
            undetermined.extend(lots)
            continue
        chain = _ancestor_chain(t, idx)
        # Drawer order: each ancestor sorts by its manual sort_order first (the
        # arranged taxonomic sequence at family-and-above), then alphabetically.
        names = [order_key(c) for c in chain]
        if chain:
            above = idx.get(chain[0].parent_name_usage_id)
            names.insert(0, top_key(chain[0], above if above and above.taxon_rank == "kingdom" else None))
        # header path = the drawer-divider ranks above this taxon (family … genus);
        # subgenus is excluded so all of a genus's species stay in one group.
        # When the determination is at a header rank itself (genus/family/super…/),
        # that taxon becomes its OWN header and the row is an indet. placeholder under
        # it — so e.g. material determined only to 'Curculionoidea' sits UNDER the
        # superfamily header, not floating above it. Otherwise (species/subspecies)
        # the header path is the ancestors and the row is the bare epithet.
        header_taxa = [c for c in chain if c.taxon_rank in _HEADER_RANKS]
        headers = [(c.taxon_rank, *_header_label(c)) for c in header_taxa]
        full = format_scientific_name(t)
        if t.taxon_rank in _HEADER_RANKS:
            epithet = "sp." if t.taxon_rank in ("genus", "subgenus") else "indet."
            ep_auth = ""
        else:
            epithet, ep_auth = _species_epithet(t)
        sp = ChecklistSpecies(
            taxon_id=taxon_id, label=full, short_label=epithet, short_auth=ep_auth,
            count=_n_specimens(lots), n_observations=len(lots) - _n_specimens(lots),
            needs_attention=any(l.needs_attention for l in lots),
            lot_groups=_group_lots(lots),
        )
        species_entries.append((tuple(names), headers, sp))

    species_entries.sort(key=lambda e: e[0])

    # Fold consecutive species sharing the same header path into one group.
    groups: list[ChecklistGroup] = []
    for _key, headers, sp in species_entries:
        if groups and groups[-1].headers == headers:
            groups[-1].species.append(sp)
        else:
            groups.append(ChecklistGroup(headers=headers, species=[sp]))

    if undetermined:
        groups.append(ChecklistGroup(
            headers=[("genus", "— undetermined —", "")],
            species=[ChecklistSpecies(
                taxon_id=None, label="— undetermined —", short_label="(no determination)",
                short_auth="", count=_n_specimens(undetermined),
                n_observations=len(undetermined) - _n_specimens(undetermined), needs_attention=True,
                lot_groups=_group_lots(undetermined),
            )],
        ))
    return groups


# ── events axis ───────────────────────────────────────────────────────────────

@dataclass
class EventGroup:
    event_id: int
    summary: str
    n_specimens: int
    n_observations: int = 0
    confidential: bool = False   # withheld from export — withholds ALL of its specimens
    lots: list[SpecimenRow] = field(default_factory=list)


def events(session: Session, filters: list[dict] | None = None,
           *, combine: str = "and", id_scope=("current",), observations: bool = False) -> list[EventGroup]:
    """Collecting events whose specimens match the filters, each with its lots."""
    rows = query_records(session, filters, observations=observations, combine=combine, id_scope=id_scope)
    by_event: dict[int | None, list[SpecimenRow]] = defaultdict(list)
    for r in rows:
        by_event[r.event_id].append(r)
    out: list[EventGroup] = []
    for event_id, lots in by_event.items():
        if event_id is None:
            continue
        ev = session.get(CollectingEvent, event_id)
        out.append(EventGroup(
            event_id=event_id,
            summary=(format_locality_label(ev) if ev else f"Event #{event_id}") or f"Event #{event_id}",
            n_specimens=_n_specimens(lots),
            n_observations=len(lots) - _n_specimens(lots),
            confidential=bool(ev.confidential) if ev else False,
            lots=sorted(lots, key=lambda l: l.taxon_label),
        ))
    out.sort(key=lambda g: g.summary)
    return out


# A "species-group name" (zoology) is a species or subspecies. The headline taxon count is
# these only — a specimen determined merely to genus/subgenus is NOT a species-group name and
# must not inflate the figure (#135). Distinct species and distinct subspecies both count.
_SPECIES_GROUP_RANKS = frozenset({"species", "subspecies"})


def counts(session: Session, filters: list[dict] | None = None,
           *, combine: str = "and", id_scope=("current",), observations: bool = False) -> dict:
    """Headline counts for the current filter set.

    ``species_group`` = distinct species/subspecies determinations (genus/subgenus-level
    determinations are excluded); ``georeferenced`` = specimens carrying coordinates,
    ``georeferenced_events`` = their events."""
    rows = query_records(session, filters, observations=observations, combine=combine, id_scope=id_scope)
    return {
        "specimens": _n_specimens(rows),
        "observations": len(rows) - _n_specimens(rows),
        "species_group": len({
            r.taxon_id for r in rows
            if r.taxon_id and (r.taxon_rank or "").lower() in _SPECIES_GROUP_RANKS}),
        "events": len({r.event_id for r in rows if r.event_id}),
        "georeferenced": sum(1 for r in rows if r.lat is not None and r.lon is not None),
        "georeferenced_events": len({r.event_id for r in rows if r.event_id
                                     and r.lat is not None and r.lon is not None}),
    }


# ── dashboard (data visualisations, #135) ─────────────────────────────────────

_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun",
           "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def _iso_year(s: str | None) -> int | None:
    """Leading year of an ISO 8601 date or interval (`2024-06/…` → 2024). None if absent."""
    head = (s or "").split("/")[0].strip()
    return int(head[:4]) if len(head) >= 4 and head[:4].isdigit() else None


def _iso_month(s: str | None) -> int | None:
    """1–12 month of an ISO 8601 date, or None. Used for phenology (collecting season)."""
    head = (s or "").split("/")[0].strip()
    if len(head) >= 7 and head[4] == "-" and head[5:7].isdigit():
        m = int(head[5:7])
        return m if 1 <= m <= 12 else None
    return None


@dataclass
class Dashboard:
    """Aggregated series for the Explore dashboard over the current filter set.

    All counts are of specimen *records* (matching the headline `specimens` figure),
    not summed individualCount. Year series are gap-free over [min, max] so the line
    charts don't imply activity in years that simply have no bin."""
    total: int
    collected_by_year: list[tuple[int, int]]      # (year, #specimens) by collecting date
    identified_by_year: list[tuple[int, int]]     # (year, #specimens) by identification date
    accum_collected: list[tuple[int, int]]        # (year, cumulative distinct species) collecting
    accum_identified: list[tuple[int, int]]       # (year, cumulative distinct species) identifying
    phenology: list[int]                          # 12 months, #specimens by collecting month
    hosts: list[tuple[str, int]]                  # (host taxon, #specimens total), most-associated first
    # Per-host breakdown by biological relationship, for the stacked host bars: host name →
    # {relationship: #specimens}. `host_relationships` is the distinct relationship set
    # (most-frequent first) → one coloured, stacked series each.
    host_breakdown: dict[str, dict[str, int]]
    host_relationships: list[str]
    undated_collected: int                        # specimens with no parseable collecting year
    undated_identified: int                       # specimens with no parseable identification year


def _fill_years(counts_by_year: dict[int, int]) -> list[tuple[int, int]]:
    """Sorted (year, count), with every intervening year present at 0."""
    if not counts_by_year:
        return []
    lo, hi = min(counts_by_year), max(counts_by_year)
    return [(y, counts_by_year.get(y, 0)) for y in range(lo, hi + 1)]


def _accumulate(first_seen: dict[int, int]) -> list[tuple[int, int]]:
    """Cumulative distinct-species curve from {taxon_id: first-seen year}."""
    per_year: dict[int, int] = defaultdict(int)
    for y in first_seen.values():
        per_year[y] += 1
    out, run = [], 0
    for y in sorted(per_year):
        run += per_year[y]
        out.append((y, run))
    return out


def dashboard(session: Session, filters: list[dict] | None = None,
              *, combine: str = "and", id_scope=("current",), host_limit: int = 15,
              observations: bool = False) -> Dashboard:
    """Build the dashboard series for the specimens matching ``filters``."""
    rows = query_records(session, filters, observations=observations, combine=combine, id_scope=id_scope)
    coll_year: dict[int, int] = defaultdict(int)
    ident_year: dict[int, int] = defaultdict(int)
    phenology = [0] * 12
    first_coll: dict[int, int] = {}     # taxon_id → earliest collecting year
    first_ident: dict[int, int] = {}    # taxon_id → earliest identification year
    hosts: dict[str, int] = defaultdict(int)
    host_by_rel: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    undated_c = undated_i = 0

    for r in rows:
        cy = _iso_year(r.event_date)
        if cy is not None:
            coll_year[cy] += 1
        else:
            undated_c += 1
        iy = _iso_year(r.date_identified)
        if iy is not None:
            ident_year[iy] += 1
        else:
            undated_i += 1
        m = _iso_month(r.event_date)
        if m is not None:
            phenology[m - 1] += 1
        if r.taxon_id and (r.taxon_rank or "").lower() in _SPECIES_GROUP_RANKS:
            if cy is not None:
                first_coll[r.taxon_id] = min(cy, first_coll.get(r.taxon_id, cy))
            if iy is not None:
                first_ident[r.taxon_id] = min(iy, first_ident.get(r.taxon_id, iy))
        for host in r.hosts:
            rel, name = host[0], host[1]
            if name:
                hosts[name] += 1
                host_by_rel[name][rel or "association"] += 1

    top_hosts = sorted(hosts.items(), key=lambda kv: (-kv[1], kv[0]))[:host_limit]
    top_names = [n for n, _ in top_hosts]
    # distinct relationships across the shown hosts, most-frequent first (stable colours).
    rel_totals: dict[str, int] = defaultdict(int)
    for n in top_names:
        for rel, c in host_by_rel[n].items():
            rel_totals[rel] += c
    host_relationships = [r for r, _ in
                          sorted(rel_totals.items(), key=lambda kv: (-kv[1], kv[0]))]
    return Dashboard(
        total=len(rows),
        collected_by_year=_fill_years(coll_year),
        identified_by_year=_fill_years(ident_year),
        accum_collected=_accumulate(first_coll),
        accum_identified=_accumulate(first_ident),
        phenology=phenology,
        hosts=top_hosts,
        host_breakdown={n: dict(host_by_rel[n]) for n in top_names},
        host_relationships=host_relationships,
        undated_collected=undated_c,
        undated_identified=undated_i,
    )
