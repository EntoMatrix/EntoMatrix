"""TaxonWorks sync tab (#149) — Collections (one Check) + Export, read-only against TW
until the user explicitly reconciles OTU ids or exports a spreadsheet.

``app/services/dwc_export.py`` (local eligibility + the DwC projection),
``app/services/tw_sync.py`` (taxon-name / OTU-id check) and the new
``app/services/tw_compare.py`` (the network half of #149's own "Step 1: Compare" —
existence + field-level diff against TaxonWorks' `dwc_occurrences` mirror, verified
against the live sandbox project, see that file's docstring) are the only sources of
truth; this file renders what they report and drives their write actions
(``reconcile_otu_ids`` and the TSV export — never a specimen-record write).

**One Check, owned by step 1** (spec 2026-10-23). `_on_check_repo` compares the collection
and also builds the export plan (`tw_export_preview.build_export_preview`); the Export step
has no check of its own. Opening it re-runs that same Check and previews the result
(`tw_export_view`); "Export spreadsheet (.tsv)" writes the stored `ExportResult.tsv` into
`data/taxonworks_exports/` (`dwc_export.write_export_file`), never a browser download.

**One collection at a time (required, not optional).** TaxonWorks' DwC-A import maps to a
single Namespace per upload (institutionCode+collectionCode, CLAUDE.md's "TaxonWorks
namespace" section), so a file mixing rows from two collections has nowhere consistent to
land. Every check in this tab is therefore scoped to one repository.

**Checks are per-collection and on demand, never automatic.** A compare issues one
TaxonWorks lookup per local catalog number (`tw_compare.py`'s docstring — `catalogNumber=`
is a real, verified exact-match filter, ~3s for 39 specimens), bounded concurrency so it
never bursts the server. Still never run for every collection the instant the tab opens:
each lookup is still one request against a shared public server, and the user may have
several collections open at once — the Collections table's "Check" stays a deliberate
per-row button (#149 follow-up), the same discipline that already governs Overpass/Photon
calls elsewhere in this app (CLAUDE.md's geocoding section), not merely a speed workaround.

**The tab carries no situation-specific copy.** Connection state (which host, whether
stored OTU ids are trusted here) is a fact about *whatever* TaxonWorks instance is
currently configured, not a standing warning banner — it is shown once, quietly, as part of
whichever collection's check surfaces it, rather than as an always-visible alarm before the
user has asked to check anything (#149 follow-up).

House style, taken from reading ``app/ui/batch_tab.py`` and ``app/ui/bulk_import_tab.py``
in full and ``app/ui/controlled_vocab_tab.py`` in part (used wherever the two disagree,
since it is the closer analogue — a collection-scoped operation with a results list and a
bulk action):

- **One `ui.card().classes("w-full max-w-5xl mx-auto shadow-sm")` per step**, headed by
  ``ui.label(...).classes("section-label")`` — never a raw ``ui.html`` heading.
- **State lives in one small mutable dict** (``state``) closed over by the handlers; no
  globals.
- **A results area is a single `ui.column()` that is `.clear()`ed and rebuilt** on every
  render (`batch_tab._render_results` / `bulk_import_tab._refresh_detail`), never patched
  piecewise.
- **A `ui.table` row action is a slot-emitted event**, exactly `controlled_vocab_tab.py`'s
  edit/merge/delete pattern (`add_slot("body-cell-actions", ...@click="$parent.$emit(...)"
  ...)`, `table.on(name, lambda e: handler(e.args))`) — not a hand-rolled per-row widget.
- **Buttons:** the primary action in a scoped tab is `.props("no-caps color=secondary")`
  (batch_tab's Fetch/Match/Apply-disposition); a low-emphasis follow-on action is
  `.props("flat dense no-caps size=sm")` (batch_tab's Copy/CSV buttons); a button that runs
  a network/long op shows `.props("loading")` while running and `.props(remove="loading")`
  in a `finally` (main.py's `_test_tw_connection`).
- **A disabled button's tooltip lives on a wrapping `ui.element("div")`, not the button
  itself** — a disabled Quasar button swallows hover, so a tooltip on it directly never
  shows (`record_sheet.py`'s Reprint button).
- **Badges** (`ui.badge(...).props(f"color={colour}")`) for small counts, using only colours
  already in use elsewhere (`primary` / `positive` / `warning` / `negative` / `grey`) —
  `bulk_import_tab`'s ready/imported/blocked/errored row.
- **Expansions** (`ui.expansion(...).classes("w-full")`, default closed) for anything
  infrequently relevant — advisory notes, withheld/refused/redacted detail
  (`bulk_import_tab`'s "Show blocked rows"; the progressive-disclosure rule).
- **Files the app writes** go into a known folder and are revealed in the file manager
  (`file_manager.reveal`, off the event loop) — the export uses no `ui.download`.
- **`ui.notify(..., type="positive"/"negative"/"warning")`**, `multi_line=True` for a
  longer message (`main.py`'s TW-connection test).
- De-emphasised helper text: `.classes("text-sm").style("color:var(--tp-base-soft)")`.
- **One step (card) visible at a time.** Reuses NiceGUI's own `ui.tabs()` /
  `ui.tab_panels()` with a Prev/Next pair, exactly `controlled_vocab_tab.py`'s own section
  list; ←/→ press Prev/Next (`step_keys`).
- Nothing here touches the network while the page is being built (no data comes from a
  network call at import/build time), and there is no `ui.timer` — nothing on this tab is
  a DB-backed select that can go stale.

**Taxonomy scope (optional).** Specimens can be restricted to one taxon and its
descendants (e.g. "Curculionoidea only") — filtering is done here, in the UI, by
restricting the `CollectionObject` query before it reaches `export_occurrences`/
`taxa_to_export`, and (design pass, live review — previously Export-step-only, which read
as a bug once the Collections diagram existed to disagree with it) `_load_report` /
`_on_check_repo` / `tw_compare.compare_repository`'s own `scope_taxon_ids`. Remembered
across restarts in `AppConfig.tw_scope_taxon_id` (CLAUDE.md's #149 section). The picker
reuses the existing taxon-search widget (`taxon_search.py::build_taxon_search`,
`sources=("local",)`) and the descendant expansion (`batch_ops.py::descendant_taxon_ids`)
— both already built for Batch tools' identical need.
"""
from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import datetime
from urllib.parse import urlsplit

from app.ui import step_keys
from nicegui import ui
from sqlalchemy.orm import selectinload

import app.ui.tw_divergence_view as tw_divergence_view
import app.ui.tw_export_view as tw_export_view
import app.services.tw_annotation_compare as tw_annotation_compare
import app.services.tw_association_compare as tw_association_compare
import app.services.repositories as repo_svc
import app.services.taxonworks as tw_svc
import app.services.tw_compare as tw_compare
import app.services.tw_divergence as tw_divergence
import app.services.tw_media_compare as tw_media_compare
from app.config import get_config, save_config, taxonworks_export_dir
from app.models import CollectingEvent, CollectionObject, Taxon, TaxonDetermination
from app.services import annotation_export, dwc_export, file_manager, taxa as taxa_svc, \
    tw_sync
from app.services.explore import specimen_rows_by_id
from app.services.taxa import confidential_taxa
from app.services.tw_export_preview import NAME_REASON, build_export_preview
from app.services.batch_ops import descendant_taxon_ids
from app.ui.taxon_search import build_taxon_search

_STEPS: tuple[tuple[str, str], ...] = (
    ("collections", "1 · Collections"),
    ("export", "2 · Export"),
    ("cannot", "3 · What cannot be exported"),
)
_STEP_KEYS = [k for k, _ in _STEPS]

# ── Status icon vocabulary (design pass) ──────────────────────────────────────────
# One Material icon per underlying FACT this tab can report about a specimen or
# file — reused wherever that fact appears, so the same condition reads as the same
# shape everywhere in the tab rather than being re-invented per section. Colour is
# always one of the five Quasar names already in use throughout this file (house
# style, module docstring) — no new colours or icons beyond this fixed set. Where a
# fact has more than one severity (e.g. a duplicate catalog number is a hard
# occurrence-level problem but only a soft exclusion for media, #157), the icon
# stays the same and only the colour changes — the same discipline already applied
# to the two causes of a leak (`_ICON_PRIVACY` vs. `_ICON_CURATION`).
_ICON_SYNCED = "check_circle"        # matches TaxonWorks exactly
_ICON_DIVERGED = "sync_problem"      # on TaxonWorks, at least one field differs
_ICON_NOT_UPLOADED = "cloud_upload"  # eligible locally, not sent yet
_ICON_DUPLICATE = "content_copy"     # one catalog number, more than one TW record
_ICON_PRIVACY = "lock_open"          # should be withheld, TaxonWorks still has it
_ICON_CURATION = "edit_note"         # no longer eligible, TaxonWorks still has it
_ICON_ORPHANED = "link_off"          # on TaxonWorks, no local specimen carries it
_ICON_MOVED = "swap_horiz"           # re-homed; TW and local namespace disagree
_ICON_PENDING = "hourglass_empty"    # not yet checked, or a lagging TW projection
_ICON_BROKEN_FILE = "broken_image"   # media row whose on-disk bytes are gone
_ICON_REMOTE_ONLY = "cloud"          # exists on TaxonWorks, nothing to do locally


def _status_badge(icon: str, color: str, text: str) -> None:
    """Icon + `ui.badge`, the app's own badge convention (module docstring) with a
    consistent icon prefix — one call site for every status badge in this tab, so
    the icon+colour pairing for a given fact can never drift between sections."""
    with ui.row().classes("items-center gap-1"):
        ui.icon(icon).props(f"color={color} size=18px")
        ui.badge(text).props(f"color={color}")


def _status_line(icon: str, color: str, text: str, *, classes: str) -> None:
    """Icon + `ui.label` — the sentence-length counterpart to `_status_badge`, for a
    status too long to fit a Quasar badge (the media panel's report lines). The icon
    stays anchored top-left while the label wraps."""
    with ui.row().classes("items-start gap-1 flex-nowrap"):
        ui.icon(icon).props(f"color={color} size=16px").classes("mt-0.5")
        ui.label(text).classes(f"flex-1 {classes}")


