"""Taxon-search widget.

States: Empty → Searching → Selected (see docs/design.md §4).

Sources are queried in order; each always runs if listed.
Default order: local DB → TaxonWorks.
Bio-association order: local DB → TaxonWorks → plants: WCVP or, chosen in Settings, the
Catalogue of Life (see docs/plant_names.md).

State dict: {'taxon_id': int|None, 'label': str, 'clear': callable}
  taxon_id = None   — nothing selected
  taxon_id = -1     — TW/WCVP import in progress (do not read yet)
  taxon_id = N > 0  — confirmed local DB id

on_select(taxon_id: int) is called after the DB record is confirmed.
"""
from __future__ import annotations

import asyncio
import html as _html_mod
import re
from types import SimpleNamespace
from typing import Callable

from app.ui import dialog_keys
from nicegui import context as _nicegui_context, ui

from app.config import get_config
import app.services.col as col_svc
import app.services.wcvp as wcvp_svc
import app.services.name_source as ns_svc
import app.services.datasets as ds_svc
import app.services.taxonworks as tw_svc
import app.services.taxa as svc_taxa
import app.services.import_preview as import_preview_svc
from app.services.import_preview import PREVIEW_FIELDS, TaxonChangeRecord
from app.ui.person_field import _NAV_SCRIPT, keep_cursor, mark_term


# ── label helpers ─────────────────────────────────────────────────────────────

def _strip_tw_info_badges(html: str) -> str:
    for cls in ("feedback-info", "feedback-secondary", "feedback-notice"):
        html = re.sub(
            rf'<span(?=[^>]*\b{cls}\b)(?=[^>]*\bfeedback-thin\b)[^>]*>.*?</span>',
            "", html, flags=re.DOTALL,
        )
    return html


