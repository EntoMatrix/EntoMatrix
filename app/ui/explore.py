"""Explore panel — the Records tab's browse/query front-end (#40).

One faceted search bar drives two views over the same filtered set:
  * Taxa   — a drawer-order checklist (family → genus headers, species rows with a
             material count + needs-attention flag), each species expands to its lots;
  * Events — collecting events, each expands to the specimens collected there.

Clicking a specimen / event drills into the existing Records edit detail (callbacks),
so nothing about editing is rebuilt. The filtered set is exported on the Export page.
"""
from __future__ import annotations

import copy
import json

import calendar as _calendar
import html as _html

from app.ui import dialog_keys
from app.ui.area_field import DRAWING
from nicegui import ui

import app.ui.record_summary as rs
from app.ui.dwc_help import explain
from app.ui.form_section import boxed_button, form_section
from app.ui.remembered import remember, remembered
from app.ui import saved_rail
from app.ui.saved_rail import Actions, build_saved_rail
from app.ui.specimen_map import build_specimen_map, start_drawing
from app.ui.theme_tokens import THEMES
from app.ui.annotation_chips import add_chip_css, chip_html


def facet_value_html(kind: str, label: str, key=None, css_color: str | None = None,
                     local: bool = False) -> str:
    """The value part of a suggestion row / chip. Annotation facets show the term as a
    chip in its colour (with a "local" badge when unlinked); everything else is the plain
    escaped label."""
    if kind == "annotation_term":
        return chip_html(label, css_color, local_only=local)
    if kind == "annotation_value" and isinstance(key, (list, tuple)) and len(key) == 2:
        value = str(key[1])
        suffix = f" = {value}"
        name = label[:-len(suffix)] if label.endswith(suffix) else label
        return (f'<span class="ann-da">{chip_html(name, css_color, local_only=local)}'
                f'= {_html.escape(value)}</span>')
    return f"<span>{_html.escape(label)}</span>"


def _iso_end(d: str) -> str:
    """A partial ISO date → its last day. 2024 → 2024-12-31, 2024-06 → 2024-06-30."""
    d = d.strip()
    if len(d) == 4:
        return f"{d}-12-31"
    if len(d) == 7:
        y, m = int(d[:4]), int(d[5:7])
        return f"{d}-{_calendar.monthrange(y, m)[1]:02d}"
    return d



def date_filter_bounds(dfrom: str | None, dto: str | None) -> tuple[str | None, str | None, str]:
    """(from, to, label) of a date facet, from what the user typed.

    The LOWER bound is the value **as typed** — "2026" stays "2026", never
    "2026-01-01". Only the UPPER bound is extended to the last day it covers.

    Stored dates are often partial (a determination label carries just the year), and
    the service compares them as plain ISO strings, where a prefix sorts first:
    "2026" < "2026-01" < "2026-01-01". So:

      typed "2026"     → from "2026",    to "2026-12-31"
          matches stored "2026", "2026-03", "2026-03-04" — everything dated in 2026
      typed "2026-03"  → from "2026-03", to "2026-03-31"
          matches stored "2026-03", "2026-03-04" — and NOT "2026": a date known only
          to the year is not known to lie in March, and is never claimed to

    Expanding the lower bound too (to "2026-01-01") silently dropped every stored
    value vaguer than a full day — the specimen list showed 5 identified in 2026 where
    the per-year chart, which reads only the year, showed 13."""
    dfrom = (dfrom or "").strip() or None
    dto = (dto or "").strip() or None
    lo = dfrom
    hi = _iso_end(dto) if dto else (_iso_end(dfrom) if dfrom else None)
    if dfrom and dto and dfrom != dto:
        label = f"{dfrom} to {dto}"
    elif dfrom:
        label = dfrom
    else:
        label = f"up to {dto}"
    return lo, hi, label

from app.services.identifiers import catalog_label
import app.services.explore as ex_svc
from app.services import permit_area, regions, stored_filters
from app.services.batch_ops import known_catalog_numbers
import app.services.saved_searches as fav_svc
import app.services.vocabularies as vocabs

_CSS = """<style>
.ex-bar { position: relative; }
.ex-drop {
    position: absolute; left: 0; right: 0; top: calc(100% + 2px); z-index: 9999;
    background: var(--tp-base-foreground); border: 1px solid var(--tp-base-border);
    border-radius: 8px; box-shadow: 0 8px 24px var(--tp-shadow); max-height: 320px; overflow-y: auto;
}
.ex-item { padding: 7px 14px; cursor: pointer; font-size: .9rem; display: flex; align-items: center; gap: 8px;
           border-bottom: 1px solid var(--tp-base-border); }
.ex-item:last-child { border-bottom: none; }
.ex-item:hover { background: var(--tp-hover); }
.ex-tag { font-size: .66rem; font-weight: 700; text-transform: uppercase; letter-spacing: .04em;
          color: var(--tp-secondary); background: var(--tp-tint);
          border-radius: 4px; padding: 1px 6px; flex-shrink: 0; }
.ex-chip { display: inline-flex; align-items: center; gap: 6px; background: var(--tp-tint);
           border: 1px solid var(--tp-base-border); border-radius: 14px;
           padding: 2px 6px 2px 10px; font-size: .82rem; }
.ex-chip .ex-x { cursor: pointer; color: var(--tp-base-faint); font-weight: 700; }
.ex-chip .ex-x:hover { color: var(--tp-danger); }
/* flat specimen list — the same two-line record-summary row as the Records picker,
   given the picker's clickable/hover/separator chrome */
.ex-spec-row { padding: 6px 10px; border-radius: 6px; cursor: pointer;
               border-bottom: 1px solid var(--tp-base-border); }
.ex-spec-row:last-child { border-bottom: none; }
.ex-spec-row:hover { background: var(--tp-hover); }
/* stacked search groups (#135): each group is a bordered block; groups joined by AND */
.ex-group { border: 1px solid var(--tp-base-border); border-radius: 10px;
            padding: 10px 12px; background: var(--tp-base-foreground); }
.ex-and { align-self: center; font-size: .66rem; font-weight: 700; letter-spacing: .08em;
          color: var(--tp-base-soft); padding: 4px 0; }
/* checklist — published-catalogue look: flush-left ranked headers distinguished by
   SIZE (higher taxa bigger), not deep indentation; subgenus is its own header. */
.ex-hdr   { display: flex; align-items: baseline; gap: 8px; line-height: 1.25; }
/* fixed-width right-aligned rank column → every name starts at the same x,
   regardless of the rank word's length (Superfamily vs Family) */
.ex-rank  { display: inline-block; width: 5.6rem; text-align: right; flex-shrink: 0;
            align-self: center; font-size: .58rem; font-weight: 600;
            text-transform: uppercase; letter-spacing: .07em; color: var(--tp-base-faint); }
.ex-name  { line-height: 1.2; }
.ex-h-superfamily { margin-top: 20px; }
.ex-h-superfamily .ex-name { font-size: 1.45rem; font-weight: 700; text-transform: uppercase; letter-spacing: .04em; }
.ex-h-family { margin-top: 18px; }
.ex-h-family .ex-name { font-size: 1.35rem; font-weight: 800; text-transform: uppercase; letter-spacing: .02em; }
.ex-h-subfamily { margin-top: 9px; }
.ex-h-subfamily .ex-name { font-size: 1.12rem; font-weight: 700; }
.ex-h-tribe { margin-top: 5px; }
.ex-h-tribe .ex-name { font-size: 1.0rem; font-weight: 600; }
.ex-h-subtribe .ex-name { font-size: .92rem; font-weight: 600; }
.ex-h-genus { margin-top: 11px; }
.ex-h-genus .ex-name { font-size: 1.08rem; font-weight: 700; font-style: italic; }
.ex-h-subgenus { margin-top: 3px; }
.ex-h-subgenus .ex-name { font-size: .9rem; font-weight: 600; font-style: italic; }
.ex-auth { font-weight: 400; font-style: normal; color: var(--tp-base-soft); font-size: .78em; }
.ex-sp-row { display: flex; align-items: center; gap: 8px; }
.ex-sp   { font-style: italic; font-size: .9rem; }
.ex-count { font-size: .72rem; color: var(--tp-base-soft); }
/* specimen-count pill — distinct from the (italic) name */
.ex-pill { display: inline-block; font-size: .68rem; font-weight: 700; line-height: 1.45;
           padding: 0 7px; border-radius: 10px; margin-left: 6px; font-style: normal;
           background: var(--tp-tint); color: var(--tp-secondary); }
.ex-warn { color: var(--tp-warning); }
.ex-lot  { padding: 3px 0 3px 4px; font-size: .82rem; cursor: pointer; border-radius: 4px;
           overflow-wrap: anywhere; }
.ex-lot:hover { background: var(--tp-hover); }
.ex-cat  { font-family: monospace; color: var(--tp-base-soft); font-size: .76rem; }
/* species line up under the (sub)genus NAME column (past the rank column), so the
   whole list shares one left edge for names instead of the epithets outdenting */
.ex-species-block { padding-left: calc(5.6rem + 8px); }
/* trim the expansion's own chrome so the epithet sits at the name column */
.ex-species-block .q-expansion-item .q-item { padding: 0; min-height: 0; }
.ex-species-block .q-expansion-item .q-item__section--avatar { min-width: 0; padding: 0; }
</style>"""


