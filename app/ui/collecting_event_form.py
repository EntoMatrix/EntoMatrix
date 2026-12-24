"""Collecting Event form — shared widget across Digitize and Records.

Renders the full collecting-event field block (coordinates + map, location with
reverse-geocode + boundary warnings, date, ecology, recordedBy, verbatim) into
the caller's NiceGUI context. The widget owns the fields, the map picker, the
geocoding, the cascade-wipe, and the read-only toggle; the calling tab owns the
chrome around it — the "Collecting Event" card, the three reuse buttons + search, the
reuse / detach banner — and the save (create vs update).

This is the single source for the event form (previously hand-built inline in
main.py and again in records_tab.py). Field order, grouping, and any future
tweaks happen here, once.

Boundary (see build_collecting_event_form):
  params  — session_factory; default_recby_fn (push-pin default); on_field_edit
            (dirty-tracking callback, fired on every user edit, suppressed while
            load()/geocode populate fields).
  handle  — collect_fields(); commit(session) → {recorded_by_id, habitat_id,
            sampling_protocol_id}; load(snapshot);
            load_place(place) → only the Place section;
            reset(); set_readonly(bool); plus recby helpers for the tab.

Reuse note: the coordinate-paste JS interceptor is scoped to a per-instance CSS
class (``_coord-lat-<uid>``) so two instances on one page (Digitize + Records)
do not cross-wire. The map picker already uses a per-instance uid.
"""
from __future__ import annotations

import re

from nicegui import ui

from app.services import geocoding
from app.services.events import PLACE_FIELDS
from app.config import get_config
from app.services.vocabularies import (
    administrative_region_vocab, country_vocab, county_vocab, habitat_vocab,
    island_vocab, sampling_protocol_vocab, state_province_vocab,
)
from app.ui.map_picker import build_map_picker
from app.services.persons import USED_AS_RECORDED_BY
from app.ui.person_field import build_person_field
from app.ui.vocab_field import build_vocab_field
from app.ui.date_input import attach_date_validation


_SECTION_CSS = """<style>
/* ── collecting event form: framed sections ── */
.ce-form { display: grid; gap: 8px; width: 100%; }
.ce-trio { display: grid; gap: 8px; grid-template-columns: repeat(3, minmax(0, 1fr)); }
.ce-section {
    border: 1px solid var(--tp-base-border); border-left: 3px solid var(--tp-secondary);
    border-radius: 8px; background: var(--tp-base-background);
    padding: 6px 12px 12px; min-width: 0;
}
.ce-section .q-field__control, .ce-section .pf-selected-display {
    background: var(--tp-base-foreground);
}
/* Quasar only fades a disabled button, which leaves it blue like the clickable ones. */
.ce-section .q-btn.disabled { color: var(--tp-base-soft) !important; opacity: .55 !important; }
.ce-title {
    font-size: .72rem; font-weight: 700; letter-spacing: .08em; text-transform: uppercase;
    color: var(--tp-secondary);
}
.ce-grid { display: grid; gap: 8px; }
.ce-grid > * { min-width: 0; }
.ce-g1 { grid-template-columns: minmax(0, 1fr); }
.ce-g5 { grid-template-columns: repeat(5, minmax(0, 1fr)); }
.ce-g221 { grid-template-columns: 2fr 2fr 1fr; }
@media (max-width: 900px) {
    .ce-trio { grid-template-columns: minmax(0, 1fr); }
    .ce-g5, .ce-g221 { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
</style>"""


def _section(title: str, icon: str) -> tuple:
    """A framed form section in the current context. Returns (header, body): the header row
    takes the section's own actions (right-aligned), the body its field grids."""
    with ui.element("div").classes("ce-section"):
        with ui.row().classes("w-full items-center gap-2 no-wrap") \
                .style("min-height:30px; margin-bottom:4px"):
            ui.icon(icon, size="18px").style("color:var(--tp-secondary)")
            ui.label(title).classes("ce-title")
            ui.space()
            header = ui.row().classes("items-center gap-1 no-wrap")
        body = ui.element("div").classes("ce-grid ce-g1")
    return header, body


def _text(label: str, **kwargs):
    """A plain text field in the form's one look (outlined, like the dropdown fields)."""
    return ui.input(label, **kwargs).props("outlined dense")


# Why a read-only event card is read-only. Callers override it with the specific reason
# (Records: "shared by N specimens — press Edit all N"); this is the Digitize default.
_DEFAULT_RO_REASON = ("Read-only — this event is reused. Detach a copy to edit it here, "
                      "or edit the original in the Records tab.")
