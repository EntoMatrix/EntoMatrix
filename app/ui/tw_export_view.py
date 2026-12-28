"""What the TaxonWorks page shows for "Not uploaded": what has to be fixed before the export, or
the specimens that are ready.

What goes into the file, what blocks it and whether the export may run are decided by
`tw_export_preview.build_export_preview` (the single owner); this module says it: one short
sentence per problem and the button that helps (`problems`, pure), and the list. The buttons'
handlers are the page's (`tw_sync_tab`).
"""
from __future__ import annotations

import html
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime

from nicegui import ui

import app.services.taxa as taxa_svc
import app.ui.record_summary as rs
from app.services.dwc_export import ExportResult
from app.services.explore import SpecimenRow
from app.services.identifiers import catalog_label
from app.services.tw_export_preview import ExportPreview
from app.services.tw_sync import NameCheck
from app.ui.form_section import boxed_button

SHOWN = 25
_SOFT = "color:var(--tp-base-soft)"
_RED_TEXT = "text-negative"

CSS = """<style>
.tw-warn { display:grid; grid-template-columns:24px minmax(0,1fr) auto; gap:2px 12px; align-items:center;
    width:100%; border-top:1px solid var(--tp-base-muted); padding:11px 0; }
.tw-warn > .q-icon { color:var(--tp-warning); }
.tw-warn .sub { grid-column:2; font-size:.85rem; color:var(--tp-base-soft); overflow-wrap:anywhere; }
.tw-warn .act { grid-column:3; grid-row:1/3; display:flex; gap:8px; }
.tw-row { border-top:1px solid var(--tp-base-muted); padding:8px 0; width:100%; }
</style>"""


@dataclass(frozen=True)
class Fix:
    """One thing in the way of the export. ``text`` is HTML (a name in italics)."""
    text: str
    sub: str = ""
    action: str = "recheck"     # create | taxon | specimen(s) | collection | terms | recheck
    target: object = None       # taxon id, or catalog number(s)


def specimens(n: int) -> str:
    return f"{n} collection object{'s' * (n != 1)}"


def _name_fix(c: NameCheck, n: int) -> Fix:
    name = taxa_svc.render_full_name(c.local_name, authorship=c.local_authorship, taxon_rank=c.local_rank)
    there = "; ".join(" ".join(x for x in (d.cached, d.authorship, f"({d.rank})" if d.rank else "") if x)
                      for d in c.candidates)
    sub = " · ".join(x for x in (specimens(n), there and "there: " + there, *c.notes) if x)
    return {
        "missing": Fix(f"{name} is not on TaxonWorks", sub, "create"),
        "ambiguous": Fix(f"{name} has {len(c.candidates) or 'several'} matches on TaxonWorks", sub, "taxon", c.taxon_id),
        "rank_mismatch": Fix(f"{name} has another rank on TaxonWorks", sub, "taxon", c.taxon_id),
        "error": Fix(f"{name} could not be looked up", sub),        # never "missing": nobody knows
    }[c.status]


_NO_CODE = "The collection has no "


def problems(preview: ExportPreview, result: ExportResult) -> list[Fix]:
    """Everything that blocks the export, in the order to fix it. Empty = nothing does."""
    out = [_name_fix(c, preview.waiting.get(c.taxon_id, 0)) for c in preview.blocking_names]
    if n := len(preview.unchecked_taxa):
        out.append(Fix(f"{n} name{'s were' if n > 1 else ' was'} not looked up",
                       specimens(sum(preview.waiting.get(t, 0) for t in preview.unchecked_taxa))))
    alike: dict[str, list[str]] = {}            # one line per problem, not per specimen
    for cn, messages in preview.rejected:
        for m in messages:
            # A code this collection lacks, said of its own objects or of moved ones: one problem.
            if " collection has no " in m or " collection it is in has no " in m:
                m = _NO_CODE + (m.partition(" has no ")[2].partition(";")[0] or "code")
            alike.setdefault(m, []).append(cn)
    for m, cns in alike.items():
        if m.startswith(_NO_CODE):
            out.append(Fix(html.escape(m), specimens(len(cns)), "collection"))
        elif m.startswith("occurrenceID: "):        # the collection that gave the first number lacks a code
            out.append(Fix("Another collection has no codes", m, "collection"))
        elif len(cns) == 1:
            out.append(Fix(f'<span class="rs-cat">{html.escape(cns[0])}</span> has a value TaxonWorks would reject',
                           m, "specimen", cns[0]))
        else:
            out.append(Fix(f"{specimens(len(cns))} have a value TaxonWorks would reject", m, "specimens", tuple(cns)))
    out += [Fix(f"The term “{html.escape(name)}” cannot be sent", why, "terms")
            for name, why in (*result.annotation_blocked, *preview.term_problems)]
    if preview.terms_error:
        out.append(Fix("The tags and data attributes could not be checked", preview.terms_error))
    if not out and not preview.can_export:          # a reason this list does not know
        out = [Fix(html.escape(r)) for r in preview.block_reasons]
    return out


