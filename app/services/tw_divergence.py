"""One per-specimen divergence report, merged from the four results a Check produces.

Single owner of "which specimens need attention on TaxonWorks, and why". Pure: no DB, no
network; the UI only renders it and the diagram counts read it.

D1 — *Diverged* means anything differs for a specimen that is on TaxonWorks: a compared DwC
field, an association (missing / only on TW / host differs), a tag or data attribute (on the
specimen, its event or one of its associations), media missing on TW, or a duplicate catalog
number. Synced means nothing at all differs *and* every comparison could be made.

D11 — each specimen on TaxonWorks counts in exactly one state, first match wins:
leaked > diverged > not_fully_checked > synced. In the *list* a specimen still appears under
every kind it has a problem of (`under`).

D10 — a whole kind that could not be checked is reported once (`failed`), never per
specimen, and no specimen is synced while any kind failed. A missing (None) result is
legal only for a kind in `failed`: otherwise it would silently read as "nothing differs".
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from app.services.tw_annotation_compare import AnnotationCompareResult, AnnotationFinding
from app.services.tw_association_compare import AssociationCompareResult
from app.services.tw_compare import CompareResult, edit_url, split_field_diff
from app.services.tw_media_compare import MediaCompareResult, SpecimenMediaGap

STATES = ("leaked", "diverged", "not_fully_checked", "synced")
KINDS = ("duplicate", "leaked", "field", "association", "annotation", "media",
         "not_checked", "confirmed_note")          # heading order (D5)
RED_KINDS = frozenset({"duplicate", "field", "association", "annotation", "media"})
KIND_LABEL = {"association": "Associations", "annotation": "Tags and data attributes",
              "media": "Media"}                      # for failed sub-checks (D10)

_CATEGORY = {
    "missing_on_tw": "missing on TaxonWorks",
    "only_on_tw": "only on TaxonWorks",
    "value_differs": "value differs",
    "unlinked_on_tw": "on TaxonWorks under a term not linked here",
}
_NOUN = {"tag": "tag", "data_attribute": "data attribute"}


@dataclass(frozen=True)
class Problem:
    kind: str                 # one of KINDS
    text: str
    tw_url: str | None = None # deep link for this problem, when it has its own record
    privacy: bool = False     # leaked: confidential (True) vs no longer eligible
    field: str = ""           # a compared field, with its two values ("" = empty)
    here: str = ""
    there: str = ""
    names: tuple[str, ...] = ()   # taxon names inside `text`, for italics


@dataclass(frozen=True)
class SpecimenDivergence:
    catalog_number: str
    # None when the compare saw a catalog number the Check's first local read did not
    # (created while TaxonWorks was being queried): rendered as "no longer in the local
    # database", never dropped.
    collection_object_id: int | None
    tw_object_id: int | None  # None only for a duplicate (several records)
    state: str                # one of STATES
    problems: tuple[Problem, ...]


@dataclass(frozen=True)
class DivergenceReport:
    specimens: tuple[SpecimenDivergence, ...]   # every in-scope specimen on TW, by catalog number
    failed: tuple[tuple[str, str], ...]          # (KIND_LABEL value, cause), D10
    notes: tuple[str, ...]                       # report-level muted lines
    media_gaps: dict[str, SpecimenMediaGap]      # catalog number -> gap (for "Prepare files")

    def catalog_numbers(self, state: str) -> tuple[str, ...]:
        return tuple(s.catalog_number for s in self.specimens if s.state == state)

    def count(self, state: str) -> int:
        return len(self.catalog_numbers(state))

    def under(self, kind: str) -> tuple[SpecimenDivergence, ...]:
        """Specimens with >=1 problem of `kind`; for "leaked", privacy rows first."""
        rows = [s for s in self.specimens if any(p.kind == kind for p in s.problems)]
        if kind == "leaked":
            rows.sort(key=lambda s: not any(p.kind == "leaked" and p.privacy
                                            for p in s.problems))
        return tuple(rows)


def _field_problem(diff: str) -> Problem:
    parts = split_field_diff(diff)
    if parts is None:
        return Problem("field", diff)
    field, x, y = parts
    return Problem("field", f"{field} — here: {x or '(empty)'} · TaxonWorks: {y or '(empty)'}",
                   field=field, here=x, there=y)


def _annotation_text(where: str, f: AnnotationFinding) -> str:
    vals = " · ".join(v for v in (
        f"here: {f.local_value}" if f.local_value else "",
        f"TaxonWorks: {f.tw_value}" if f.tw_value else "") if v)
    return (f"{where} {_NOUN[f.kind]} {f.name}: {_CATEGORY[f.category]}"
            + (f" — {vals}" if vals else ""))


def build_divergence_report(
    *,
    local_ids: Mapping[str, int],
    tw_ids: Mapping[str, int],
    compare: CompareResult,
    annotations: AnnotationCompareResult | None,
    associations: AssociationCompareResult | None,
    media: MediaCompareResult | None,
    failed: Mapping[str, str],
) -> DivergenceReport:
    for kind, res in (("annotation", annotations), ("association", associations),
                      ("media", media)):
        if res is None and kind not in failed:
            raise ValueError(f"no {kind} compare result and no {kind} failure — "
                             f"its collection objects would read as synced")
    leaked_by = {lk.catalog_number: lk for lk in compare.leaked}
    population = (set(compare.synced) | {d.catalog_number for d in compare.diverged}
                  | set(compare.on_tw_not_compared) | set(leaked_by)
                  | {g.catalog_number for g in compare.duplicates})
    probs: dict[str, list[Problem]] = {cn: [] for cn in population}
    fallback_tw: dict[str, int] = {}

    def add(cn: str, p: Problem) -> None:
        if cn in probs:                      # out-of-scope findings are dropped
            probs[cn].append(p)

    for g in compare.duplicates:
        for tid, code in zip(g.tw_object_ids, g.institution_codes):
            add(g.catalog_number, Problem(
                "duplicate", f"TaxonWorks record {tid} ({code or 'no namespace'})",
                tw_url=edit_url(tid)))
    for lk in compare.leaked:
        fallback_tw[lk.catalog_number] = lk.tw_object_id
        cause = "confidential here" if lk.privacy else "no longer eligible"
        add(lk.catalog_number, Problem("leaked", f"{cause} — {'; '.join(lk.reasons)}",
                                       privacy=lk.privacy))
        for d in lk.field_diffs:
            add(lk.catalog_number, _field_problem(d))
    for d in compare.diverged:
        fallback_tw[d.catalog_number] = d.tw_object_id
        for diff in d.field_diffs:
            add(d.catalog_number, _field_problem(diff))
    for cn, note in compare.field_notes:
        add(cn, Problem("confirmed_note", note))
    for cn in compare.on_tw_not_compared:
        add(cn, Problem("not_checked", "fields not compared — TaxonWorks returned no field values"))

    if associations is not None:
        for rows, fmt in (
            (associations.to_add, lambda r: f"missing on TaxonWorks: {r.relationship} → {r.host}"),
            (associations.only_on_tw, lambda r: f"only on TaxonWorks: {r.relationship} → {r.host}"),
            (associations.host_differs, lambda r: (
                f"host differs: {r.relationship} → here {r.host}, TaxonWorks {r.tw_host}"
                + (f" ({r.reason})" if r.reason else ""))),
        ):
            for r in rows:
                add(r.catalog_number, Problem("association", fmt(r), tw_url=edit_url(r.tw_specimen_id),
                                              names=tuple({r.host, r.tw_host} - {None, ""})))
                # The row's own tags / data attributes and notes, listed with it.
                for line in r.annotations:
                    add(r.catalog_number, Problem("association", "  with " + line))
                for note in r.notes:
                    add(r.catalog_number, Problem("association", "  note: " + note))
        for r in associations.cant_compare:
            add(r.catalog_number, Problem(
                "not_checked",
                f"association not compared: {r.relationship} → {r.host} — {r.reason}", names=(r.host,)))
        for r in associations.confirmed_with_notes:
            add(r.catalog_number, Problem(
                "confirmed_note",
                f"confirmed: {r.relationship} → {r.host} — {'; '.join(r.notes)}", names=(r.host,)))
        for af in associations.annotation_findings:
            add(af.catalog_number, Problem(
                "annotation", _annotation_text(f"association {af.association}", af.finding),
                tw_url=edit_url(af.tw_specimen_id)))
    if annotations is not None:
        for f in annotations.findings:
            add(f.catalog_number, Problem(
                "annotation", _annotation_text(f.target, f),
                tw_url=edit_url(f.tw_object_id)))

    media_gaps: dict[str, SpecimenMediaGap] = {}
    if media is not None:
        for gap in media.gaps:
            if gap.catalog_number not in probs:
                continue
            media_gaps[gap.catalog_number] = gap
            names = lambda ms: [m.original_filename or f"file {m.media_id}" for m in ms]
            up = [m for m in gap.local_only if not m.missing_on_disk]
            if up:
                add(gap.catalog_number, Problem(
                    "media", f"{len(up)} file(s) not on TaxonWorks: {', '.join(names(up))}",
                    tw_url=gap.edit_url))
            for n in names([m for m in gap.local_only if m.missing_on_disk]):
                add(gap.catalog_number, Problem("media", f"recorded but missing on disk: {n}"))

    specimens = []
    for cn in sorted(probs):
        ps = tuple(sorted(probs[cn], key=lambda p: KINDS.index(p.kind)))
        kinds = {p.kind for p in ps}
        if cn in leaked_by:
            state = "leaked"
        elif kinds & RED_KINDS:
            state = "diverged"
        elif "not_checked" in kinds or failed:
            state = "not_fully_checked"
        else:
            state = "synced"
        tw_id = None if "duplicate" in kinds else tw_ids.get(cn, fallback_tw.get(cn))
        specimens.append(SpecimenDivergence(cn, local_ids.get(cn), tw_id, state, ps))

    notes: list[str] = []
    terms: list[str] = []
    for res in (annotations, associations):
        for t in (res.unverified_terms if res is not None else ()):
            if t not in terms:
                terms.append(t)
    if terms:
        notes.append("Not compared — link not verified on this instance: " + ", ".join(terms))
    # These counts come from the sub-checks' collection-wide passes, not the taxon scope.
    if media is not None and media.tw_only_count:
        notes.append(f"{media.tw_only_count} file(s) on TaxonWorks have no matching local file "
                     f"— nothing to act on here (whole collection).")
    if associations is not None:
        for count, what in (
                (associations.not_on_tw_count,
                 "association(s) on collection objects not on TaxonWorks yet — export them first"),
                (associations.numberless_count,
                 "association(s) on collection objects without a catalog number — never exported"),
                (associations.taxon_subject_count,
                 "association(s) with a taxon as subject — not compared")):
            if count:
                notes.append(f"Not compared: {count} {what} (whole collection).")

    order = list(KIND_LABEL)        # ValueError (order.index) on an unknown kind: loud
    amb = sorted({c for res in (annotations, associations, media) if res is not None
                  for c in res.ambiguous_catalog_numbers} & set(probs))
    if amb:
        notes.append("Not compared — catalog number held by more than one TaxonWorks record "
                     "(tags, data attributes, associations and media): " + ", ".join(amb))

    failed_t = tuple((KIND_LABEL[k], c) for k, c in sorted(
        failed.items(), key=lambda kc: order.index(kc[0])))
    return DivergenceReport(tuple(specimens), failed_t, tuple(notes), media_gaps)