def _set_tooltip(el, text: str) -> None:
    """Replace an element's tooltip text.

    `Element.tooltip()` APPENDS a Tooltip child — calling it again stacks a second one and the
    first still wins, so a lock/unlock cycle would leave the original text showing (and grow the
    DOM). Reuse the existing Tooltip if there is one.
    """
    from nicegui.elements.tooltip import Tooltip

    for slot in el.slots.values():
        for child in slot.children:
            if isinstance(child, Tooltip):
                child.set_text(text)
                return
    el.tooltip(text)


_CONF_TOOLTIP = ("Withhold this event's specimens from public export — a confidential event "
                 "drops all its specimens from the DwC export (TaxonWorks). Local-only flag.")


_LOOKUP_TOOLTIP = ("Fill country, stateProvince, admin. region, county, municipality and "
                   "island from the centre point")


class _VocabInput:
    """Adapts a ``build_vocab_field`` handle to the ``ui.input`` interface this form uses.

    The geography levels are FK-backed controlled vocabularies and must behave like one
    (existing entries, "✚ add" for a new name, keyboard nav, live options) — but the form
    reads and writes them as ``.value`` in a dozen places, and the field registry drives
    collect / load / reset / readonly generically. This keeps that contract.

    ``.code`` exposes the ISO code of the *picked row*: two rows can share a name (Limburg
    BE-VLI / NL-LI), so the name alone does not identify the pick.
    """

    __slots__ = ("_h",)

    def __init__(self, handle: dict):
        self._h = handle

    @property
    def value(self) -> str:
        return self._h["get_value"]() or ""

    @value.setter
    def value(self, val) -> None:
        self._h["set_value"]((str(val) if val is not None else "") or None)

    @property
    def code(self) -> str | None:
        return self._h["get_code"]()

    def set_value(self, name: str | None, code: str | None = None) -> None:
        self._h["set_value"](name or None, code)

    def tooltip(self, text: str):
        """Forward to the underlying input. _set_readonly() puts the read-only REASON on every
        locked control, and this adapter is not a NiceGUI element — without this it raised
        AttributeError and aborted _set_readonly, leaving the whole form editable."""
        el = self._h.get("element")
        if el is not None:
            _set_tooltip(el, text)
        return self

    def props(self, add: str | None = None, *, remove: str | None = None):
        """Only 'readonly' is ever toggled on these fields by _set_readonly()."""
        if add and "readonly" in add:
            self._h["set_readonly"](True)
        if remove and "readonly" in remove:
            self._h["set_readonly"](False)
        return self