def _render_tw_label(r: dict, valid_name: str = "") -> str:
    raw = r.get("label_html") or _html_mod.escape(r.get("label") or "")
    cleaned = _strip_tw_info_badges(raw)
    cleaned = re.sub(r"(&nbsp;\s*)+", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if valid_name:
        cleaned = f"{cleaned} = <i>{_html_mod.escape(valid_name)}</i> &#10003;"
    return cleaned


def _local_item_html(
    name: str,
    *,
    is_synonym: bool,
    accepted: str | None,
    nomenclatural_code: str | None = None,
    taxon_rank: str | None = None,
    authorship: str | None = None,
    qualifier: str | None = None,
    accepted_rank: str | None = None,
    accepted_authorship: str | None = None,
) -> str:
    """One local result / determination chip. The name is rendered by the single owner of the
    convention, `taxa.render_full_name` — only the genus group and below is italic, the
    authorship is roman, and an open-nomenclature `qualifier` (for a determination) is placed
    by the two-group rule (cf./aff./nr./? prefix the whole name, the rest suffix it). `name`
    is the bare composed name; authorship/qualifier are passed apart.
    """
    prefix = "🌿 " if nomenclatural_code == "ICN" else ""
    n = prefix + svc_taxa.render_full_name(
        name, qualifier=qualifier, authorship=authorship, taxon_rank=taxon_rank)
    if not is_synonym:
        return n
    if accepted:
        acc = svc_taxa.render_full_name(
            accepted, authorship=accepted_authorship, taxon_rank=accepted_rank)
        return f"{n} &#10060; = {acc} &#10003;"
    return f"{n} &#10060;"


def _ds_item_html(row, accepted, reason: str, spec) -> str:
    """One row of a user-added dataset. Same shape as the WCVP row, but the refusal test is
    spec-driven (a dataset's ranks/statuses are its own) and the icon is neutral."""
    e = _html_mod.escape
    html = f'📖 <i>{e(row.name)}</i>'
    if row.authorship:
        html += f' {e(row.authorship)}'

    if row.is_refused(spec):
        badge = (f"rank {row.rank or 'none'}" if row.rank_unsupported(spec)
                 else row.status.lower())
        html += f' <span class="wcvp-blocked-badge">⊘ {e(badge)}</span>'
        if reason:
            html += f'<div class="wcvp-blocked-reason">{e(reason)}</div>'
        return html

    if accepted is not None:
        html += (
            ' &#10060; = '
            f'<i>{e(accepted.name)}</i>'
            + (f' {e(accepted.authorship)}' if accepted.authorship else "")
            + ' &#10003;'
        )
    if row.family:
        html += (
            f' <span style="color:var(--tp-base-soft);font-size:.8rem">'
            f'{e(row.family)}</span>'
        )
    return html


_DS_BADGE = (
    '<span class="wcvp-import-badge"'
    ' title="This taxon is imported from a user-added name dataset (experimental)">'
    '✚ add</span>'
)


def _wcvp_item_html(row, accepted, reason: str) -> str:
    """One WCVP row.

    A refused name (Unplaced / Misapplied / an unmodelled rank) states its reason and must
    NOT borrow the synonym form `Name ❌ = Accepted ✓` — that form asserts *synonym of*, and a
    misapplication is precisely not a synonymy. See docs/plant_names.md §4.
    """
    e = _html_mod.escape
    html = f'🌿 <i>{e(row.name)}</i>'
    if row.authorship:
        html += f' {e(row.authorship)}'

    if row.is_refused:
        # Name the reason, not the status. A name refused for its RANK is very often a
        # perfectly ordinary synonym, and a "⊘ synonym" badge would say that synonyms cannot
        # be imported — they can, and usually are.
        badge = (f"rank {row.rank or 'none'}" if row.rank_unsupported
                 else row.status.lower())
        html += f' <span class="wcvp-blocked-badge">⊘ {e(badge)}</span>'
        if reason:
            html += (f'<div class="wcvp-blocked-reason">{e(reason)}</div>')
        return html

    if accepted is not None:
        html += (
            ' &#10060; = '
            f'<i>{e(accepted.name)}</i>'
            + (f' {e(accepted.authorship)}' if accepted.authorship else "")
            + ' &#10003;'
        )
    if row.family:
        html += (
            f' <span style="color:var(--tp-base-soft);font-size:.8rem">'
            f'{e(row.family)}</span>'
        )
    return html


# ── import badges ─────────────────────────────────────────────────────────────

_TW_BADGE = (
    '<span class="tw-import-badge"'
    ' title="This taxon and its parent taxa were imported from TaxonWorks">'
    '✚ add</span>'
)
_WCVP_BADGE = (
    '<span class="wcvp-import-badge"'
    ' title="This taxon is imported from the World Checklist of Vascular Plants (WCVP)">'
    '✚ add</span>'
)
_COL_BADGE = _WCVP_BADGE.replace("World Checklist of Vascular Plants (WCVP)", "Catalogue of Life")
# A refused row carries no ✚ add badge: in this widget the badge *means* "clicking imports
# this", so its absence is the primary signal, as it already is for local rows.
_WCVP_BLOCKED_TITLE = (
    "This name cannot be imported: the database records a name only as accepted, or as "
    "replaced by another name. Create it deliberately in the taxon editor if you need it."
)


# ── CSS ───────────────────────────────────────────────────────────────────────

_TW_CSS = """
<style>
/* ── result text ───────────────────────────────────────────────────── */
.tw-result               { font-size:.9rem; line-height:1.5; }
.tw-result i             { font-style:italic; }
.tw-result mark          { background:var(--tp-mark); color:var(--tp-mark-content); border-radius:2px; padding:0 1px; }
.feedback                { display:inline-block; font-size:.67rem; font-weight:600;
                           padding:1px 5px; border-radius:3px; margin-left:4px;
                           vertical-align:middle; line-height:1.6; }
.feedback-thin           { padding:0 4px; font-size:.62rem; }
.feedback-info           { background:color-mix(in srgb, var(--tp-secondary) 14%, var(--tp-base-foreground)); color:var(--tp-secondary); }
.feedback-secondary      { background:var(--tp-base-muted); color:var(--tp-base-soft); }
.feedback-notice         { background:color-mix(in srgb, var(--tp-success) 14%, var(--tp-base-foreground)); color:var(--tp-success); }
.feedback-warning        { background:color-mix(in srgb, var(--tp-warning) 14%, var(--tp-base-foreground)); color:var(--tp-warning); }
.feedback-danger         { background:color-mix(in srgb, var(--tp-danger) 14%, var(--tp-base-foreground)); color:var(--tp-danger); }

/* ── selected display (replaces the input in Selected state) ───────── */
.tw-selected-display {
  position: relative;
  display: none;
  align-items: center;
  gap: 8px;
  border: 1px solid var(--tp-field-border);
  border-radius: 4px;
  min-height: 40px;
  padding: 4px 8px 4px 12px;
  background: var(--tp-base-foreground);
  box-sizing: border-box;
  width: 100%;
  cursor: default;
}
.tw-selected-display:hover { border-color: var(--tp-field-border-hover); }
.tw-selected-content     { flex: 1; min-width: 0; }
.tw-selected-label       { position:absolute; top:3px; left:12px; right:28px; font-size:10px;
                           line-height:12px; opacity:.6; white-space:nowrap; overflow:hidden; }
.tw-selected-label + .tw-selected-content { font-size:.9rem; line-height:18px; padding-top:12px; }
.tw-clear-btn            { cursor:pointer; color:var(--tp-base-faint); font-size:.85rem;
                           padding:2px 4px; border-radius:2px; flex-shrink:0;
                           line-height:1; }
.tw-clear-btn:hover      { color:var(--tp-danger); }

/* ── dropdown ──────────────────────────────────────────────────────── */
.tw-dropdown             { position:absolute; left:0; right:0; top:calc(100% + 2px); z-index:9999;
                           background:var(--tp-base-foreground); border:1px solid var(--tp-base-border);
                           border-radius:8px; box-shadow:0 8px 24px var(--tp-shadow);
                           max-height:340px; overflow-y:auto; display:none; }
.tw-dropdown-item        { padding:10px 16px; cursor:pointer;
                           border-bottom:1px solid var(--tp-base-muted); transition:background .1s; }
.tw-dropdown-item:hover  { background:var(--tp-hover); }
.tw-dropdown-empty       { padding:12px 16px; color:var(--tp-base-faint);
                           font-size:.85rem; font-style:italic; }
.tw-section-label        { padding:4px 16px 2px; font-size:.72rem; font-weight:700;
                           letter-spacing:.08em; text-transform:uppercase;
                           color:var(--tp-base-faint); border-bottom:1px solid var(--tp-base-muted); }
.tw-action-row           { padding:8px 16px; font-size:.82rem; color:var(--tp-secondary);
                           cursor:pointer; border-bottom:none; display:flex;
                           align-items:center; gap:6px; }
.tw-action-row:hover     { background:var(--tp-hover); }

/* TaxonWorks import items */
.tw-import-badge { display:inline-flex; align-items:center; gap:2px;
                   background:var(--tp-tint); color:var(--tp-secondary);
                   border-radius:4px; padding:1px 6px; font-size:.72rem;
                   font-weight:600; margin-right:7px; vertical-align:middle;
                   letter-spacing:.02em; cursor:help; }

/* WCVP import items */
.wcvp-section-label  { padding:4px 16px 2px; font-size:.72rem; font-weight:700;
                       letter-spacing:.08em; text-transform:uppercase;
                       color:var(--tp-success); border-bottom:1px solid var(--tp-base-muted); }
.wcvp-import-badge   { display:inline-flex; align-items:center; gap:2px;
                       background:color-mix(in srgb, var(--tp-success) 14%, var(--tp-base-foreground)); color:var(--tp-success);
                       border-radius:4px; padding:1px 6px; font-size:.72rem;
                       font-weight:600; margin-right:7px; vertical-align:middle;
                       cursor:help; }

/* Refused names: shown so the user learns the name exists rather than inventing it by
   hand, but never importable. Muted, no ✚ add badge, not clickable. */
.tw-dropdown-item--blocked         { background:transparent; opacity:.62;
                                     cursor:not-allowed; }
.tw-dropdown-item--blocked:hover   { background:var(--tp-base-muted) !important; }
.wcvp-blocked-badge  { display:inline-flex; align-items:center; gap:2px;
                       background:var(--tp-base-muted); color:var(--tp-base-soft);
                       border-radius:4px; padding:1px 6px; font-size:.7rem;
                       font-weight:600; margin-left:7px; vertical-align:middle;
                       letter-spacing:.02em; }
.wcvp-blocked-reason { font-size:.74rem; color:var(--tp-base-soft);
                       margin-top:1px; font-style:normal; }
.wcvp-hint           { padding:8px 16px; font-size:.78rem; color:var(--tp-base-soft); }

/* ── focus ring on input ───────────────────────────────────────────── */
.tw-search-wrap .q-field--focused .q-field__control {
  border-color:var(--tp-secondary) !important;
  box-shadow:0 0 0 2px var(--tp-tint) !important;
}

/* ── import preview dialog ─────────────────────────────────────────── */
.imp-change-block   { margin-bottom:16px; }
.imp-change-header  { display:flex;align-items:center;gap:8px;margin-bottom:6px; }
.imp-name           { font-size:.88rem;font-weight:600;font-style:italic;
                      color:var(--tp-base-content); }
.imp-rank           { font-size:.75rem;color:var(--tp-base-soft); }
.imp-table          { width:100%;border-collapse:collapse;font-size:.8rem;margin-left:8px; }
.imp-table th       { text-align:left;padding:2px 8px;color:var(--tp-base-soft);
                      font-weight:600;font-size:.75rem;
                      border-bottom:1px solid var(--tp-base-border); }
.imp-table td       { padding:3px 8px;border-bottom:1px solid var(--tp-base-muted);
                      color:var(--tp-base-content);white-space:nowrap; }
.imp-field          { color:var(--tp-base-soft);font-size:.75rem;font-family:monospace; }
.imp-null           { color:var(--tp-base-faint); }
.imp-cell-new       { background:color-mix(in srgb, var(--tp-success) 14%, var(--tp-base-foreground)); }
.imp-cell-upd       { background:color-mix(in srgb, var(--tp-warning) 14%, var(--tp-base-foreground)); }
.tw-dropdown-item.dropdown-item--active { background: var(--tp-chosen) !important; }
</style>
"""


# ── import preview dialog ─────────────────────────────────────────────────────

def _build_change_html(rec: TaxonChangeRecord) -> str:
    """Render one changed-row section as an HTML string for the preview dialog."""
    is_new = rec.is_new
    badge_cls = "feedback feedback-notice" if is_new else "feedback feedback-warning"
    badge_text = "NEW" if is_new else "UPDATED"

    rows_html = ""
    for field_key, field_label in PREVIEW_FIELDS:
        before_val = rec.before.get(field_key) if rec.before else None
        after_val  = rec.after.get(field_key)
        if not before_val and not after_val:
            continue
        if not is_new and before_val == after_val:
            continue

        def _cell(val: object, extra_cls: str = "") -> str:
            cls_attr = f' class="{extra_cls}"' if extra_cls else ""
            if val is None:
                return f'<td{cls_attr}><span class="imp-null">—</span></td>'
            return f'<td{cls_attr}>{_html_mod.escape(str(val))}</td>'

        before_td = _cell(before_val) if not is_new else ""
        after_td  = _cell(after_val, "imp-cell-new" if is_new else "imp-cell-upd")
        rows_html += (
            f'<tr>'
            f'<td class="imp-field">{_html_mod.escape(field_label)}</td>'
            f'{before_td}{after_td}'
            f'</tr>'
        )

    if not rows_html:
        return ""

    before_th = "<th>Before</th>" if not is_new else ""
    after_label = "Value" if is_new else "After"

    return (
        f'<div class="imp-change-block">'
        f'<div class="imp-change-header">'
        f'<span class="{badge_cls}">{badge_text}</span>'
        f'<span class="imp-name">{_html_mod.escape(rec.scientific_name)}</span>'
        f'<span class="imp-rank">[{_html_mod.escape(rec.taxon_rank)}]</span>'
        f'</div>'
        f'<table class="imp-table">'
        f'<tr><th></th>{before_th}<th>{after_label}</th></tr>'
        f'{rows_html}'
        f'</table>'
        f'</div>'
    )


def _highest_rank_first(rows, term: str, refused) -> list:
    """A name source's matches; what cannot be taken over stays last."""
    return sorted(rows, key=lambda r: (bool(refused(r)), *svc_taxa.rank_key(r.name, r.rank, term)))


async def _show_import_preview_dialog(
    changes: list[TaxonChangeRecord],
    source_name: str,
    client,
) -> bool:
    """Show a modal diff table and return True (Apply) or False (Cancel).

    Shows one section per new/modified Taxon row.  If changes is empty the
    dialog is skipped and True is returned immediately.
    """
    if not changes:
        return True

    with client:
        with ui.dialog().props("persistent") as dlg, ui.card().classes("q-pa-lg").style(
            "min-width:520px;max-width:740px;width:90vw"
        ):
            ui.label(f"Import from {source_name}").classes("text-base font-semibold")
            (
                ui.label("Review changes before applying:")
                .classes("text-xs block q-mt-xs q-mb-md")
                .style("color:var(--tp-base-soft)")
            )

            with ui.scroll_area().style("max-height:55vh"):
                for rec in changes:
                    html_block = _build_change_html(rec)
                    if html_block:
                        ui.html(html_block)

            with ui.row().classes("justify-end gap-2 q-mt-md"):
                ui.button("Cancel", on_click=lambda: dlg.submit(False)).props("flat no-caps") \
                    .classes(dialog_keys.ESC)
                ui.button(
                    "Apply import",
                    on_click=lambda: dlg.submit(True),
                ).props("color=secondary no-caps").classes(dialog_keys.ENTER)

        dlg.open()

    # #65: this dialog is rebuilt on every import and was never removed, so each pick left a
    # hidden dialog behind for the life of the session. It is *awaited*, so it cannot use the
    # on-close delete guard — the result has to be read first. `finally` so it dies even if the
    # await is cancelled.
    try:
        return await dlg
    finally:
        dlg.delete()


# ── widget ────────────────────────────────────────────────────────────────────

def build_taxon_search(
    session_factory,
    on_select=None,
    *,
    nomenclatural_codes: list[str] | None = None,
    sources: tuple | list = ("local", "taxonworks", "datasets"),
    placeholder: str = "Enter genus or species name…",
    initial_taxon_id: int | None = None,
    initial_label: str = "",
    autofocus: bool = False,
    label: str = "",
    ranks: Callable[[], list[str]] | None = None,
    on_clear: Callable[[], None] | None = None,
    offer_kingdoms: bool = False,
) -> dict:
    """Build the taxon-search widget in the current NiceGUI context.

    ``autofocus``: in a dialog, put the cursor here when it opens (not with an initial
    taxon: the search field is hidden then).

    ``label``: small label above the chosen name, for a form with several such fields.
    ``offer_kingdoms``: the empty field lists the kingdoms. For the parent of a name: in a new
    collection there is nothing else, and nobody can guess what to type.
    ``ranks``: asked at every search, limits the names of the database to these ranks.

    Returns {'taxon_id': int|None, 'label': str, 'clear': callable}.

    sources controls which sources run and in what order. Each listed source
    always runs — no conditional fallback. Valid values: 'local', 'taxonworks',
    'plants', 'datasets'. Default: ('local', 'taxonworks'). Bio-association use case passes
    ('local', 'taxonworks', 'plants') — TaxonWorks stays primary, for consistency with
    the published mirror; WCVP or the Catalogue of Life supplies plant names neither source knows.

    'datasets' runs every user-added name dataset (experimental) and is always LAST: such a
    checklist is the fallback when no other source knows the name, not a competitor to them.

    nomenclatural_codes filters the local DB section (e.g. ['ICN'] for plants).
    Does not filter TW or WCVP results — those are authoritative for their own
    nomenclatural domain.
    """
    ui.add_head_html(_TW_CSS)
    ui.add_head_html(_NAV_SCRIPT)
    client = _nicegui_context.client

    def _with_session(fn):
        with session_factory() as s:
            return fn(s)

    state: dict = {"taxon_id": None, "label": "", "_task": None, "_pick": 0}

    # ── layout ───────────────────────────────────────────────────────────────
    with ui.element("div").classes("tw-search-wrap").style("position:relative; width:100%"):

        search_inp = (
            ui.input(placeholder=placeholder)
            .props("outlined dense autocomplete=off" + (" autofocus" if autofocus and not initial_taxon_id else ""))
            .classes("w-full")
        )

        selected_display = ui.element("div").classes("tw-selected-display")
        with selected_display:
            if label:
                label_el = ui.label(label).classes("tw-selected-label")
            selected_html = ui.html("").classes("tw-selected-content tw-result")
            clear_span    = ui.html('<span class="tw-clear-btn" title="Clear">✕</span>')

        dropdown = ui.element("div").classes("tw-dropdown")
        keep_cursor(dropdown)

    # ── state transitions ─────────────────────────────────────────────────────

    def _hide_dropdown():
        dropdown.style("display:none")

    def _show_dropdown():
        # A slow source must not reopen a list the user has closed (Esc, or left the field).
        if not state.get("_dismissed"):
            dropdown.style("display:block")

    # An import runs on while its name is fetched and its preview is open. The field may be
    # cleared or filled with another taxon meanwhile; the late import must then not set
    # taxon_id, or the form shows one taxon and saves another. Each pick and each clear
    # raises "_pick"; an import goes on only while its own number is the current one.
    def _start_import(item_html: str, label: str) -> int:
        _enter_selected(item_html, label=label)
        state["taxon_id"] = -1  # import in progress
        return state["_pick"]

    async def _confirm_import(pick: int, changes: list, source: str) -> bool:
        """Ask for the import; False if it was refused or its pick is no longer current."""
        confirmed = await _show_import_preview_dialog(changes, source, client)
        if state["_pick"] != pick:
            if confirmed:
                with client:
                    ui.notify("Not imported: the taxon was cleared or replaced meanwhile.",
                              type="warning")
            return False
        if not confirmed:
            _clear()
        return confirmed

    def _enter_selected(html_content: str, label: str = "") -> None:
        state["_pick"] += 1
        state["label"] = label
        selected_html.set_content(html_content)
        selected_display.style(add="display:flex;", remove="display:none;")
        search_inp.style(add="display:none;")
        _hide_dropdown()

    def _clear() -> None:
        state["_pick"] += 1
        state["taxon_id"] = None
        state["label"]    = ""
        selected_html.set_content("")
        selected_display.style(add="display:none;", remove="display:flex;")
        search_inp.style(remove="display:none;")
        search_inp.value = ""
        search_inp.run_method("focus")
        if on_clear:
            on_clear()

    clear_span.on("click", lambda _: _clear())

    # ── local section ─────────────────────────────────────────────────────────

    def _build_local_section(local: list) -> None:
        if not local:
            return
        ui.label("In database").classes("tw-section-label")
        for res in local:
            item_html = _local_item_html(
                res.scientific_name or res.label,
                is_synonym=res.is_synonym,
                accepted=res.accepted_name,
                nomenclatural_code=res.nomenclatural_code,
                taxon_rank=res.taxon_rank,
                authorship=res.authorship,
                accepted_rank=res.accepted_rank,
                accepted_authorship=res.accepted_authorship,
            )
            item = ui.element("div").classes("tw-result tw-dropdown-item")
            with item:
                ui.html(item_html)
            item.on("click", lambda _, res=res, h=item_html: _select_local(res, h))

    def _select_local(res, item_html: str) -> None:
        _enter_selected(item_html, label=res.label)
        state["taxon_id"] = res.id
        if on_select:
            on_select(res.id)

    # ── TaxonWorks section ────────────────────────────────────────────────────

    async def _append_tw_section(term: str) -> None:
        with dropdown:
            tw_sec = ui.element("div")
        with tw_sec:
            ui.label("Searching TaxonWorks…").classes("tw-dropdown-empty")

        try:
            results = await tw_svc.search_taxon_names(term)
        except tw_svc.TaxonWorksUnreachable as exc:
            # A rejected token / wrong base URL used to render exactly like "TaxonWorks
            # knows no such name" — the section simply vanished, so a mis-set connection
            # was invisible until someone diffed config.json. Say which failure it is.
            tw_sec.clear()
            with tw_sec:
                ui.label("TaxonWorks").classes("tw-section-label")
                ui.label(str(exc)).classes("tw-dropdown-empty")
            _show_dropdown()
            return
        except Exception as exc:
            tw_sec.clear()
            with tw_sec:
                ui.label("TaxonWorks").classes("tw-section-label")
                ui.label(f"TaxonWorks search failed: {exc}").classes("tw-dropdown-empty")
            _show_dropdown()
            return

        tw_sec.clear()
        if not results:
            return

        # Batch-fetch full taxon-name records for all results so we can get the
        # valid-name label (for synonyms), the nomenclatural code (for 🌿), and —
        # load-bearing for the dedup below — the composed full name ("cached").
        # The autocomplete payload's "name" field is only the bare epithet
        # ("formosus", not "Polydrusus formosus"); fetch first so dedup never
        # has to fall back to it (#152).
        all_ids = list({
            tid
            for r in results
            for tid in (r["id"], r.get("valid_taxon_name_id"))
            if tid
        })
        detail_cache: dict[int, dict] = {}
        if all_ids:
            async def _fetch_detail(tw_id: int) -> tuple[int, dict]:
                try:
                    d = await tw_svc.fetch_taxon_name(tw_id)
                    return tw_id, d or {}
                except Exception:
                    return tw_id, {}
            detail_cache = dict(await asyncio.gather(*[_fetch_detail(i) for i in all_ids]))

        # Filter out names already in the local DB — matched on the full
        # composed name ("cached"), never the bare epithet. An epithet alone
        # does not identify a species: with the old bare-name match, a local
        # "Entimus formosus" silently hid every TaxonWorks "… formosus" result,
        # including unrelated genera (#152).
        total_before_dedup = len(results)
        tw_full_names = {
            r["id"]: detail_cache.get(r["id"], {}).get("cached", "") for r in results
        }
        candidate_names = {n for n in tw_full_names.values() if n}
        if candidate_names:
            from app.models import Taxon as _Taxon

            def _already_local(s) -> set[str]:
                return {
                    row[0] for row in
                    s.query(_Taxon.scientific_name)
                    .filter(_Taxon.scientific_name.in_(candidate_names))
                    .all()
                }

            already_local = _with_session(_already_local)
            results = [
                r for r in results if tw_full_names.get(r["id"]) not in already_local
            ]

        if not results:
            if total_before_dedup:
                with tw_sec:
                    ui.label("TaxonWorks").classes("tw-section-label")
                    ui.label("All matches are already in the local database.").classes(
                        "tw-dropdown-empty"
                    )
                _show_dropdown()
            return

        if nomenclatural_codes:
            allowed = {c.lower() for c in nomenclatural_codes}
            results = [
                r for r in results
                if (detail_cache.get(r["id"], {}).get("nomenclatural_code") or "").lower() in allowed
            ]
            if not results:
                return

        def _rank_key(r: dict):
            found = detail_cache.get(r["id"], {})
            return svc_taxa.rank_key(found.get("cached"), found.get("rank"), term)

        with tw_sec:
            ui.label("TaxonWorks").classes("tw-section-label")
            for r in sorted(results, key=_rank_key):
                vid = r.get("valid_taxon_name_id")
                valid_name = (
                    detail_cache.get(vid, {}).get("cached", "")
                    if vid and vid != r.get("id") else ""
                )
                nomen = (detail_cache.get(r["id"], {}).get("nomenclatural_code") or "").lower()
                prefix = "🌿 " if nomen == "icn" else ""
                item_html = prefix + _TW_BADGE + _render_tw_label(r, valid_name)
                item = ui.element("div").classes(
                    "tw-result tw-dropdown-item tw-dropdown-item--import"
                )
                with item:
                    ui.html(item_html)
                item.on(
                    "click",
                    lambda _, r=r, h=item_html: asyncio.ensure_future(_on_tw_pick(r, h)),
                )
        _show_dropdown()

    async def _on_tw_pick(r: dict, item_html: str) -> None:
        label = r.get("label") or r.get("name") or ""
        pick = _start_import(item_html, label)

        tw_id = r["id"]
        try:
            tw_data, otu_id = await asyncio.gather(
                tw_svc.fetch_full_classification(tw_id),
                tw_svc.fetch_otu_id_for_taxon_name(tw_id),
            )
        except Exception as exc:
            if state["_pick"] != pick:
                return
            with client:
                ui.notify(f"TaxonWorks fetch failed: {exc}", type="negative")
            _clear()
            return
        if state["_pick"] != pick:
            return
        if tw_data is None:
            with client:
                ui.notify("Taxon not found in TaxonWorks.", type="warning")
            _clear()
            return

        mismatch_msgs: list[str] = []

        def _run_preview(session):
            return svc_taxa.get_or_create_from_tw_data(
                session, tw_data, otu_id=otu_id, mismatches=mismatch_msgs
            )

        def _run_apply(session):
            return svc_taxa.get_or_create_from_tw_data(session, tw_data, otu_id=otu_id)

        try:
            with session_factory() as session:
                changes = import_preview_svc.collect_import_preview(
                    session, lambda: _run_preview(session)
                )
        except Exception as exc:
            with client:
                ui.notify(f"Preview failed: {exc}", type="negative")
            _clear()
            return

        if not await _confirm_import(pick, changes, "TaxonWorks"):
            return

        try:
            with session_factory() as session:
                with session.begin():
                    tid = _run_apply(session).id
        except Exception as exc:
            with client:
                ui.notify(f"Local DB error: {exc}", type="negative")
            _clear()
            return

        state["taxon_id"] = tid
        with client:
            for msg in mismatch_msgs:
                ui.notify(f"Taxonomy mismatch: {msg}", type="warning", timeout=8000)
        if on_select:
            on_select(tid)

    # ── WCVP section (plants) ────────────────────────────────────────────────
    #
    # Local SQLite, not an API: POWO and WCVP both sit behind a Cloudflare bot challenge
    # that answers a plain HTTP client with 403 on ~17 of 20 requests, and the old code
    # swallowed that failure — silently importing IPNI-only data with no nomenclatural
    # code, no ancestor authorship, and every synonym recorded as an accepted name.
    # See docs/plant_names.md and issue #98. Nothing here is async or fallible over the
    # network, so nothing here may swallow an exception.

    # The index handle is NOT cached. Holding it open locks the file on Windows (a rebuild
    # then fails with PermissionError) and pins a stale inode on POSIX (the app keeps serving
    # the old index after a rebuild). Opening per query costs ~1.5 ms and means a freshly
    # installed index is picked up on the next search, with no restart. See issue #104.

    def _append_wcvp_section(term: str) -> None:
        with dropdown:
            sec = ui.element("div")

        try:
            db = wcvp_svc.open_index()
        except wcvp_svc.IndexMissing:
            with sec:
                ui.label("World Checklist of Vascular Plants").classes("wcvp-section-label")
                ui.label(
                    "No plant index installed — see Settings → Name sources"
                ).classes("wcvp-hint")
            _show_dropdown()
            return

        try:
            results = _highest_rank_first(wcvp_svc.search(db, term, limit=8), term, lambda r: r.is_refused)
            if not results:
                return
            rendered = [
                (row,
                 None if row.is_refused else wcvp_svc.accepted_name(db, row),
                 wcvp_svc.refusal_reason(db, row) if row.is_refused else "")
                for row in results
            ]
        finally:
            db.close()

        with sec:
            ui.label("World Checklist of Vascular Plants").classes("wcvp-section-label")
            for row, accepted, reason in rendered:
                body = _wcvp_item_html(row, accepted, reason)

                if row.is_refused:
                    # No ✚ add badge and no click handler: the row informs, it does not act.
                    item = ui.element("div").classes(
                        "tw-result tw-dropdown-item tw-dropdown-item--blocked"
                    )
                    item.props(f'title="{_WCVP_BLOCKED_TITLE}"')
                    with item:
                        ui.html(body)
                    continue

                item_html = _WCVP_BADGE + body
                item = ui.element("div").classes(
                    "tw-result tw-dropdown-item tw-dropdown-item--wcvp"
                )
                with item:
                    ui.html(item_html)
                item.on(
                    "click",
                    lambda _, r=row, lbl=row.label, h=item_html: asyncio.ensure_future(
                        _on_wcvp_pick(r, lbl, h)
                    ),
                )
        _show_dropdown()

    async def _on_wcvp_pick(row, label: str, item_html: str) -> None:
        pick = _start_import(item_html, label)

        # Read everything needed from the index, then close it: an open handle blocks a
        # rebuild on Windows (#104), and the import preview below awaits a user decision.
        db = wcvp_svc.open_index()
        try:
            fields = wcvp_svc.fields_from_wcvp(db, row)
            source = wcvp_svc.index_meta(db).get("label", "WCVP")
        except wcvp_svc.NotImportable as exc:
            # A refused row has no click handler, so this is a data problem (e.g. a synonym
            # whose accepted name is missing from Kew's archive). Say so; never guess.
            with client:
                ui.notify(f"Cannot import: {exc}", type="negative", timeout=8000)
            _clear()
            return
        finally:
            db.close()
        await _import_plant(pick, fields, source)

    def _append_col_section(term: str):
        """Put the section in its place and return the coroutine that fills it, so that an
        unreachable server does not hold up the sections after it."""
        with dropdown:
            sec = ui.element("div")
        with sec:
            ui.label("Catalogue of Life").classes("wcvp-section-label")
            waiting = ui.label("Searching…").classes("wcvp-hint")
        _show_dropdown()
        return _fill_col_section(term, sec, waiting)

    async def _fill_col_section(term: str, sec, waiting) -> None:
        try:
            results = _highest_rank_first(await col_svc.search(term), term, lambda r: r.is_refused)
        except col_svc.ColError as exc:
            waiting.set_text(str(exc))
            return
        if not results:
            sec.delete()
            return
        waiting.delete()
        with sec:
            for row in results:
                accepted = SimpleNamespace(name=row.accepted, authorship=None) if row.accepted else None
                body = _wcvp_item_html(row, accepted, row.refusal)
                if row.is_refused:
                    with ui.element("div").classes(
                            "tw-result tw-dropdown-item tw-dropdown-item--blocked") as item:
                        ui.html(body)
                    item.props(f'title="{_WCVP_BLOCKED_TITLE}"')
                    continue
                item_html = _COL_BADGE + body
                with ui.element("div").classes(
                        "tw-result tw-dropdown-item tw-dropdown-item--wcvp") as item:
                    ui.html(item_html)
                item.on("click", lambda _, r=row, h=item_html: asyncio.ensure_future(
                    _on_col_pick(r, h)))

    async def _on_col_pick(row, item_html: str) -> None:
        pick = _start_import(item_html, row.label)
        try:
            fields = await col_svc.fields_for(row.id)
        except col_svc.ColError as exc:
            if pick == state["_pick"]:
                with client:
                    ui.notify(f"Cannot import: {exc}", type="negative", timeout=8000)
                _clear()
            return
        if pick != state["_pick"]:          # cleared, or another name chosen meanwhile
            return
        await _import_plant(pick, fields, col_svc.SOURCE)

    async def _import_plant(pick: int, fields: dict, source: str) -> None:
        mismatch_msgs: list[str] = []

        def _run_preview(session):
            return svc_taxa.get_or_create_from_wcvp_data(
                session, fields, mismatches=mismatch_msgs
            )

        def _run_apply(session):
            return svc_taxa.get_or_create_from_wcvp_data(session, fields)

        try:
            with session_factory() as session:
                changes = import_preview_svc.collect_import_preview(
                    session, lambda: _run_preview(session)
                )
        except Exception as exc:
            with client:
                ui.notify(f"Preview failed: {exc}", type="negative")
            _clear()
            return

        if not await _confirm_import(pick, changes, source):
            return

        try:
            with session_factory() as session:
                with session.begin():
                    tid = _run_apply(session).id
        except Exception as exc:
            with client:
                ui.notify(f"Local DB error: {exc}", type="negative")
            _clear()
            return

        state["taxon_id"] = tid
        with client:
            for msg in mismatch_msgs:
                ui.notify(f"Taxonomy mismatch: {msg}", type="warning", timeout=8000)
        if on_select:
            on_select(tid)

    # ── user-added name datasets (experimental) — LAST in the chain ────────────
    # Each registered dataset gets its own section, searched only after local / TaxonWorks /
    # WCVP have had their say. Index handles are opened per query and closed immediately, for
    # the same reasons as WCVP's (a held handle blocks a rebuild on Windows, pins a stale inode
    # on POSIX). A dataset whose index is missing is skipped in silence — it is registered but
    # not built, which the Settings card reports; a search box is not the place to nag.

    def _append_dataset_sections(term: str) -> None:
        for ds in ds_svc.list_datasets():
            try:
                spec = ds.spec
                db = ds.open()
            except (ns_svc.NameSourceError, OSError):
                continue
            try:
                results = _highest_rank_first(ns_svc.search(db, term, spec, limit=8), term,
                                              lambda r: r.is_refused(spec))
                if not results:
                    continue
                rendered = [
                    (row,
                     None if row.is_refused(spec) else ns_svc.accepted_name(db, row),
                     ns_svc.refusal_reason(db, row, spec) if row.is_refused(spec) else "")
                    for row in results
                ]
            finally:
                db.close()

            with dropdown:
                sec = ui.element("div")
            with sec:
                ui.label(f"{ds.label} · experimental").classes("wcvp-section-label")
                for row, accepted, reason in rendered:
                    body = _ds_item_html(row, accepted, reason, spec)
                    if row.is_refused(spec):
                        # No ✚ add badge and no click handler: the row informs, it does not act.
                        item = ui.element("div").classes(
                            "tw-result tw-dropdown-item tw-dropdown-item--blocked")
                        item.props(f'title="{_WCVP_BLOCKED_TITLE}"')
                        with item:
                            ui.html(body)
                        continue
                    item_html = _DS_BADGE + body
                    item = ui.element("div").classes(
                        "tw-result tw-dropdown-item tw-dropdown-item--wcvp")
                    with item:
                        ui.html(item_html)
                    item.on(
                        "click",
                        lambda _, r=row, d=ds, lbl=row.label, h=item_html:
                            asyncio.ensure_future(_on_dataset_pick(r, d, lbl, h)),
                    )
            _show_dropdown()

    async def _on_dataset_pick(row, ds, label: str, item_html: str) -> None:
        pick = _start_import(item_html, label)

        # Read everything needed from the index, then close it: an open handle blocks a rebuild
        # on Windows (#104), and the preview below awaits a user decision.
        db = ds.open()
        try:
            chain = ns_svc.chain_for(db, row, ds.spec)
        except ns_svc.NotImportable as exc:
            # A refused row has no click handler, so this is a data problem (e.g. a synonym
            # whose accepted name is missing from the archive). Say so; never guess.
            with client:
                ui.notify(f"Cannot import: {exc}", type="negative", timeout=8000)
            _clear()
            return
        finally:
            db.close()

        mismatch_msgs: list[str] = []

        def _run(session, mismatches=None):
            return svc_taxa.get_or_create_from_chain(
                session, chain["chain"],
                accepted_chain=chain["accepted_chain"],
                mismatches=mismatches,
            )

        try:
            with session_factory() as session:
                changes = import_preview_svc.collect_import_preview(
                    session, lambda: _run(session, mismatch_msgs)
                )
        except Exception as exc:
            with client:
                ui.notify(f"Preview failed: {exc}", type="negative")
            _clear()
            return

        if not await _confirm_import(pick, changes, ds.label):
            return

        try:
            with session_factory() as session:
                with session.begin():
                    tid = _run(session).id
        except Exception as exc:
            with client:
                ui.notify(f"Local DB error: {exc}", type="negative")
            _clear()
            return

        state["taxon_id"] = tid
        with client:
            for msg in mismatch_msgs:
                ui.notify(f"Taxonomy mismatch: {msg}", type="warning", timeout=8000)
        if on_select:
            on_select(tid)

    # ── debounced search ──────────────────────────────────────────────────────

    async def _on_search(e):
        if state["taxon_id"] is not None:
            return

        prev = state["_task"]
        if prev and not prev.done():
            prev.cancel()

        state["_dismissed"] = False
        if state.pop("_in_page", False):
            dropdown.style(remove="position:static")
        term = (e.value or "").strip()
        if term and state.pop("_kingdoms", False):      # no answer to what is typed now
            dropdown.clear()
            _hide_dropdown()
        if len(term) < 2:
            _hide_dropdown()
            mark_term(dropdown, term)
            if not term:
                _offer_kingdoms()
            return

        async def _do():
            try:
                await asyncio.sleep(0.15)

                dropdown.clear()
                mark_term(dropdown, term)

                if "local" in sources:
                    local = _with_session(
                        lambda s: svc_taxa.search_taxa_for_display(
                            s, term, limit=10,
                            nomenclatural_codes=nomenclatural_codes or None,
                            ranks=ranks() if ranks else None,
                        )
                    )
                    with dropdown:
                        _build_local_section(local)
                    _show_dropdown()

                if "taxonworks" in sources and tw_svc.is_configured():
                    await _append_tw_section(term)

                fill_col = None
                if "plants" in sources:
                    if get_config().plant_source == "col":
                        fill_col = _append_col_section(term)
                    else:       # local index: no await, no network, no failure to swallow
                        _append_wcvp_section(term)

                if "datasets" in sources:
                    # LAST in the chain, deliberately: a user-added checklist is the fallback
                    # when local / TaxonWorks / WCVP do not know the name, never a competitor
                    # to them. Local index, so no await and nothing to swallow.
                    _append_dataset_sections(term)

                if fill_col:
                    await fill_col

                if not any(isinstance(el, (ui.label, ui.html)) for el in dropdown.descendants()):
                    dropdown.clear()            # an empty box is no answer
                    with dropdown:
                        ui.label("Nothing found.").classes("tw-dropdown-empty")
                    if term == state.get("_seeded"):    # not typed: covers no button below the field
                        dropdown.style("position:static")
                        state["_in_page"] = True        # stays, or the button moves under the hand
                    _show_dropdown()

            except asyncio.CancelledError:
                pass

        state["_task"] = asyncio.create_task(_do())

    search_inp.on_value_change(_on_search)

    def _set_query(text: str) -> None:
        """Seed the box with `text` and run the search — used to auto-fetch a
        name known ahead of time (e.g. an imported host plant, #6). Clears any
        prior selection first so `_on_search` is not short-circuited."""
        _clear()
        term = state["_seeded"] = (text or "").strip()
        search_inp.value = term
        _on_search(SimpleNamespace(value=term))

    state["set_query"] = _set_query

    def _choose(taxon_id: int) -> None:
        """Choose a name of the database, as if the user had picked it from the list."""
        with session_factory() as s:
            known = s.get(svc_taxa.Taxon, taxon_id)
            name, label = svc_taxa.render_full_name_of(known), svc_taxa.compose_full_name(s, known)
        _enter_selected(name, label=label)
        state["taxon_id"] = taxon_id
        if on_select:
            on_select(taxon_id)

    state["choose"] = _choose

    def _suggest(text: str) -> None:
        """Search for `text` as soon as the user comes into the still empty field."""
        state["_suggested"] = text

    state["suggest"] = _suggest

    async def _on_blur(_):
        state["_dismissed"] = True
        await asyncio.sleep(0.2)
        if state["_dismissed"] and not state.get("_in_page"):      # not back in the field already
            _hide_dropdown()

    search_inp.on("blur", _on_blur)

    def _offer_kingdoms() -> None:
        if not offer_kingdoms or state["taxon_id"] is not None:
            return
        state["_kingdoms"] = True
        mark_term(dropdown, "")
        dropdown.clear()
        with dropdown:
            _build_local_section(_with_session(lambda s: svc_taxa.search_taxa_for_display(
                s, "", nomenclatural_codes=nomenclatural_codes or None, ranks=["kingdom"])))
            ui.label("Or type a name").classes("text-sm px-3 py-1").style("color:var(--tp-base-soft)")
        _show_dropdown()

    def _on_focus(_):
        # Back in the field: show the list again, also one that was answered meanwhile.
        state["_dismissed"] = False
        term = (search_inp.value or "").strip()
        suggested = state.pop("_suggested", "")
        if suggested and not term and state["taxon_id"] is None:
            _set_query(suggested)
            return
        if not term:
            _offer_kingdoms()
        if (state["taxon_id"] is None and len(term) >= 2 and dropdown.default_slot.children
                and dropdown.props.get("data-term") == term):
            _show_dropdown()

    search_inp.on("focus", _on_focus)

    def _set_label(text: str) -> None:
        """Rename a field that has a ``label``."""
        label_el.set_text(text)
        search_inp.props(f'placeholder="{text}"')

    state["set_label"] = _set_label
    state["clear"] = _clear
    # Typed but no name picked (yet): what a form must not drop silently.
    state["unpicked"] = lambda: ((search_inp.value or "").strip()
                                 if state["taxon_id"] in (None, -1) else "")

    if initial_taxon_id and initial_label:
        with session_factory() as s:        # as a name, in italics, like one just chosen
            known = s.get(svc_taxa.Taxon, initial_taxon_id)
            html = (svc_taxa.render_full_name_frozen(initial_label, taxon_rank=known.taxon_rank)
                    if known else _html_mod.escape(initial_label))
        _enter_selected(html, label=initial_label)
        state["taxon_id"] = initial_taxon_id

    return state