def _name_auth(name: str, auth: str) -> str:
    """Render a name with its authorship in a muted span (authorship kept separate by
    the service, so no fragile guessing about where the name ends)."""
    out = _html.escape(name)
    if auth:
        out += f' <span class="ex-auth">{_html.escape(auth)}</span>'
    return out


# Colour-blind-safe categorical palette, by cohort/series index. These are the
# LIGHT-background (darker) shades used when the option is built; the client-side
# themer swaps each to the index-aligned brighter shade in dark mode (_ECHART_DARK
# below must stay in the same order). A dark-blue line is fine on white but too dark
# on near-black, so the palette itself has to follow the theme, not just the text.
# by theme; a chart is drawn in the first one and recoloured in the browser (_ECHART_THEME_JS)
_PALETTES = [[theme[f"chart-{i}"] for i in range(1, 9)] for theme in THEMES.values()]
_SERIES_COLORS = tuple(_PALETTES[0])

# Re-theme ECharts (canvas → can't read the app's `.dark` CSS) from the current theme,
# and again whenever the theme toggles. `_tpThemeECharts` is also called by the server
# after (re)building the dashboard charts. Series colours are left untouched — only the
# chrome text/lines follow the theme. Retries because a chart's instance may not exist
# yet the instant its div is added.
_ECHART_THEME_JS = """
<script>
(function () {
  var PALETTES = __PALETTES__;          // of every theme, in the same order
  function token(name) {
    return getComputedStyle(document.documentElement).getPropertyValue('--tp-chart-' + name).trim();
  }
  function swap(c) {                    // a palette colour, of any theme → the current theme's
    for (var p = 0; p < PALETTES.length; p++) {
      var i = PALETTES[p].indexOf(c);
      if (i >= 0) return token(i + 1);
    }
    return null;                        // not one of ours (e.g. gridline) → leave it
  }
  function themeOne(el) {
    var inst = window.echarts && window.echarts.getInstanceByDom(el);
    if (!inst) return false;
    var text = token('text'), axis = token('axis'), line = token('line'), split = token('grid');
    // Series colours: swap each between the themes' palettes by index; only
    // itemStyle.color is touched, so the solid/dashed lineStyle survives the merge.
    var series = [];
    (inst.getOption().series || []).forEach(function (s) {
      var cur = (s.itemStyle && s.itemStyle.color) || s.color;
      var mapped = swap(cur);
      series.push(mapped ? { itemStyle: { color: mapped } } : {});
    });
    inst.setOption({
      textStyle: { color: text },
      legend: { textStyle: { color: text } },
      xAxis: { axisLabel: { color: axis }, axisLine: { lineStyle: { color: line } } },
      yAxis: { axisLabel: { color: axis }, axisLine: { lineStyle: { color: line } },
               splitLine: { lineStyle: { color: split } } },
      series: series
    });
    return true;
  }
  // Theme ONE chart, retrying until its instance exists — charts in a multi-chart
  // dashboard mount at slightly different times, so each retries independently (a
  // single shared retry that stopped at the first success left the rest dark).
  function themeEl(el, tries) {
    tries = tries || 0;
    if (themeOne(el)) return;
    if (tries < 25) setTimeout(function () { themeEl(el, tries + 1); }, 80);
  }
  function themeAll() {
    document.querySelectorAll('.nicegui-echart').forEach(function (el) { themeEl(el, 0); });
  }
  window._tpThemeECharts = themeAll;
  // Re-theme on dark-mode toggle (class flips on <html>). documentElement exists during
  // head parse; document.body does NOT — so the body observer waits for DOMContentLoaded
  // (observing a null body throws).
  new MutationObserver(themeAll)
    .observe(document.documentElement, { attributes: true, attributeFilter: ['class'] });
  function _observeBody() {
    // Theme every chart the moment it is added to the DOM, independent of any server call.
    new MutationObserver(function (muts) {
      muts.forEach(function (m) {
        m.addedNodes.forEach(function (n) {
          if (n.nodeType !== 1) return;
          if (n.classList && n.classList.contains('nicegui-echart')) themeEl(n, 0);
          else if (n.querySelectorAll)
            n.querySelectorAll('.nicegui-echart').forEach(function (el) { themeEl(el, 0); });
        });
      });
    }).observe(document.body, { childList: true, subtree: true });
  }
  if (document.body) _observeBody();
  else document.addEventListener('DOMContentLoaded', _observeBody);
})();
</script>
""".replace("__PALETTES__", json.dumps(_PALETTES))


def _line_chart(categories: list[str], series: list[dict], *, show_legend: bool = True) -> dict:
    """ECharts option for a category-axis chart. Each series is a dict:
    ``{"name", "values", "type" ('line'|'bar'), "color"?, "dashed"?}``. A missing
    colour falls back to the palette by position. Integer y-axis (counts)."""
    out_series = []
    for i, s in enumerate(series):
        typ = s["type"]
        color = s.get("color") or _SERIES_COLORS[i % len(_SERIES_COLORS)]
        spec = {"name": s["name"], "type": typ, "data": s["values"],
                "smooth": typ == "line", "showSymbol": typ == "line",
                "itemStyle": {"color": color}}
        if typ == "line" and s.get("dashed"):
            spec["lineStyle"] = {"type": "dashed"}
        out_series.append(spec)
    return {
        "tooltip": {"trigger": "axis"},
        "legend": {"show": show_legend, "top": 0,
                   "data": [s["name"] for s in series]},
        "grid": {"left": 8, "right": 16, "top": 34 if show_legend else 12,
                 "bottom": 8, "containLabel": True},
        "xAxis": {"type": "category", "data": categories,
                  "axisLabel": {"hideOverlap": True}},
        "yAxis": {"type": "value", "minInterval": 1},
        "series": out_series,
    }