# ── Collections flow diagram (design pass, 4th attempt) ────────────────────────────
# A fixed-layout flowchart, not a Sankey: every box is the SAME size regardless of
# its count (live review: sizes must not scale with the number — a specimen count
# can climb very high, and a box sized to hold "Not uploaded 48213" legibly is not
# the same size as one sized to hold "Diverged 2"). What varies between collections
# is only which boxes exist (a zero-count category is omitted, never a zero-width
# sliver) and the numbers printed in them — the shape is otherwise identical every
# time, so returning collections stay recognisable at a glance rather than having to
# be re-read from scratch. Straight connector lines carry the "flow":
#
#     Total -> {Not eligible, Eligible} -> {Not uploaded, Uploaded} -> {Synced, Diverged}
#
# (live review: there was room to split "how many were even sent" from "of those
# sent, how many still match" instead of flattening both questions into one 3-way
# list — matches `tw_compare.CompareResult`'s own shape more closely: `not_on_tw` is
# a fundamentally different fact from `diverged`, which requires the row to be on
# TaxonWorks first.) Boxes are `@click="$parent.$emit('open_col', ...)"` targets,
# reusing the exact event the plain table already emits (`_on_open_col`) — every
# LEAF box (not "Uploaded", a structural grouping node with no facet of its own)
# opens exactly what the table's numeric columns used to. The click target and the
# label are grouped in one `<g>` (`_flow_box`) — a `@click` on the rect alone left
# the label unclickable, since the `<text>` painted on top of it intercepts the
# pointer (verified live). This requires a real Vue-template compilation context (a
# `q-td` slot) — a bare `ui.html()` snippet's `@click` is never compiled at all
# (verified live: a plain `ui.element('div').add_slot(...)` silently drops the
# directive); a one-row, headerless `ui.table` around this SVG gives it that context
# cheaply, reusing the one mechanism already proven to work in this file.
_FLOW_W, _FLOW_H = 660, 210
_FLOW_BOX_W = 110
_FLOW_BOX_H, _FLOW_GAP, _FLOW_GAP_X = 34, 8, 60
_FLOW_C1_X = 8
_FLOW_C2_X = _FLOW_C1_X + _FLOW_BOX_W + _FLOW_GAP_X
_FLOW_C3_X = _FLOW_C2_X + _FLOW_BOX_W + _FLOW_GAP_X
_FLOW_C4_X = _FLOW_C3_X + _FLOW_BOX_W + _FLOW_GAP_X
_FLOW_CENTER_Y = _FLOW_H / 2
# The Not-eligible/Eligible split (C1->C2) is the one place TWO columns each grow their
# OWN children (C3): Eligible's own 2-box subtree (Not uploaded/Uploaded) can extend up
# to (_FLOW_BOX_H+_FLOW_GAP)/2 ≈ 21px past Eligible's own top edge, and — since #170's
# "Leaked" box below hangs the same way off Not eligible — the two subtrees must never
# be close enough to touch. The plain `_FLOW_GAP` (8px) used everywhere else leaves only
# 8px between the parents themselves, nowhere near enough room; this split alone uses a
# wider gap so both subtrees have clearance regardless of which one currently has a
# child. Verified in `tests/test_tw_sync_flow_diagram.py` (rects never overlap).
_FLOW_C2_GAP = 30
# Fixed hex, not --tp-* vars: a flow segment must read the same saturated colour on
# both a light and a dark page background (the vars flip meaning between themes),
# unlike the icons/badges elsewhere which sit on a plain surface. `_FLOW_C_ELIGIBLE`
# and `_FLOW_C_UPLOADED` are deliberately their OWN colours, never reused from a
# child below them — reusing a child's colour for its parent read as if the two were
# the same category. `_FLOW_C_NOT_UPLOADED` (live review) is amber-700, the exact hex
# behind this file's own `text-amber-700` warning convention (§ module docstring) —
# "not yet uploaded" is the one flow fact this tab already treats as a warning
# elsewhere (the media panel's own "not yet on TaxonWorks" line). `_FLOW_C_UPLOADED`
# is `--tp-secondary`'s light-mode hex (#0369a1) — the one flow colour that already
# had a fixed meaning in this app, now correctly on the box it belongs to.
_FLOW_C_TOTAL = "#52525b"
_FLOW_C_NOT_ELIGIBLE = "#9ca3af"
_FLOW_C_ELIGIBLE = "#0e7490"
_FLOW_C_NOT_UPLOADED = "#b45309"
_FLOW_C_UPLOADED = "#0369a1"
_FLOW_C_SYNCED = "#16a34a"
_FLOW_C_DIVERGED = "#dc2626"
# Same red as Diverged, deliberately — both are "this needs attention now", and #170's
# Leaked box (on TaxonWorks despite being confidential locally: an active privacy
# breach) is if anything the more urgent of the two.
_FLOW_C_LEAKED = "#dc2626"


def _flow_stack(n: int, center_y: float, *, gap: float = _FLOW_GAP) \
        -> list[tuple[float, float]]:
    """`n` fixed-height boxes, stacked with a fixed gap, centred as a group on
    `center_y` — the box positions never depend on any count, only on how many
    boxes are present (0..2 here). `center_y` is the PARENT box's own vertical
    midpoint, not a fixed canvas centre (live review) — a column of two children
    must straddle the exact height the connecting line branches from, which is only
    the canvas centre for the first column; every later column's parent (e.g.
    "Eligible") is itself off-centre whenever ITS OWN column has two boxes.

    `gap` defaults to the module-wide `_FLOW_GAP` but is overridable — see
    `_FLOW_C2_GAP`, the one split whose two branches each grow their own subtree and so
    need more clearance between them than any other split in this tree."""
    if n <= 0:
        return []
    total_h = n * _FLOW_BOX_H + (n - 1) * gap
    y = center_y - total_h / 2
    out = []
    for _ in range(n):
        out.append((y, y + _FLOW_BOX_H))
        y += _FLOW_BOX_H + gap
    return out


def _flow_box(x: float, y0: float, y1: float, w: float, fill: str, label: str, *,
              text_color: str = "#fff", weight: int = 400,
              repo_id: int | None = None, col: str | None = None,
              tooltip: str = "Explore the subset", dashed_border: str = "") -> str:
    """A box + its label, grouped in one `<g>` so the click target covers the whole
    visible shape — a `@click` on the `<rect>` alone left the label unclickable,
    since the `<text>` painted on top of it intercepts the pointer (verified live:
    clicking the visible number inside a box did nothing until the two were grouped
    under one handler). Clickable boxes get the `.flow-box` hover class (its rule is
    injected once by `flow_diagram_svg`) and a native `<title>` tooltip — live review:
    a box must visibly react to hover and say what a click does, and *only* a real
    box may look hoverable (the table row itself has its own default hover highlight
    from this app's global `.q-table tbody tr:hover` rule, which read as "the whole
    background is clickable" until `_render_flow_rows` suppressed it for this table)."""
    click, cls, title = "", "", ""
    if repo_id is not None and col is not None:
        click = (f' style="cursor:pointer" @click="$parent.$emit(\'open_col\', '
                 f'{{repo_id: {repo_id}, col: \'{col}\'}})"')
        cls = ' class="flow-box"'
        title = f'<title>{tooltip}</title>'
    border = (f' stroke="{dashed_border}" stroke-width="2" stroke-dasharray="5,3"'
              if dashed_border else "")
    rect = (f'<rect x="{x:.1f}" y="{y0:.1f}" width="{w:.1f}" height="{y1 - y0:.1f}" '
            f'rx="4" fill="{fill}"{border}/>')
    text = _flow_label(x + w / 2, (y0 + y1) / 2 + 4, label, color=text_color,
                        weight=weight)
    return f'<g{cls}{click}>{title}{rect}{text}</g>'


def _flow_line(x0: float, y0: float, x1: float, y1: float, color: str) -> str:
    return (f'<line x1="{x0:.1f}" y1="{y0:.1f}" x2="{x1:.1f}" y2="{y1:.1f}" '
            f'stroke="{color}" stroke-width="3" stroke-linecap="round" opacity="0.55"/>')


def _flow_label(x: float, y: float, text: str, *, size: int = 11, weight: int = 400,
                anchor: str = "middle", color: str = "#fff") -> str:
    return (f'<text x="{x:.1f}" y="{y:.1f}" font-size="{size}" font-weight="{weight}" '
            f'text-anchor="{anchor}" fill="{color}" font-family="inherit" '
            f'style="pointer-events:none">{text}</text>')


def _flow_column(x: float, parent_box: tuple[float, float] | None, repo_id: int,
                  items: list[tuple], *,
                  gap: float = _FLOW_GAP) -> tuple[list[str], dict]:
    """Stack the non-zero `items` (count, colour, `open_col` name-or-None, label) at
    `x`, connected by a line from `parent_box`'s vertical centre (skipped if there is
    no parent, i.e. this is the first column). Returns the markup plus each item's
    own `(y0, y1)` box, keyed by its `open_col` name, so the NEXT column can anchor
    its own connector lines to a specific child rather than only ever to the parent.

    `gap` — see `_FLOW_C2_GAP`."""
    parts: list[str] = []
    boxes: dict[str, tuple[float, float]] = {}
    visible = [it for it in items if it[0] > 0]
    # Centre this column's stack on the PARENT box's own vertical midpoint (live
    # review), not a fixed canvas centre — so the branch line always leaves the
    # parent at its exact centre, with the (up to two) children straddling that
    # height symmetrically. Only the first column (no parent) uses the canvas centre.
    center_y = (parent_box[0] + parent_box[1]) / 2 if parent_box is not None \
        else _FLOW_CENTER_Y
    for (y0, y1), (n, color, col, label, *extra) in zip(
            _flow_stack(len(visible), center_y, gap=gap), visible):
        text_color = "#1f2937" if color == _FLOW_C_NOT_ELIGIBLE else "#fff"
        parts.append(_flow_box(x, y0, y1, _FLOW_BOX_W, color, f"{label} {n}",
                                text_color=text_color,
                                repo_id=repo_id if col else None, col=col,
                                **({"tooltip": extra[0]} if extra else {})))
        if parent_box is not None:
            p0, p1 = parent_box
            parts.append(_flow_line(x - _FLOW_GAP_X, (p0 + p1) / 2, x, (y0 + y1) / 2,
                                     color))
        if col:
            boxes[col] = (y0, y1)
        elif label:
            boxes[label] = (y0, y1)   # "Uploaded" — a structural node, no col
    return parts, boxes


def flow_diagram_svg(
    repo_id: int, total: int, not_eligible: int, eligible: int,
    not_uploaded: int, synced: int, diverged: int, *, pending: bool = False,
    leaked: int = 0, not_fully_checked: int = 0,
) -> str:
    """One collection's classification, as a fixed-layout flow diagram — box size
    never encodes the count (design pass, live review):

        Total -> {Not eligible, Eligible}
        Not eligible -> {Leaked}
        Eligible -> {Not uploaded, Uploaded}
        Uploaded -> {Synced, Diverged, Not fully checked}

    "Not fully checked" is drawn only when its count is > 0, in red, and clicking it
    re-runs the Check (`col="check"`): some comparisons could not be made, so those
    specimens are neither known to match nor known to differ.

    "Uploaded" (synced + diverged + not fully checked) is a structural grouping node, not itself a
    catalog-number facet the rest of the app knows how to list — it has no
    `open_col` click target, unlike every leaf box, which all reuse the identical
    facets the plain table's numeric columns already opened. `pending=True` (Check
    not yet run) draws only the first split. Pure function of the inputs — no
    NiceGUI/Vue involved beyond the literal markup, so it's testable and reviewable
    on its own (`tests/test_tw_sync_flow_diagram.py`).

    `leaked` (live review, #170 follow-up) is the already-on-TaxonWorks subset of
    `not_eligible` — every leaked specimen, both causes (confidential here, or no longer
    eligible on curatorial grounds), counted by the divergence report
    (`report.count("leaked")`) so the box, its click-through and the report's Leaked
    heading always agree. It hangs its own single box off "Not eligible". Known only
    once a Check has run (same as not_uploaded/synced/diverged), so it is 0 while
    pending."""
    if total <= 0:
        return f'<svg width="{_FLOW_W}" height="{_FLOW_H}" xmlns="http://www.w3.org/2000/svg"></svg>'

    # The `.flow-box` hover rule lives in the page-level stylesheet injected by
    # `build_tw_sync_tab` (its `ui.add_head_html(...)` call — an inline string, not a
    # named constant), not here — a `<style>` tag embedded in
    # this SVG string is silently stripped by Vue's runtime template compiler when the
    # string is compiled as a `q-td` slot (verified live: the tag never reached the
    # DOM at all), the same class of bug that made the label unclickable before boxes
    # were grouped in one `<g>`. Only markup that is itself an element with real
    # geometry survives that compilation step — CSS must be injected the other way.
    total_box = (_FLOW_CENTER_Y - _FLOW_BOX_H / 2, _FLOW_CENTER_Y + _FLOW_BOX_H / 2)
    specimen_word = "specimen" if total == 1 else "specimens"
    parts = [_flow_box(
        _FLOW_C1_X, *total_box, _FLOW_BOX_W, _FLOW_C_TOTAL,
        f"Total {total} {specimen_word}", weight=600, repo_id=repo_id, col="total",
    )]

    p2, boxes2 = _flow_column(_FLOW_C2_X, total_box, repo_id, [
        (not_eligible, _FLOW_C_NOT_ELIGIBLE, "not_eligible", "Not eligible"),
        (eligible, _FLOW_C_ELIGIBLE, "eligible", "Eligible"),
    ], gap=_FLOW_C2_GAP)
    parts += p2
    eligible_box = boxes2.get("eligible")
    not_eligible_box = boxes2.get("not_eligible")

    if pending:
        # Anchor on the Eligible box, or — when every specimen here is ineligible
        # (code review fix) — on Total instead, so the "Check now" box is always
        # drawn. This is a pending row's ONLY check affordance: the header's
        # Re-check button only appears once `pending` is false (`_render_flow_rows`),
        # so an eligible-box-only anchor left an all-ineligible collection with no
        # way at all to trigger its first Check from the flow view.
        if eligible_box is not None:
            y0, y1 = eligible_box
            src_x = _FLOW_C2_X + _FLOW_BOX_W
        else:
            y0, y1 = total_box
            src_x = _FLOW_C1_X + _FLOW_BOX_W
        # The Check trigger lives in the placeholder box itself (live review) —
        # clicking it emits `col: 'check'`, handled by `_render_flow_rows` calling
        # `_on_check_repo` for this row instead of `_on_open_col`. A dashed border
        # in the app's own action colour (`--tp-secondary`, the same blue every
        # primary button in this tab uses) plus a play glyph — live review: the
        # neutral grey fill alone didn't read as "click here", only as an inert
        # placeholder.
        parts.append(_flow_box(_FLOW_C3_X, y0, y1, _FLOW_BOX_W,
                                "var(--tp-base-muted)", "▶ Check now",
                                text_color="var(--tp-secondary)", weight=600,
                                dashed_border="var(--tp-secondary)",
                                repo_id=repo_id, col="check",
                                tooltip="Check this collection against "
                                        "TaxonWorks"))
        parts.append(_flow_line(src_x, (y0 + y1) / 2,
                                 _FLOW_C3_X, (y0 + y1) / 2, "var(--tp-base-muted)"))
        return (f'<svg width="{_FLOW_W}" height="{_FLOW_H}" '
                f'xmlns="http://www.w3.org/2000/svg">' + "".join(parts) + "</svg>")

    # Leaked hangs off Not eligible, not Eligible — a leaked specimen IS one of the
    # not-eligible ones (it withholds for the same reason any other does; it just
    # happens to already be sitting on TaxonWorks from before that reason applied).
    # Single-item column: no complementary "the rest" box, matching how this same
    # figure has always been an alert (the page's own separate issues list, `_ICON_
    # PRIVACY`), not a full partition of "Not eligible" into exhaustive categories.
    if not_eligible_box is not None and leaked > 0:
        p_leak, _boxes_leak = _flow_column(_FLOW_C3_X, not_eligible_box, repo_id, [
            (leaked, _FLOW_C_LEAKED, "leaked", "Leaked"),
        ])
        parts += p_leak

    uploaded = synced + diverged + not_fully_checked
    p3, boxes3 = _flow_column(_FLOW_C3_X, eligible_box, repo_id, [
        (not_uploaded, _FLOW_C_NOT_UPLOADED, "not_uploaded", "Not uploaded"),
        (uploaded, _FLOW_C_UPLOADED, None, "Uploaded"),
    ])
    parts += p3
    uploaded_box = boxes3.get("Uploaded")

    # #4 (live review) — everything eligible already matches TaxonWorks: say so
    # plainly rather than leaving the reader to notice an empty "Diverged" slot.
    all_synced = (uploaded > 0 and not_uploaded == 0 and diverged == 0
                  and not_fully_checked == 0)
    p4, _boxes4 = _flow_column(_FLOW_C4_X, uploaded_box, repo_id, [
        (synced, _FLOW_C_SYNCED, "synced", "✓ Synced" if all_synced else "Synced"),
        (diverged, _FLOW_C_DIVERGED, "diverged", "Diverged"),
        (not_fully_checked, _FLOW_C_DIVERGED, "check", "Not fully checked",
         "Some comparisons could not be made — re-run the Check "
         "(see 'Not fully checked' below for why)"),
    ])
    parts += p4

    return (f'<svg width="{_FLOW_W}" height="{_FLOW_H}" xmlns="http://www.w3.org/2000/svg">'
            + "".join(parts) + "</svg>")


