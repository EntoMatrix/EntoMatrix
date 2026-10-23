"""The Export step's decision, pure: what would be written, what blocks it, and why.

Fed by the one Check (`ExportResult`, the name pre-flight, the term pre-flight). Makes no
request and reads no database, so every rule here is testable by building the inputs.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from app.services.annotation_export import TermCheck
from app.services.dwc_export import ExportResult
from app.services.tw_sync import NameCheck

# Why a name blocks, by `NameCheck.status`. An "error" is a failed lookup, never "missing".
NAME_REASON = {
    "missing": "missing on TaxonWorks",
    "ambiguous": "several matches on TaxonWorks",
    "rank_mismatch": "rank differs on TaxonWorks",
    "error": "lookup failed — re-run the Check",
}


@dataclass(frozen=True)
class ExportPreview:
    ready: tuple[str, ...]                                   # catalog numbers, file order
    name_blocked: tuple[tuple[str, str], ...]                # (catalog number, reason)
    rejected: tuple[tuple[str, tuple[str, ...]], ...]        # (catalog number, messages)
    blocking_names: tuple[NameCheck, ...]
    term_problems: tuple[tuple[str, str], ...]               # (term name, reason)
    terms_error: str | None
    already_on_tw: int
    withheld: int
    can_export: bool
    block_reasons: tuple[str, ...]


def _count(n: int, one: str, many: str) -> str:
    return one if n == 1 else many.format(n=n)


def build_export_preview(
    result: ExportResult,
    *,
    taxon_of: Mapping[str, int],
    name_checks: Sequence[NameCheck],
    term_checks: Sequence[TermCheck] | None,
    terms_error: str | None,
    already_on_tw: int,
) -> ExportPreview:
    # Only names of this export's specimens count; a check for any other taxon is ignored.
    in_export = set(taxon_of.values())
    blocking = tuple(c for c in name_checks if c.blocks_export and c.taxon_id in in_export)
    by_taxon = {c.taxon_id: c for c in blocking}

    refused: dict[str, list[str]] = {}
    for p in result.refused:
        refused.setdefault(p.catalog_number, []).append(f"{p.column}: {p.message}")

    eligible = list(result.written) + [cn for cn in refused if cn not in result.written]
    name_blocked = tuple(
        (cn, NAME_REASON[by_taxon[taxon_of[cn]].status])
        for cn in eligible if cn in taxon_of and taxon_of[cn] in by_taxon)
    blocked_cns = {cn for cn, _ in name_blocked}
    ready = tuple(cn for cn in result.written if cn not in blocked_cns)

    term_problems = tuple((c.local_name, c.reason or "") for c in (term_checks or ()) if not c.ok)
    n_terms = len(result.annotation_blocked) + len(term_problems)

    reasons: list[str] = []
    if blocking:
        reasons.append(_count(len(blocking), "1 name blocks the export",
                              "{n} names block the export"))
    if result.refused:
        reasons.append(_count(len(result.refused),
                              "1 value TaxonWorks would reject blocks the export",
                              "{n} values TaxonWorks would reject block the export"))
    if n_terms:
        reasons.append(f"{n_terms} annotation term(s) block the export")
    if terms_error:
        reasons.append(f"Annotation terms could not be checked: {terms_error} — re-run the Check")
    if not reasons and not ready:
        reasons.append("Nothing new to export")

    return ExportPreview(
        ready=ready,
        name_blocked=name_blocked,
        rejected=tuple((cn, tuple(msgs)) for cn, msgs in refused.items()),
        blocking_names=blocking,
        term_problems=term_problems,
        terms_error=terms_error,
        already_on_tw=already_on_tw,
        withheld=len(result.withheld),
        can_export=not reasons,
        block_reasons=tuple(reasons),
    )