def exported_line(at: datetime, n: int) -> str:
    return f"File with {specimens(n)} saved at {at:%H:%M}"


def plan_is_current(started_generation: int, current_generation: int) -> bool:
    """Whether a finished Check's export plan may be stored: only if nothing that makes
    it stale (scope or collection change, a save elsewhere) happened while it ran."""
    return started_generation == current_generation


def warn(text: str, sub: str = ""):
    """One warning: a sentence, what it is about, and on the right the slot for its buttons."""
    with ui.element("div").classes("tw-warn"):
        ui.icon("error_outline", size="22px")
        ui.html(f"<span>{text}</span>")
        buttons = ui.element("div").classes("act")
        ui.label(sub).classes("sub")
    return buttons


def render_fixes(fixes: list[Fix], actions: Mapping[str, tuple[tuple[str, str, Callable], ...]]) -> None:
    """``actions``: for each `Fix.action` its buttons (text, icon, handler(target))."""
    for f in fixes:
        with warn(f.text, f.sub):
            for text, icon, handler in actions[f.action]:
                boxed_button(text, icon, lambda _e, h=handler, t=f.target: h(t))


def render_rows(entries: list[tuple[str | None, SpecimenRow | None, tuple[str, ...]]],
                on_open_specimen: Callable[[int], None] | None = None) -> None:
    """(catalog number, row, lines under it). A row that is gone is said, never dropped."""
    def draw(some) -> None:
        for cn, row, lines in some:
            with ui.element("div").classes("tw-row"):
                if row is None:
                    ui.label(f"{catalog_label(cn)} — no longer in the local database")
                else:
                    el = ui.html(rs.explore_row_html(row))
                    if on_open_specimen:
                        el.classes("cursor-pointer").on("click", lambda _e, i=row.co_id: on_open_specimen(i))
                for line in lines:
                    ui.label(line).classes("text-sm").style(_SOFT)

    draw(entries[:SHOWN])
    if len(entries) > SHOWN:
        with ui.column().classes("w-full gap-0") as rest:
            def more() -> None:
                rest.clear()
                with rest:
                    draw(entries[SHOWN:SHOWN + 200])
                    if len(entries) > SHOWN + 200:
                        ui.label(f"{len(entries) - SHOWN - 200} more: see Explore").classes("text-sm").style(_SOFT)
            ui.button(f"{len(entries) - SHOWN} more", icon="expand_more", on_click=more).props("flat dense no-caps")


def render_warnings(result: ExportResult) -> None:
    """What nobody but the user can check: a name in a text, and the namespaces of objects that moved and have no number in
    their collection yet (there is no way to ask TaxonWorks for them)."""
    if result.still_named:
        warn("The name of a collector who is not to be named may still be in a text",
             ", ".join(f"{column} ({specimens(n)})" for column, n in result.still_named)
             + " · recordedBy is empty · does not block the export")
    for name, n in result.namespaces:
        warn(f"TaxonWorks needs a namespace with the short name “{html.escape(name)}”",
             f"{specimens(n)} with a number from there · without it TaxonWorks rejects these rows · "
             "the app cannot check it · does not block the export")


def render_details(result: ExportResult, advisory: list[NameCheck]) -> None:
    """What the file says otherwise than the record, and notes on names. Never blocks, so closed."""
    lines = [f"{cn}: {note}" for cn, notes in result.redacted for note in notes]
    lines += [f"{c.local_name}: {'; '.join(c.notes)}" for c in advisory]
    if result.annotation_columns:
        lines.append("Tags and data attributes in the file: " + ", ".join(c.header for c in result.annotation_columns))
    lines += [f"{name} stays here, it is only a local term ({specimens(n)})" for name, n in result.annotation_local_only]
    if not lines:
        return
    n = len(result.redacted)
    title = "About this file" + (f": {n} without the collector's name" if n else "")
    with ui.expansion(title, icon="info_outline").props("dense").classes("w-full"):
        for line in lines:
            ui.label(line).classes("text-sm").style(_SOFT)
