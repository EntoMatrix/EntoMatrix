"""The TaxonWorks compare report: which specimens differ, and in what.

Renders a `tw_divergence.DivergenceReport` and nothing else: what differs, and why, is decided
by `tw_divergence.build_divergence_report` (the single owner).

What needs doing comes first and is all that is open: records that should not be on TaxonWorks,
then specimens that differ, each **once** with everything about it, then those not fully checked.
What is fine is one line. A field shows its two values side by side, because either side may be
the wrong one: every specimen has "Edit here" and "TaxonWorks". Build detail: docs/design.md.

This module and `tw_sync_tab` import each other as *modules* (attribute access at call time), so
neither needs the other fully initialised at import.
"""
from __future__ import annotations

import asyncio
import html
import re
from collections.abc import Callable

from nicegui import ui

import app.services.taxa as taxa_svc
import app.services.tw_compare as tw_compare
import app.services.tw_media_compare as tw_media_compare
import app.ui.record_summary as rs
import app.ui.tw_sync_tab as tab
from app.services.explore import SpecimenRow, specimen_rows_by_id
from app.services.tw_divergence import DivergenceReport, Problem, SpecimenDivergence
from app.ui.form_section import boxed_button

# What each check is called, in the lines of a specimen and where it found nothing.
_KIND_NAME = {
    "duplicate": "Catalog number", "leaked": "Reason", "field": "Fields", "association": "Associations",
    "annotation": "Tags and data attributes", "media": "Media", "not_checked": "Not checked",
    "confirmed_note": "Note",
}
_CHECKS = ("field", "association", "annotation", "media")

_SOFT = "color:var(--tp-base-soft)"
# #166 — nothing on TaxonWorks is not the same as "nothing differs"; the two must never
# share one message, or an empty compare reads as a positive result.
EMPTY_TEXT = "No specimens in scope are on TaxonWorks yet — nothing was compared."
# Red text: the tab's own `text-red-600`, lifted to red-400 on the dark surface where 600
# falls under ~3:1 contrast (the app's `dark:` variant pattern).
_RED_TEXT = "text-red-600 dark:text-red-400"

CSS = """<style>
.dv-item { display:grid; grid-template-columns:minmax(0,1fr) auto; gap:4px 16px; align-items:center;
    width:100%; border-top:1px solid var(--tp-base-muted); padding:10px 0; }
.dv-lines { grid-column:1/-1; display:grid; grid-template-columns:auto minmax(0,1fr); gap:4px 20px;
    align-items:baseline; }
.dv-k { font-size:.85rem; color:var(--tp-base-soft); }
.dv-v { display:flex; flex-wrap:wrap; gap:2px 28px; align-items:baseline; min-width:0; overflow-wrap:anywhere; }
.dv-s { font-size:.8rem; color:var(--tp-base-soft); margin-right:6px; }
.dv-x { font-weight:600; } .dv-none { color:var(--tp-base-soft); font-style:italic; }
</style>"""


def _s(n: int) -> str:
    return f"{n} specimen{'s' * (n != 1)}"


def headline(state: str, n: int, *, confidential: int = 0) -> str:
    if state == "leaked":
        return f"{_s(n)} should not be on TaxonWorks" + (
            f", {confidential} of them confidential" if confidential and confidential < n
            else ", confidential here" if confidential else "")
    if state == "diverged":
        return f"{_s(n)} differ{'s' * (n == 1)}"
    if state == "not_fully_checked":
        return f"{_s(n)} not fully checked. Run Check again."
    return f"{_s(n)} match{'es' * (n == 1)}"


def _confidential(rows) -> int:
    """How many of `rows` leaked for a privacy reason (the rest: no longer eligible)."""
    return sum(any(p.kind == "leaked" and p.privacy for p in s.problems) for s in rows)


def clean_checks(report: DivergenceReport) -> list[str]:
    """The checks that ran and found nothing. One that failed is never among them (D10)."""
    failed = {name for name, _cause in report.failed}
    return [_KIND_NAME[k] for k in _CHECKS
            if report.specimens and not report.under(k) and _KIND_NAME[k] not in failed]