def build_collecting_event_form(
    session_factory,
    *,
    default_recby_fn=None,
    on_field_edit=None,
    footer_slot=None,
) -> dict:
    """Render the collecting-event field block into the current context.

    Returns a handle dict:
      card_fields_present : (no card — caller wraps); see module docstring.
      collect_fields()    : {snake_case field: value} for the save path.
      commit(session)     : resolve the FK-backed fields → a dict of ids
                            {recorded_by_id, habitat_id, sampling_protocol_id}
                            (each may be None); spread into create/update.
      load(snapshot)      : populate every field from a dict (suppresses on_field_edit).
      reset()             : blank every field.
      set_readonly(bool)  : lock/unlock all fields + map (reused-event / view-only).
      recby_refresh()     : refresh the recordedBy options from the DB.
      recby_get()         : current recordedBy value.
    """
    # "filled" counts load / load_place / reset: a location lookup still running then belongs
    # to what was there before, and its answer must not land in the new data.
    _st = {"populating": False, "editable": True, "ro_reason": "", "looking_up": False,
           "filled": 0}

    def _fire_edit():
        if not _st["populating"] and on_field_edit:
            on_field_edit()

    # ── cascade-wipe: clearing a coarser admin level blanks the finer ones ──
    def _wipe_from(level: str) -> None:
        # region_in (admin. region) sits between state and county, so a country/state
        # change blanks it too (resolved at runtime — region_in is defined below).
        if level == "country":
            state_in.value = region_in.value = county_in.value = muni_in.value = locality_in.value = ""
            for _b in (_state_warn, _county_warn, _muni_warn):
                _b.classes(add="hidden")
        elif level == "state":
            region_in.value = county_in.value = muni_in.value = locality_in.value = ""
            for _b in (_county_warn, _muni_warn):
                _b.classes(add="hidden")
        elif level == "county":
            muni_in.value = locality_in.value = ""
            for _b in (_muni_warn,):
                _b.classes(add="hidden")
        elif level == "muni":
            locality_in.value = ""

    def _on_country_change(_=None):
        if not _st["populating"]:
            _wipe_from("country")
        _fire_edit()

    def _on_state_change(_=None):
        # The picked row's ISO code lives on the field itself: choosing "Bavaria (DE-BY)"
        # from the dropdown carries DE-BY, while a free-typed name carries none. Nothing
        # to clear here.
        if not _st["populating"]:
            _wipe_from("state")
        _fire_edit()

    def _on_county_change(_=None):
        if not _st["populating"]:
            _wipe_from("county")
        _fire_edit()

    def _on_muni_change(_=None):
        if not _st["populating"]:
            _wipe_from("muni")
        _fire_edit()

    def _geocode_input(label, on_change=None, placeholder="", vocab=None):
        """Input + hidden inline warning menu + ok icon + pending spinner.

        Returns (input, btn, tip, items_col, ok_icon, spinner). The spinner marks *this*
        field as awaiting its own source, so a slow lookup shows where it is still working
        instead of the whole form sitting inert.

        With *vocab*, the field is the controlled-vocabulary dropdown (the same UX as the
        person field) rather than a bare text input — these levels are FK-backed vocabs and
        should look like it. The warning menu / ✓ / spinner stay as siblings in the row.
        """
        with ui.row().classes("col-span-1 items-center gap-0 w-full"):
            if vocab is not None:
                inp = _VocabInput(build_vocab_field(
                    session_factory, vocab, label,
                    on_change=on_change, classes="flex-1 min-w-0"))
            else:
                inp = _text(label, on_change=on_change,
                               placeholder=placeholder).classes("flex-1 min-w-0")
            with (
                ui.button(icon="warning_amber")
                .props("flat dense round size=xs color=orange")
                .classes("hidden")
            ) as btn:
                tip = ui.tooltip("")
                with ui.menu():
                    ui.label("Centre-point value — click to choose:") \
                        .classes("text-xs text-grey-7 q-px-sm q-pt-xs")
                    ui.separator()
                    items_col = ui.column().classes("q-pa-xs")
            ok_icon = (
                ui.icon("check_circle", size="xs")
                .props("color=positive")
                .classes("hidden")
            )
            spinner = ui.spinner(size="xs").props("color=primary").classes("hidden")
        return inp, btn, tip, items_col, ok_icon, spinner

    def _spin(spinners, on: bool) -> None:
        for sp in spinners:
            sp.classes(remove="hidden") if on else sp.classes(add="hidden")

    def _on_lat_change(e):
        # Fallback when the JS paste interceptor isn't installed yet.
        val = str(e.value) if e.value is not None else ""
        nums = re.findall(r"[-+]?\d+(?:\.\d+)?", val.strip())
        if len(nums) >= 2:
            try:
                la, lo = float(nums[0]), float(nums[1])
            except ValueError:
                la = lo = None
            if la is not None and -90 <= la <= 90 and -180 <= lo <= 180:
                lat_in.value = nums[0]
                lon_in.value = nums[1]
        _fire_edit()

    # ── Sections ────────────────────────────────────────────────────────────
    # Place on top, then Date | Ecology | Recorded by side by side. "Reuse locality" fills
    # exactly the Place section (events.PLACE_FIELDS), so what belongs to it is a rule.
    ui.add_head_html(_SECTION_CSS)
    with ui.element("div").classes("ce-form"):
        place_header, place_body = _section("Place", "place")
        with ui.element("div").classes("ce-trio"):
            _, date_body = _section("Date", "event")
            _, ecology_body = _section("Ecology", "eco")
            _, recorded_body = _section("Recorded by", "person")

    # ── Place: coordinates first ────────────────────────────────────────────
    with place_body, ui.element("div").classes("ce-grid ce-g5"):
        lat_in      = _text("latitude",      on_change=_on_lat_change)
        lon_in      = _text("longitude",     on_change=_fire_edit)
        uncert_in   = _text("uncertainty m", on_change=_fire_edit)
        elev_min_in = _text("elev min m",    on_change=_fire_edit).classes("col-span-1")
        elev_max_in = _text("elev max m",    on_change=_fire_edit).classes("col-span-1")

    # Per-instance JS hook classes so two instances on one page don't collide.
    _coord_sink = ui.element('span').style('display:none')
    _uid = f"ce{_coord_sink.id}"
    lat_in.classes(f"col-span-1 _coord-lat-{_uid}")
    lon_in.classes(f"col-span-1 _coord-lon-{_uid}")
    uncert_in.classes("col-span-1")

    def _on_coord_paste_event(e):
        try:
            d = e.args  # {lat, lon}
            lat_in.value = str(d["lat"])
            lon_in.value = str(d["lon"])
            _fire_edit()
        except (KeyError, TypeError):
            pass

    _coord_sink.on('coord-paste', _on_coord_paste_event)
    _csink_id = _coord_sink.id
    _clid = list(_coord_sink._event_listeners.keys())[-1]

    async def _inject_coord_paste_js():
        # Fire-and-forget: the script self-installs (retries via setTimeout) and
        # emits paste events back — we don't need its return value, so a slow client
        # ack must not raise (e.g. during a busy initial page build). Give it headroom
        # and swallow only the ack timeout; the JS is delivered regardless.
        try:
            await ui.run_javascript(f"""
        (function install() {{
            var latEl = document.querySelector('._coord-lat-{_uid} input');
            var lonEl = document.querySelector('._coord-lon-{_uid} input');
            if (!latEl) {{ setTimeout(install, 300); return; }}
            latEl.addEventListener('paste', function(ev) {{
                var text = (ev.clipboardData || window.clipboardData).getData('text');
                var nums = text.match(/[-+]?\\d+(?:\\.\\d+)?/g);
                if (!nums || nums.length < 2) return;
                var lat = parseFloat(nums[0]), lon = parseFloat(nums[1]);
                if (lat < -90 || lat > 90 || lon < -180 || lon > 180) return;
                ev.preventDefault();
                var nset = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
                nset.call(latEl, String(lat));
                if (lonEl) nset.call(lonEl, String(lon));
                window.socket.emit('event', {{
                    id: {_csink_id},
                    client_id: window.clientId,
                    listener_id: '{_clid}',
                    args: [JSON.stringify({{lat: String(lat), lon: String(lon)}})]
                }});
            }});
        }})();
        """, timeout=5.0)
        except TimeoutError:
            pass   # JS still ran on the client; only the round-trip ack was slow

    ui.timer(0.3, _inject_coord_paste_js, once=True)

    async def _reverse_geocode(lat: float, lon: float) -> dict | None:
        """Fill the administrative fields and island for the centre point (services/geocoding).

        Locality is the user's own field and is never touched. Returns the looked-up fields
        ({} when no area contains the point), or None when the lookup failed (reported here).
        """
        def _write(f: dict) -> None:
            _st["populating"] = True
            # The ISO codes ride along with the names: the geocoder identified *these* rows
            # (Bavaria = DE-BY), so the save must not resolve to a same-named uncoded row.
            country_in.set_value(f.get("country"), f.get("country_code"))
            state_in.set_value(f.get("state"), f.get("state_code"))
            region_in.value = f.get("region", "")
            county_in.value = f.get("county", "")
            muni_in.value = f.get("municipality", "")
            island_in.value = f.get("island", "")
            _st["populating"] = False
            _fire_edit()

        # Blank first, so the previous point's values can neither sit there during the lookup
        # nor survive one that fails or finds nothing (CLAUDE.md §2).
        _write({})
        _spin(_geocode_spinners, True)
        asked = (_st["filled"], lat_in.value, lon_in.value)

        def _outdated() -> bool:
            return asked != (_st["filled"], lat_in.value, lon_in.value)

        try:
            fields = await geocoding.lookup(lat, lon)
        except geocoding.LookupFailed as ex:
            if _outdated():
                return None
            ui.notify("The location could not be looked up, the fields are left empty. "
                      f"OpenStreetMap's Nominatim service: {ex}",
                      type="negative", multi_line=True, timeout=12000,
                      classes="text-left", close_button="OK")
            return None
        finally:
            _spin(_geocode_spinners, False)
        if _outdated():
            ui.notify("The coordinates changed during the lookup, so its result was not "
                      "used.", type="info")
            return None
        _write(fields or {})
        return fields or {}

    def _on_map_change(lat: float, lon: float, unc):
        lat_in.value    = str(round(lat, 7))
        lon_in.value    = str(round(lon, 7))
        uncert_in.value = str(int(round(unc))) if unc else ""
        _fire_edit()

    _map = build_map_picker(_on_map_change, default_layer=get_config().map_default_layer)

    with place_header:
        def _open_map():
            ro = not _st["editable"]
            try:
                lat = float(lat_in.value)
                lon = float(lon_in.value)
            except (TypeError, ValueError):
                _map["open"]()
                _map["set_readonly"](ro)
                return
            unc = None
            try:
                unc = float(uncert_in.value) if uncert_in.value else None
            except ValueError:
                pass
            _map["fly_to"](lat, lon, unc)
            _map["set_readonly"](ro)

        (
            ui.button("Map", icon="map", on_click=_open_map)
            .props("flat dense size=sm")
            .tooltip("Open map to pick coordinates")
        )

        def _clear_place():
            """Empty the whole Place section (and only it), with the marker."""
            _map["clear"]()
            _load_place(dict.fromkeys(PLACE_FIELDS))
            for _icon in (*_geocode_ok_icons, _state_warn, _county_warn, _muni_warn):
                _icon.classes(add="hidden")
            _fire_edit()

        _clear_coords_btn = (
            ui.button("Clear", icon="clear", on_click=_clear_place)
            .props("flat dense size=sm")
            .tooltip("Empty all fields of this section and remove the marker")
        )

        def _coords_problem() -> str:
            """Why the coordinates cannot be looked up; "" when they can."""
            lat, lon = (str(w.value or "").strip() for w in (lat_in, lon_in))
            missing = [n for n, v in (("latitude", lat), ("longitude", lon)) if not v]
            if missing:
                return f"No {' and '.join(missing)} set. Enter coordinates or pick them on the map."
            for name, v, limit in (("latitude", lat, 90), ("longitude", lon, 180)):
                try:
                    ok = -limit <= float(v) <= limit
                except ValueError:
                    ok = False
                if not ok:
                    return (f"The {name} “{v}” is not valid. Use decimal degrees with a "
                            f"point, from -{limit} to {limit}.")
            return ""

        def _refresh_lookup_btn(_=None) -> None:
            """Single owner of the button's state: clickable only with usable coordinates on
            an editable form, and its tooltip says what is wrong otherwise."""
            problem = "" if _st["editable"] else _st["ro_reason"]
            problem = problem or _coords_problem()
            _lookup_btn.set_enabled(not problem and not _st["looking_up"])
            _set_tooltip(_lookup_btn, problem or _LOOKUP_TOOLTIP)

        async def _fill_from_coords():
            if _coords_problem():
                return                          # changed between the click and its arrival
            lat, lon = float(lat_in.value), float(lon_in.value)
            unc: float | None = None
            try:
                unc = float(uncert_in.value) if uncert_in.value else None
            except ValueError:
                pass
            # Usually about 3 s (three requests, one per second), longer with a retry.
            # `loading` on a flat button is easy to miss; the label change + disabled state +
            # the per-field spinners are not.
            _st["looking_up"] = True
            _refresh_lookup_btn()
            _lookup_btn.props("loading=true")
            _lookup_btn.set_text("Detecting…")
            _lookup_status.set_text("Looking up this point…")
            _lookup_status.classes(remove="hidden")
            for _ok in _geocode_ok_icons:
                _ok.classes(add="hidden", remove="lookup-ok-fade")
            try:
                res = await _reverse_geocode(lat, lon)
            finally:
                _st["looking_up"] = False
                _lookup_btn.props(remove="loading")
                _refresh_lookup_btn()
                _lookup_btn.set_text("Detect location")
                _lookup_status.classes(add="hidden")
            if res is None:
                return
            if not res:
                ui.notify("No administrative area contains this point (open sea?).",
                          type="warning")
                return
            # Name every gap rather than let one pass unseen (region and island are common).
            _open = [label for key, label in (
                ("country", "country"), ("state", "stateProvince"), ("region", "admin. region"),
                ("county", "county"), ("municipality", "municipality"), ("island", "island"))
                if not res[key]]
            ui.notify("Location fields filled from coordinates."
                      + (f" Not supplied: {', '.join(_open)}." if _open else ""), type="positive")
            # NO boundary-crossing check (#110 reverted, 2026-07-12). Both implementations were
            # unacceptable and a third design is needed:
            #   * Photon perimeter samples answered a DIFFERENT question (proximity, not
            #     containment) and reported a different admin tier, so every Greek lookup raised
            #     a false crossing — and clicking the warning OVERWROTE a correct stateProvince.
            #   * Overpass containment answered correctly but moved the check onto the same
            #     2-slot budget as the hierarchy query: measured 0.9–12 s and wildly variable,
            #     against Photon's steady 3.2 s, making every lookup slow and unpredictable.
            # Until there is a design that is both correct and affordable, the app raises NO
            # crossing warning at all. That is the honest state: no warning is better than a
            # wrong one that rewrites a good value.
            for _ok in _geocode_ok_icons:
                _ok.classes(remove="hidden", add="lookup-ok-fade")
            ui.timer(1.4, lambda: [
                _ok.classes(add="hidden", remove="lookup-ok-fade") for _ok in _geocode_ok_icons
            ], once=True)

        _lookup_btn = (
            ui.button("Detect location", icon="auto_fix_high", on_click=_fill_from_coords)
            .props("flat dense size=sm")
        )
        for _w in (lat_in, lon_in):
            _w.on_value_change(_refresh_lookup_btn)
        _refresh_lookup_btn()
        _lookup_status = (
            ui.label("").classes("hidden text-xs text-grey-6 italic")
        )

    # ── Place: administrative levels, then the locality ─────────────────────
    # The five administrative levels are FK-backed controlled vocabularies (migration 0041),
    # so they get the vocab dropdown; municipality / locality / verbatimLocality are
    # deliberately free text and stay plain inputs. There is no countryCode field: the
    # code belongs to the country vocab row (pill in its dropdown) and is derived at
    # export/label time — a second editable copy drifted (migration 0057).
    with place_body, ui.element("div").classes("ce-grid ce-g5"):
        country_in, _cntry_warn, _cntry_tip, _cntry_items, _cntry_ok, _cntry_sp = _geocode_input(
            "country", on_change=_on_country_change, vocab=country_vocab)
        state_in, _state_warn, _state_tip, _state_items, _state_ok, _state_sp = _geocode_input(
            "stateProvince", on_change=_on_state_change, vocab=state_province_vocab)
        # administrative region (Regierungsbezirk tier) — a controlled vocab too, but no DwC
        # term. Filled from the enclosing admin_level-5 boundary when Nominatim names one and that
        # L5 is not itself the ISO state. Resolved name→id in the events service.
        with ui.row().classes("col-span-1 items-center gap-0 w-full"):
            region_in = _VocabInput(build_vocab_field(
                session_factory, administrative_region_vocab, "admin. region",
                on_change=_fire_edit, classes="flex-1 min-w-0"))
            _region_sp = ui.spinner(size="xs").props("color=primary").classes("hidden")
        county_in, _county_warn, _county_tip, _county_items, _county_ok, _county_sp = _geocode_input(
            "county", on_change=_on_county_change, vocab=county_vocab)
        muni_in, _muni_warn, _muni_tip, _muni_items, _muni_ok, _muni_sp = _geocode_input(
            "municipality", on_change=_on_muni_change)
    _geocode_ok_icons = [_cntry_ok, _state_ok, _county_ok, _muni_ok]

    with place_body, ui.element("div").classes("ce-grid ce-g221"):
        locality_in = _text("locality", on_change=_fire_edit)
        verblocal_in = _text("verbatimLocality", on_change=_fire_edit)
        with ui.row().classes("items-center gap-0 w-full"):
            island_in = _VocabInput(build_vocab_field(
                session_factory, island_vocab, "island",
                on_change=_fire_edit, classes="flex-1 min-w-0"))
            _island_sp = ui.spinner(size="xs").props("color=primary").classes("hidden")

    _geocode_spinners = [_cntry_sp, _state_sp, _region_sp, _county_sp, _muni_sp, _island_sp]

    # ── Date ────────────────────────────────────────────────────────────────
    with date_body:
        edate_in = _text("eventDate", placeholder="YYYY-MM-DD or YYYY-MM-DD/YYYY-MM-DD",
                            on_change=_fire_edit)
        attach_date_validation(edate_in, allow_interval=True)
        verbdate_in = _text("verbatimEventDate", on_change=_fire_edit)

    # ── Ecology ─────────────────────────────────────────────────────────────
    with ecology_body:
        # habitat + samplingProtocol are controlled vocabularies (same dropdown as
        # the person/preparation fields). They are NOT in _event_widgets — their
        # values are FK ids resolved at commit (like recordedBy), not text.
        habitat_field  = build_vocab_field(
            session_factory, habitat_vocab, "habitat",
            on_change=_fire_edit, classes="w-full")
        protocol_field = build_vocab_field(
            session_factory, sampling_protocol_vocab, "samplingProtocol",
            on_change=_fire_edit, classes="w-full")

    # ── Recorded by ─────────────────────────────────────────────────────────
    with recorded_body:
        with ui.row().classes("w-full items-center gap-1"):
            recby_state = build_person_field(
                session_factory, "recordedBy", used_in=USED_AS_RECORDED_BY,
                default_fn=default_recby_fn,
                on_change=_fire_edit,
            )
        fieldnum_in = _text("fieldNumber", on_change=_fire_edit)

    # Footer: verbatimLabel, the Confidential flag and the caller's widgets (event media
    # button, right) share one line to save vertical space. A confidential
    # event withholds all its specimens from the DwC export. Local-only flag.
    with ui.row().classes("w-full items-center gap-3 no-wrap mt-2"):
        verblabel_in = _text("verbatimLabel", on_change=_fire_edit).classes("grow")
        conf_chk = (
            ui.checkbox("Confidential")
            .props("dense")
            .tooltip("Withhold this event's specimens from public export — a "
                     "confidential event drops all its specimens from the DwC "
                     "export (TaxonWorks). Local-only flag.")
        )
        conf_chk.on_value_change(lambda e: _fire_edit())
        # The footer holds the event's media button (and whatever else a caller adds). Keep the
        # container: attaching media to a reused/shared event IS an edit of that event — it
        # shows up on every specimen using it — so read-only must reach these buttons too. The
        # form owns read-only; a caller must not have to remember to lock its own footer.
        _footer_box = None
        if footer_slot is not None:
            _footer_box = ui.row().classes("items-center gap-1")
            with _footer_box:
                footer_slot()

    # ── field registry: single source for collect / load / reset / readonly ──
    _event_widgets = {
        "country":                          country_in,
        "state_province":                   state_in,
        "administrative_region":            region_in,
        "county":                           county_in,
        "municipality":                     muni_in,
        "island":                           island_in,
        "locality":                         locality_in,
        "verbatim_locality":                verblocal_in,
        "event_date":                       edate_in,
        "verbatim_event_date":              verbdate_in,
        "decimal_latitude":                 lat_in,
        "decimal_longitude":                lon_in,
        "coordinate_uncertainty_in_meters": uncert_in,
        "minimum_elevation_in_meters":      elev_min_in,
        "maximum_elevation_in_meters":      elev_max_in,
        "field_number":                     fieldnum_in,
        "verbatim_label":                   verblabel_in,
    }

    def _collect_fields() -> dict:
        # Text fields only; the FK-backed vocabs (habitat / samplingProtocol) and
        # recordedBy are resolved to ids by commit() — kept out of here so that
        # validation (which calls collect_fields) has no get_or_create side effect.
        out = {name: w.value for name, w in _event_widgets.items()}
        out["confidential"] = 1 if conf_chk.value else 0
        # Not event columns: consumed by events._resolve_geo_fields, which resolves the
        # vocab row by (name, iso_code). Empty when the level was typed by hand, picked
        # from an uncoded row, or the geocoder found no ISO tag.
        out["country_iso"] = country_in.code or ""
        out["state_province_iso"] = state_in.code or ""
        return out

    def _commit(s) -> dict:
        """Resolve the FK-backed fields and return the id triplet to store on the
        event: recordedBy + habitat + samplingProtocol (creating vocab rows as
        needed). Spread into the create/update call alongside collect_fields()."""
        return {
            "recorded_by_id":       recby_state["commit"](s),
            "habitat_id":           habitat_field["commit"](s),
            "sampling_protocol_id": protocol_field["commit"](s),
        }

    def _has_content() -> bool:
        """True if any event field or a FK-backed vocab / recordedBy holds a value."""
        if any(str(w.value or "").strip() for w in _event_widgets.values()):
            return True
        if conf_chk.value:
            return True
        return bool(
            recby_state["get_value"]()
            or habitat_field["get_value"]()
            or protocol_field["get_value"]()
        )

    def _reset() -> None:
        _st["filled"] += 1
        for w in _event_widgets.values():
            w.value = ""
        conf_chk.value = False
        recby_state["set_value"](None)
        habitat_field["set_value"](None)
        protocol_field["set_value"](None)

    def _load(snapshot: dict) -> None:
        """Populate every field from a snapshot dict (suppresses on_field_edit)."""
        def _s(v):
            return "" if v is None else str(v)
        _st["filled"] += 1
        _st["populating"] = True
        for name, w in _event_widgets.items():
            w.value = _s(snapshot.get(name))
        # Re-apply the two coded levels *with* their codes. Without this a name shared by
        # two rows (Limburg BE-VLI / NL-LI) is ambiguous, the field adopts no code, and
        # re-saving would silently re-point the event at the uncoded row.
        country_in.set_value(_s(snapshot.get("country")) or None,
                             snapshot.get("country_iso"))
        state_in.set_value(_s(snapshot.get("state_province")) or None,
                           snapshot.get("state_province_iso"))
        conf_chk.value = bool(snapshot.get("confidential"))
        recby_state["set_value"](snapshot.get("recorded_by") or None)
        habitat_field["set_value"](snapshot.get("habitat") or None)
        protocol_field["set_value"](snapshot.get("sampling_protocol") or None)
        _st["populating"] = False

    def _load_place(place: dict, *, confidential: bool = False) -> None:
        """Replace the Place section with another event's place (events.place_snapshot) and
        leave every other field as it is. `confidential` can only SET the flag: the place of
        a confidential event must not reach the export through a new, unmarked event."""
        _st["filled"] += 1
        _st["populating"] = True
        for name in PLACE_FIELDS:
            if name in _event_widgets:
                v = place[name]
                _event_widgets[name].value = "" if v is None else str(v)
        # With their codes, for the reason given in _load.
        country_in.set_value(place["country"], place["country_iso"])
        state_in.set_value(place["state_province"], place["state_province_iso"])
        if confidential:
            conf_chk.value = True
        _st["populating"] = False

    _footer_tips: dict[int, str] = {}   # footer button → its own tooltip, restored on unlock

    def _first_tooltip(el) -> str:
        from nicegui.elements.tooltip import Tooltip

        for slot in el.slots.values():
            for child in slot.children:
                if isinstance(child, Tooltip):
                    return child.text
        return ""

    def _buttons_in(el):
        """Every ui.button under `el` (the footer slot's content is built by the caller)."""
        from nicegui.elements.button import Button

        if isinstance(el, Button):
            yield el
        for slot in el.slots.values():
            for child in slot.children:
                yield from _buttons_in(child)

    def _set_readonly(readonly: bool, reason: str = "") -> None:
        """Lock/unlock the whole event card. `reason` is shown on every locked control.

        A disabled control with no explanation is a mystery — the share banner is above the
        fold and the Digitize card's hint is elsewhere, so the reason is put where the user's
        cursor already is.
        """
        editable = not readonly
        _st["editable"] = editable
        _st["ro_reason"] = reason or _DEFAULT_RO_REASON
        for w in _event_widgets.values():
            w.props(remove="readonly") if editable else w.props("readonly")
            # Not every registry entry is a NiceGUI element (_VocabInput is an adapter), so the
            # tooltip is optional — never let it abort the lock.
            tip = getattr(w, "tooltip", None)
            if tip is not None:
                tip("" if editable else _st["ro_reason"])   # _VocabInput forwards; see below
        conf_chk.set_enabled(editable)
        _set_tooltip(conf_chk, _CONF_TOOLTIP if editable else _st["ro_reason"])
        recby_state["set_readonly"](readonly)
        habitat_field["set_readonly"](readonly)
        protocol_field["set_readonly"](readonly)
        # Media (and anything else in the footer): attaching to a reused/shared event edits
        # that event for every specimen on it, so it is locked with the rest.
        if _footer_box is not None:
            for btn in _buttons_in(_footer_box):
                btn.set_enabled(editable)
                _set_tooltip(btn, _footer_tips.setdefault(id(btn), _first_tooltip(btn))
                             if editable else _st["ro_reason"])
        _refresh_lookup_btn()
        _clear_coords_btn.set_enabled(editable)
        _map["set_readonly"](readonly)

    return {
        "collect_fields": _collect_fields,
        "has_content":    _has_content,
        "commit":         _commit,
        "load":           _load,
        "load_place":     _load_place,
        "reset":          _reset,
        "set_readonly":   _set_readonly,
        "recby_refresh":  recby_state["refresh"],
        "recby_get":      recby_state["get_value"],
        # Name getters for the FK-backed vocab fields — used by value-based
        # unsaved-changes detection (#47) to snapshot current values without a
        # session (no get_or_create side effect).
        "habitat_get":    habitat_field["get_value"],
        "protocol_get":   protocol_field["get_value"],
    }