def build_tw_sync_tab(session_factory, refreshers: dict | None = None,
                       open_explore=None, open_specimen=None) -> dict:
    """`open_explore(groups)` — hand a facet-group list (Explore's own `state["groups"]`
    shape) to Explore and switch the app to it, exactly the `on_open_specimen`/
    `on_open_event` "drill into another tab" pattern Explore itself already uses toward
    Records, just in the other direction (#149 follow-up: "let me examine these in
    Explore"). `None` when the caller hasn't wired it — every click site degrades to a
    no-op rather than raising, so this file still renders standalone (e.g. in a test).
    `open_specimen(id)` opens one in Records, for "Edit here" in the report.

    Returns the tab's handle: `{"on_shown": async callable}` for main.py to await when the
    TaxonWorks main tab becomes active."""
    # Page-level, not embedded in the per-row SVG string (design pass, live review):
    # a `<style>` tag placed *inside* `flow_diagram_svg`'s output is silently stripped
    # when that string is compiled as a `q-td` slot's Vue template — verified live,
    # the tag never reached the DOM at all, so a hover rule written there can never
    # fire. Both flow-diagram style rules live here instead, where the row-hover-kill
    # rule (below) was already proven to survive.
    #   - `.tp-flow-table tbody tr:hover` cancels this app's global
    #     `.q-table tbody tr:hover td` row-highlight (main.py) for the flow diagram's
    #     own one-row tables specifically — without it, the whole SVG's blank
    #     background looked hoverable/clickable, not just the actual boxes.
    #   - `.flow-box:hover rect` is the one remaining hover affordance, and it only
    #     ever covers a real `open_col` click target.
    ui.add_head_html(
        "<style>"
        ".tp-flow-table tbody tr:hover td{background:transparent !important}"
        ".flow-box{cursor:pointer}"
        ".flow-box:hover rect{filter:brightness(1.15)}"
        "</style>"
    )
    refreshers = refreshers or {}
    # `compare` is per-collection: {repo_id: {"result": CompareResult, "checks": [...],
    # "label": str, "export": {...}}} — step 1's Check, which also carries the export plan
    # step 2 previews (`export`, dropped when a new Check starts). Keyed by collection so a
    # Check of one collection can never gate the Export button of another.
    # `repo_id`/`repo_code` is the working collection.
    state: dict = {
        "repo_id": None, "repo_code": "",
        "compare": {}, "checking_repo": None,
        # Bumped by anything that makes a running Check's export plan stale (scope or
        # working-collection change, a save elsewhere): a Check that ends with another
        # generation than it started with stores no export plan.
        "generation": 0,
        # The last reconcile's `UnvouchedTaxon` rows — the names still holding an id
        # this instance would not vouch for, kept so the list stays on screen and can
        # be acted on, rather than vanishing with the toast that announced the count.
        "unvouched": (),
    }
    # Called with `repo_id` once step 1's Check has finished, whether it succeeded or
    # failed, so a later step can re-render from `state["compare"][repo_id]`. Called
    # plainly, one after another: a callback that raises surfaces as an error, it is
    # not swallowed.
    on_check_done: list[Callable[[int], None]] = []

    with session_factory() as _s:
        _default_repo = repo_svc.get_default(_s)
        state["repo_id"] = _default_repo.id if _default_repo else None
        state["repo_code"] = repo_svc.display_label(_default_repo) if _default_repo else ""

    def _repo_options(s) -> dict:
        return {r.id: repo_svc.display_label(r)
                for r in repo_svc.list_repositories(s)}

    def _scoped_cos(s, scope_id, *, repo_id: int | None = None,
                     expanded_scope_ids: set[int] | None = None) \
            -> list[CollectionObject]:
        """One collection's specimens, restricted to the optional taxon scope.
        Re-run per session that needs the rows — the returned instances must never
        outlive `s` (`export_occurrences` lazy-loads off them). `repo_id` defaults to the Export
        step's own working collection — the Collections step (design pass, live
        review: the taxon restriction must apply there too, not only at export
        time) passes each row's own `repo_id` instead, reusing this exact query
        rather than a second copy of the join. Defined here, ahead of both the
        Collections and Export step sections, because `_load_report` (Collections)
        calls it synchronously during the initial page build — long before the
        Export step section that used to own this function would even have run.

        `expanded_scope_ids`: the descendant expansion, when the caller already
        computed it (code review fix — `_load_report` loops over every repository
        with the SAME `scope_id`; without this, `descendant_taxon_ids` re-walked
        the same taxon tree once per collection for no reason). Left `None`
        (the default) this computes it itself, exactly as before.

        One collection at a time (required, not a convenience) — TaxonWorks'
        DwC-A import maps to a single Namespace per upload, so a file mixing rows
        from two collections has nowhere consistent to land.
        """
        q = (
            s.query(CollectionObject)
            # `export_decision` (called per row by `_load_report`/`ineligible_specimens`/
            # `eligible_specimens`) reads `co.collecting_event.recorded_by_person` — without
            # this eager-load every one of those calls is a fresh lazy-loaded round trip
            # (code review fix: this option existed on the pre-scoping query this replaced
            # and was silently dropped when the query moved here).
            .options(
                selectinload(CollectionObject.collecting_event)
                .selectinload(CollectingEvent.recorded_by_person)
            )
            .filter(CollectionObject.repository_id ==
                    (repo_id if repo_id is not None else state["repo_id"]))
            .order_by(CollectionObject.catalog_number)
        )
        if scope_id is not None:
            # Every descendant (species under a genus, subspecies under a
            # species, …) counts as "in scope" — the same expansion Batch tools
            # uses for "all specimens of a taxon" (batch_ops.py).
            scope_ids = (expanded_scope_ids if expanded_scope_ids is not None
                         else descendant_taxon_ids(s, scope_id))
            q = q.join(
                TaxonDetermination,
                (TaxonDetermination.collection_object_id == CollectionObject.id)
                & (TaxonDetermination.is_current == 1),
            ).filter(TaxonDetermination.taxon_id.in_(scope_ids))
        return q.all()

    def _open_catalog_numbers(catalog_numbers, label: str) -> None:
        """The generic hand-off to Explore for "these specific specimens" — every
        report-table cell below that isn't the whole-collection case goes through this
        one function, so there is exactly one place that builds a `catalog_numbers`
        facet group (app/services/explore.py)."""
        if open_explore is None:
            return
        # A specimen in a foreign collection may have no catalog number, and this
        # hand-off addresses specimens by number — say so rather than drop them quietly.
        numberless = sum(1 for c in catalog_numbers if not c)
        catalog_numbers = [c for c in catalog_numbers if c]
        if numberless:
            ui.notify(
                f"{numberless} specimen(s) without a catalog number cannot be listed "
                "here — find them in Explore by their collection.",
                type="warning", multi_line=True, timeout=8000)
        if not catalog_numbers:
            ui.notify("Nothing to show — this is empty.", type="info")
            return
        open_explore([{"op": "and", "facets": [{
            "kind": "catalog_numbers", "label": label,
            "key": tuple(catalog_numbers), "tag": "TaxonWorks sync",
        }]}])

    def _render_blocking_names(blocking) -> None:
        """The export's blocking names (step 2's Names block), each with the real reason
        from `NAME_REASON` — never "missing" unless `status == "missing"` (§5c)."""
        if not blocking:
            return
        ui.label(f"Names blocking export ({len(blocking)})").classes("section-label mt-3")
        for c in blocking:
            with ui.column().classes("w-full gap-0 mt-1"):
                ui.label(
                    f"{c.local_name} ({c.local_rank or '—'}) — {NAME_REASON[c.status]}"
                ).classes("text-sm font-medium")
                for note in c.notes:
                    ui.label(f"· {note}").classes("text-xs") \
                        .style("color:var(--tp-base-soft)")
                if c.candidates:
                    cand_txt = "; ".join(
                        f"{cd.cached} {cd.authorship or ''} ({cd.rank or '—'})".strip()
                        for cd in c.candidates
                    )
                    ui.label(f"· candidates on TaxonWorks: {cand_txt}") \
                        .classes("text-xs").style("color:var(--tp-base-soft)")
                if c.status == "missing":
                    ui.label(
                        "Add this name in TaxonWorks, then run Check again."
                    ).classes(f"text-xs {tw_divergence_view._RED_TEXT}")
                    ui.link(
                        "Open TaxonWorks → New taxon name",
                        f"{tw_svc.web_base()}/tasks/nomenclature/new_taxon_name",
                        new_tab=True,
                    ).classes("text-xs")

    # ── Step navigation — one card visible at a time (NiceGUI tabs) ─────────────────────
    with ui.row().classes("w-full max-w-5xl mx-auto items-center gap-2 mb-2 flex-nowrap"):
        prev_btn = ui.button("Prev", icon="chevron_left") \
            .props("flat dense no-caps").tooltip("Previous step (wraps around)")
        with ui.tabs().props("dense inline-label outside-arrows mobile-arrows") \
                .classes("flex-1 min-w-0") as step_tabs:
            for _key, _title in _STEPS:
                ui.tab(_key, label=_title)
        next_btn = ui.button("Next", icon="chevron_right") \
            .props("flat dense no-caps icon-right").tooltip("Next step (wraps around)")

    def _cycle(step: int) -> None:
        cur = step_tabs.value or _STEP_KEYS[0]
        idx = (_STEP_KEYS.index(cur) + step) % len(_STEP_KEYS)
        step_tabs.set_value(_STEP_KEYS[idx])

    prev_btn.on_click(lambda: _cycle(-1))
    next_btn.on_click(lambda: _cycle(+1))
    step_keys.mark("taxonworks", step_tabs, prev_btn, next_btn)

    with ui.tab_panels(step_tabs, value=_STEP_KEYS[0]).classes("w-full").props("keep-alive"):

        # ── Step 1 — Collections (per-collection #149 "Step 1: Compare") ───────────────
        with ui.tab_panel("collections").classes("p-0"):
            with ui.card().classes("w-full max-w-5xl mx-auto shadow-sm"):
                # Header block, condensed (D9): one gap-1 column instead of each
                # line carrying its own top margin.
                with ui.column().classes("w-full gap-1"):
                    with ui.row().classes("w-full items-center justify-between"):
                        ui.label("Collections").classes("section-label")
                        # Inline with the title (design pass, live review) rather than its
                        # own row below — saves vertical space; flow view is the default,
                        # the switch is the escape hatch back to the plain table.
                        flow_switch = ui.switch("Flow diagram", value=True) \
                            .props("color=secondary dense") \
                            .tooltip("Off shows the plain table")
                    cfg = get_config()
                    host = urlsplit(cfg.tw_base).netloc or "(not configured)"
                    ui.label(f"Connected to {host}.").classes("text-sm") \
                        .style("color:var(--tp-base-soft)")
                    ui.label(
                        "TaxonWorks allows only one collection (namespace) per upload. "
                        "Select a collection to work on:"
                    ).classes("text-sm").style("color:var(--tp-base-soft)")

                    # ── Working collection — first, not last: everything below (the
                    # report, a per-row Check, the Export step) is scoped by or acts on
                    # one collection, so picking it is the first decision, not something
                    # found at the bottom after already having looked at everything.
                    with ui.row().classes("items-center gap-2 mt-1"):
                        wc_label = ui.label().classes("text-sm font-medium")
                        wc_change_btn = ui.button("Change", icon="swap_horiz") \
                            .props("flat dense no-caps size=sm")
                    wc_select = ui.select(
                        options={}, label="Working collection",
                        with_input=True,
                    ).classes("w-full").style("display:none")

                    def _sync_wc_label() -> None:
                        if state["repo_id"] is None:
                            wc_label.set_text(
                                "⚠ No default collection set — choose one below, or set "
                                "one in Settings."
                            )
                            wc_select.style("display:block")
                        else:
                            wc_label.set_text(f"Working collection: {state['repo_code']}")

                    def _toggle_wc_change() -> None:
                        state["wc_open"] = not state.get("wc_open", False)
                        wc_select.style(
                            "display:block" if state["wc_open"] else "display:none")
                        if state["wc_open"]:
                            with session_factory() as s:
                                wc_select.set_options(_repo_options(s))

                    wc_change_btn.on_click(_toggle_wc_change)

                    def _on_wc_change(e) -> None:
                        if not e.value:
                            return
                        with session_factory() as s:
                            r = s.get(repo_svc.Repository, e.value)
                        if r is None:
                            return
                        state["repo_id"] = r.id
                        state["repo_code"] = repo_svc.display_label(r)
                        state["generation"] += 1
                        _sync_wc_label()
                        wc_select.style("display:none")
                        _render_report()
                        # Step 2 showed the previous collection's plan: clear it, so no
                        # Export button stands for a collection no longer worked on.
                        _sync_export_header()
                        _clear_export()

                    wc_select.on_value_change(_on_wc_change)
                    _sync_wc_label()

                    # ── Taxon scope (optional) — beside the working collection ──────────
                    # Both answer "what am I working on", so they belong together; it used
                    # to sit on the Export card, where it read as an export-time argument
                    # rather than a standing choice. Remembered across restarts in
                    # `AppConfig.tw_scope_taxon_id` (see the field's comment for why config
                    # rather than a table, and what the dangling-reference guard is for).
                    _scope_seed_id = get_config().tw_scope_taxon_id
                    _scope_seed_label = ""
                    _scope_was_stale = False
                    if _scope_seed_id is not None:
                        with session_factory() as _s:
                            _seed = _s.get(Taxon, _scope_seed_id)
                            if _seed is None:
                                # The remembered taxon is gone (deleted, or merged away).
                                # Keeping it would silently scope every export to nothing —
                                # the silent wrong value of §2 — so it is dropped and said.
                                _scope_was_stale = True
                                _scope_seed_id = None
                                _cfg = get_config()
                                _cfg.tw_scope_taxon_id = None
                                save_config(_cfg)
                            else:
                                _scope_seed_label = taxa_svc.compose_scientific_name(
                                    _s, _seed)

                    ui.label("Restrict to a taxon (optional)").classes(
                        "text-sm font-semibold mt-1")
                    ui.label(
                        "Only specimens currently determined within this taxon (and its "
                        "descendants) are in scope — e.g. Curculionoidea only. Leave "
                        "empty for the whole collection. Applies to the export file and "
                        "to the report below."
                    ).classes("text-xs").style("color:var(--tp-base-soft)")
                    if _scope_was_stale:
                        ui.label(
                            "The remembered taxon no longer exists and was cleared — "
                            "every specimen in the collection is in scope again."
                        ).classes("text-xs text-amber-700")

                    def _remember_scope(taxon_id: int | None) -> None:
                        cfg = get_config()
                        cfg.tw_scope_taxon_id = taxon_id
                        save_config(cfg)
                        _sync_export_header()
                        # A compare is only valid for the scope it ran under (final
                        # review): drop every cached result and its rendered list, so
                        # the counts read "Pending" until the next Check.
                        state["generation"] += 1
                        state["compare"].clear()
                        compare_results.clear()
                        _clear_export()
                        # The Collections diagram/table reads this same config value
                        # (`_load_report`'s `scope_id`) — without an explicit refresh here
                        # it kept showing whatever subset was in scope at the last page
                        # load or Check, including after the restriction was cleared back
                        # to "the whole collection" (live review).
                        _render_report()

                    with ui.row().classes("w-full items-center gap-2 mt-1"):
                        scope_state = build_taxon_search(
                            session_factory, sources=("local",),
                            placeholder="e.g. Curculionoidea — leave empty for the whole "
                                        "collection",
                            initial_taxon_id=_scope_seed_id,
                            initial_label=_scope_seed_label,
                            on_select=_remember_scope,
                        )

                        def _clear_scope() -> None:
                            # An explicit control, because the widget's own clear does not
                            # fire `on_select` — without this the remembered value could be
                            # emptied on screen while config.json still held it.
                            scope_state["clear"]()
                            _remember_scope(None)

                        ui.button("Clear", icon="close", on_click=_clear_scope) \
                            .props("flat dense no-caps size=sm")

                # Consent policy — read-only here (Settings owns it), but the eligible/
                # not-eligible split depends on it, so it must be visible without a
                # trip to Settings to find out which one is active. Only the active
                # option is shown, not both. Rendered per-diagram, not once at the top
                # of the card (design pass, live review: "most intuitive" beneath each
                # collection's own title and diagram, where the number it explains
                # actually lives) — `_consent_status_text()` is called fresh each
                # render rather than kept live via a shared label, since the whole row
                # is already rebuilt on every `_render_report()` refresh anyway.
                _CONSENT_OPT_TEXT = {
                    "name_removed": "Export the record with their name removed",
                    "consented_only": "Do not export",
                }

                def _consent_status_text() -> str:
                    nonconsent = get_config().tw_export_nonconsent or "name_removed"
                    active = _CONSENT_OPT_TEXT.get(nonconsent, nonconsent)
                    return f"Collectors who did not explicitly consent: {active}"

                ui.separator().classes("my-3")

                report_state: dict = {
                    "rows": [], "reasons": {}, "table": None,
                    "flow_view": True,
                }
                report_col = ui.column().classes("w-full mt-2")

                def _load_report(s) -> None:
                    # The optional taxon restriction applies here too now (design
                    # pass, live review) — it used to be Export-step-only (the module
                    # docstring's own prior claim), which read as a bug once the
                    # Collections diagram existed to compare against: restricting the
                    # export to Curculionoidea while this report still counted every
                    # specimen made "Total" look wrong rather than merely unscoped.
                    # `_scoped_cos` is the Check's own query (above), reused
                    # rather than a second copy of the taxon-descendant join.
                    scope_id = get_config().tw_scope_taxon_id
                    # Computed once (code review fix), not once per repository below —
                    # every collection in this loop shares the same `scope_id`, so the
                    # descendant-taxon walk it drives is the same set every time.
                    scope_ids = (descendant_taxon_ids(s, scope_id)
                                 if scope_id is not None else None)
                    rows: list[dict] = []
                    reasons_by_repo: dict[int, tuple] = {}
                    # Only the working collection — TaxonWorks takes one collection
                    # (namespace) per upload, so the report shows the one being worked
                    # on, never every collection side by side.
                    working = (s.get(repo_svc.Repository, state["repo_id"])
                               if state["repo_id"] is not None else None)
                    for r in ([working] if working is not None else []):
                        cos = _scoped_cos(s, scope_id, repo_id=r.id,
                                          expanded_scope_ids=scope_ids)
                        hidden = confidential_taxa(s)
                        eligible = sum(1 for co in cos if dwc_export.export_decision(
                            co, confidential_taxa=hidden).eligible)
                        # Already-checked collections keep their real numbers across a
                        # report refresh (e.g. after switching the working collection
                        # below) instead of resetting to "Pending". Short on purpose
                        # (design pass) — "Check pending" ×3 columns was most of why
                        # this table needed a horizontal scrollbar.
                        cached = state["compare"].get(r.id)
                        pending = "Pending"
                        rows.append({
                            "repo_id": r.id,
                            "collection": repo_svc.display_label(r),
                            "total": len(cos),
                            "eligible": eligible,
                            "not_eligible": len(cos) - eligible,
                            # Counted by the divergence report (the one source for
                            # synced / diverged / not fully checked), not by the
                            # occurrence compare alone.
                            "synced": (cached["report"].count("synced")
                                       if cached else pending),
                            "diverged": (cached["report"].count("diverged")
                                         if cached else pending),
                            "not_fully_checked": (
                                cached["report"].count("not_fully_checked")
                                if cached else pending),
                            "not_uploaded": (len(cached["result"].not_on_tw)
                                             if cached else pending),
                            # #170 follow-up — withheld here but already on
                            # TaxonWorks, its own diagram box. Counts BOTH causes
                            # (confidential, or no longer eligible), by the divergence
                            # report, so it matches the report's Leaked heading and
                            # badge (final review); those name the confidential subset.
                            "leaked": (cached["report"].count("leaked")
                                       if cached else pending),
                        })
                        reasons_by_repo[r.id] = tw_compare.ineligible_specimens(
                            s, repository_id=r.id, scope_taxon_ids=scope_ids)
                    report_state["rows"] = rows
                    report_state["reasons"] = reasons_by_repo

                # Every numeric column hands its specimens to Explore on click (#149
                # follow-up — "let me examine these"), except "collection" (a label, not
                # a count) and "actions" (its own Check button). One handler for all six:
                # the column name IS the row dict's own key, so no per-column function.
                _CLICKABLE_COLS = (
                    "total", "not_eligible", "eligible", "not_uploaded", "synced",
                    "diverged", "not_fully_checked", "leaked",
                )
                # icon + Quasar colour-when-nonzero for the four columns that report a
                # compare outcome (module-level icon vocabulary).
                _STATUS_COL_ICON = {
                    "not_uploaded": (_ICON_NOT_UPLOADED, "primary"),
                    "synced": (_ICON_SYNCED, "positive"),
                    "diverged": (_ICON_DIVERGED, "negative"),
                    "not_fully_checked": (_ICON_DIVERGED, "negative"),
                    "leaked": (_ICON_PRIVACY, "negative"),
                }

                def _on_open_col(payload: dict) -> None:
                    repo_id = payload.get("repo_id")
                    col = payload.get("col")
                    row = next(
                        (r for r in report_state["rows"] if r["repo_id"] == repo_id),
                        None)
                    if row is None:
                        return
                    label = row["collection"]

                    if col == "total":
                        # NOT the plain "every specimen in this repository" facet any
                        # more (code review fix) — under an active taxon scope that
                        # facet is the whole collection, disagreeing with the (scoped)
                        # number on the box itself. `_scoped_cos` is the same query
                        # `_load_report` used to compute that number, so the hand-off
                        # and the count it came from can never disagree.
                        scope_id = get_config().tw_scope_taxon_id
                        with session_factory() as s:
                            cats = [co.catalog_number for co in
                                    _scoped_cos(s, scope_id, repo_id=repo_id)]
                        _open_catalog_numbers(cats, label)
                        return

                    if col == "not_eligible":
                        # Already resolved for the "Why some are not eligible"
                        # expansion — reuse it rather than re-querying.
                        cats = [cat for cat, _ in
                                report_state["reasons"].get(repo_id, ())]
                        _open_catalog_numbers(cats, f"{label} — not eligible")
                        return

                    if col == "eligible":
                        # Scope-aware (code review fix — this used to ignore the taxon
                        # restriction, so clicking "Eligible" under an active scope
                        # opened every eligible specimen in the whole collection).
                        scope_id = get_config().tw_scope_taxon_id
                        with session_factory() as s:
                            scope_ids = (descendant_taxon_ids(s, scope_id)
                                         if scope_id is not None else None)
                            cats = tw_compare.eligible_specimens(
                                s, repository_id=repo_id, scope_taxon_ids=scope_ids)
                        _open_catalog_numbers(list(cats), f"{label} — eligible")
                        return

                    # The remaining four (not_uploaded / synced / diverged / leaked)
                    # only exist once this collection's own Check has run — the table
                    # shows "Check pending" for them until then, so there is nothing to
                    # hand to Explore yet.
                    data = state["compare"].get(repo_id)
                    if data is None:
                        ui.notify("Run Check for this collection first.",
                                  type="warning")
                        return
                    result: tw_compare.CompareResult = data["result"]
                    if col == "not_uploaded":
                        _open_catalog_numbers(
                            list(result.not_on_tw), f"{label} — not yet uploaded")
                    elif col in ("synced", "diverged", "not_fully_checked"):
                        _suffix = {"synced": "matches TaxonWorks",
                                   "diverged": "diverged",
                                   "not_fully_checked": "not fully checked"}[col]
                        _open_catalog_numbers(
                            list(data["report"].catalog_numbers(col)),
                            f"{label} — {_suffix}")
                    elif col == "leaked":
                        _open_catalog_numbers(
                            list(data["report"].catalog_numbers("leaked")),
                            f"{label} — on TaxonWorks but withheld here")

                def _render_report() -> None:
                    # No explicit consent-status sync needed here any more — each
                    # row's card calls `_consent_status_text()` fresh as part of
                    # `_render_flow_rows`, and the whole `report_col` is rebuilt below
                    # regardless, so a stale value can't linger either way.
                    report_col.clear()
                    with session_factory() as s:
                        _load_report(s)
                    rows = report_state["rows"]
                    with report_col:
                        if not rows:
                            ui.label(
                                "Choose a working collection above."
                            ).classes("text-sm").style("color:var(--tp-base-soft)")
                            return
                        if report_state["flow_view"]:
                            _render_flow_rows(rows)
                        else:
                            _render_table(rows)
                        # No "Why some are not eligible" list here any more (#170,
                        # debloating): clicking a collection's "Not eligible" box (the
                        # flow diagram) or column (the plain-table fallback) opens the
                        # exact same catalog-number list in Explore, where each
                        # specimen row now carries its own withheld-reason badges
                        # (record_summary.py's `consent_badge_html`/
                        # `identification_doubt_badge_html`) — one list, not two, and
                        # the one in Explore can't grow unbounded the way an
                        # always-expanded page-level list would for a big database.

                def _render_table(rows: list[dict]) -> None:
                    table = ui.table(
                        columns=[
                            {"name": "collection", "label": "Collection",
                             "field": "collection", "align": "left"},
                            # Short headers (design pass) — the long originals
                            # ("Collection objects (local)", "Matches TaxonWorks")
                            # were the main reason this table needed a horizontal
                            # scrollbar even on a normal window; the "Eligible = …"
                            # legend line below already spells the columns out in
                            # full, so the header only needs to be recognisable, not
                            # self-explanatory.
                            {"name": "total", "label": "Total",
                             "field": "total", "align": "right"},
                            {"name": "not_eligible", "label": "Not eligible",
                             "field": "not_eligible", "align": "right"},
                            {"name": "eligible", "label": "Eligible",
                             "field": "eligible", "align": "right"},
                            {"name": "not_uploaded", "label": "Not uploaded",
                             "field": "not_uploaded", "align": "right"},
                            {"name": "synced", "label": "Synced",
                             "field": "synced", "align": "right"},
                            {"name": "diverged", "label": "Diverged",
                             "field": "diverged", "align": "right"},
                            {"name": "not_fully_checked", "label": "Not fully checked",
                             "field": "not_fully_checked", "align": "right"},
                            # #170 follow-up: the plain-table view is a fallback for
                            # the flow diagram, not a lesser one — it must offer the
                            # same visibility into a live privacy breach (a specimen
                            # confidential here that TaxonWorks still holds).
                            {"name": "leaked", "label": "Leaked",
                             "field": "leaked", "align": "right"},
                            {"name": "actions", "label": "",
                             "field": "actions", "align": "right"},
                        ],
                        rows=rows, row_key="repo_id",
                    ).classes("w-full").props("flat dense wrap-cells")
                    table.add_slot("body-cell-actions", """
                        <q-td :props="props">
                            <q-btn color="secondary" dense no-caps size="sm"
                                icon="fact_check" label="Check"
                                @click="$parent.$emit('check_repo', props.row)" />
                        </q-td>
                    """)
                    table.on("check_repo", lambda e: _on_check_repo(e.args))
                    # The three compare-derived columns carry a status icon (design
                    # pass) — the same icon+colour this tab uses everywhere else for
                    # the same fact (synced/diverged/not-uploaded). "Pending" (no
                    # compare run yet) shows the neutral hourglass instead; a real
                    # zero shows grey, a real nonzero shows the fact's colour.
                    # `total`/`eligible`/`not_eligible` are plain counts, not a
                    # compare outcome, so they stay unstyled.
                    for _col in _CLICKABLE_COLS:
                        icon_html = ""
                        if _col in _STATUS_COL_ICON:
                            _icon, _color = _STATUS_COL_ICON[_col]
                            icon_html = f"""
                                <q-icon v-if="props.row.{_col} === 'Pending'"
                                    name="{_ICON_PENDING}" size="14px" color="grey" />
                                <q-icon v-else name="{_icon}" size="14px"
                                    :color="props.row.{_col} > 0 ? '{_color}' : 'grey'" />
                            """
                        table.add_slot(f"body-cell-{_col}", f"""
                            <q-td :props="props" class="text-right"
                                style="cursor:pointer"
                                @click="$parent.$emit('open_col',
                                    {{repo_id: props.row.repo_id, col: '{_col}'}})">
                                <span class="row items-center justify-end no-wrap"
                                    style="gap:2px">
                                    {icon_html}
                                    <span style="text-decoration:underline dotted">
                                        {{{{ props.row.{_col} }}}}
                                    </span>
                                </span>
                            </q-td>
                        """)
                    table.on("open_col", lambda e: _on_open_col(e.args))
                    report_state["table"] = table

                def _render_flow_rows(rows: list[dict]) -> None:
                    """One flow diagram per collection — the Collection name stays (so
                    the row is still identifiable); the six numeric columns are
                    replaced by `flow_diagram_svg`'s picture of the same six numbers.
                    `not_uploaded`/`synced`/`diverged` read "Pending" before that
                    collection's own Check has run, and the Check trigger lives
                    directly in the diagram's "Check pending" box (live review) rather
                    than a separate button — a small icon-only Recheck button stays in
                    the header only once a collection HAS been checked, since the
                    diagram no longer has a pending box to click at that point.

                    Each diagram is its own one-row, headerless `ui.table` — not a
                    `ui.card` + `ui.html()` — because only a `q-td` slot actually
                    compiles the `@click="$parent.$emit(...)"` directives baked into
                    the SVG by `flow_diagram_svg`; a bare `ui.html()` snippet's clicks
                    go nowhere (verified live). `.tp-flow-table` cancels this app's
                    global `.q-table tbody tr:hover` row highlight (live review: it
                    made the whole diagram's blank background look clickable, which
                    was misleading — only `flow_diagram_svg`'s own `.flow-box` hover
                    rule should suggest anything is clickable)."""
                    for r in rows:
                        pending = r["synced"] == "Pending"
                        svg = flow_diagram_svg(
                            r["repo_id"], r["total"], r["not_eligible"], r["eligible"],
                            0 if pending else r["not_uploaded"],
                            0 if pending else r["synced"],
                            0 if pending else r["diverged"],
                            pending=pending,
                            not_fully_checked=0 if pending else r["not_fully_checked"],
                            leaked=0 if pending else r["leaked"],
                        )
                        with ui.card().classes("w-full mb-2 shadow-none") \
                                .props("bordered"):
                            # Created before anything that references it (code review
                            # fix): a `for` loop does not open a new Python scope, so
                            # `row_status` is one variable in `_render_flow_rows` that
                            # every iteration REBINDS — a closure that reads it by
                            # name, not as a bound default argument, resolves it at
                            # CLICK time, by which point the loop has finished and
                            # every row's callback sees the LAST row's label (verified:
                            # this was the actual live bug — clicking any non-last
                            # collection's Check/Re-check wrote its status into the
                            # last collection's card instead of its own). `row=r` below
                            # already used the correct pattern; `row_status` now does
                            # too, bound explicitly wherever it is used.
                            row_status = ui.label("").classes(
                                "text-sm font-semibold mt-1") \
                                .style("color:var(--tp-secondary);order:99")

                            with ui.row().classes("w-full items-center justify-between"):
                                ui.label(r["collection"]).classes("text-sm font-medium")
                                if not pending:
                                    ui.button(icon="fact_check", color="secondary") \
                                        .props("no-caps dense flat round size=sm") \
                                        .tooltip("Re-check against TaxonWorks") \
                                        .on_click(
                                            lambda _=None, row=r, status=row_status:
                                            _on_check_repo(row, status.set_text))
                            diag = ui.table(
                                columns=[{"name": "svg", "label": "",
                                          "field": "svg", "align": "left"}],
                                rows=[{"svg": ""}], row_key="svg",
                            ).props("flat dense hide-header hide-bottom") \
                                .classes("w-full mt-1 tp-flow-table")
                            diag.add_slot("body-cell-svg", f'<q-td :props="props">{svg}</q-td>')
                            # Beneath the title and the diagram (design pass, live
                            # review: "most intuitive there") — this collection's
                            # "Not eligible" count is exactly what this policy decides,
                            # so it belongs right where that number is shown, not once
                            # at the top of the whole card.
                            ui.label(_consent_status_text()).classes("text-xs mt-1") \
                                .style("color:var(--tp-base-soft)")

                            def _on_flow_click(payload: dict, row=r, status=row_status):
                                # `_on_check_repo` is async — its coroutine must be
                                # RETURNED, not just called, or NiceGUI never awaits
                                # it and the click silently does nothing.
                                if payload.get("col") == "check":
                                    return _on_check_repo(row, status.set_text)
                                _on_open_col(payload)
                                return None
                            diag.on("open_col", lambda e: _on_flow_click(e.args))

                def _on_flow_switch(e) -> None:
                    report_state["flow_view"] = e.value
                    _render_report()

                flow_switch.on_value_change(_on_flow_switch)

                _render_report()

                compare_status = ui.label("").classes("text-sm mt-1") \
                    .style("color:var(--tp-base-soft)")
                compare_results = ui.column().classes("w-full mt-1")

                async def _reconcile_for(repo_id: int) -> None:
                    """Re-point every stored OTU id, not just this export's names.

                    The scope is `taxa_with_stored_otu_ids` — the rows the provenance
                    stamp actually makes a claim about — unioned with whatever this
                    collection's compare already checked (those may hold no id yet and
                    can earn one). Reusing the compare's checks alone could never reach
                    the ancestor rows that carry most of the ids, so `unvouched` could
                    never reach zero; see the service docstring.
                    """
                    data = state["compare"].get(repo_id)
                    export_status.set_text("Reconciling OTU ids — checking names…")
                    try:
                        with session_factory() as s:
                            taxa_list = tw_sync.taxa_with_stored_otu_ids(s)
                            seen = {t.id for t in taxa_list}
                            for c in (data["checks"] if data else ()):
                                if c.taxon_id not in seen:
                                    extra = s.get(Taxon, c.taxon_id)
                                    if extra is not None:
                                        taxa_list.append(extra)
                                        seen.add(c.taxon_id)
                            if not taxa_list:
                                ui.notify("No taxon carries a TaxonWorks OTU id yet.",
                                          type="info")
                                _render_export(repo_id)
                                return
                            # `check_names` needs the session live across its requests
                            # (it composes each name from ORM attributes while they are
                            # in flight) — the same note as `_on_check_repo`'s call.
                            checks = await tw_sync.check_names(s, taxa_list)
                            # Contrary evidence retracts the stamp before anything is
                            # written, so a failure below cannot leave a false claim of
                            # trust standing.
                            tw_sync.invalidate_otu_provenance(checks)
                            res = tw_sync.reconcile_otu_ids(s, checks)
                            s.commit()
                    except Exception as exc:                    # noqa: BLE001
                        ui.notify(f"Failed: {exc}", type="negative", multi_line=True)
                        _render_export(repo_id)
                        return
                    state["unvouched"] = res.unvouched_rows
                    host_after = urlsplit(get_config().tw_base).netloc
                    if res.provenance_recorded:
                        ui.notify(
                            f"Re-pointed {res.changed} OTU id(s) — every stored id now "
                            f"belongs to {host_after}.", type="positive")
                    else:
                        # Not a clean sweep: say which ids are still foreign, or the
                        # count alone reads as "done" while the banner still says
                        # untrusted (and it is right to).
                        ui.notify(
                            f"Re-pointed {res.changed} OTU id(s), but {res.unvouched} "
                            f"taxon(s) still hold an id that could not be vouched for "
                            f"on {host_after} — their names are not on this instance "
                            f"yet. The stored ids stay marked untrusted until they are.",
                            type="warning", multi_line=True, timeout=8000)
                    _render_export(repo_id)

                _REASON_TEXT = {
                    "ambiguous": "TaxonWorks has several names with this spelling — "
                                 "pick the right one, it cannot be guessed",
                    "missing": "this name is not on TaxonWorks at all, so the stored "
                               "id belongs to some other server",
                    "rank_mismatch": "TaxonWorks has this spelling only at another rank",
                    "error": "the lookup failed, so nothing could be confirmed",
                    "not checked": "not covered by this run",
                }

                async def _apply_manual_otu(
                    repo_id: int, taxon_id: int, taxon_name_id: int | None, label: str
                ) -> None:
                    """Store one OTU id chosen by hand — a picked candidate, or nothing.

                    `taxon_name_id=None` clears the stored id. Clearing is a real fix,
                    not a cop-out: when a name is not on this instance, an id captured
                    on another server is a false claim about this one, and no id claims
                    nothing (§2).
                    """
                    try:
                        otu_id = None
                        if taxon_name_id is not None:
                            otu_id = await tw_svc.fetch_otu_id_for_taxon_name(
                                taxon_name_id)
                            if otu_id is None:
                                ui.notify(
                                    f"TaxonWorks has no OTU for {label} — nothing to "
                                    f"store. Create the OTU there first.",
                                    type="warning", multi_line=True, timeout=8000)
                                return
                        with session_factory() as s:
                            tw_sync.set_stored_otu_id(s, taxon_id, otu_id)
                            s.commit()
                    except Exception as exc:                     # noqa: BLE001
                        ui.notify(f"Failed: {exc}", type="negative", multi_line=True)
                        return
                    # Drop the row from the pending list; the stamp is deliberately NOT
                    # granted here — only a full reconcile may make that DB-wide claim.
                    state["unvouched"] = tuple(
                        r for r in state["unvouched"] if r.taxon_id != taxon_id
                    )
                    ui.notify(
                        f"Stored OTU id {otu_id} for {label}." if otu_id is not None
                        else f"Cleared the stored OTU id for {label}.",
                        type="positive")
                    _render_export(repo_id)

                def _render_unvouched(repo_id: int) -> None:
                    rows = state["unvouched"]
                    if not rows:
                        return
                    with ui.expansion(
                            f"Stored OTU ids that could not be vouched for "
                            f"({len(rows)})").classes("w-full mt-2"):
                        ui.label(
                            "These names still carry an OTU id this server would not "
                            "confirm, which is what keeps the ids marked untrusted. "
                            "Fix each one here: pick the right name where TaxonWorks "
                            "offers a choice, or clear the id when the name is not on "
                            "this server."
                        ).classes("text-xs mb-1").style("color:var(--tp-base-soft)")
                        for row in rows:
                            ui.label(
                                f"{row.name}"
                                f"{f' ({row.rank})' if row.rank else ''} — stores "
                                f"{row.stored_otu_id}"
                            ).classes("text-xs font-medium mt-2")
                            ui.label(
                                f"· {_REASON_TEXT.get(row.reason, row.reason)}"
                            ).classes("text-xs").style("color:var(--tp-base-soft)")
                            with ui.row().classes("items-center gap-2 flex-wrap"):
                                for cand in row.candidates:
                                    # Authorship is the homonym tiebreaker (§5c), so it
                                    # is on the button — without it the two Otiorhynchini
                                    # candidates are indistinguishable in the very
                                    # control that picks between them.
                                    caption = " ".join(x for x in (
                                        cand.cached, cand.authorship or "") if x)
                                    ui.button(
                                        f"Use {caption}",
                                        on_click=(
                                            lambda _=None, t=row.taxon_id,
                                            n=cand.taxon_name_id, l=caption:
                                            _apply_manual_otu(repo_id, t, n, l)
                                        ),
                                    ).props("no-caps flat dense size=sm color=primary")
                                ui.button(
                                    "Clear stored id",
                                    on_click=(
                                        lambda _=None, t=row.taxon_id, l=row.name:
                                        _apply_manual_otu(repo_id, t, None, l)
                                    ),
                                ).props("no-caps flat dense size=sm color=warning")
                            for note in row.notes:
                                ui.label(f"· {note}").classes("text-xs") \
                                    .style("color:var(--tp-base-soft)")

                def _render_compare_results(repo_id: int) -> None:
                    compare_results.clear()
                    data = state["compare"].get(repo_id)
                    if data is None:
                        return
                    with compare_results:
                        ui.separator().classes("my-2")
                        # One grouped list of the specimens that need attention on
                        # TaxonWorks (spec 2026-10-22, layout B). What diverges and why is
                        # `tw_divergence.build_divergence_report`'s alone; the view only
                        # draws it. "Not yet uploaded" is the diagram's and the Export
                        # step's (D6); orphans / moved / namespace mismatch wait for #178
                        # (D7) — `tw_compare` still computes them.
                        tw_divergence_view.render_divergence_report(
                            data["report"], session_factory=session_factory,
                            on_open_catalog_numbers=_open_catalog_numbers,
                            label=data["label"], on_open_specimen=open_specimen)

                        # Names moved to the Export step (spec 2026-10-23, D5): they
                        # block the export, not the compare.

                async def _on_check_repo(
                    row: dict, status_setter: Callable[[str], None] | None = None,
                ) -> None:
                    # Flow view (live review) passes the row's OWN status label —
                    # "Checking X…" should read as obviously attached to that specific
                    # diagram, not as one shared line the user has to go find
                    # elsewhere on the page. Falls back to the page-level
                    # `compare_status` (the plain-table view has no per-row label).
                    _status = status_setter or compare_status.set_text
                    if state["checking_repo"] is not None:
                        ui.notify("A check is already running.", type="warning")
                        return
                    repo_id = row["repo_id"]
                    state["checking_repo"] = repo_id
                    started_generation = state["generation"]
                    # A failed re-check must never leave the previous export plan
                    # standing: drop it now, a successful Check stores a fresh one.
                    (state["compare"].get(repo_id) or {}).pop("export", None)
                    _status(f"Checking {row['collection']}…")
                    # The optional taxon restriction applies to the compare too now
                    # (design pass, live review) — matches `_load_report`'s own use of
                    # `_scoped_cos`, so the diagram's post-Check numbers are scoped
                    # exactly the same way as its pre-Check ones.
                    scope_id = get_config().tw_scope_taxon_id
                    try:
                        with session_factory() as s:
                            cos = _scoped_cos(s, scope_id, repo_id=repo_id)
                            taxa_list = tw_sync.taxa_to_export(s, cos)
                            catalog_numbers = [co.catalog_number for co in cos]
                            local_ids = {co.catalog_number: co.id for co in cos}
                            first_read_ids = {co.id for co in cos}

                        # Identity first, fields second — and in that order for a
                        # reason (CLAUDE.md §5c). `/identifiers` is the authoritative
                        # answer to "does TaxonWorks hold this catalog number", in one
                        # request for the whole project; `dwc_occurrences` is a
                        # generated projection whose `catalogNumber` is populated on
                        # ~1/500 rows and which can lag a fresh import, so reading
                        # existence from it would report a just-uploaded specimen as
                        # absent and re-upload it into a CREATE-ONLY importer. It is
                        # asked only for the field values, and only about numbers the
                        # index already says are there.
                        def _on_index_progress(done: int, total: int) -> None:
                            _status(
                                f"Checking {row['collection']} — reading TaxonWorks' "
                                f"catalog-number index ({done} of {total})…"
                            )

                        index = await tw_compare.fetch_catalog_index(
                            on_progress=_on_index_progress)
                        present = [c for c in catalog_numbers if index.has(c)]

                        def _on_progress(done: int, total: int) -> None:
                            _status(
                                f"Checking {row['collection']} — compared {done} "
                                f"of {total} specimen(s) against TaxonWorks…"
                            )

                        tw_by_cat = await tw_compare.fetch_tw_rows_for_catalog_numbers(
                            present, on_progress=_on_progress)

                        _status(
                            f"Checking {row['collection']} — checking "
                            f"{len(taxa_list)} name(s) against TaxonWorks…"
                        )
                        with session_factory() as s:
                            scope_taxon_ids = (
                                descendant_taxon_ids(s, scope_id)
                                if scope_id is not None else None
                            )
                            cmp_result = tw_compare.compare_repository(
                                s, tw_by_cat, repository_id=repo_id, index=index,
                                scope_taxon_ids=scope_taxon_ids)
                            # `check_names` needs a live session for the whole call —
                            # it composes each name from ORM attributes while the
                            # requests are in flight (its own docstring); this is
                            # bounded by tw_sync's own concurrency limit, and no
                            # session is held across the TaxonWorks lookups above.
                            checks = await tw_sync.check_names(s, taxa_list)
                        # Any stored id this instance does not recognise falsifies the
                        # provenance stamp on the spot — the compare only checks the
                        # export's own names, so this rarely fires here, but evidence
                        # is evidence and it costs nothing to act on it.
                        tw_sync.invalidate_otu_provenance(checks)

                        # The export plan, for the Export step: the scoped specimens
                        # not on TaxonWorks (#149 Step 3.1: eligible AND not on TW).
                        # Existence is read from the `/identifiers` index fetched
                        # above, never from `dwc_occurrences` (CLAUDE.md §5c): that
                        # projection can lag a fresh import, and a false "not on
                        # TaxonWorks" puts the specimen back into a CREATE-ONLY
                        # importer's file. Local work only — and in its own session,
                        # because `export_occurrences` lazy-loads off each specimen,
                        # so no ORM row may cross an `await`.
                        # Restricted to exactly the specimens read (and whose names were
                        # checked) at the start: one added meanwhile never slips in. A
                        # determination changed meanwhile can still bring a taxon the
                        # name check never saw — `build_export_preview` blocks that one
                        # as "not checked" (fail closed).
                        with session_factory() as s:
                            cos_new = [co for co in _scoped_cos(s, scope_id,
                                                                 repo_id=repo_id)
                                       if co.id in first_read_ids
                                       and not index.has(co.catalog_number)]
                            export_result = dwc_export.export_occurrences(s, cos_new)
                            taxon_of = tw_sync.eligible_taxon_ids(cos_new)
                            already_on_tw = len(catalog_numbers) - len(cos_new)

                        # The term pre-flight (only when the plan emits annotation
                        # columns and none is already blocked). Its failure does not
                        # fail the Check: the terms count as not checked, and the
                        # Export step says so.
                        _status(f"Checking {row['collection']} — checking annotation "
                                f"terms…")
                        term_checks = None
                        terms_error = None
                        try:
                            term_checks = (
                                await annotation_export.check_terms(
                                    export_result.annotation_columns)
                                if export_result.annotation_columns
                                and not export_result.annotation_blocked
                                else [])
                        except tw_svc.TaxonWorksUnreachable as terms_exc:
                            terms_error = str(terms_exc)

                        # Earlier export files not yet uploaded: a specimen already in
                        # one must not go into a second file (CREATE-ONLY importer).
                        # Disk reads, so off the event loop.
                        keys = dwc_export.export_keys(export_result.tsv)
                        try:
                            found, archive_errors = await asyncio.to_thread(
                                lambda: dwc_export.previously_exported(
                                    taxonworks_export_dir(), keys))
                        except OSError as arch_exc:
                            found, archive_errors = {}, (
                                ("data/taxonworks_exports/", str(arch_exc)),)

                        export_preview = build_export_preview(
                            export_result, taxon_of=taxon_of, name_checks=checks,
                            term_checks=term_checks, terms_error=terms_error,
                            already_on_tw=already_on_tw,
                            previously_exported={keys[k]: v for k, v in found.items()},
                            archive_errors=archive_errors)

                        # #149 step 1.6 — media. Reuses the SAME `index` already pulled
                        # above (no second `/identifiers` request) and runs in the same
                        # bulk shape as the occurrence compare: a couple of requests for
                        # the whole collection, never one per specimen. Isolated in its
                        # own try/except (#162) — a diagnostic-only sub-feature failing
                        # must not discard the occurrence/name compare that already
                        # succeeded at real cost (many TaxonWorks requests above).
                        _status(
                            f"Checking {row['collection']} — comparing media…"
                        )
                        media_result = None
                        media_error = None
                        try:
                            with session_factory() as s:
                                media_result = await tw_media_compare.run_media_compare(
                                    s, repository_id=repo_id, index=index)
                                # `ensure_md5` backfills md5_fingerprint on legacy rows
                                # via flush() only — without a commit here it is
                                # silently rolled back on session close and every row
                                # re-hashes from disk on the next Check (#154).
                                s.commit()
                        except tw_svc.TaxonWorksUnreachable as media_exc:
                            # Stated once, as the report's red banner (D10).
                            media_error = str(media_exc)

                        _status(f"Checking {row['collection']} — comparing annotations…")
                        ann_result = None
                        ann_error = None
                        try:
                            with session_factory() as s:
                                ann_result = await tw_annotation_compare.run_annotation_compare(
                                    s, repository_id=repo_id, index=index)
                        except tw_svc.TaxonWorksUnreachable as ann_exc:
                            # Stated once, as the report's red banner (D10).
                            ann_error = str(ann_exc)

                        _status(f"Checking {row['collection']} — comparing biological "
                                f"associations…")
                        assoc_result = None
                        assoc_error = None
                        try:
                            with session_factory() as s:
                                assoc_result = await tw_association_compare \
                                    .run_association_compare(s, repository_id=repo_id,
                                                             index=index)
                        except tw_svc.TaxonWorksUnreachable as assoc_exc:
                            assoc_error = str(assoc_exc)
                    except tw_svc.TaxonWorksUnreachable as exc:
                        ui.notify(str(exc), type="negative", multi_line=True,
                                  timeout=8000)
                        _status("Check failed.")
                        check_failed = True
                        state["check_failed_repo"] = repo_id
                    else:
                        check_failed = False
                        state["check_failed_repo"] = None
                    finally:
                        state["checking_repo"] = None
                    # After the `finally`, so a callback already sees no Check running.
                    if check_failed:
                        for done in on_check_done:
                            done(repo_id)
                        return

                    # The one per-specimen divergence report. Specimens only on
                    # one side of an ambiguous catalog number (not exactly one TW
                    # entry) get no TW id here and are handled by the builder.
                    tw_ids = {cat: entries[0].tw_object_id
                              for cat in local_ids
                              if len(entries := index.get(cat)) == 1}
                    failed = {k: v for k, v in (
                        ("association", assoc_error), ("annotation", ann_error),
                        ("media", media_error)) if v is not None}
                    report = tw_divergence.build_divergence_report(
                        local_ids=local_ids, tw_ids=tw_ids, compare=cmp_result,
                        annotations=ann_result, associations=assoc_result,
                        media=media_result, failed=failed)

                    # Data changed while the Check ran: its export plan describes the
                    # old data (or the old scope) and must not arm the Export button.
                    plan_current = tw_export_view.plan_is_current(
                        started_generation, state["generation"])
                    state["compare"][repo_id] = {
                        "result": cmp_result, "report": report,
                        "annotations_error": ann_error, "media_error": media_error, "checks": checks, "media": media_result,
                        "annotations": ann_result,
                        "associations": assoc_result, "associations_error": assoc_error,
                        "label": row["collection"],
                        # A new Check replaces the whole entry, so `exported` resets:
                        # exporting again needs a fresh Check (spec D3).
                        "export_stale": not plan_current,
                    }
                    if plan_current:
                        state["compare"][repo_id]["export"] = {
                            "result": export_result, "taxon_of": taxon_of,
                            "term_checks": term_checks, "terms_error": terms_error,
                            "already_on_tw": already_on_tw, "local_ids": local_ids,
                            "preview": export_preview, "exported": None,
                            "checked_at": datetime.now(),
                        }
                    _status(f"Checked {row['collection']}.")

                    # Re-derive the whole report rather than patching individual
                    # fields on the old row: `eligible`/`not_eligible`/the "why not
                    # eligible" reasons all come from `export_decision`, which reads
                    # `config.tw_export_nonconsent` (and the confidential flags)
                    # fresh on every call — but the report table's *initial* numbers
                    # are from page-build time (`_render_report()` runs once). A
                    # config change made after that point only ever reached the
                    # visible table by patching it back in somewhere; re-running the
                    # same load-and-render this check already paid the query cost
                    # for is simpler than hand-picking which fields to patch, and
                    # cannot drift from it. (This was the actual bug behind
                    # "changing the config isn't applied until restart" — restarting
                    # just forces a fresh page load, which was never the real fix.)
                    _render_report()

                    _render_compare_results(repo_id)
                    for done in on_check_done:
                        done(repo_id)

        # ── Step 2 — Export to TaxonWorks (#149 "Step 3: Emit the export spreadsheet") ──
        # A preview of step 1's Check, never a check of its own (spec 2026-10-23, D1).
        # Opening the tab always re-runs that Check: a result from an earlier visit may
        # be stale (specimens edited, file already uploaded), and the importer is
        # CREATE-ONLY. What goes into the file and what blocks it is
        # `tw_export_preview.build_export_preview`'s alone; this section draws the header
        # and the action column, `tw_export_view` the preview.
        with ui.tab_panel("export").classes("p-0"):
            with ui.card().classes("w-full max-w-5xl mx-auto shadow-sm"):
                # Two columns, neither wraps under the other (D3): the action stays top
                # right, so no scrolling is needed to reach it.
                with ui.row().classes("w-full items-start gap-4 flex-nowrap"):
                    with ui.column().classes("flex-1 min-w-0 gap-1"):
                        ui.label("Export to TaxonWorks").classes("section-label")
                        export_chips = ui.row().classes("items-center gap-2 flex-wrap")
                        with ui.row().classes("items-center gap-2"):
                            export_status = ui.label("").classes("text-sm") \
                                .style("color:var(--tp-base-soft)")
                            rerun_link = ui.label("Re-run Check").classes("text-sm") \
                                .style("color:var(--tp-secondary); cursor:pointer")
                        ui.label("Before uploading in TaxonWorks:").classes(
                            "text-xs font-medium mt-2").style("color:var(--tp-base-soft)")
                        ui.label(
                            "1. Map (institutionCode, collectionCode) → a Namespace in "
                            "TW's DwC-A Import settings, or every row stages as NotReady "
                            "(the catalogNumber has nowhere to live)."
                        ).classes("text-xs").style("color:var(--tp-base-soft)")
                        # Item 2 is filled from the Check (`result.preparations_used`).
                        prep_line = ui.label("").classes("text-xs") \
                            .style("color:var(--tp-base-soft)")
                        for _note in (
                            "3. The file is TAB-separated, with \" as the string "
                            "delimiter (TaxonWorks' own default) — upload it as-is; a "
                            "comma file would parse as one column.",
                            "4. Consider enabling \"restrict to existing nomenclature\" "
                            "in the import settings, so an import can never silently "
                            "create a new name.",
                        ):
                            ui.label(_note).classes("text-xs") \
                                .style("color:var(--tp-base-soft)")
                    export_action = ui.column().classes("items-end gap-1 shrink-0") \
                        .style("max-width:20rem; text-align:right")

                export_body = ui.column().classes("w-full mt-2")

                _PREP_PENDING = ("2. These preparation values must exist as "
                                 "PreparationTypes in TW — the Check lists them.")
                _DWCA_URL_PATH = "/tasks/dwca_import/index"

                def _sync_export_header() -> None:
                    export_chips.clear()
                    with export_chips:
                        if state["repo_id"] is None:
                            ui.label("⚠ No working collection chosen in step 1 — pick "
                                     "one there first.").classes("text-sm font-medium")
                        else:
                            label = (scope_state.get("label") or "").strip()
                            for text in (state["repo_code"],
                                         label if scope_state.get("taxon_id") and label
                                         else "Whole collection"):
                                ui.label(text).classes("text-xs font-medium").style(
                                    "color:var(--tp-secondary); border:1px solid "
                                    "var(--tp-secondary); border-radius:14px; "
                                    "padding:1px 10px")
                        ui.label("change in step 1").classes("text-xs").style(
                            "color:var(--tp-secondary); cursor:pointer").on(
                            "click", lambda: step_tabs.set_value("collections"))
                    rerun_link.set_visibility(state["repo_id"] is not None)

                def _export_entry() -> dict | None:
                    """The working collection's export plan from the last Check, or None
                    (none run, or the last one failed — `_on_check_repo` drops the entry
                    when a Check starts)."""
                    if state["repo_id"] is None:
                        return None
                    return (state["compare"].get(state["repo_id"]) or {}).get("export")

                def _disabled_export_button(tip: str) -> None:
                    # Tooltip on a wrapping div: a disabled button swallows hover.
                    with ui.element("div").classes("inline-flex"):
                        ui.button("Export spreadsheet (.tsv)", icon="save") \
                            .props("no-caps color=secondary").set_enabled(False)
                        ui.tooltip(tip)

                def _dwca_link() -> None:
                    # Route verified against TaxonWorks' routes.rb: `scope :dwca_import
                    # ... get :index, as: 'dwca_import_task'` → /tasks/dwca_import/index.
                    ui.link("Open TaxonWorks → DwC-A Import",
                            f"{tw_svc.web_base()}{_DWCA_URL_PATH}", new_tab=True) \
                        .classes("text-sm")

                def _render_export_action(entry: dict | None, *, note: str = "") -> None:
                    export_action.clear()
                    with export_action:
                        if entry is None:
                            _disabled_export_button(note or "Run the Check first")
                            if note:
                                ui.label(note).classes(
                                    f"text-xs {tw_divergence_view._RED_TEXT}")
                            _dwca_link()
                            return
                        preview, result = entry["preview"], entry["result"]
                        if entry["exported"] is not None:
                            path, at, n = entry["exported"]
                            ui.button("Next: upload in TaxonWorks", icon="open_in_new",
                                      on_click=lambda: ui.navigate.to(
                                          f"{tw_svc.web_base()}{_DWCA_URL_PATH}",
                                          new_tab=True)) \
                                .props("no-caps color=secondary")
                            line = tw_export_view.exported_line(at, n, path.name)
                            with ui.row().classes("items-center gap-0 justify-end"):
                                ui.label(line[:-len(path.name)]).classes("text-xs") \
                                    .style("color:var(--tp-base-soft)")
                                ui.label(path.name).classes("text-xs").style(
                                    "color:var(--tp-secondary); cursor:pointer").on(
                                    "click", lambda p=path: asyncio.to_thread(
                                        file_manager.reveal, p)).tooltip(str(path))
                            ui.label("Export again? Re-run the Check first.") \
                                .classes("text-xs").style("color:var(--tp-base-soft)")
                            return
                        if preview.can_export:
                            ui.button("Export spreadsheet (.tsv)", icon="save",
                                      on_click=lambda: _export_click()) \
                                .props("no-caps color=secondary") \
                                .tooltip("Save into data/taxonworks_exports/")
                        else:
                            _disabled_export_button("; ".join(preview.block_reasons))
                        for reason in preview.block_reasons:
                            ui.label(reason).classes(
                                f"text-xs {tw_divergence_view._RED_TEXT}")
                        if preview.can_export_anyway:
                            ui.button("Export again anyway",
                                      on_click=lambda: _confirm_export_anyway(entry)) \
                                .props("flat dense no-caps size=sm")
                        bad_terms = list(result.annotation_blocked) \
                            + list(preview.term_problems)
                        for name, why in bad_terms:
                            ui.label(f"{name} — {why}").classes("text-xs") \
                                .style("color:var(--tp-base-soft)")
                        if bad_terms:
                            ui.label("Fix them in Controlled Vocabularies → Tags & data "
                                     "attributes (Verify), then run Check again.") \
                                .classes(f"text-xs {tw_divergence_view._RED_TEXT}")
                        _dwca_link()

                def _confirm_export_anyway(shown: dict) -> None:
                    files = shown["preview"].exported_files
                    with ui.dialog() as dlg, ui.card().classes("max-w-lg"):
                        ui.label("Export again anyway?").classes("section-label")
                        ui.label(
                            "These specimens are already in an earlier export file that "
                            "is not uploaded yet. TaxonWorks' importer only creates "
                            "records: uploading both files creates every specimen twice, "
                            "and the duplicates cannot be deleted through the API."
                        ).classes("text-sm")
                        for f in files:
                            ui.label(f"· {f}").classes("text-xs") \
                                .style("color:var(--tp-base-soft)")
                        with ui.row().classes("w-full justify-end gap-2 mt-2"):
                            ui.button("Cancel", on_click=dlg.close) \
                                .props("flat no-caps")

                            async def _go() -> None:
                                dlg.close()
                                await _export_click(override=True)
                            ui.button("Export anyway", icon="save", on_click=_go) \
                                .props("no-caps color=negative")
                    dlg.on_value_change(lambda e: dlg.delete() if not e.value else None)
                    dlg.open()

                async def _export_click(override: bool = False) -> None:
                    # Re-read everything at click time: the button may have been drawn
                    # before a newer Check started or failed. `override` comes only from
                    # the confirm dialog, and lifts only the earlier-file block.
                    entry = _export_entry()
                    if (entry is None or state["checking_repo"] is not None
                            or state.get("exporting")):
                        ui.notify("Run the Check first.", type="warning")
                        return
                    preview = entry["preview"]
                    allowed = preview.can_export or (override and preview.can_export_anyway)
                    if not allowed or entry["exported"] is not None:
                        ui.notify("This Check cannot be exported (again) — re-run the "
                                  "Check.", type="warning")
                        return
                    result = entry["result"]
                    at = datetime.now()
                    state["exporting"] = True
                    try:
                        path = await asyncio.to_thread(
                            lambda: dwc_export.write_export_file(
                                result.tsv, folder=taxonworks_export_dir(), now=at))
                    except (OSError, ValueError) as exc:
                        ui.notify(f"Could not write the export file: {exc}",
                                  type="negative", multi_line=True, timeout=8000)
                        return
                    finally:
                        state["exporting"] = False
                    entry["exported"] = (path, at, result.row_count)
                    ui.notify(f"Saved {path.name}.", type="positive")
                    if _export_entry() is entry:
                        _render_export_action(entry)

                def _render_export_names(repo_id: int, preview) -> None:
                    """The Names block (D5): only the export's own blocking names, the
                    OTU-provenance warning with Reconcile, and the unvouched ids — shown
                    only when something is wrong there."""
                    current_host, recorded_host, trusted = tw_sync.otu_instance_state()
                    if not (preview.n_blocking_names or not trusted
                            or state["unvouched"]):
                        return
                    _render_blocking_names(preview.blocking_names)
                    if preview.unchecked_taxa:
                        n = len(preview.unchecked_taxa)
                        ui.label(
                            f"{n} name{'' if n == 1 else 's'} of this export "
                            f"{'was' if n == 1 else 'were'} not checked against "
                            f"TaxonWorks — re-run the Check."
                        ).classes(f"text-sm mt-1 {tw_divergence_view._RED_TEXT}")
                    if not trusted:
                        # Two distinct untrusted states: provenance recorded for another
                        # host, or none recorded (never established, or retracted by
                        # `invalidate_otu_provenance`). Neither is "unknown".
                        ui.label(
                            (f"⚠ OTU ids stored locally were captured on "
                             f"{recorded_host}; this server is {current_host} — a "
                             f"stored id may name a different entity here.")
                            if recorded_host else
                            (f"⚠ The stored OTU ids have no recorded provenance for "
                             f"{current_host}, so a stored id may name a different "
                             f"entity here — or nothing at all. Reconcile to "
                             f"establish it.")
                        ).classes("text-sm text-amber-700 dark:text-amber-400 mt-2")
                        # Reconcile computes its own scope (every taxon carrying an id,
                        # DB-wide), so it does not depend on this export having names.
                        checks = (state["compare"].get(repo_id) or {}).get("checks") or ()
                        with session_factory() as _s:
                            stored_n = len(tw_sync.taxa_with_stored_otu_ids(_s))
                        with ui.element("div").classes("inline-flex mt-1"):
                            rec_btn = ui.button(
                                "Reconcile OTU ids by name", icon="sync") \
                                .props("no-caps color=secondary")
                            rec_btn.set_enabled(bool(stored_n or checks))
                            if stored_n:
                                ui.tooltip(
                                    f"Checks all {stored_n} taxon(s) that carry a "
                                    f"TaxonWorks OTU id, not just this export's names")
                            elif not checks:
                                ui.tooltip("No taxon carries a TaxonWorks OTU id yet")
                        rec_btn.on_click(lambda: _reconcile_for(repo_id))
                    _render_unvouched(repo_id)

                def _clear_export(status: str = "") -> None:
                    export_body.clear()
                    export_status.set_text(status)
                    prep_line.set_text(_PREP_PENDING)
                    _render_export_action(None)

                def _render_export(repo_id: int) -> None:
                    """Draw step 2 from the working collection's export plan."""
                    entry = _export_entry()
                    export_body.clear()
                    if entry is None:
                        prep_line.set_text(_PREP_PENDING)
                        stale = (state["compare"].get(repo_id) or {}).get("export_stale")
                        lead = ("Data changed during the Check" if stale
                                else "Check failed"
                                if state.get("check_failed_repo") == repo_id
                                else "No current Check")
                        export_status.set_text(f"{lead} —")
                        _render_export_action(None, note=f"{lead} — Re-run Check")
                        return
                    preview, result = entry["preview"], entry["result"]
                    export_status.set_text(f"Checked {entry['checked_at']:%H:%M} ·")
                    prep_line.set_text(
                        "2. These preparation values must exist as PreparationTypes "
                        "in TW: " + ", ".join(result.preparations_used) + "."
                        if result.preparations_used else
                        "2. No preparation values are used by the rows ready to export.")
                    _render_export_action(entry)

                    # Full rows of the listed specimens, keyed by co id so another
                    # collection's same-numbered specimen can never stand in (RF1).
                    local_ids = entry["local_ids"]
                    listed = (list(preview.ready)
                              + [cn for cn, _ in preview.name_blocked]
                              + [cn for cn, _ in preview.rejected])
                    with session_factory() as s:
                        by_id = specimen_rows_by_id(
                            s, {local_ids[cn] for cn in listed if cn in local_ids})
                    rows = {cn: by_id[local_ids[cn]] for cn in listed
                            if cn in local_ids and local_ids[cn] in by_id}

                    with export_body:
                        ui.separator().classes("mb-2")
                        tw_export_view.render_summary(preview, result)
                        _render_export_names(repo_id, preview)
                        tw_export_view.render_export_preview(preview, rows=rows)

                        # Information only, never blocking: matched names with notes
                        # (e.g. an authorship spelling), the annotation columns, and
                        # local-only annotations.
                        in_export = set(entry["taxon_of"].values())
                        checks = (state["compare"].get(repo_id) or {}).get("checks") or ()
                        advisory = [c for c in checks if c.status == "match" and c.notes
                                    and c.taxon_id in in_export]
                        if advisory:
                            with ui.expansion(f"Advisory notes ({len(advisory)})") \
                                    .classes("w-full mt-2"):
                                for c in advisory:
                                    ui.label(f"{c.local_name} — {'; '.join(c.notes)}") \
                                        .classes("text-xs") \
                                        .style("color:var(--tp-base-soft)")
                        if result.annotation_columns:
                            ui.label(
                                f"{len(result.annotation_columns)} annotation column(s): "
                                + ", ".join(c.header for c in result.annotation_columns)
                            ).classes("text-xs mt-2").style("color:var(--tp-base-soft)")
                        if result.annotation_local_only:
                            ui.label(
                                "Local-only annotations (not exported): "
                                + "; ".join(f"{n} on {k} specimen(s)"
                                            for n, k in result.annotation_local_only)
                            ).classes("text-xs mt-1").style("color:var(--tp-base-soft)")

                async def _start_export_check() -> None:
                    """Tab open and "Re-run Check": step 1's Check, the same call."""
                    if state["repo_id"] is None:
                        _clear_export()
                        return
                    state["export_waiting"] = True
                    if state["checking_repo"] is not None:
                        # A Check is already running (RF5): no second one, no "already
                        # running" toast — `_on_export_check_done` renders when it ends.
                        # A progress line already on screen is kept.
                        _clear_export(export_status.text or "Checking…")
                        return
                    _clear_export()
                    await _on_check_repo(
                        {"repo_id": state["repo_id"], "collection": state["repo_code"]},
                        export_status.set_text)

                def _on_export_check_done(repo_id: int) -> None:
                    waiting = state.pop("export_waiting", False)
                    if repo_id != state["repo_id"]:
                        if waiting:       # the running Check was another collection's
                            _clear_export()
                            _render_export_action(
                                None, note="A Check of another collection finished — "
                                           "Re-run Check")
                        return
                    _render_export(repo_id)

                on_check_done.append(_on_export_check_done)

                def _on_data_changed() -> None:
                    """main.py's cross-tab refresh (`_refreshers`), called by the save
                    paths and by Settings. Re-renders the Collections report (the consent
                    policy decides eligibility) and drops any stored export plan, so the
                    Export button can never write a file from before the change."""
                    # The plans go first: if drawing the report fails, an outdated file must
                    # not stay writable (it may hold a record just marked as confidential).
                    state["generation"] += 1      # a running Check stores no plan
                    dropped = state["checking_repo"] is None and [
                        d.pop("export") for d in state["compare"].values() if "export" in d]
                    if dropped:
                        _clear_export("Records or settings changed since the Check —")
                    _render_report()

                refreshers["twsync"] = _on_data_changed
                rerun_link.on("click", _start_export_check)

                async def _show_export_step() -> None:
                    _sync_export_header()
                    # Never show a preview from an earlier visit.
                    _clear_export()
                    await _start_export_check()

                async def _on_step_change(e) -> None:
                    if e.value == "export":
                        await _show_export_step()

                step_tabs.on_value_change(_on_step_change)
                _sync_export_header()
                _clear_export()

        # ── Step 3 — What cannot be exported (static, always visible) ──────────────
        with ui.tab_panel("cannot").classes("p-0"):
            with ui.card().classes("w-full max-w-5xl mx-auto shadow-sm"):
                ui.label("What cannot be exported").classes("section-label")
                ui.label(
                    "TaxonWorks' DwC importer has no path for these — create them "
                    "in TaxonWorks by hand."
                ).classes("text-sm").style("color:var(--tp-base-soft)")
                with ui.expansion("Show details").classes("w-full mt-1"):
                    for line in (
                        "Biological associations — associatedTaxa is [Not mapped].",
                        "Media / depictions.",
                        "Annotations on biological associations, and annotation terms "
                        "that are local only.",
                        "Life-stage history.",
                        "Disposition.",
                        "Other catalog numbers (otherCatalogNumbers).",
                        "Synonymy — taxonomicStatus is [Not mapped]; TW derives "
                        "status from the name it matches, not from an imported "
                        "value.",
                        "municipality / locality are dropped by TW's importer, "
                        "which is why our export folds them into verbatimLocality.",
                    ):
                        ui.label(f"· {line}").classes("text-xs") \
                            .style("color:var(--tp-base-soft)")

    async def _on_shown() -> None:
        """The TaxonWorks main tab became active: every visit to the Export step re-runs
        the Check (spec D1), also when step 2 was left selected."""
        if step_tabs.value == "export":
            await _show_export_step()

    return {"on_shown": _on_shown}
