"""The area of a permit or project: search a region, draw it, or take it from a file (#188).

However it was made, the field then shows its outline with the specimens as dots. The field
only holds the area; the form saves it. Where boundaries come from: ``services/regions.py``.
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable

from nicegui import ui

from app.services import explore, permit_area, permits, regions
from app.services.permit_area import AreaError, AreaInfo
from app.ui import dialog_keys, record_summary as rs
from app.ui.document_box import drop_zone, row_button
from app.ui.form_section import boxed_button
from app.ui.specimen_map import build_specimen_map, set_area, start_drawing, stop_drawing

_log = logging.getLogger(__name__)

CSS = """<style>
.ar-hits { border: 1px solid var(--tp-base-border); border-radius: 6px; width: 100%;
           background: var(--tp-base-foreground); max-height: 330px; overflow: auto; }
.ar-hit { display: grid; grid-template-columns: 22px minmax(0, 1fr) auto; gap: 0 10px; width: 100%;
          align-items: center; text-align: left; padding: 7px 12px; cursor: pointer; color: inherit;
          background: none; border: 0; border-top: 1px solid var(--tp-base-muted); }
.ar-hit:first-child { border-top: 0; }
.ar-hit:hover, .ar-hit:focus-visible { background: color-mix(in srgb, var(--tp-secondary) 12%, transparent); }
.ar-hit .q-icon { grid-row: span 2; color: var(--tp-secondary); }
.ar-hit small { grid-column: 2; font-size: .8rem; }
.ar-soft { color: var(--tp-base-soft); font-size: .8rem; }
/* The whole button takes a dropped file too. */
.pm-drop.ar-file { border: 0; padding: 0; overflow: hidden; }
</style>"""

_SOFT = "color:var(--tp-base-soft)"
DRAWING = ("Click the corners. A double-click ends it, Backspace takes the last corner back, "
            "Esc stops.")


def _located(session_factory) -> tuple[list[int], list[tuple]]:
    with session_factory() as s:
        facts = [f for f in permits.load_facts(s) if f.lat is not None and f.lon is not None]
    return [f.co_id for f in facts], [(f.lat, f.lon, f.uncertainty_m) for f in facts]


def _specimens(n: int) -> str:
    return f"{n} collection object{'s' * (n != 1)}"


def build_area_field(session_factory, *, value: AreaInfo | None = None,
                     on_change: Callable[[], None] = lambda: None) -> dict:
    """Render into the current context. Returns ``{"value"}``, which gives the area or None,
    and ``{"unpicked"}``, a region that was typed but not chosen."""
    state: dict = {"area": value, "search": 0, "typed": ""}
    ids, places = _located(session_factory)

    def _popup(co_id: int) -> str:
        with session_factory() as s:
            row = next(iter(explore.query_specimens(s, [{"kind": "co_ids", "key": [co_id]}])), None)
        return rs.explore_row_html(row) if row else "This collection object no longer exists."

    def _map(area: AreaInfo | None, height: str, *, wheel: bool, on_drawn=None):
        """Dots of specimens outside the area are grey. Returns (map, how many are inside)."""
        inside = permit_area.count_inside(area.wkt, [p[:2] for p in places]) if area else []
        points = [(i, *p, "excluded" if area and not here else None)
                  for i, p, here in zip(ids, places, inside or [False] * len(ids))]
        box = build_specimen_map(points, _popup, height=height, wheel_zoom=wheel, on_drawn=on_drawn,
                                 area=permit_area.outline(area.wkt) if area else None)
        return box, sum(inside)

    holder = ui.column().classes("w-full gap-2")

    def _set(area: AreaInfo | None) -> None:
        state.update(area=area, search=state["search"] + 1, typed="")
        _show()
        on_change()

    def _show() -> None:
        holder.clear()
        area = state["area"]
        with holder:
            if area is None:
                _choose()
                return
            with ui.row().classes("w-full items-center gap-2 no-wrap"):
                with ui.column().classes("gap-0 min-w-0"):
                    ui.label(area.name).classes("font-medium ellipsis w-full")
                    ui.label(" · ".join(x for x in (area.summary, area.source) if x)) \
                        .classes("text-xs").style(_SOFT)
                ui.space()
                boxed_button("Edit on map", "edit", _open_window)
                row_button("close", "Remove area", lambda: _set(None))
            _, n = _map(area, "260px", wheel=False)
            if places:
                ui.label(f"{_specimens(n)} inside").classes("text-sm").style(_SOFT)

    # ── nothing chosen yet ───────────────────────────────────────────────────

    def _choose() -> None:
        with ui.input(placeholder="Search a region and press Enter, e.g. Göttingen") \
                .props('outlined dense aria-label="Search a region"').classes("w-full") as field:
            with field.add_slot("prepend"):
                ui.icon("search")
            with field.add_slot("append"):
                busy = ui.spinner(size="18px")
        busy.set_visibility(False)
        hits = ui.element("div").classes("ar-hits")
        hits.set_visibility(False)
        with ui.row().classes("items-center gap-2"):
            boxed_button("Draw on map", "edit", _open_window)
            drop_zone("", ",".join(permit_area.SUFFIXES), _file, button=("File", "upload_file")) \
                .tooltip("GeoPackage, Shapefile (.zip), GeoJSON or KML. You can also drop it here.")
            boxed_button("Paste WKT", "code", _paste_wkt)

        async def _search() -> None:
            query = (field.value or "").strip()
            if not query:
                return
            state["search"] += 1
            mine = state["search"]
            busy.set_visibility(True)
            problem, found, here = "", [], []
            try:
                here = await asyncio.to_thread(regions.search_loaded, query)
            except Exception as exc:        # a damaged file must not stop the other search
                _log.exception("The loaded boundaries could not be searched")
                problem = f"The boundaries loaded before could not be read ({exc}). "
            try:
                found = await regions.search(query)
            except regions.LookupFailed as exc:
                problem += f"OpenStreetMap could not be searched: {exc}"
            if state["search"] != mine or holder.is_deleted:
                return                      # another search, or an area was chosen meanwhile
            busy.set_visibility(False)
            _list(query, here + found, problem)

        def _list(query: str, found: list[regions.Region], problem: str) -> None:
            hits.clear()
            hits.set_visibility(True)
            loaded = set(regions.loaded_countries())
            missing = list(dict.fromkeys(r.country_code for r in found
                                         if r.country_code and r.country_code not in loaded))[:3]
            with hits:
                for r in found:
                    under = " · ".join(x for x in (r.kind, r.country, r.area.summary) if x)
                    _hit("park" if "park" in r.kind.lower() or "reserve" in r.kind.lower() else "map",
                         r.name, under, r.source, lambda _e, a=r.area: _set(a))
                if problem or not found:
                    ui.label(problem or f"No region found for “{query}”. Draw it on the map, or use a file.") \
                        .classes("text-sm px-3 py-2")
                for code in missing:
                    _hit("download", f"Also search geoBoundaries for {regions.country_name(code)}",
                         "Regions without the sea, with their year. Loaded once.",
                         "", lambda _e, c=code: _load(query, c))

        def _hit(icon: str, name: str, under: str, right: str, on_click) -> None:
            with ui.element("button").classes("ar-hit").props("type=button").on("click", on_click):
                ui.icon(icon, size="20px")
                ui.label(name)
                ui.label(right).classes("ar-soft")
                with ui.element("small").classes("ar-soft"):
                    ui.label(under)

        async def _load(query: str, code: str) -> None:
            state["search"] += 1
            mine = state["search"]
            hits.clear()
            with hits:
                note = ui.label(f"Loading {regions.country_name(code)}…").classes("text-sm px-3 py-2")
            busy.set_visibility(True)

            def _progress(text: str) -> None:
                if not note.is_deleted:
                    note.set_text(f"Loading {regions.country_name(code)}… {text}")
            failed = ""
            try:
                await regions.load_country(code, _progress)
            except regions.LookupFailed as exc:
                failed = str(exc)
            except Exception as exc:        # e.g. the disk is full
                _log.exception("The boundaries of %s could not be loaded", code)
                failed = str(exc) or type(exc).__name__
            if state["search"] != mine or holder.is_deleted:
                return
            if failed:
                busy.set_visibility(False)
                note.set_text(f"Not loaded: {failed}")
                return
            field.value = query
            await _search()

        field.on("keydown.enter", _search)
        field.on_value_change(lambda e: (state.update(typed=(e.value or "").strip()), on_change()))

    def _file(name: str, data: bytes) -> None:
        try:
            _set(permit_area.from_file(data, name))
        except AreaError as exc:
            ui.notify(str(exc), type="negative", timeout=10000, close_button=True)

    def _paste_wkt() -> None:
        # Beside the field, not in it: that one is emptied when the area arrives.
        with outside, ui.dialog() as dlg, ui.card().style("width:560px; max-width:95vw"):
            ui.label("Paste WKT").classes("section-label")
            ui.label("Longitude and latitude in WGS 84. For another coordinate system write its "
                     "number in front: SRID=25832;POLYGON (…)").classes("text-sm").style(_SOFT)
            text = ui.textarea("WKT").props("outlined dense autofocus").classes("w-full")
            problem = ui.label().classes("text-sm").style("color:var(--tp-danger)")

            def _use() -> None:
                try:
                    _set(permit_area.from_wkt(text.value or ""))
                except AreaError as exc:
                    problem.set_text(str(exc))
                else:
                    dlg.close()

            with ui.row().classes("w-full justify-end gap-2"):
                ui.button("Cancel", on_click=dlg.close).props("flat no-caps")
                ui.button("Use", on_click=_use).props("no-caps").classes(f"btn-save {dialog_keys.ENTER}")
        dlg.on_value_change(lambda e: dlg.delete() if not e.value else None)
        dlg.open()

    # ── drawing ──────────────────────────────────────────────────────────────

    def _open_window() -> None:
        """Polygons are added to the area or cut out of it. The rest of a border that was found
        or loaded stays exact, which moving its thousands of corners by hand could not promise."""
        steps: list[AreaInfo | None] = [state["area"]]
        mode: list[bool | None] = [None]            # None: not drawing; else whether it cuts

        with outside, ui.dialog().props("persistent") as dlg, \
                ui.card().classes("gap-3").style("width:1100px; max-width:96vw"):
            ui.label("Draw the area").classes("section-label")
            with ui.row().classes("w-full items-center gap-2"):
                add = boxed_button("Add a polygon", "add", lambda: _draw(False))
                cut = boxed_button("Cut out", "content_cut", lambda: _draw(True))
                undo = boxed_button("Undo", "undo", lambda: _undo())
                hint = ui.label().classes("text-sm").style(_SOFT)
            box, _ = _map(steps[0], "min(62vh, 620px)", wheel=True, on_drawn=lambda c: _drawn(c))
            with ui.row().classes("w-full items-center gap-2"):
                total = ui.label().classes("text-sm")
                ui.space()
                ui.button("Cancel", on_click=dlg.close).props("flat no-caps").classes(dialog_keys.ESC)
                use = ui.button("Use this area", on_click=lambda: _use()).props("no-caps") \
                    .classes(f"btn-save {dialog_keys.ENTER}")

        def _refresh() -> None:
            area, busy = steps[-1], mode[0] is not None
            for button, on in ((add, not busy), (cut, not busy and area is not None),
                               (undo, not busy and len(steps) > 1),
                               (use, not busy and area is not None)):
                button.set_enabled(on)
            hint.set_text(DRAWING if busy else "")
            inside = sum(permit_area.count_inside(area.wkt, [p[:2] for p in places])) if area else 0
            total.set_text(f"{area.summary} · {_specimens(inside)} inside" if area else "")

        def _draw(cuts: bool) -> None:
            mode[0] = cuts
            start_drawing(box)
            _refresh()

        def _drawn(corners: list | None) -> None:
            cuts, mode[0] = bool(mode[0]), None
            if corners is not None:
                try:
                    steps.append(regions.change(
                        steps[-1], regions.drawn_polygon([(x, y) for x, y in corners]), cut=cuts))
                    _redraw()
                except AreaError as exc:
                    ui.notify(str(exc), type="warning")
            _refresh()

        def _undo() -> None:
            steps.pop()
            _redraw()
            _refresh()

        def _redraw() -> None:
            set_area(box, permit_area.outline(steps[-1].wkt) if steps[-1] else None)

        def _use() -> None:
            if mode[0] is not None or steps[-1] is None:
                return
            area = steps[-1]
            dlg.close()
            if area is not state["area"]:
                _set(area)

        def _closed(e) -> None:
            if not e.value:
                stop_drawing(box)
                dlg.delete()
        dlg.on_value_change(_closed)
        dlg.open()
        if steps[0] is None:
            _draw(False)
        else:
            _refresh()

    outside = ui.element("div").classes("hidden")
    _show()
    return {"value": lambda: state["area"], "unpicked": lambda: state["typed"]}