def _load_summaries(session_factory, report: DivergenceReport) -> dict[int, SpecimenRow]:
    """Every listed specimen, in ONE session for the whole report."""
    ids = {s.collection_object_id for s in report.specimens
           if s.problems and s.collection_object_id is not None}
    if not ids:
        return {}
    with session_factory() as s:
        return specimen_rows_by_id(s, ids)


def _prepare_button(gap) -> None:
    """Stage one specimen's missing files for drag-and-drop into TaxonWorks (#149 step 1.6).
    TaxonWorks has no import path for media, so nothing here pushes bytes anywhere."""
    async def _prepare(gap=gap) -> None:
        # #164 — stage_for_upload() copies files with shutil.copy2, real blocking disk
        # I/O; off the event loop the same way ensure_md5's disk reads were (#155), or a
        # specimen with several large media files freezes the UI for every connected
        # client while "Prepare files" runs.
        try:
            folder, skipped = await asyncio.to_thread(
                tw_media_compare.stage_for_upload, gap)
        except OSError as exc:
            ui.notify(f"Could not stage the files: {exc}", type="negative")
            return
        tw_media_compare.open_folder(folder)
        if skipped:
            # #159 — a gap file whose on-disk bytes are missing is a real integrity
            # problem; never fold it into a success notice (CLAUDE.md "never skip
            # silently").
            names = ", ".join(m.original_filename or f"file {m.media_id}" for m in skipped)
            ui.notify(
                f"Copied to {folder}, but {len(skipped)} file(s) could not be found on "
                f"disk and were skipped: {names}",
                type="warning", multi_line=True, timeout=8000,
            )
        else:
            ui.notify(
                f"Files copied to {folder} — opening the folder so you can drag them "
                f"into TaxonWorks.",
                type="positive", multi_line=True,
            )
    ui.button("Prepare files", icon="folder_open", on_click=_prepare) \
        .props("flat dense no-caps size=sm")


def _name_html(text: str) -> str:
    """A name as one string (what TaxonWorks gives), its author roman. The rank is not known;
    a single word with the ending of a family group is not italic."""
    name, author = taxa_svc.split_scientific_name_authorship(text)
    family = re.fullmatch(r"\w+(idae|inae|ini|ina|oidea|aceae|oideae|ales)", name)
    return taxa_svc.scientific_name_html(name, "family" if family else "species", author)


def _value(field: str, value: str) -> str:
    if not value:
        return '<span class="dv-none">empty</span>'
    text = _name_html(value) if field == "scientificName" else html.escape(value)
    return f'<span class="dv-x">{text}</span>'


def _text(p: Problem) -> str:
    """The sentence as HTML, taxon names in italics. In one pass: a name may contain another."""
    names = sorted((n for n in p.names if n), key=len, reverse=True)
    if not names:
        return html.escape(p.text)
    parts = re.split("(" + "|".join(map(re.escape, names)) + ")", p.text)
    return "".join(_name_html(x) if x in names else html.escape(x) for x in parts)


def _line(p: Problem) -> None:
    if p.field:
        ui.label(p.field).classes("dv-k")
        ui.html(f'<span><span class="dv-s">here</span>{_value(p.field, p.here)}</span>'
                f'<span><span class="dv-s">TaxonWorks</span>{_value(p.field, p.there)}</span>').classes("dv-v")
        return
    ui.label(_KIND_NAME[p.kind]).classes("dv-k")
    with ui.element("div").classes("dv-v"):
        ui.html(_text(p)).classes(_RED_TEXT if p.kind == "leaked" else "")
        if p.kind == "duplicate" and p.tw_url:              # one record each
            ui.link("Open", p.tw_url, new_tab=True)


