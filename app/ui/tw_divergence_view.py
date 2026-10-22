"""The TaxonWorks compare report as ONE grouped list of specimens (layout "B").

Renders a `tw_divergence.DivergenceReport` and nothing else: which specimens diverge, under
which kind, and why, is decided by `tw_divergence.build_divergence_report` (the single
owner); this module only draws it (CLAUDE.md §6 — UI thin).

Layout, top to bottom (spec `docs/superpowers/specs/2026-10-22-tw-compare-gui-design.md`):

- one badge per non-zero state (each specimen counted once, D11);
- one red line per sub-check that could not run (D10) — never repeated per specimen;
- one heading per kind of problem, most urgent first (`KINDS`), each specimen drawn as the
  shared specimen row (`record_summary.specimen_html`) with a 3px left bar and its problem
  lines under it (a specimen with two kinds sits under both headings, D2/D11);
- a kind with nothing to report keeps its heading slot as one muted line ("no differences",
  or "not checked" when its check failed), then the report-level notes.

The icon/colour vocabulary is the TaxonWorks tab's own (`tw_sync_tab._ICON_*`,
`_status_badge`, `_status_line`). The two modules import each other as *modules* (attribute
access at call time), so neither needs the other fully initialised at import.
"""
from __future__ import annotations

import asyncio
from collections.abc import Callable

from nicegui import ui
from sqlalchemy.orm import selectinload

import app.services.tw_compare as tw_compare
import app.services.tw_media_compare as tw_media_compare
import app.ui.record_summary as rs
import app.ui.tw_sync_tab as tab
from app.models import CollectionObject
from app.services.tw_divergence import KINDS, DivergenceReport, SpecimenDivergence
from app.ui.record_sheet import _co_summary

# Heading text per kind, without its count (also the name `report.failed` uses).
_KIND_NAME = {
    "duplicate": "Duplicate catalog numbers on TaxonWorks",
    "leaked": "Leaked",
    "field": "Field differs",
    "association": "Associations",
    "annotation": "Tags and data attributes",
    "media": "Media",
    "not_checked": "Not fully checked",
    "confirmed_note": "Confirmed with notes",
}
_HEADING_SUFFIX = {"not_checked": " — re-run the Check"}

# Which problem lines a row shows under each heading. Leaked also shows the specimen's field
# differences, so one trip to TaxonWorks fixes both (spec D5.2).
_LINES_UNDER = {"leaked": ("leaked", "field")}

# State badges, STATES order (D11 counts each specimen once).
_STATE_BADGE = (
    ("leaked", "negative", "{n} leaked"),
    ("diverged", "negative", "{n} diverged"),
    ("not_fully_checked", "negative", "{n} not fully checked — re-run the Check"),
    ("synced", "positive", "{n} synced"),
)

_SOFT = "color:var(--tp-base-soft)"
# #166 — nothing on TaxonWorks is not the same as "nothing differs"; the two must never
# share one message, or an empty compare reads as a positive result.
EMPTY_TEXT = "No specimens in scope are on TaxonWorks yet — nothing was compared."
# Red text: the tab's own `text-red-600`, lifted to red-400 on the dark surface where 600
# falls under ~3:1 contrast (the app's `dark:` variant pattern). Bars and icons use the
# Quasar `negative` colour, as everywhere in this tab.
_RED_TEXT = "text-red-600 dark:text-red-400"


def heading_text(kind: str, n: int, *, confidential: int = 0) -> str:
    """The heading over one kind's specimens, with its count. Leaked counts both causes
    and names the confidential subset when there is one."""
    extra = f" — {confidential} confidential" if kind == "leaked" and confidential else ""
    return f"{_KIND_NAME[kind]} ({n}){extra}{_HEADING_SUFFIX.get(kind, '')}"


def _confidential(rows) -> int:
    """How many of `rows` leaked for a privacy reason (the rest: no longer eligible)."""
    return sum(1 for s in rows if any(p.kind == "leaked" and p.privacy for p in s.problems))


_SLOT_KINDS = ("duplicate", "leaked", "field", "association", "annotation", "media")


def slot_states(report: DivergenceReport) -> tuple[tuple[str, str], ...]:
    """`(kind, "listed" | "clean" | "not_checked")` for the six slot kinds in KINDS order.

    Every slot keeps its heading position so the order never changes. A kind whose check
    failed (`report.failed`, named by its heading text) and has no specimens is
    "not_checked" — "no differences" would be a false claim. Nothing compared: `()`."""
    if not report.specimens:          # nothing compared: no "no differences" claim (#166)
        return ()
    failed = {name for name, _cause in report.failed}
    out = []
    for k in KINDS:
        if k not in _SLOT_KINDS:
            continue
        if report.under(k):
            out.append((k, "listed"))
        elif _KIND_NAME[k] in failed:
            out.append((k, "not_checked"))
        else:
            out.append((k, "clean"))
    return tuple(out)


def _is_red(kind: str) -> bool:
    return kind != "confirmed_note"


def _load_summaries(session_factory, report: DivergenceReport) -> dict[int, dict]:
    """Every listed specimen's row data, in ONE session for the whole report."""
    ids = {s.collection_object_id for s in report.specimens
           if s.problems and s.collection_object_id is not None}
    if not ids:
        return {}
    out: dict[int, dict] = {}
    with session_factory() as s:
        cos = (s.query(CollectionObject)
               .options(selectinload(CollectionObject.collecting_event),
                        selectinload(CollectionObject.subject_associations))
               .filter(CollectionObject.id.in_(ids)).all())
        for co in cos:
            d = _co_summary(s, co)
            d.pop("co_id")
            out[co.id] = d
    return out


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