def _carry(accum: list[tuple[int, int]], years: list[int]) -> list[int]:
    """Expand a cumulative (year → running total) curve onto `years`, carrying the
    last value forward across gap years (a saturation curve never dips)."""
    d = dict(accum)
    out, last = [], 0
    for y in years:
        if y in d:
            last = d[y]
        out.append(last)
    return out


def count_text(view: str, c: dict) -> str:
    """The number(s) that belong to the open view, not all there are. Field observations are
    named where they are among them."""
    def n(key: str, one: str) -> str:        # singular for 0 or 1
        return f"{c[key]} {one}{'s' * (c[key] > 1)}"

    if view == "taxa":
        return n("species_group", "species-group name")
    if view == "events":
        return n("events", "event")
    if view == "map":
        return f"{n('georeferenced', 'record' if c['observations'] else 'collection object')} and {n('georeferenced_events', 'event')} georeferenced"
    return n("specimens", "collection object") + (f" and {n('observations', 'field occurrence')}" if c["observations"] else "")


TEMPORARY = "Temporary filter"            # the tag of a list of records from another page


def build_explore_panel(session_factory, *, on_open_specimen, on_open_event,
                        on_open_observation=lambda fo_id: None) -> dict:
    """Returns ``refresh``, ``open_groups(groups, view)`` for a temporary filter from another page, and ``specimen_ids()``: the specimens of
    the search, for Batch tools, or None while nothing is filtered (that would be all there are)."""
    ui.add_head_html(_CSS)
    ui.add_head_html(saved_rail.CSS)
    ui.add_head_html(rs.CSS)
    add_chip_css()                       # annotation facets render as coloured term chips
    # ECharts renders to canvas, so it can't inherit the app's `.dark` CSS theme — its
    # legend/axis text stays dark and is unreadable in dark mode. Re-theme every chart
    # instance from the current theme, and again whenever the theme toggles.
    ui.add_head_html(_ECHART_THEME_JS)

    def _with(fn):
        with session_factory() as s:
            return fn(s)

    def _write(fn):
        """Like _with but commits — for favorite create/rename/delete/default writes."""
        with session_factory() as s:
            r = fn(s)
            s.commit()
            return r

    # Stacked search groups (#135): each group = {op, facets:[{kind,label,key,tag}]}.
    # Facets within a group combine by its op (AND/OR); the groups combine by AND.
    # dash_compare: plot each group as its own cohort/series (needs ≥2 groups).
    # dash_dates: which date axes to plot; None = the role-based auto default.
    # id_scope: which determinations the taxon filter searches (#137) — current only by
    # default; the user can add past determinations and/or the frozen verbatim text.
    # A new name or a merge elsewhere is followed (`OpenFilter`).
    state = stored_filters.OpenFilter({"groups": [{"op": "and", "facets": []}], "view": "taxa",
             "before": None,              # what was set when a temporary filter came
             "dash_compare": False, "dash_dates": None, "id_scope": {"current"},
             "observations": remembered("explore_observations", ("off", "on")) == "on"})
    _PLACEHOLDER = "Search taxa, localities, collectors, collections, dispositions, tags, catalog numbers — or type NULL for missing values…"

    def _all_facets():
        return [f for g in state["groups"] for f in g["facets"]]

    # ── layout: the search bar shares a row with the favorites rail (right on wide,
    # below on narrow); the RESULTS span the full container width underneath, so the
    # dashboard charts / checklist use the whole reclaimed wide-screen space (#137). ──
    with ui.row().classes("w-full gap-4 items-start"):
        with ui.column().classes("flex-1 min-w-0 gap-2"):
            # ── search groups + toolbar ───────────────────────────────────
            with ui.card().classes("w-full shadow-sm"):
                groups_box = ui.column().classes("w-full gap-0")
                # One row while there is room. The left part takes what is left and wraps inside, so
                # a longer count never moves the buttons.
                with ui.row().classes("items-center gap-x-4 gap-y-2 w-full"):
                    with ui.row().classes("items-center gap-x-4 gap-y-1 no-wrap") \
                            .style("flex:1 1 300px; min-width:0"):
                        count_lbl = ui.label("").classes("text-sm") \
                            .style("color:var(--tp-base-soft)")
                        observations_sw = ui.switch("Field occurrences", value=state["observations"]) \
                            .props("dense").classes("text-sm shrink-0") \
                            .tooltip("Also show what was seen, but not collected")
                    with ui.row().classes("items-center gap-x-1 gap-y-2"):
                        taxa_btn = ui.button("Taxa", icon="account_tree").props("dense no-caps")
                        specimens_btn = ui.button("Records", icon="list") \
                            .props("dense no-caps flat").tooltip("Flat list of the matching records")
                        events_btn = ui.button("Events", icon="place").props("dense no-caps flat")
                        map_btn = ui.button("Map", icon="map").props("dense no-caps flat") \
                            .tooltip("The matching records on a map")
                        dashboard_btn = ui.button("Dashboard", icon="insights") \
                            .props("dense no-caps flat").tooltip("Charts for the filtered set")

        fav_rail = ui.column().classes("ex-fav-rail w-full lg:w-56 shrink-0 gap-1 order-last")

    results = ui.column().classes("w-full gap-0 mt-2")

    # ── facet dropdown (per group input) ──────────────────────────────────
    def _refresh_dropdown(g, drop, term: str):
        drop.clear()
        term = (term or "").strip()
        if not term:
            drop.style("display:none")
            return
        facets = _with(lambda s: ex_svc.search_facets(s, term, limit=8))
        active = {(f["kind"], str(f["key"])) for f in g["facets"]}   # already in THIS group
        facets = [f for f in facets if (f.kind, str(f.key)) not in active]
        if not facets:
            drop.style("display:none")
            return
        with drop:
            for f in facets:
                item = ui.element("div").classes("ex-item")
                with item:
                    ui.html(f'<span class="ex-tag">{_html.escape(f.tag)}</span>'
                            + facet_value_html(f.kind, f.label, f.key, f.css_color, f.local))
                item.on("click", lambda _, fc=f, gg=g: _add_chip(gg, fc))
        drop.style("display:block")

    def _add_chip(g, f):
        g["facets"].append(ex_svc.chip_dict(f))
        state["dash_dates"] = None       # a changed filter re-applies the smart date default
        _render_groups()
        _refresh()

    def _add_date_chip(g, field, dfrom, dto):
        """Add a date facet — a single day or a range, on the collecting or ident. date."""
        dfrom = (dfrom or "").strip() or None
        dto = (dto or "").strip() or None
        if not dfrom and not dto:
            ui.notify("Pick at least one date.", type="warning")
            return
        # A typed ISO 8601 interval ("2019-06-15/2019-06-20", the eventDate format) IS a range.
        if dfrom and "/" in dfrom:
            a, b = dfrom.split("/", 1)
            dfrom, dto = a.strip() or None, (b.strip() or None)
        tag = "Collected" if field == "collected" else "Identified date"
        lo, hi, label = date_filter_bounds(dfrom, dto)
        g["facets"].append({"kind": "date", "field": field, "from": lo, "to": hi,
                            "label": label, "tag": tag})
        state["dash_dates"] = None
        _render_groups()
        _refresh()

    def _open_date_dialog(g):
        dlg = ui.dialog()
        with dlg, ui.card().classes("gap-2").style("min-width:300px"):
            ui.label("Add a date filter").classes("text-sm font-medium")
            dtype = ui.toggle({"collected": "Collecting date", "identified": "Identified date"},
                              value="collected").props("dense no-caps unelevated")

            def _do():
                _add_date_chip(g, dtype.value, from_in.value, to_in.value)
                dlg.close()

            def _date_field(label, autofocus=False):
                # A typed field (write the year directly — no scrolling) with a calendar popup.
                # `no-parent-event` keeps each field's popup independent; `minimal` drops the
                # q-date title banner (which showed a stray "—" with no value). Enter in any
                # field submits (= Add filter), so the whole dialog is keyboard-only.
                inp = ui.input(label, placeholder="YYYY-MM-DD").props(
                    "dense outlined" + (" autofocus" if autofocus else "")).classes("w-full")
                with ui.menu().props("no-parent-event") as menu:
                    ui.date().bind_value(inp).props("minimal today-btn")
                    with ui.row().classes("justify-end w-full"):
                        ui.button("Close", on_click=menu.close).props("flat dense no-caps")
                with inp.add_slot("append"):
                    ui.icon("edit_calendar").classes("cursor-pointer").on("click", menu.open)
                return inp

            from_in = _date_field("Date", autofocus=True)
            to_in = _date_field("To (optional)")
            with ui.row().classes("justify-end w-full gap-2"):
                ui.button("Cancel", on_click=dlg.close).props("flat dense no-caps")
                ui.button("Add filter", on_click=_do).props("dense no-caps unelevated") \
                    .classes(dialog_keys.ENTER)
        dlg.on_value_change(lambda e: dlg.delete() if not e.value else None)
        dlg.open()

    def _open_numbers_dialog(g, text=""):
        """A list of catalog numbers as one filter. Those no specimen has are named first;
        only then can the rest be added."""
        dlg = ui.dialog()
        asked = {"text": None}

        def _do():
            found, missing = _with(lambda s: known_catalog_numbers(s, numbers_in.value or ""))
            if not found and not missing:
                ui.notify("Paste at least one catalog number.", type="warning")
                return
            if missing and asked["text"] != numbers_in.value:
                asked["text"] = numbers_in.value
                shown = ", ".join(missing[:30]) + (f" and {len(missing) - 30} more" if len(missing) > 30 else "")
                problem.set_text(f"{len(missing)} not found: {shown}")
                problem.set_visibility(True)
                add_btn.set_text(f"Add the {len(found)} found")
                add_btn.set_enabled(bool(found))
                return
            g["facets"].append(ex_svc.catalog_number_chip(found))
            state["dash_dates"] = None
            dlg.close()
            _render_groups()
            _refresh()

        def _typed():
            if asked["text"] is not None and asked["text"] != numbers_in.value:
                asked["text"] = None
                problem.set_visibility(False)
                add_btn.set_text("Add filter")
                add_btn.set_enabled(True)

        with dlg, ui.card().classes("gap-2").style("width:480px"):
            ui.label("Search a list of catalog numbers").classes("text-sm font-medium")
            numbers_in = ui.textarea("Catalog numbers", value=text, on_change=_typed,
                                     placeholder="One per line, or separated by spaces or commas") \
                .props('outlined autofocus input-style="max-height:45vh"').classes("w-full")
            problem = ui.label("").classes("text-sm").style("color:var(--tp-warning); overflow-wrap:anywhere")
            problem.set_visibility(False)
            with ui.row().classes("justify-end w-full gap-2"):
                ui.button("Cancel", on_click=dlg.close).props("flat dense no-caps")
                add_btn = ui.button("Add filter", on_click=_do).props("dense no-caps unelevated") \
                    .classes(dialog_keys.ENTER)
        dlg.on_value_change(lambda e: dlg.delete() if not e.value else None)
        dlg.open()

    def _open_extra_dialog(g):
        """Two separate things, one Apply (#196): a disposition as a further filter of this search,
        and which identifications all searches look at."""
        dispositions = _with(lambda s: {d.id: d.name for d in vocabs.disposition_vocab.list(s)})
        dlg = ui.dialog()
        chks = {}

        def _apply():
            scope = {key for key, c in chks.items() if c.value}
            if not scope:
                ui.notify("Tick at least one kind of identification.", type="warning")
                return
            if disposition.value is not None and not any(
                    f["kind"] == "disposition" and f["key"] == disposition.value for f in g["facets"]):
                g["facets"].append({"kind": "disposition", "key": disposition.value,
                                    "label": dispositions[disposition.value], "tag": "Disposition"})
                state["dash_dates"] = None
            state["id_scope"] = scope
            dlg.close()
            _render_groups()
            _refresh()

        with dlg, ui.card().classes("gap-3").style("width:440px"):
            ui.label("Extra filters").classes("text-sm font-medium")
            with ui.element("div").classes("ce-form"):
                # To exclude a disposition, set the search's operator to NOT (#140).
                _, body = form_section("Only one disposition", "inventory_2")
                with body:
                    disposition = ui.select(dispositions, label="Disposition", clearable=True) \
                        .props("dense outlined").classes("w-full")
                    if not dispositions:
                        disposition.disable()
                        ui.label("No dispositions defined yet.").classes("text-xs") \
                            .style("color:var(--tp-base-soft)")
                _, body = form_section("Identifications to search", "manage_search")
                with body:
                    ui.label("For all searches: where a taxon is looked for.").classes("text-xs") \
                        .style("color:var(--tp-base-soft)")
                    for text, key in (("Current identification (default)", "current"),
                                      ("Past identifications (any determination)", "past"),
                                      ("Verbatim (name as originally written)", "verbatim")):
                        chks[key] = ui.checkbox(text, value=key in state["id_scope"]).props("dense")
            with ui.row().classes("justify-end w-full gap-2"):
                ui.button("Cancel", on_click=dlg.close).props("flat dense no-caps")
                ui.button("Apply", on_click=_apply).props("dense no-caps unelevated") \
                    .classes(dialog_keys.ENTER)
        dlg.on_value_change(lambda e: dlg.delete() if not e.value else None)
        dlg.open()

    # REVIEW 0.2.1: A link from another page opens as a temporary filter; the user's own filters come back
    # when it is removed. Find a sequence of links, "Clear all", favorites and "Remove this search" that loses
    # them or brings back the wrong ones.
    def _is_temporary(f) -> bool:
        """From another page (`_show_there`), instead of the filters in ``before``."""
        return bool(state["before"] and f.get("temporary"))

    def _remove_chip(g, i):
        if _is_temporary(g["facets"][i]):
            _back_to_before()
            return
        del g["facets"][i]
        if not g["facets"] and len(state["groups"]) > 1:
            state["groups"].remove(g)          # an emptied group disappears (never the last)
        state["dash_dates"] = None
        _render_groups()
        _refresh()

    def _set_op(g, v):
        g["op"] = v or "and"
        _refresh()

    def _add_group():
        state["groups"].append({"op": "and", "facets": []})
        _render_groups()                        # empty group changes nothing → no _refresh

    def _remove_group(g):
        if any(_is_temporary(f) for f in g["facets"]):
            _back_to_before()
            return
        state["groups"].remove(g)
        if not state["groups"]:
            state["groups"].append({"op": "and", "facets": []})
        _render_groups()
        _refresh()

    def _back_to_before():
        """The temporary filter goes, and what was set before it is there again."""
        _load_search(state["before"]["groups"], state["before"]["id_scope"])

    def _clear_all():
        _load_search([])

    def _build_group(g):
        with ui.element("div").classes("ex-group w-full"):
            with ui.row().classes("items-center gap-2 w-full no-wrap"):
                with ui.element("div").classes("ex-bar w-full"):
                    inp = ui.input(placeholder=_PLACEHOLDER) \
                        .props("outlined dense clearable").classes("w-full")
                    drop = ui.element("div").classes("ex-drop").style("display:none")
                inp.on_value_change(lambda e, gg=g, dd=drop: _refresh_dropdown(gg, dd, e.value or ""))
                # A search box holds one line: a pasted list would run together into one word.
                inp.on("paste", lambda e, gg=g: _open_numbers_dialog(gg, e.args), js_handler="""e => {
                    const text = e.clipboardData.getData('text').trim();
                    if (/[\\n\\t]/.test(text)) { e.preventDefault(); emit(text); } }""")
                ui.button(icon="format_list_numbered", on_click=lambda _, gg=g: _open_numbers_dialog(gg)) \
                    .props('flat dense round size=sm aria-label="Catalog numbers"') \
                    .tooltip("Search a list of catalog numbers")
                ui.button(icon="calendar_month", on_click=lambda _, gg=g: _open_date_dialog(gg)) \
                    .props("flat dense round size=sm") \
                    .tooltip("Add a date filter (collecting or identified date)")
                ui.button(icon="tune", on_click=lambda _, gg=g: _open_extra_dialog(gg)) \
                    .props("flat dense round size=sm") \
                    .tooltip("Extra filters: disposition, past identifications")
                if len(state["groups"]) > 1:
                    ui.button(icon="close", on_click=lambda _, gg=g: _remove_group(gg)) \
                        .props("flat dense round size=sm").tooltip("Remove this search")
            if g["facets"]:
                with ui.row().classes("items-center gap-2 mt-2"):
                    for i, f in enumerate(g["facets"]):
                        chip = ui.element("div").classes("ex-chip")
                        with chip:
                            back = _is_temporary(f)
                            tag = " · ".join(dict.fromkeys((TEMPORARY, f["tag"]))) if back else f["tag"]
                            ui.html(f'<span class="ex-tag">{_html.escape(tag)}</span>'
                                    + facet_value_html(f["kind"], f["label"], f.get("key"),
                                                       f.get("css_color"),
                                                       bool(f.get("local"))))
                            ui.html(f'<span class="ex-x" title="{"Remove, and back to the filters before" if back else "Remove"}">✕</span>').on(
                                "click", lambda _, gg=g, idx=i: _remove_chip(gg, idx))
                    # The operator shows from the FIRST chip — NOT applies to a single
                    # filter too (#140). AND/OR are equivalent for one facet; NOT negates it.
                    if g["facets"]:
                        tog = ui.toggle({"and": "AND", "or": "OR", "not": "NOT"}, value=g["op"]) \
                            .props("dense no-caps unelevated size=sm") \
                            .tooltip("How this search's filters combine — AND: match every "
                                     "filter · OR: match any · NOT: match none (exclude them)")
                        tog.on_value_change(lambda e, gg=g: _set_op(gg, e.value))

    def _reset_scope():
        state["id_scope"] = {"current"}
        _render_groups()
        _refresh()

    def _render_groups():
        groups_box.clear()
        with groups_box:
            for gi, g in enumerate(state["groups"]):
                if gi > 0:
                    ui.html('<div class="ex-and">AND</div>')
                _build_group(g)
            with ui.row().classes("items-center gap-2 mt-2"):
                ui.button("Add another search", icon="add", on_click=_add_group) \
                    .props("flat dense no-caps size=sm") \
                    .tooltip("Stack another search — combined with AND")
                if _all_facets() or state["id_scope"] != {"current"}:
                    ui.button("Clear all", on_click=_clear_all).props("flat dense no-caps size=sm")
            # Non-default identification scope is a global setting — surface it as a chip so
            # it's never a silent modifier (#137).
            if state["id_scope"] != {"current"}:
                names = {"current": "current", "past": "past IDs", "verbatim": "verbatim"}
                shown = " + ".join(names[k] for k in ("current", "past", "verbatim")
                                   if k in state["id_scope"])
                with ui.row().classes("items-center gap-2 mt-2"):
                    chip = ui.element("div").classes("ex-chip")
                    with chip:
                        ui.html('<span class="ex-tag">Identifications</span>'
                                f'<span>{_html.escape(shown)}</span>')
                        ui.html('<span class="ex-x" title="Reset to current only">✕</span>') \
                            .on("click", lambda: _reset_scope())

    # ── results ───────────────────────────────────────────────────────────
    def _lot_line(lot) -> str:
        bits = []
        if lot.sex:
            bits.append(_html.escape(lot.sex))
        if lot.count and lot.count != 1:
            bits.append(f"×{lot.count}")
        meta = ("  ·  ".join(bits) + "  ·  ") if bits else ""
        loc = _html.escape(lot.locality or "—")
        what = rs.observation_html(lot.host_of) if lot.fo_id is not None \
            else f'<span class="ex-cat">{_html.escape(catalog_label(lot.catalog))}</span>'
        return f"{what}  {meta}{loc}"

    def _ask(question, groups=None):
        """One of explore_svc's functions about the open search, or about ``groups``."""
        return _with(lambda s: question(s, state["groups"] if groups is None else groups,
                                        id_scope=state["id_scope"], observations=state["observations"]))

    def _open_row(r) -> None:
        on_open_specimen(r.co_id) if r.co_id is not None else on_open_observation(r.fo_id)

    def _nothing() -> None:
        ui.label("Nothing matches." if state["observations"] else "No collection objects match.") \
            .classes("text-sm italic mt-3").style("color:var(--tp-base-faint)")

    def _render_taxa(groups):
        if not groups:
            _nothing()
            return
        prev: list[str] = []   # header names already printed (catalogue: print on change)
        for g in groups:
            names = [nm for _r, nm, _a in g.headers]
            i = 0
            while i < len(prev) and i < len(names) and prev[i] == names[i]:
                i += 1
            for rank, name, auth in g.headers[i:]:
                ui.html(f'<div class="ex-hdr ex-h-{rank}">'
                        f'<span class="ex-rank">{_html.escape(rank)}</span>'
                        f'<span class="ex-name">{_name_auth(name, auth)}</span></div>')
            prev = names
            with ui.element("div").classes("ex-species-block w-full"):
                for sp in g.species:
                    exp = ui.expansion().classes("w-full").props("dense")
                    with exp.add_slot("header"):
                        with ui.element("div").classes("ex-sp-row"):
                            if sp.needs_attention:
                                ui.html('<span class="ex-warn" title="needs attention">⚠</span>')
                            ui.html(f'<span class="ex-sp">{_name_auth(sp.short_label, sp.short_auth)}</span>'
                                    + (f'<span class="ex-pill" title="collection objects / lots">{sp.count}</span>'
                                       if sp.count else "")
                                    + (f'<span class="ex-pill" title="field occurrences">{sp.n_observations} field occ.</span>'
                                       if sp.n_observations else ""))
                    with exp:
                        for lg in sp.lot_groups:
                            if lg.count == 1:
                                lot = lg.specimens[0]
                                row = ui.html('<div class="ex-lot">' + _lot_line(lot) + "</div>")
                                row.on("click", lambda _, r=lot: _open_row(r))
                            else:
                                # identical event + associations → collapsed, expand for each
                                lexp = ui.expansion().classes("w-full").props("dense")
                                with lexp.add_slot("header"):
                                    ui.html('<div class="ex-lot">'
                                            f'{_html.escape(lg.locality or "—")}'
                                            f'<span class="ex-pill" title="identical collection objects">{lg.count}</span>'
                                            "</div>")
                                with lexp:
                                    for lot in lg.specimens:
                                        meta = []
                                        if lot.sex:
                                            meta.append(_html.escape(lot.sex))
                                        m = ("  ·  " + "  ·  ".join(meta)) if meta else ""
                                        row = ui.html('<div class="ex-lot" style="padding-left:18px">'
                                                      f'<span class="ex-cat">{_html.escape(catalog_label(lot.catalog))}</span>{m}</div>')
                                        row.on("click", lambda _, r=lot: _open_row(r))

    def _render_specimens(rows):
        """Flat list of matching specimens, each as the same two-line record-summary row
        the Records picker uses; click to open in Records."""
        if not rows:
            _nothing()
            return
        for r in rows:
            row = ui.html(rs.explore_row_html(r)).classes("ex-spec-row w-full")
            row.on("click", lambda _, r=r: _open_row(r))

    def _render_events(evs):
        if not evs:
            ui.label("No events match.").classes("text-sm italic mt-3") \
                .style("color:var(--tp-base-faint)")
            return
        for g in evs:
            exp = ui.expansion().classes("w-full").props("dense")
            with exp.add_slot("header"):
                with ui.row().classes("items-center gap-2 w-full"):
                    ui.button(icon="edit", on_click=lambda _, e=g.event_id: on_open_event(e)) \
                        .props("flat dense round size=xs").tooltip("Open event")
                    ui.html(rs.event_html(summary=g.summary, n_specimens=g.n_specimens,
                                          n_observations=g.n_observations,
                                          confidential=g.confidential))
            with exp:
                for lot in g.lots:
                    # The event IS the locality here.
                    row = ui.html(rs.explore_row_html(
                        lot, locality="", event_date=None, recorded_by=None, identified_by=None))
                    row.on("click", lambda _, r=lot: _open_row(r))

    def _render_map(rows):
        """One dot per matching record; those without coordinates are counted above it."""
        by_id = {r.key: r for r in rows if r.lat is not None and r.lon is not None}
        missing = len(rows) - len(by_id)
        kind = "record" if state["observations"] else "collection object"
        if not by_id:
            if rows:
                ui.label(f"No matching {kind} has coordinates.") \
                    .classes("text-sm italic mt-3").style("color:var(--tp-base-faint)")
            else:
                _nothing()
            return
        points = [(r.key, r.lat, r.lon, r.uncertainty_m) for r in by_id.values()]
        note = (f'Not shown: {missing} {kind}{"s" if missing != 1 else ""} without coordinates.'
                if missing else "")

        area = ex_svc.area_facet(state["groups"])
        outline = permit_area.outline(area["key"]) if area else None

        def _map(height, on_open, on_drawn):          # one key: the large map opens where this one is
            return build_specimen_map(points, lambda key: rs.explore_row_html(by_id[key]), height=height,
                                      on_open=on_open, key="explore", area=outline, on_drawn=on_drawn)

        def _area_button(get_map, beside):
            """The button, ``beside()``, then the hint, which so moves nothing. Returns what the map
            is to call when the drawing is over."""
            button = boxed_button("Add to the area" if area else "Select an area", "highlight_alt", lambda: _start())
            explain(button, "Select an area", "Draw a polygon around the collection objects you want. It becomes a filter "
                    "like the others, for all views, favorites and Batch tools; ✕ on it takes it away.",
                    "Another polygon is added to the area. When the Dashboard compares searches, the area counts "
                    "for the search it stands in, like every filter.",
                    "Collection objects without coordinates are in no area. How exact a coordinate is does not count.")
            beside()
            hint = ui.label().classes("text-xs").style("color:var(--tp-base-soft)")

            def _start():
                button.disable()
                hint.set_text(DRAWING)
                start_drawing(get_map())

            def _over(corners) -> bool:
                button.enable()
                hint.set_text("")
                if corners is None:
                    return False
                try:
                    ex_svc.add_area(state["groups"], regions.drawn_polygon([(x, y) for x, y in corners]))
                except permit_area.AreaError as exc:
                    ui.notify(str(exc), type="warning")
                    return False
                state["dash_dates"] = None
                return True
            return _over

        def _note():
            if note:
                ui.label(note).classes("text-xs").style("color:var(--tp-base-soft)")

        def _open_large():
            with ui.dialog().props("persistent") as dlg, \
                    ui.card().classes("p-3 gap-2").style("width:96vw; max-width:96vw; height:94vh; max-height:94vh"):
                with ui.row().classes("w-full items-center gap-3 no-wrap"):
                    ui.label(count_lbl.text).classes("text-sm")
                    over = _area_button(lambda: large, _note)
                    ui.space()
                    ui.button(icon="close", on_click=dlg.close).classes(dialog_keys.ESC) \
                        .props('flat round dense aria-label="Close"').tooltip("Close (Esc)")

                def _open_record(key):
                    dlg.close()
                    _open_row(by_id[key])

                def _drawn(corners):
                    if over(corners):
                        dlg.close()
                        _render_groups()
                        _refresh()
                large = _map("calc(94vh - 72px)", _open_record, _drawn)
            dlg.on_value_change(lambda e: dlg.delete() if not e.value else None)
            dlg.open()

        def _drawn_here(corners):
            if over_here(corners):
                _render_groups()
                _refresh()

        def _beside():
            boxed_button("Large map", "open_in_full", _open_large)
            _note()
        with ui.row().classes("w-full items-center gap-3 mb-2"):
            over_here = _area_button(lambda: small, _beside)
        small = _map("max(420px, 70vh)", lambda key: _open_row(by_id[key]), _drawn_here)

    def _effective_dates():
        """(show_collecting, show_identification) — the explicit Dates selection if the
        user set one, else the role-based smart default (#135): filtering by Collector
        reveals the collecting-date axis and hides identification (not what you filtered
        for); filtering by 'identified by' does the reverse; both / neither → both."""
        if state["dash_dates"] is not None:
            return ("collected" in state["dash_dates"], "identified" in state["dash_dates"])
        kinds = {f["kind"] for f in _all_facets()}
        has_coll, has_ident = "collector" in kinds, "identified_by" in kinds
        return (has_coll or not has_ident, has_ident or not has_coll)

    def _toggle_date(key):
        show_c, show_i = _effective_dates()
        cur = {k for k, on in (("collected", show_c), ("identified", show_i)) if on}
        cur.symmetric_difference_update({key})
        if cur:                              # never let both switch off (nothing to plot)
            state["dash_dates"] = cur
            _refresh()

    def _set_dash_compare(v):
        state["dash_compare"] = bool(v)
        _refresh()

    def _group_label(g):
        labels = [f["label"] for f in g["facets"]]
        op = g.get("op")
        if op == "not":
            return "NOT " + (" OR ".join(labels) or "—")   # match none of these
        return (" OR " if op == "or" else " + ").join(labels) or "All"

    def _undated_note(d, *, collecting, identification):
        bits = []
        if collecting and d.undated_collected:
            bits.append(f"{d.undated_collected} without a collecting date")
        if identification and d.undated_identified:
            bits.append(f"{d.undated_identified} without an identification date")
        if bits:
            ui.html('<span class="text-xs" style="color:var(--tp-base-soft)">'
                    f'Not shown: {"; ".join(_html.escape(b) for b in bits)}.</span>')

    def _render_dashboard():
        groups_with_facets = [g for g in state["groups"] if g["facets"]]
        can_compare = len(groups_with_facets) >= 2
        compare = state["dash_compare"] and can_compare
        show_c, show_i = _effective_dates()
        records = "All records" if state["observations"] else "Collection objects"

        # cohorts: in compare mode, one per search group (each evaluated on its own);
        # otherwise the single combined set.
        if compare:
            cohorts = [(_group_label(g),
                        _ask(ex_svc.dashboard, [g]))
                       for g in groups_with_facets]
        else:
            cohorts = [(None, _ask(ex_svc.dashboard))]

        # ── controls ──
        with ui.row().classes("items-center gap-4 mt-2 w-full"):
            if can_compare:
                ui.toggle({False: "Combined", True: "Compare searches"}, value=compare) \
                    .props("dense no-caps unelevated size=sm") \
                    .on_value_change(lambda e: _set_dash_compare(e.value)) \
                    .tooltip("Combined: the searches AND into one set · "
                             "Compare: one series per search")
                if compare:
                    ui.label("Only the Dashboard compares. For Export, Batch tools and permits a record has to match "
                             "all searches.").classes("text-xs").style("color:var(--tp-base-soft)")
            with ui.row().classes("items-center gap-1"):
                ui.label("Dates:").classes("text-xs").style("color:var(--tp-base-soft)")
                for lbl, key, on in (("Collected", "collected", show_c),
                                     ("Identified", "identified", show_i)):
                    ui.button(lbl, on_click=lambda k=key: _toggle_date(k)) \
                        .props(f'dense no-caps size=sm {"unelevated" if on else "outline"}')

        if all(d.total == 0 for _l, d in cohorts):
            with ui.column().classes("gap-1 mt-3"):
                _nothing()
                if can_compare and not compare:
                    ui.label("The searches are combined with AND. To chart each search "
                             "separately, switch to “Compare searches”.") \
                        .classes("text-xs").style("color:var(--tp-base-soft)")
            return

        # colour: by cohort in compare mode; by date-role in combined mode.
        def _color(ci, role):
            return _SERIES_COLORS[ci % len(_SERIES_COLORS)] if compare \
                else _SERIES_COLORS[0 if role == "collected" else 1]

        def _series_name(label, role):
            role_txt = "collected" if role == "collected" else "identified"
            if compare:
                return f"{label} — {role_txt}" if (show_c and show_i) else label
            return "Collected" if role == "collected" else "Identified"

        # ── timelines: specimens collected / identified, per year ──
        raw = []   # (name, [(year,count)], type, color, dashed)
        typ = "line" if compare else "bar"
        for ci, (label, d) in enumerate(cohorts):
            if show_c:
                raw.append((_series_name(label, "collected"), d.collected_by_year, typ,
                            _color(ci, "collected"), False))
            if show_i:
                raw.append((_series_name(label, "identified"), d.identified_by_year, typ,
                            _color(ci, "identified"), compare and show_c))
        t_years = sorted({y for _n, data, *_ in raw for y, _c in data})
        with ui.card().classes("w-full shadow-sm mt-2"):
            ui.label(f"{records} over time").classes("text-sm font-medium")
            ui.echart(_line_chart(
                [str(y) for y in t_years],
                [{"name": n, "values": [dict(data).get(y, 0) for y in t_years],
                  "type": tp, "color": col, "dashed": dsh}
                 for n, data, tp, col, dsh in raw],
                show_legend=len(raw) > 1,
            )).classes("w-full").style("height:300px")
            if not compare:
                _undated_note(cohorts[0][1], collecting=show_c, identification=show_i)

        # ── species-accumulation (saturation) curves ──
        araw = []
        for ci, (label, d) in enumerate(cohorts):
            if show_c:
                araw.append((_series_name(label, "collected"), d.accum_collected,
                             _color(ci, "collected"), False))
            if show_i:
                araw.append((_series_name(label, "identified"), d.accum_identified,
                             _color(ci, "identified"), compare and show_c))
        a_years = sorted({y for _n, data, *_ in araw for y, _c in data})
        if a_years:
            with ui.card().classes("w-full shadow-sm mt-2"):
                ui.label("Species accumulation").classes("text-sm font-medium")
                ui.html('<span class="text-xs" style="color:var(--tp-base-soft)">'
                        'cumulative distinct species-group names</span>')
                ui.echart(_line_chart(
                    [str(y) for y in a_years],
                    [{"name": n, "values": _carry(data, a_years), "type": "line",
                      "color": col, "dashed": dsh} for n, data, col, dsh in araw],
                    show_legend=len(araw) > 1,
                )).classes("w-full").style("height:300px")

        # ── phenology (collecting month) — a collecting-date view, one series/cohort ──
        if show_c:
            with ui.card().classes("w-full shadow-sm mt-2"):
                ui.label("Phenology").classes("text-sm font-medium")
                ui.html('<span class="text-xs" style="color:var(--tp-base-soft)">'
                        f'{records.lower()} by month of collection</span>')
                ui.echart(_line_chart(
                    list(ex_svc._MONTHS),
                    [{"name": (label or records), "values": list(d.phenology),
                      "type": "bar", "color": _color(ci, "collected")}
                     for ci, (label, d) in enumerate(cohorts)],
                    show_legend=compare,
                )).classes("w-full").style("height:280px")

        # ── host associations — bars STACKED and coloured by biological relationship
        # (one chart per cohort in compare mode). Hovering a bar reveals each relationship's
        # share (axis tooltip); the legend maps colour → relationship. ──
        for ci, (label, d) in enumerate(cohorts):
            if not d.hosts:
                continue
            with ui.card().classes("w-full shadow-sm mt-2"):
                title = f"Host associations — {label}" if compare else "Host associations"
                ui.label(title).classes("text-sm font-medium")
                names = [n for n, _ in d.hosts][::-1]      # bottom-up for horizontal bars
                rels = d.host_relationships
                series = [{
                    "name": rel, "type": "bar", "stack": "host",
                    "data": [d.host_breakdown.get(n, {}).get(rel, 0) for n in names],
                    "itemStyle": {"color": _SERIES_COLORS[ri % len(_SERIES_COLORS)]},
                } for ri, rel in enumerate(rels)]
                ui.echart({
                    "tooltip": {"trigger": "axis", "axisPointer": {"type": "shadow"}},
                    "legend": {"top": 0, "type": "scroll", "data": rels},
                    "grid": {"left": 8, "right": 24, "top": 34, "bottom": 8,
                             "containLabel": True},
                    "xAxis": {"type": "value", "minInterval": 1},
                    "yAxis": {"type": "category", "data": names},
                    "series": series,
                }).classes("w-full").style(f"height:{max(220, 26 * len(names) + 96)}px")

        # newly-built charts render dark text by default — theme them to the app's mode.
        ui.run_javascript("window._tpThemeECharts && window._tpThemeECharts()")

    def _refresh():
        groups_with_facets = [g for g in state["groups"] if g["facets"]]
        comparing = (state["view"] == "dashboard" and state["dash_compare"]
                     and len(groups_with_facets) >= 2)
        if comparing:
            # each search is its own cohort; the AND-combined total would read 0 for
            # disjoint searches, so show per-search specimen counts instead.
            parts = [f"{_group_label(g)}: {count_text('specimens', _ask(ex_svc.counts, [g]))}"
                     for g in groups_with_facets]
            count_lbl.set_text("Comparing — " + "  ·  ".join(parts))
        else:
            c = _ask(ex_svc.counts)
            count_lbl.set_text(count_text(state["view"], c))
        results.clear()
        with results:
            if state["view"] == "taxa":
                _render_taxa(_ask(ex_svc.checklist))
            elif state["view"] == "specimens":
                _render_specimens(_ask(ex_svc.query_records))
            elif state["view"] == "events":
                _render_events(_ask(ex_svc.events))
            elif state["view"] == "map":
                _render_map(_ask(ex_svc.query_records))
            else:
                _render_dashboard()   # fetches its own cohorts (combined or per-search)

    _view_btns = {"taxa": taxa_btn, "specimens": specimens_btn,
                  "events": events_btn, "map": map_btn, "dashboard": dashboard_btn}

    def _open_view(v):
        state["view"] = v
        for name, btn in _view_btns.items():
            btn.props(remove="flat") if name == v else btn.props("flat")

    def _set_view(v):
        remember("explore_view", v)      # only what the user picks, not where a link led
        _open_view(v)
        _refresh()

    def _show_observations(on: bool) -> None:
        state["observations"] = on
        observations_sw.value = on

    def _switch_observations(e) -> None:
        if e.value != state["observations"]:        # by the user, not by _show_observations
            state["observations"] = e.value
            if state["before"]:                     # it stays so when the temporary filter goes
                state["before"]["observations"] = e.value
            remember("explore_observations", "on" if e.value else "off")
            _refresh()
    observations_sw.on_value_change(_switch_observations)

    taxa_btn.on_click(lambda: _set_view("taxa"))
    specimens_btn.on_click(lambda: _set_view("specimens"))
    events_btn.on_click(lambda: _set_view("events"))
    map_btn.on_click(lambda: _set_view("map"))
    dashboard_btn.on_click(lambda: _set_view("dashboard"))
    _open_view(remembered("explore_view", _view_btns))

    def _is_filtered() -> bool:
        return bool(_all_facets()) or state["id_scope"] == {"past"}   # nearly every specimen has a verbatim one

    def _specimen_ids() -> list[int] | None:
        if not _is_filtered():
            return None
        return [r.co_id for r in _with(lambda s: ex_svc.query_specimens(
            s, state["groups"], id_scope=state["id_scope"]))]

    def _observation_ids() -> list[int] | None:
        """The field observations of the same filter; None if nothing is filtered."""
        if not _is_filtered():
            return None
        return [r.fo_id for r in _with(lambda s: ex_svc.query_observations(
            s, state["groups"], id_scope=state["id_scope"]))]

    def _filtered_records() -> tuple[list[int], list[int]] | None:
        """(specimens, field observations) as Explore shows them now; None if nothing is filtered."""
        ids = _specimen_ids()
        return None if ids is None else (ids, _observation_ids() if state["observations"] else [])

    def _filter() -> dict | None:
        """The filter itself, for a permit or project that finds its records by it."""
        return copy.deepcopy({"groups": _to_keep(),
                              "id_scope": sorted(state["id_scope"])}) if _is_filtered() else None

    def _to_keep() -> list[dict]:
        """The searches as they can be stored: where they came from is no part of them."""
        return [{**g, "facets": [{k: v for k, v in f.items() if k != "temporary"} for f in g["facets"]]}
                for g in state["groups"] if g["facets"]]

    # ── favorites (saved searches) ────────────────────────────────────────
    # REVIEW 0.2.1: Shows a new name in the open filter. Can it redraw or reset something while the user is
    # typing or choosing?
    def _follow() -> None:
        """What is set was renamed or merged on another page: show the names and records of now."""
        if not state.pop("changed", False):
            return
        for groups in filter(None, (state["groups"], state["before"] and state["before"]["groups"])):
            now, _ = _with(lambda s: fav_svc.resolve_groups(s, groups))
            for g, g_now in zip(groups, now):
                for f, f_now in zip(g["facets"], g_now["facets"]):
                    f.update(label=f_now["label"], tag=f_now["tag"])
        _render_groups()
        _refresh()
    ui.timer(1.0, _follow)

    # REVIEW 0.2.1: The one way of opening filters. Is the state complete afterwards: groups, identifications
    # searched, field occurrences shown, what comes back later?
    def _load_search(groups, id_scope=("current",)):
        """Replace all that is set with ``groups``. What a temporary filter had changed besides is as it was."""
        before, state["before"] = state["before"], None
        if before:
            _show_observations(before["observations"])
        state["id_scope"] = set(id_scope)
        state["groups"] = groups or [{"op": "and", "facets": []}]
        state["dash_dates"] = None
        _render_groups()
        _refresh()

    def _open_groups(groups, view="specimens"):
        """A filter built elsewhere in the app (a list from Batch tools, a link in Overview, Taxonomy or TaxonWorks
        sync) as a temporary one instead of all others, which come back when it is removed. In the view the
        link asks for; it is set without `_set_view`, which would first ask with the old filters."""
        there = any(_is_temporary(f) for f in _all_facets())           # sent once more: what was before the first
        before = state["before"] if there else copy.deepcopy(
            {k: state[k] for k in ("groups", "id_scope", "observations")})
        _open_view(view)
        _show_observations(False)            # what the sender counted: specimens, by the current identification
        state["before"] = before
        state["id_scope"] = {"current"}
        state["groups"] = [{**g, "facets": [{**f, "temporary": True} for f in g["facets"]]} for g in groups] \
            or [{"op": "and", "facets": []}]
        state["dash_dates"] = None
        _render_groups()
        _refresh()

    def _apply_favorite(fav_id):
        res = _with(lambda s: fav_svc.resolve_by_id(s, fav_id))
        if res is None:
            _refresh_favorites()          # vanished under us
            return
        applied = fav_svc.apply_groups(res["groups"])
        _load_search(applied, res["id_scope"])
        if res["stale"]:
            ui.notify(f"{res['stale']} filter(s) in this favorite no longer exist and "
                      "were skipped.", type="warning")

    _refresh_favorites = build_saved_rail(
        fav_rail, Actions(
            entries=lambda: _with(lambda s: fav_svc.list_searches(s)),
            use=_apply_favorite,
            create=lambda name: _write(lambda s: fav_svc.create(s, name, _to_keep(), state["id_scope"])),
            rename=lambda i, name: _write(lambda s: fav_svc.rename(s, i, name)),
            delete=lambda i: _write(lambda s: fav_svc.delete(s, i)),
            set_default=lambda i: _write(lambda s: fav_svc.set_default(s, i)),
            refuse=lambda: None if _all_facets() else "Add at least one filter before saving a favorite."),
        title="Favorites", noun="favorite", save_label="Save current search",
        empty="No favorites yet. Build a search, then “Save current search”.",
        default_hint="Applied when Explore opens")

    _render_groups()   # renders the first (empty) search group + Add-another button
    # Apply the default favorite on open, if one is set (otherwise the empty search).
    _default = _with(lambda s: fav_svc.get_default(s))
    if _default is not None:
        _apply_favorite(_default.id)
    else:
        _refresh()
    _refresh_favorites()
    return {"refresh": _refresh, "open_groups": _open_groups, "specimen_ids": _specimen_ids,
            "observation_ids": _observation_ids, "records": _filtered_records, "filter": _filter}