def _item(spec: SpecimenDivergence, summary: SpecimenRow | None, report: DivergenceReport,
          on_open_specimen: Callable[[int], None] | None) -> None:
    with ui.element("div").classes("dv-item"):
        if summary is not None:
            ui.html(f'<span class="rs-cat">{html.escape(spec.catalog_number)}</span>&nbsp; ' + rs.name_html(
                summary.taxon_name or summary.taxon_label, summary.taxon_rank, summary.authorship,
                summary.identification_qualifier)).classes("text-base min-w-0")
        else:                               # vanished since the Check — say so, never drop it
            ui.label(f"{spec.catalog_number} — no longer in the local database")
        with ui.row().classes("items-center gap-2 justify-end"):
            if spec.catalog_number in report.media_gaps and any(
                    p.kind == "media" and p.tw_url for p in spec.problems):
                _prepare_button(report.media_gaps[spec.catalog_number])
            if on_open_specimen and summary is not None:
                boxed_button("Edit here", "edit",
                             lambda _e, i=spec.collection_object_id: on_open_specimen(i))
            if spec.tw_object_id is not None:
                boxed_button("TaxonWorks", "open_in_new", lambda _e, i=spec.tw_object_id:
                             ui.navigate.to(tw_compare.edit_url(i), new_tab=True))
        with ui.element("div").classes("dv-lines"):
            for p in spec.problems:
                _line(p)


def render_divergence_report(
    report: DivergenceReport, *, session_factory,
    on_open_catalog_numbers: Callable[[list[str], str], None], label: str,
    on_open_specimen: Callable[[int], None] | None = None, state: str,
) -> None:
    """Draw the specimens of ``state``, the box chosen in the graph, into the current container."""
    for name, cause in report.failed:
        tab._status_line(tab._ICON_DIVERGED, "negative",
                         f"{name} could not be checked: {cause} — run Check again.",
                         classes=f"text-sm font-semibold {_RED_TEXT}")
    if not report.specimens:
        ui.label(EMPTY_TEXT).classes("text-sm").style(_SOFT)

    summaries = _load_summaries(session_factory, report)
    rows = [s for s in report.specimens if s.state == state]
    if state == "leaked":
        rows.sort(key=lambda s: not _confidential([s]))
    if rows and state != "synced":
        with ui.row().classes("w-full items-center gap-2 no-wrap pb-3"):
            ui.icon("error_outline", size="22px").style(
                f"color:var({'--tp-danger' if state == 'leaked' else '--tp-warning'})")
            ui.label(headline(state, len(rows), confidential=_confidential(rows))) \
                .classes("text-lg font-semibold")
            ui.space()
            boxed_button("Show in Explore", "travel_explore", lambda _e, r=rows, st=state:
                         on_open_catalog_numbers([s.catalog_number for s in r],
                                                 f"{label} — {headline(st, len(r))}"))
        with ui.column().classes("w-full gap-0"):
            for spec in rows:
                if spec.problems:           # none: only a check of all specimens failed, see above
                    _item(spec, summaries.get(spec.collection_object_id), report, on_open_specimen)

    if rows and state == "synced":
        with ui.row().classes("w-full items-center gap-2 no-wrap"):
            ui.icon("check_circle", size="22px").props("color=positive")
            ui.label(headline("synced", len(rows))).classes("text-lg font-semibold")
            ui.space()
            boxed_button("Show in Explore", "travel_explore", lambda _e: on_open_catalog_numbers(
                [s.catalog_number for s in rows], f"{label} — matches TaxonWorks"))
        noted = [s for s in rows if s.problems]
        if noted:
            with ui.expansion(headline("synced", len(noted)) + ", with a note", icon="info_outline") \
                    .props("dense").classes("w-full"):
                for spec in noted:
                    _item(spec, summaries.get(spec.collection_object_id), report, on_open_specimen)
    elif rows and (checks := clean_checks(report)):
        with ui.row().classes("w-full items-center gap-2 mt-2 no-wrap"):
            ui.icon("check_circle", size="22px").props("color=positive")
            ui.label(", ".join([checks[0], *(c[0].lower() + c[1:] for c in checks[1:])]) + ": no differences")
    for note in report.notes:
        ui.label(note).classes("text-sm mt-1").style(_SOFT)
