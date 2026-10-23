"""The TaxonWorks Export step's preview: summary badges and the three specimen headings.

Renders a `tw_export_preview.ExportPreview` and nothing else: which specimens go into the
file, which block it and why, and whether the export may run are decided by
`tw_export_preview.build_export_preview` (the single owner); this module only draws it
(CLAUDE.md §6 — UI thin). The header and the action column (Export button, block reasons,
"Next: upload in TaxonWorks") stay in `tw_sync_tab`, which owns their handlers; so does the
Names block, which needs the tab's Reconcile actions.

Layout (spec `docs/superpowers/specs/2026-10-23-tw-export-step-design.md`, D4–D8):

- summary badges via `tw_sync_tab._status_badge`; the two red ones only when non-zero;
- the redacted-collector note, when it applies;
- three headings, always in their slot (D6 variety B): Ready to export (no bar), Name blocks
  export and Value TaxonWorks would reject (red, 3px negative bar, the reason or the
  `dwc_export._validate_row` messages under each row). An empty heading is one line: a
  green `check_circle` and a muted "none".

Withheld and already-on-TaxonWorks specimens are counts only, never listed. Imports the tab
and `tw_divergence_view` as *modules* (attribute access at call time): they import each other.
"""
from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime

from nicegui import ui

import app.ui.record_summary as rs
import app.ui.tw_divergence_view as tw_divergence_view
import app.ui.tw_sync_tab as tab
from app.services.dwc_export import ExportResult
from app.services.explore import SpecimenRow
from app.services.tw_export_preview import ExportPreview

_SOFT = "color:var(--tp-base-soft)"

_HEADING = {
    "ready": "Ready to export",
    "names": "Name blocks export",
    "rejected": "Value TaxonWorks would reject",
}


def heading_slots(preview: ExportPreview) -> tuple[tuple[str, int], ...]:
    """`(slot, count)` for the three headings, always all three and in this order."""
    return (("ready", len(preview.ready)),
            ("names", len(preview.name_blocked)),
            ("rejected", len(preview.rejected)))


def _count(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def exported_line(at: datetime, n: int, filename: str) -> str:
    """The quiet line under "Next: upload in TaxonWorks" after an export."""
    return f"✓ Exported {at:%H:%M} · {_count(n, 'specimen', 'specimens')} · {filename}"


def plan_is_current(started_generation: int, current_generation: int) -> bool:
    """Whether a finished Check's export plan may be stored: only if nothing that makes
    it stale (scope or collection change, a save elsewhere) happened while it ran."""
    return started_generation == current_generation


def render_summary(preview: ExportPreview, result: ExportResult) -> None:
    """Summary badges and the redacted-collector note."""
    with ui.row().classes("gap-3 items-center flex-wrap"):
        tab._status_badge(tab._ICON_NOT_UPLOADED, "primary",
                          f"{len(preview.ready)} ready to export")
        tab._status_badge(tab._ICON_REMOTE_ONLY, "grey",
                          f"{preview.already_on_tw} already on TaxonWorks")
        # Withheld = left out by `export_decision` (privacy, certainty or identity) — not
        # a leak, so not the padlock-open icon.
        tab._status_badge("remove_circle_outline", "grey", f"{preview.withheld} withheld")
        if preview.n_blocking_names:
            tab._status_badge(tab._ICON_DIVERGED, "negative",
                              _count(preview.n_blocking_names, "name blocks the export",
                                     "names block the export"))
        # Counts values (problems), like the block reason — a specimen may have several.
        n_values = sum(len(msgs) for _cn, msgs in preview.rejected)
        if n_values:
            tab._status_badge(tab._ICON_DIVERGED, "negative",
                              _count(n_values, "value TaxonWorks would reject",
                                     "values TaxonWorks would reject"))
    if result.redacted:
        ui.label(
            f"{len(result.redacted)} row(s) export with the collector's name removed."
        ).classes("text-sm mt-2")
        with ui.expansion(f"Show details ({len(result.redacted)})").classes("w-full"):
            for cat, notes in result.redacted:
                for note in notes:
                    ui.label(f"{cat} — {note}").classes("text-xs").style(_SOFT)


def _render_row(catalog: str, summary: SpecimenRow | None, lines: tuple[str, ...],
                *, red: bool) -> None:
    bar = "border-left:3px solid var(--q-negative)" if red else ""
    with ui.column().classes("w-full gap-0 py-1 pl-2").style(bar):
        if summary is not None:
            ui.html(rs.explore_row_html(summary)).classes("w-full min-w-0")
        else:                             # vanished since the Check — say so, never drop it
            ui.label(f"{catalog} — no longer in the local database").classes("text-sm")
        for line in lines:
            ui.label(line).classes(f"text-xs {tw_divergence_view._RED_TEXT}")


def render_export_preview(preview: ExportPreview, *,
                          rows: Mapping[str, SpecimenRow]) -> None:
    """The three headings with full rows; `rows` is keyed by catalog number and holds
    only the working collection's specimens (the caller maps them through the Check's
    `local_ids`)."""
    entries = {
        "ready": [(cn, ()) for cn in preview.ready],
        "names": [(cn, (reason,)) for cn, reason in preview.name_blocked],
        "rejected": list(preview.rejected),
    }
    for slot, n in heading_slots(preview):
        red = slot != "ready"
        with ui.row().classes("w-full items-center gap-2 mt-3 no-wrap"):
            if not n:
                ui.icon("check_circle").props("color=positive size=18px")
                ui.label(_HEADING[slot]).classes("section-label").style(_SOFT)
                ui.label("none").classes("text-xs").style(_SOFT)
                continue
            ui.icon(tab._ICON_DIVERGED if red else tab._ICON_NOT_UPLOADED) \
                .props(f"color={'negative' if red else 'primary'} size=18px")
            # `section-label` sets its own muted colour; `!` lets the red win.
            ui.label(f"{_HEADING[slot]} ({n})").classes(
                "section-label" + (" !text-red-600 dark:!text-red-400" if red else ""))
        if not n:
            continue
        with ui.column().classes("w-full gap-1"):
            for cn, lines in entries[slot]:
                _render_row(cn, rows.get(cn), tuple(lines), red=red)