def _render_row(spec: SpecimenDivergence, kind: str, summary: dict | None,
                report: DivergenceReport) -> None:
    red = _is_red(kind)
    bar = "var(--q-negative)" if red else "var(--tp-base-border)"
    line_cls = _RED_TEXT if red else ""
    line_style = "" if red else _SOFT
    kinds = _LINES_UNDER.get(kind, (kind,))
    problems = [p for p in spec.problems if p.kind in kinds]
    with ui.column().classes("w-full gap-0 py-1 pl-2") \
            .style(f"border-left:3px solid {bar}"):
        with ui.row().classes("w-full items-center gap-2 no-wrap"):
            if summary is not None:
                ui.html(rs.specimen_html(**summary)).classes("flex-1 min-w-0")
            else:                         # vanished since the Check — say so, never drop it
                ui.label(f"{spec.catalog_number} — no longer in the local database") \
                    .classes("flex-1 min-w-0 text-sm")
            if kind == "leaked" and any(p.privacy for p in problems):
                ui.icon(tab._ICON_PRIVACY).props("color=negative size=18px") \
                    .tooltip("Confidential here — TaxonWorks still shows it")
            if kind == "media" and spec.catalog_number in report.media_gaps \
                    and any(p.tw_url for p in problems):
                _prepare_button(report.media_gaps[spec.catalog_number])
            if spec.tw_object_id is not None:
                ui.link("Open in TaxonWorks", tw_compare.edit_url(spec.tw_object_id),
                        new_tab=True).classes("text-xs whitespace-nowrap")
        for p in problems:
            with ui.row().classes("items-center gap-2 flex-wrap"):
                ui.label(p.text).classes(f"text-xs {line_cls}").style(line_style)
                if spec.tw_object_id is None and p.tw_url:   # duplicates: one per record
                    ui.link("Open in TaxonWorks", p.tw_url, new_tab=True) \
                        .classes("text-xs")


def render_divergence_report(
    report: DivergenceReport, *, session_factory,
    on_open_catalog_numbers: Callable[[list[str], str], None], label: str,
) -> None:
    """Draw `report` into the current NiceGUI container."""
    present = [(st, color, text.format(n=report.count(st)))
               for st, color, text in _STATE_BADGE if report.count(st)]
    # Leaked counts both causes (confidential / no longer eligible); the badge names the
    # confidential subset, the most urgent part, when there is one.
    n_conf = _confidential(report.under("leaked"))
    if n_conf:
        present = [(st, c, f"{t} — {n_conf} confidential" if st == "leaked" else t)
                   for st, c, t in present]
    if present:
        with ui.row().classes("gap-3 items-center flex-wrap"):
            for st, color, text in present:
                icon = tab._ICON_SYNCED if st == "synced" else tab._ICON_DIVERGED
                tab._status_badge(icon, color, text)

    for name, cause in report.failed:
        tab._status_line(tab._ICON_DIVERGED, "negative",
                         f"{name} could not be checked: {cause} — run Check again.",
                         classes=f"text-sm font-semibold {_RED_TEXT}")

    summaries = _load_summaries(session_factory, report)
    states = dict(slot_states(report))
    for kind in KINDS:
        rows = report.under(kind)
        if not rows:
            state = states.get(kind)
            if state is not None:             # "clean" / "not_checked": keep the slot
                clean = state == "clean"
                with ui.row().classes("w-full items-center gap-2 mt-3 no-wrap"):
                    ui.icon("check_circle" if clean else tab._ICON_PENDING) \
                        .props(f"color={'positive' if clean else 'grey'} size=18px")
                    ui.label(_KIND_NAME[kind]).classes("section-label").style(_SOFT)
                    ui.label("no differences" if clean else "not checked") \
                        .classes("text-xs").style(_SOFT)
            continue
        red = _is_red(kind)
        with ui.row().classes("w-full items-center gap-2 mt-3 no-wrap"):
            ui.icon(tab._ICON_DIVERGED if red else tab._ICON_PENDING) \
                .props(f"color={'negative' if red else 'grey'} size=18px")
            # `section-label` sets its own muted colour; `!` lets the red win on red kinds.
            ui.label(heading_text(kind, len(rows), confidential=_confidential(rows))) \
                .classes(
                "section-label" + (" !text-red-600 dark:!text-red-400" if red else ""))
            ui.space()
            ui.button("Show in Explore", icon="open_in_new",
                      on_click=lambda _=None, k=kind, rs_=rows: on_open_catalog_numbers(
                          [s.catalog_number for s in rs_], f"{label} — {_KIND_NAME[k]}")) \
                .props("flat dense no-caps size=sm")
        with ui.column().classes("w-full gap-1"):
            for spec in rows:
                _render_row(spec, kind, summaries.get(spec.collection_object_id), report)

    if not report.specimens:
        ui.label(EMPTY_TEXT).classes("text-xs mt-3").style(_SOFT)
    for note in report.notes:
        ui.label(note).classes("text-xs mt-1").style(_SOFT)
