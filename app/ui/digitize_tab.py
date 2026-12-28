"""Digitize tab (Specimen Digitization): the specimen / identifications / collecting
event / biological associations cards, the Standard / Visiting / Mounting modes, the
two layouts (normal, single-card stepper), the single Save, and the value-based
unsaved-changes poll.

Moved verbatim out of main.py. `mode_state` and `bio_codes` are the SAME objects
main.py's header (mode switch) and Settings (association filter) mutate in place — do
not copy them. Returns a handle: ``reset_layout()`` applies a layout change from
Settings live.
"""
from __future__ import annotations


from app.ui import step_keys
from app.ui import dialog_keys
from nicegui import ui
import app.services.person_defaults as pd_svc
import app.services as svc
import app.services.identifiers as id_svc
import app.services.repositories as repo_svc
import app.services.persons as persons_svc
from app.config import get_config
import app.services.events as ev_svc
import app.services.explore as explore
import app.services.field_occurrence as fo_svc
from app.services.label_text import format_event_preview_html
from app.ui.added_rows import added_list, added_row, added_text, taxon_html
from app.ui.card_heading import card_heading
from app.ui.live_select import set_options_if_changed
from app.ui.association_entry import build_association_entry
from app.ui.identification_list import build_identification_list
from app.ui.mounting_session import build_mounting_session_section
from app.ui.recent_events import build_recent_events_card
from app.ui.inaturalist_import import build_inaturalist_import
from app.ui.observation_form import build_observation_form
from app.ui.specimen_form import build_specimen_form
from app.ui.collecting_event_form import build_collecting_event_form
from app.ui.event_reuse import build_event_share_banner
import app.ui.record_summary as _record_summary
from app.ui.media_panel import build_media_button
from app.ui.external_id_panel import build_external_id_button
from app.ui.life_stage_panel import build_life_stage_button
from app.ui.annotation_panel import (build_annotation_button,
                                     confirm_staged_on_existing_event)
from app.ui.event_completeness import confirm_incomplete_event
from app.ui.check_panel import build_check_panel, check_strip
from app.ui.permit_findings import PermitFindings
from app.ui.ready_button import field_outlines, focus_field, ready_note, summary
import app.services.media as media_svc
import app.services.external_ids as extid_svc
import app.services.annotations as ann_svc
from app.services.biological import check_staged_relationships
from app.services.validation import validate_event_fields, missing_event_fields


# mode → (button, icon, tooltip, search-field label)
_REUSE_MODES = {
    "reuse": ("Reuse existing event", "link",
              "Link this collection object to an existing event", "Search events to reuse…"),
    "copy": ("Detach and copy", "fork_right",
             "Copy everything from an event into a new, editable one",
             "Search events to copy…"),
    "locality": ("Reuse locality", "place",
                 "Copy only the place (coordinates, administrative fields, island, locality)",
                 "Search localities…"),
}
# validation.missing_event_fields label → the fields it stands for: (key, label on the page)
_RECOMMENDED_FIELDS = {
    "Coordinates": (("decimal_latitude", "latitude"), ("decimal_longitude", "longitude")),
    "Country": (("country", "country"),),
    "State/province": (("state_province", "stateProvince"),),
    "Municipality": (("municipality", "municipality"),),
    "Date": (("event_date", "eventDate"),),
    "Recorded by": ((None, "recordedBy"),),
}
_RECOMMENDED_IDENT = {"Identified by": "identifiedBy", "Date identified": "dateIdentified"}
_REUSE_CSS = """<style>
/* empty, it would still take the card's gap */
.ev-banner:empty { display: none; }
.ev-chip {
    display: inline-flex; align-items: center; gap: 5px; border: 0; border-radius: 999px;
    padding: 3px 6px 3px 8px; font-size: 12px; font-weight: 500; line-height: 18px;
    white-space: nowrap; cursor: pointer;
    background: color-mix(in srgb, var(--tp-secondary) 14%, transparent);
    color: var(--tp-secondary);
}
.ev-chip .q-icon { font-size: 14px; }
.ev-chip:hover { background: color-mix(in srgb, var(--tp-secondary) 26%, transparent); }
.ev-chip:focus-visible { outline: 2px solid var(--tp-secondary); outline-offset: 2px; }
.ev-chip--link { background: var(--tp-mode-standard); color: var(--tp-on-fill); }
.ev-chip--link:hover {
    background: color-mix(in srgb, var(--tp-mode-standard) 85%, #000);
}
.ev-summary { font-size: 13px; color: var(--tp-base-soft); }
</style>"""

# origin → (chip text, icon); icons as on the button that leads there
_ORIGIN_CHIPS = {
    "link": ("Linked to #{}", "link"),
    "copy": ("Copied from #{}", "fork_right"),
    "locality": ("Locality from #{}", "place"),
}


def build_digitize_tab(session_factory, *, refreshers, mode_state, mark_form_clean, bio_codes,
                       on_open_event):
    # Same names the code below used while it lived inline in main.py.
    _sf = session_factory
    _refreshers = refreshers
    _mode_state = mode_state
    _mark_form_clean = mark_form_clean

    def _with_session(fn):
        with _sf() as s:
            return fn(s)

    def _default_recby() -> str | None:
        with _sf() as s:
            return pd_svc.get_defaults(s)[1]

    # ── per-connection state ─────────────────────────────────────
    state = {"event_id": None, "populating": False}
    bio_state: dict = {
        "associations": [],  # list of {rel_id, rel_name, taxon_id, taxon_label}
    }

    def _event_opts() -> dict:
        return _with_session(
            lambda s: {o.id: o.summary
                       for o in svc.search_collecting_events(s, "")}
        )

    def _locality_opts() -> dict:
        return _with_session(
            lambda s: {o.event_id: o.summary for o in ev_svc.locality_options(s)})

    # Recent specimens are shown as a compact, fully-visible list (the old
    # 10-column table truncated everything) — last 8, rendered through the SAME
    # shared record-summary row every other browse surface uses (Records picker,
    # Explore): catalog + name (qualifier + italics by rank) on top,
    # place/host/date/leg/det beneath, plus the export badges. Confirmation of what
    # was just saved, not a data grid (browsing/search lives in Records/Explore).
    _RECENT_LIMIT = 8

    def _recent_html() -> str:
        if _mode_state["value"] == "observation":
            seen = _with_session(lambda s: explore.query_observations(s, limit=_RECENT_LIMIT))
            return f'<div class="rc-list">{"".join(map(_record_summary.explore_row_html, seen))}</div>' \
                if seen else '<div class="rc-empty">No field occurrences yet.</div>'
        rows = _with_session(lambda s: svc.recent_specimens(s, limit=_RECENT_LIMIT))
        if not rows:
            return '<div class="rc-empty">No collection objects yet.</div>'
        cards = [
            _record_summary.specimen_html(
                catalog=id_svc.format_catalog_display(
                    r.collection_code, r.catalog_number),
                name=r.scientific_name or "",
                rank=r.taxon_rank,
                authorship=r.authorship,
                qualifier=r.identification_qualifier,
                hosts=r.hosts,
                sex=r.sex,
                count=r.individual_count,
                locality=r.place,
                event_date=r.event_date,
                recorded_by=r.recorded_by,
                identified_by=r.identified_by,
                date_identified=r.date_identified,
                confidential=r.confidential,
                event_confidential=r.event_confidential,
                confidential_taxon=r.confidential_taxon,
                recorded_by_state=r.recorded_by_state,
                determination_reasons=r.determination_reasons,
            )
            for r in rows
        ]
        return f'<div class="rc-list">{"".join(cards)}</div>'

    # Form column + check panel side by side, centred as a pair. `tp-dig-root` is what
    # main.py's CSS keys on to let sticky positioning work in this tab panel.
    dig_root = ui.row().classes(
        "tp-dig-root w-full justify-center items-start flex-nowrap gap-4")
    # max-w is set by _apply_digitize_layout (max-w-7xl normal / max-w-5xl mounting /
    # max-w-4xl single-card); never hard-coded here.
    with dig_root:
        dig_container = ui.column().classes("flex-1 min-w-0 px-4 pt-2 pb-16 gap-4")
    with dig_container:

        # ── STEP HEADER (single-card mode only) ──────────────────
        # Clickable step chips; built + highlighted by the layout logic
        # block below. Hidden entirely in normal multi-card layout.
        step_header_row = ui.row().classes(
            "tp-stepper-bar w-full items-center gap-1 mb-1"
        )
        step_header_row.set_visibility(False)

        # ── SPECIMEN + IDENTIFICATION (paired in normal mode) ─────
        # Normal mode lays these two short cards side-by-side (flex-wrap
        # → stack when narrow); single-card mode shows only the current
        # step's card, so the row simply holds one full-width card.
        # Staged specimen-media controllers (one per specimen card; the bytes
        # are stored now and committed to the new specimen on Save). Each card
        # has its own button in its header; a mode switch wipes both.
        spec_media = {}
        spec_media_v = {}
        spec_extid = {}
        spec_extid_v = {}
        spec_ls = {}
        spec_ls_v = {}
        spec_ann = {}
        spec_ann_v = {}
        # Persistent backing lists for the staged footer controllers. The footer is
        # rebuilt whenever the form re-renders (layout toggle, field edits); without a
        # persistent store each rebuild would bind a FRESH empty list and silently drop
        # already-staged files — bytes on disk, no DB row (the media-loss bug). Passing
        # these as staged_store makes staged items survive re-renders; a deliberate wipe
        # still clears them via each handle's clear() (see the mode-switch wipe).
        _sm_items, _sm_items_v = [], []          # specimen media (standard / visiting)
        _se_items, _se_items_v = [], []          # specimen ext-ids
        _sl_items, _sl_items_v = [], []          # specimen life-stage
        _sa_items, _sa_items_v = [], []          # specimen annotations

        def _mk_spec_footer(media_holder, extid_holder, ls_holder, ann_holder,
                            media_store, extid_store, ls_store, ann_store):
            # Staged controllers, rendered bottom-right of the specimen card.
            ls_holder.update(build_life_stage_button(
                _sf, staged=True, staged_store=ls_store))
            ann_holder.update(build_annotation_button(
                _sf, target="specimen", staged=True, staged_store=ann_store,
                tooltip="Collection object annotations (added on Save)"))
            extid_holder.update(build_external_id_button(
                _sf, target_kind="collection_object", staged=True,
                staged_store=extid_store,
                tooltip="Collection object resource identifiers (attached on Save)"))
            media_holder.update(build_media_button(
                _sf, target_kind="collection_object", staged=True,
                staged_store=media_store,
                tooltip="Collection object media (attached on Save)"))

        with ui.row().classes("w-full flex-wrap gap-4 items-start") as spec_row:
            # Shared specimen-field block (see app/ui/specimen_form.py).
            # Widgets are unpacked into locals so the save/validate/wipe
            # paths below reference them unchanged.
            spec = build_specimen_form(
                _sf, identifier_policy="standard",
                footer_slot=lambda: _mk_spec_footer(
                    spec_media, spec_extid, spec_ls, spec_ann,
                    _sm_items, _se_items, _sl_items, _sa_items))
            specimen_card = spec["card"]
            specimen_card.classes(remove="w-full", add="flex-1 min-w-[360px]")
            # Visiting-collection variant: free-text identity, pure data
            # capture (no reserved code, no print queue). Hidden until the
            # mode toggle selects it; occupies the same slot as the standard
            # card (only one of the two is ever visible).
            spec_visiting = build_specimen_form(
                _sf, identifier_policy="visiting",
                footer_slot=lambda: _mk_spec_footer(
                    spec_media_v, spec_extid_v, spec_ls_v, spec_ann_v,
                    _sm_items_v, _se_items_v, _sl_items_v, _sa_items_v))
            spec_visiting["card"].set_visibility(False)
            spec_visiting["card"].classes(remove="w-full",
                                          add="flex-1 min-w-[360px]")
            # A field observation: seen, not collected. It takes the place of the specimen and
            # shares the identifications and the event.
            obs_media, obs_extid, _om_items, _oe_items = {}, {}, [], []

            def _obs_footer():
                target = dict(target_kind="field_occurrence", staged=True)
                obs_extid.update(build_external_id_button(
                    _sf, staged_store=_oe_items, **target,
                    tooltip="Links of the field occurrence, e.g. iNaturalist (attached on Save)"))
                obs_media.update(build_media_button(
                    _sf, staged_store=_om_items, **target,
                    tooltip="Media of the field occurrence (attached on Save)"))

            obs_import: dict = {}

            def _obs_import() -> dict:
                obs_import.update(build_inaturalist_import(_sf, parts=lambda: {
                    "dets": det_state, "event": ce, "event_id": state["event_id"], "links": obs_extid,
                    "start_over": _start_over}))
                return obs_import

            def _start_over() -> None:
                _clear_staged()
                _clear_after_save()

            obs = build_observation_form(footer_slot=_obs_footer, import_slot=_obs_import) | {
                # What only a specimen has: nothing locked, nothing counted.
                "policy": "observation", "sync_lock": lambda: None, "shake_lock": lambda: None,
                "unlock": lambda: None, "locked": lambda: [], "counting": lambda: None}
            obs["card"].set_visibility(False)
            obs["card"].classes(remove="w-full", add="flex-1 min-w-[360px]")
            # The save/validate/clear paths read from whichever form is active.
            _active_spec = [spec]

            # ── IDENTIFICATION ────────────────────────────────────
            with ui.card().classes("shadow-sm flex-1 min-w-[360px]") \
                    as identification_card:
                with ui.row().classes("items-center gap-2 mb-1 w-full"):
                    card_heading("Identifications")
                    ui.space()
                    ui.button("Clear", icon="clear",
                              on_click=lambda: (det_state["clear"](), obs_import["settle"]())) \
                        .props("flat dense no-caps size=sm") \
                        .tooltip("Clear unsaved identifications")
                ui.separator()
                det_state = build_identification_list(_sf)

        def _staged() -> list[dict]:
            """What waits behind the icons of the active card: links, media and so on."""
            return ([obs_extid, obs_media] if _active_spec[0] is obs
                    else [spec_media_v, spec_extid_v, spec_ls_v, spec_ann_v] if _active_spec[0] is spec_visiting
                    else [spec_media, spec_extid, spec_ls, spec_ann])

        def _clear_staged() -> None:
            """Part of emptying the whole form."""
            obs_import["forget"]()
            for x in (spec_media, spec_media_v, spec_extid, spec_extid_v, spec_ls, spec_ls_v,
                      spec_ann, spec_ann_v, obs_extid, obs_media, event_media, event_ann):
                x["clear"]()

        # ── COLLECTING EVENT ─────────────────────────────────────
        with ui.card().classes("w-full shadow-sm") as event_card:
            with ui.row().classes("items-center gap-3 mb-1 w-full"):
                card_heading("Collecting Event")
                event_chip = ui.row().classes("items-center")
                ui.space()
                ui.button("Clear", icon="clear",
                          on_click=lambda: (_clear_event_card(), obs_import["settle"]())) \
                    .props("flat dense no-caps size=sm") \
                    .tooltip("Clear the event selection and fields")
            event_summary = ui.html("").classes("ev-summary")
            event_summary.set_visibility(False)

            # Where the event data came from. A new event is the normal case and shows
            # nothing; otherwise a chip names the source event and opens it in Records.
            # "place" is the reused locality as filled in: once it differs, the chip goes.
            _origin: dict = {"place": None}

            def _place_now() -> dict:
                fields = ce["collect_fields"]()
                return {k: fields.get(k) for k in ev_svc.PLACE_FIELDS}

            def _set_origin(kind, eid=None, summary: str = "") -> None:
                _origin["place"] = _place_now() if kind == "locality" else None
                event_chip.clear()
                event_summary.set_content(summary)
                event_summary.set_visibility(bool(summary))
                if kind is None:
                    return
                text, icon = _ORIGIN_CHIPS[kind]
                with event_chip, ui.element("button").props("type=button") \
                        .classes(f"ev-chip ev-chip--{kind}") as chip:
                    ui.icon(icon)
                    ui.label(text.format(eid))
                    ui.icon("chevron_right")
                    ui.tooltip(f"View event #{eid} in Records")
                chip.on("click", lambda: _view_origin(eid))

            def _view_origin(eid: int) -> None:
                if _with_session(lambda s: svc.get_event(s, eid)) is None:
                    ui.notify("That event no longer exists.", type="warning")
                    return
                on_open_event(eid)

            ui.separator()

            # Three ways to start from an existing record; each opens the one search field
            # below in its own mode (label, options, what a pick does). No search field is
            # shown until a button is clicked.
            ui.add_head_html(_REUSE_CSS)
            _search: dict = {"mode": None, "quiet": False}
            _search_btns: dict = {}
            with ui.row().classes("items-center gap-2 w-full"):
                for _m, (_text, _icon, _tip, _) in _REUSE_MODES.items():
                    _search_btns[_m] = (
                        ui.button(_text, icon=_icon, on_click=lambda m=_m: _toggle_search(m))
                        .props("flat no-caps dense").classes("boxed-btn").tooltip(_tip))
            event_sel = (
                ui.select(options={}, with_input=True, clearable=True, label=" ")
                .props("outlined dense hide-bottom-space")
                .classes("w-full")
            )
            event_sel.set_visibility(False)

            def _set_search(value=None) -> None:
                """Offer the current mode's options and show `value`, without that counting
                as a pick."""
                _search["quiet"] = True
                try:
                    opts = _locality_opts() if _search["mode"] == "locality" else _event_opts()
                    set_options_if_changed(event_sel, opts)
                    event_sel.value = value if value in opts else None
                finally:
                    _search["quiet"] = False

            def _sync_linked() -> None:
                """Keep a linked event as it is in the database. It is shown read-only here
                but can be edited elsewhere (its chip opens it in Records); stale fields
                would be copied by "Detach & copy to edit"."""
                linked = state["event_id"]
                if linked is None:
                    return
                current = _with_session(lambda s: _read_event(s, linked))
                if current is None:
                    _close_search()
                    _select_event(None)         # deleted or merged away elsewhere
                    _set_origin(None)
                    ui.notify("The reused event no longer exists. Its data stay in the form "
                              "as a new event.", type="warning", multi_line=True)
                elif current != state["event_loaded"]:
                    _select_event(linked)

            def _refresh_search() -> None:
                _sync_linked()
                if _search["mode"] is not None:
                    _set_search(event_sel.value)

            def _show_search_mode(mode) -> None:
                _search["mode"] = mode
                for m, btn in _search_btns.items():
                    btn.classes(add="active") if m == mode else btn.classes(remove="active")
                event_sel.set_visibility(mode is not None)

            def _close_search() -> None:
                """Hide the search. Never touches the linked event or the fields."""
                _set_search(None)
                _show_search_mode(None)

            def _toggle_search(mode: str) -> None:
                if _search["mode"] == mode:
                    _close_search()
                    return
                _show_search_mode(mode)
                event_sel.set_label(_REUSE_MODES[mode][3])
                _set_search(state["event_id"] if mode == "reuse" else None)
                # Cursor and list as soon as the box is on the page. A fixed delay here lost
                # the first letters typed.
                ui.run_javascript(f"""(function go(n) {{
                    const q = getElement({event_sel.id})?.$refs?.qRef;
                    if (!q || !q.$el.offsetParent) {{
                        if (n) requestAnimationFrame(() => go(n - 1));
                        return;
                    }}
                    // Not q.focus() / q.showPopup(): while anything fades in or out (the button's
                    // own tooltip), Quasar 2 puts those off. The list then stayed shut, and the
                    // cursor was taken out of the field the user had gone on to.
                    const box = q.$el.querySelector('input');
                    box.focus(); q.filter(box.value);
                }})(60)""")

            def _on_search_pick(eid) -> None:
                if _search["quiet"]:
                    return
                if _search["mode"] == "reuse":
                    _select_event(eid)          # None (the ✕) unlinks
                    return
                if eid is None:
                    return
                if _search["mode"] == "copy":
                    _select_event(eid)
                    if state["event_id"] == eid:
                        _detach_to_edit()
                        return
                elif _reuse_locality(eid):
                    _close_search()
                    return
                ui.notify("That event no longer exists.", type="warning")
                _refresh_search()

            ui.timer(2.0, _refresh_search)

            # Reuse banner (orange "shared by N" + Detach-&-copy); populated
            # when an existing event is reused, cleared otherwise.
            event_banner = ui.column().classes("w-full ev-banner")

            def _on_event_field_edit(_=None):
                if not state["populating"] and state["event_id"] is not None:
                    source, state["event_id"] = state["event_id"], None
                    _set_origin("copy", source)
                elif _origin["place"] is not None and _place_now() != _origin["place"]:
                    _set_origin(None)       # no longer that event's locality

            # Event media (staged; committed to the event on Save). Built
            # into the form's footer so it shares the Confidential line.
            event_media: dict = {}
            event_ann: dict = {}
            _ea_items: list = []
            _em_items: list = []   # persistent staged store (survives form re-renders)

            def _event_footer():
                event_media.update(build_media_button(
                    _sf, target_kind="collecting_event", staged=True,
                    staged_store=_em_items,
                    tooltip="Event media (attached on Save)"))
                event_ann.update(build_annotation_button(
                    _sf, target="event", staged=True, staged_store=_ea_items,
                    tooltip="Event annotations (added on Save — also to a reused event)"))

            ce = build_collecting_event_form(
                _sf,
                default_recby_fn=_default_recby,
                on_field_edit=_on_event_field_edit,
                footer_slot=_event_footer,
            )

            def _refresh_person_opts():
                ce["recby_refresh"]()
                det_state["refresh_person_opts"]()

            _refreshers["person_opts"] = _refresh_person_opts

            def _read_event(s, eid: int):
                """(form snapshot, summary line, (specimens, sightings)), or None if it is gone."""
                ev = svc.get_event(s, eid)
                if ev is None:
                    return None
                snapshot = ev_svc.event_form_snapshot(s, eid)
                preview = format_event_preview_html(ev)
                n_shared = (ev_svc.count_co_at_event(s, eid), ev_svc.count_sightings_at_event(s, eid))
                return snapshot, preview, n_shared

            def _select_event(eid):
                if eid is None:
                    # Unlinked: its data stay in the form, as a copy.
                    if state["event_id"] is not None:
                        _set_origin("copy", state["event_id"])
                    state["event_id"] = None
                    ce["set_readonly"](False)
                    _hide_reuse_banner()
                    return
                loaded = _with_session(lambda s: _read_event(s, eid))
                if loaded is None:
                    return
                snapshot, ev_preview, ev_n = loaded
                state["event_loaded"] = loaded      # what the form shows; see _sync_linked
                # Unlock first: a locked dropdown refuses to be emptied, so switching from one
                # reused event to another would keep the first one's collector / habitat
                # wherever the second has none.
                ce["set_readonly"](False)
                ce["load"](snapshot)
                state["event_id"] = eid
                _set_origin("link", eid, ev_preview)
                ce["set_readonly"](True)
                _show_reuse_banner(eid, ev_n)

            event_sel.on_value_change(lambda e: _on_search_pick(e.value))

            def _reuse_locality(eid: int) -> bool:
                """Fill only the Place section from event `eid`; what is entered stays a new
                event. A linked event is let go together with its data: its date and
                collector were never entered for this one."""
                def _read(s):
                    place = ev_svc.place_snapshot(s, eid)
                    return place and (place, ev_svc.place_is_confidential(s, eid))

                found = _with_session(_read)
                if found is None:
                    return False
                snap, conf = found
                if state["event_id"] is not None:
                    state["event_id"] = None
                    ce["set_readonly"](False)
                    _hide_reuse_banner()
                    ce["reset"]()
                ce["load_place"](snap, confidential=conf)
                _set_origin("locality", eid)
                if conf:
                    ui.notify("This locality belongs to a confidential event, so this event "
                              "was marked Confidential too.", type="warning",
                              multi_line=True, timeout=8000)
                return True

            def _use_event(eid: int) -> None:
                """Reuse an existing event (check-panel suggestion, Mounting's recent events)."""
                _close_search()
                _select_event(eid)
                if state["event_id"] != eid:
                    # Deleted or merged away since it was suggested: say so, and drop
                    # the cached suggestion rather than leave a dead "Use" button.
                    ui.notify("That event no longer exists.", type="warning")
                    _refresh_checks()

        # ── BIOLOGICAL ASSOCIATIONS ───────────────────────────────
        with ui.card().classes("w-full shadow-sm") as bio_card:
            with ui.row().classes("items-center gap-2 mb-1 w-full"):
                card_heading("Biological Associations")
                ui.space()
                ui.button("Clear", icon="clear",
                          on_click=lambda: _clear_bio_card()) \
                    .props("flat dense no-caps size=sm") \
                    .tooltip("Clear staged associations")
            ui.separator()

            entry = build_association_entry(
                _sf, codes=bio_codes, on_add=lambda: _add_assoc())
            rel_field, bio_obj_state = entry["relationship"], entry["taxon"]
            bio_qual = entry["qualifier"]

            def _add_assoc() -> bool:
                """Stage the association being entered. True iff it was staged."""
                rel_name = rel_field["get_value"]()
                rel_id   = entry["rel_id"]()
                taxon_id = bio_obj_state["taxon_id"]
                if not rel_id:
                    ui.notify("Select a relationship first.", type="warning")
                    return False
                if not taxon_id:
                    ui.notify("Select an associated taxon first.", type="warning")
                    return False
                if taxon_id == -1:
                    ui.notify("Taxon is still being imported — please wait a moment.", type="warning")
                    return False
                bio_state["associations"].append({
                    "rel_id":      rel_id,
                    "rel_name":    rel_name,
                    "taxon_id":    taxon_id,
                    "qualifier":   bio_qual["get_value"](),
                    "taxon_label": bio_obj_state["label"],
                    # Per-association staged media + external links; persist
                    # across list re-renders (passed as staged_store) and are
                    # committed to the new association id on Save.
                    "media_items": [],
                    "extid_items": [],
                })
                bio_obj_state["clear"]()
                rel_field["set_value"](None)
                bio_qual["set_value"](None)
                _refresh_assoc_list()
                return True

            def _assoc_blocker() -> dict | None:
                """What keeps the association being entered from being added: a part of it
                is missing. None when the row is empty or complete."""
                rel, taxon = rel_field["get_value"](), bio_obj_state["taxon_id"]
                if taxon == -1:
                    what, text = "Associated taxon", "The associated taxon is still importing"
                elif rel and not taxon:
                    what, text = "Associated taxon", "Associated taxon is missing"
                elif not rel and bio_obj_state["unpicked"]() and not taxon:
                    what, text = "Associated taxon", "Associated taxon is not chosen from the list"
                elif not rel and (taxon or bio_qual["get_value"]()):
                    what, text = "Relationship", "Relationship is missing"
                else:
                    return None
                return {"step": 3, "group": "Biological Associations", "key": "assoc-half",
                        "what": what, "text": text, "error": f"{text}: complete the "
                        "biological association or clear it.", "clear": entry["clear"],
                        "field": "Relationship" if what == "Relationship" else "Type plant"}

            assoc_list_col = added_list()

            def _refresh_assoc_list():
                assoc_list_col.clear()
                assoc_list_col.set_visibility(bool(bio_state["associations"]))
                with assoc_list_col:
                    for i, a in enumerate(bio_state["associations"]):
                        with added_row("association"):
                            ui.icon("eco", size="20px")
                            added_text(taxon_html(_sf, a["taxon_id"], a.get("qualifier"),
                                                  a["taxon_label"]), lead=a["rel_name"])
                            # Per-association staged external link + media
                            # (committed on Save).
                            a.setdefault("media_items", [])
                            a.setdefault("extid_items", [])
                            a.setdefault("annotation_items", [])
                            build_annotation_button(
                                _sf, target="association", staged=True,
                                staged_store=a["annotation_items"],
                                tooltip="Association annotations (on Save; stay local)")
                            build_external_id_button(
                                _sf, target_kind="field_occurrence",
                                staged=True, staged_store=a["extid_items"],
                                tooltip="Field occurrence resource identifier "
                                        "(iNaturalist URL, on Save)")
                            build_media_button(
                                _sf, target_kind="biological_association",
                                staged=True, staged_store=a["media_items"],
                                tooltip="Association media (attached on Save)")
                            (
                                ui.button("", icon="close")
                                .props('flat dense round size=sm aria-label="Remove association"')
                                .on_click(lambda _, idx=i: _remove_assoc(idx))
                            )

            def _remove_assoc(idx: int):
                bio_state["associations"].pop(idx)
                _refresh_assoc_list()

            _refresh_assoc_list()

        # ── MOUNTING SESSION SECTION ─────────────────────────────
        # Built here so it appears below Collecting Event + Bio
        # Associations (the sections shared by both modes).
        # Hidden by default; mode toggle controls visibility.
        with ui.column().classes("tp-dig-part w-full gap-4") as ms_section:
            ms_state = build_mounting_session_section(
                _sf,
                collect_event_fields=lambda: ce["collect_fields"](),
                commit_event=lambda s: ce["commit"](s),
                commit_event_extras=lambda s, ev_id: (event_ann["commit"](s, ev_id),
                                                      event_media["commit"](s, ev_id)),
                bio_state=bio_state,
                on_saved=lambda: _ms_on_saved(),
                event_id_getter=lambda: state["event_id"],
                recorded_by_getter=lambda: ce["recby_get"](),
                confirm_pending=lambda: _add_entered_for_mounting(),
                confirm_event_annotations=lambda ev_id: confirm_staged_on_existing_event(
                    _sf, event_ann, ev_id, media=event_media),
                event_has_content=lambda: ce["has_content"](),
                on_event_saved=lambda eid: _ms_on_event_saved(eid),
            )
            # Recent events, expandable to their specimens; "Use" links one into
            # the event form (e.g. one saved earlier with "Save event only").
            recent_events = build_recent_events_card(
                _sf, on_use_event=lambda eid: _use_event(eid))
            _refreshers["recent_events"] = recent_events["refresh"]
        ms_section.set_visibility(False)

        # ── SAVE BAR ─────────────────────────────────────────────
        with ui.row().classes("tp-dig-actions w-full items-center gap-4 px-1") as std_save_row:
            locked_btn = ui.button(icon="lock", on_click=lambda: _show_locked()) \
                .props("flat no-caps dense").classes("boxed-btn") \
                .tooltip("This stays for the next collection objects. Click to go to the lock.")
            locked_btn.set_visibility(False)
            # The number is on the first step, Save on the last: show what will be saved.
            count_chip = ui.button(on_click=lambda: _show_locked()).props("flat no-caps dense") \
                .classes("count-chip") \
                .tooltip("The catalog number that will be saved; it goes up by one after every "
                         "save. Compare it with the label. Click to go to it.")
            count_chip.set_visibility(False)
            save_strip = check_strip(own_line=True)
            ui.space()
            status_lbl = ui.label("").classes("text-sm italic").style("color:var(--tp-base-soft)")
            with ui.row().classes("items-center gap-3 no-wrap ml-auto min-w-0"):  # wraps as one
                show_save_state = ready_note(lambda: _clear_half_entries(None))
                save_btn = ui.button("Save collection object", icon="save").classes("btn-save shrink-0")

        # ── STEP NAV (single-card mode, non-final steps) ─────────
        # Back / Next between cards; shown only in single-card mode and
        # only before the last step (the last step shows the save bar
        # above, whose Save performs the single real commit). Buttons are
        # wired in the layout-logic block below.
        with ui.row().classes("tp-dig-actions tp-sticky-bar w-full items-center gap-3 px-1 no-wrap") \
                as step_nav_row:
            back_btn = ui.button("Back", icon="chevron_left").props("flat")
            nav_strip = check_strip()
            ui.space()
            show_next_state = ready_note(lambda: _clear_half_entries(_step_idx[0]))
            next_btn = ui.button("Next") \
                .props("icon-right=chevron_right").classes("btn-save shrink-0")
        step_nav_row.set_visibility(False)

        # ── RECENT SPECIMENS ──────────────────────────────────────
        with ui.card().classes("w-full shadow-sm"):
            with ui.row().classes("items-center gap-2 mb-1"):
                recent_title = ui.label("Recent collection objects").classes("section-label")
                ui.space()
                ui.button("", icon="refresh", on_click=lambda: _refresh_table()) \
                    .props("flat dense round").tooltip("Refresh")
            recent_box = ui.html(_recent_html()).classes("w-full")

        # ── save / clear logic ────────────────────────────────────

        # The collecting-event fields, registry, collect/clear, and the
        # editable/read-only toggle now live in build_collecting_event_form
        # (ce handle: collect_fields / reset / set_readonly). The tab keeps
        # the event-reuse chrome below.

        # ── Event reuse: read-only fields + Detach-&-copy ──────────────
        # A reused (existing) event is shown read-only; editing a shared
        # event is only possible in Records. "Detach & copy to edit" turns
        # the fields editable as a NEW event for this specimen (clears the
        # link, so save creates a fresh event — the copy).
        def _hide_reuse_banner():
            event_banner.clear()

        def _detach_to_edit():
            # In the card's context: a reload replaces the banner holding the clicked button,
            # and nothing can be sent to the browser from a deleted button's context.
            with event_card:
                _sync_linked()          # copy the event as it is now, not as it was when linked
                _close_search()
                source = state["event_id"]
                if source is None:
                    return              # deleted meanwhile: already let go, with a notice
                state["event_id"] = None
                ce["set_readonly"](False)
                _hide_reuse_banner()
                _set_origin("copy", source)

        def _show_reuse_banner(eid: int, shared_by: tuple[int, int]):
            event_banner.clear()
            shared = f" — shared by {ev_svc.users_text(*shared_by)}" if sum(shared_by) > 1 else ""
            msg = (f"Reusing event #{eid}{shared}. Fields are read-only; detach a "
                   f"copy to edit here, or edit the original in the Records tab.")
            with event_banner:
                build_event_share_banner(
                    message=msg,
                    actions=[{
                        "label": "Detach & copy to edit",
                        "icon": "fork_right",
                        "on_click": _detach_to_edit,
                        "primary": True,
                    }],
                )

        def _collect_specimen_fields(session) -> dict:
            # session: needed to resolve the preparations controlled-vocab
            # name → preparation_id (get_or_create), like the person fields.
            active = _active_spec[0]
            ident = active["get_identifier_fields"]()
            return {
                "catalog_number":    ident["catalog_number"],
                # Membership is the repository FK (#75): the default collection
                # (standard) or the one picked from the vocabulary (visiting).
                "repository_id":     active["commit_repository"](session),
                "individual_count":  int(active["count_in"].value or 1),
                "preparation_id":    active["prep_field"]["commit"](session),
                "life_stage":        active["stage_sel"].value,
                "disposition_id":    active["disp_field"]["commit"](session),
                "basis_of_record":   active["basis_sel"].value,
                "occurrence_remarks":active["rem_in"].value,
                "other_catalog_numbers": active["othercat_in"].value,
                "confidential":      1 if active["conf_chk"].value else 0,
            }

        def _blockers() -> list[dict]:
            """What keeps the specimen from being saved (standard and visiting), in the
            order of the steps. The ONE list behind the colour of Next and Save, their text,
            the check panel and Save's own refusal, so they cannot disagree.

            ``step``: the card; ``what`` / ``text``: for the page; ``error``: Save's message;
            ``field``: where the cursor goes; ``clear``: empties a half-filled entry."""
            out: list[dict] = []

            def add(step, key, what, text, error, field=None, clear=None):
                out.append({"step": step, "group": _step_label(step), "key": key, "what": what,
                            "text": text, "error": error, "field": field, "clear": clear})

            active = _active_spec[0]
            if active is obs:
                for b in obs["blockers"]():
                    add(0, "obs-" + b["what"], b["what"], b["text"], b["text"] + ".", b["field"])
            elif active["policy"] == "visiting":
                # Only the collection is required. A foreign collection's
                # specimen may have no catalog number at all (migration 0072).
                if not (active["repo_field"]["get_value"]() or "").strip():
                    add(0, "spec-collection", "Collection", "Collection is missing",
                        "Choose the collection this collection object belongs to.", "Collection")
                taken = active["taken_number"]()
                if taken:
                    add(0, "spec-number-taken", "another catalog number",
                        taken, f"{taken}. Enter another number.",
                        "catalogNumber")
            # standard: membership derives from the default collection's code
            # (#83); institutionCode is optional metadata on the repo.
            elif not (ident := active["get_identifier_fields"]())["collection_code"]:
                add(0, "spec-default-collection", "Default collection",
                    "No default collection is set (Settings)",
                    "No default collection set. Open Settings to choose one.")
            elif not ident["catalog_number"]:
                add(0, "spec-identifier", "Identifier code", "Identifier code is missing",
                    "Select an identifier code first.", "identifier")
            if active is not obs and (why := active["other_numbers"]["problem"]()):
                add(0, "spec-other-number", "otherCatalogNumbers", why, f"{why}.", "Namespace")
            half = det_state["half_entered"]()
            if det_state["importing"]():
                add(1, "det-importing", "Taxon name", "The taxon is still importing",
                    "The taxon is still importing. Wait a moment.")
            elif half and det_state["get_dets"]():
                add(1, "det-half", "Taxon name", "Taxon name is missing",
                    "Choose a taxon for the identification you started, or clear it.",
                    "Enter genus", det_state["clear_entry"])
            elif not det_state["has_pending"]() and not det_state["get_dets"]():
                add(1, "det-missing", "Taxon name", "Taxon name is missing",
                    "Choose a taxon for the identification.", "Enter genus",
                    det_state["clear_entry"] if half else None)
            if det_state["editing"]():
                add(1, "det-editing", "Open edit", "An identification is still being edited",
                    "You are still editing an identification. Press Save there, or close it "
                    "with the pencil to drop the changes.")
            bad_event = validate_event_fields(ce["collect_fields"]())
            if bad_event:
                add(2, "ev-invalid", "Correct event data", bad_event, bad_event)
            assoc = None if active is obs else _assoc_blocker()
            return out + ([assoc] if assoc else [])

        def _recommended() -> list[str]:
            """Event fields worth filling in; Save asks about them but never refuses."""
            return missing_event_fields(ce["collect_fields"](),
                                        recorded_by=bool(ce["recby_get"]()))

        def _clear_half_entries(step: int | None) -> None:
            """Empty the half-filled entries of one step (None: of all)."""
            for b in _blockers():
                if b["clear"] and step in (None, b["step"]):
                    b["clear"]()
            _sync_ready()

        def _clear_after_save():
            _active_spec[0]["reset"]()
            # Clear bio associations
            bio_state["associations"].clear()
            bio_obj_state["clear"]()
            rel_field["set_value"](None)
            bio_qual["set_value"](None)
            _refresh_assoc_list()
            _clear_event_card()
            det_state["clear"]()

        def _show_locked() -> None:
            _go_to_step(0)
            ui.run_javascript(f"""setTimeout(() => getElement({_active_spec[0]["card"].id})
                ?.$el.scrollIntoView({{block: 'nearest'}}), 50)""")
            _active_spec[0]["shake_lock"]()

        # Per-card "Clear" handlers (header buttons). Each resets only its
        # own card's uncommitted fields — used to discard a typo or a
        # wrong pick without touching the other cards or saving.
        def _clear_event_card():
            _close_search()
            state["event_id"] = None
            _set_origin(None)
            ce["set_readonly"](False)
            _hide_reuse_banner()
            ce["reset"]()

        def _clear_bio_card():
            bio_state["associations"].clear()
            bio_obj_state["clear"]()
            rel_field["set_value"](None)
            bio_qual["set_value"](None)
            _refresh_assoc_list()

        def _has_any_content() -> bool:
            """Aggregate: does the Digitize form hold unsaved data in any
                    card? Drives the mode-switch confirm. Checks the active mode's
                    specimen surface (standard/visiting card or the mounting table)
                    plus the shared identification, event and bio cards."""
            mode = _mode_state["value"]
            if mode == "mounting":
                spec_dirty = ms_state["has_content"]()
            else:
                spec_dirty = _active_spec[0]["has_content"]()
            return (
                spec_dirty
                or det_state["has_content"]()
                or ce["has_content"]()
                or state.get("event_id") is not None
                or bool(bio_state["associations"])
                or bool(rel_field["get_value"]())
                or bool(bio_qual["get_value"]())
                or bool(bio_obj_state["taxon_id"])
                or any(x["has_content"]() for x in _staged())
                or event_media["has_content"]()
                or event_ann["has_content"]()
                or any(a.get("media_items") or a.get("extid_items")
                       or a.get("annotation_items")
                       for a in bio_state["associations"])
            )

        def _add_entered() -> bool:
            """Add the complete entries still in their forms, so Save never drops one.
            False if one could not be added (it has said why)."""
            if _mode_state["value"] != "mounting" and not det_state[
                    "add_pending" if det_state["has_pending"]() else "edits_done"]():
                return False
            return not rel_field["get_value"]() or _add_assoc()

        async def _add_entered_for_mounting() -> bool:
            blocker = _assoc_blocker()
            if blocker:
                ui.notify(blocker["error"], type="negative")
                focus_field(blocker["field"])
                return False
            return _add_entered()

        async def _on_save():
            _active_spec[0]["sync_lock"]()
            blockers = _blockers()
            if blockers:
                ui.notify(blockers[0]["error"], type="negative")
                _go_to_step(blockers[0]["step"])
                if blockers[0]["field"]:
                    focus_field(blockers[0]["field"])
                return
            lacks = det_state["missing"]()[0]       # of the one still in the form, if any
            if not _add_entered():
                return
            try:
                _with_session(lambda s: check_staged_relationships(
                    s, bio_state["associations"]))
            except ValueError as exc:
                ui.notify(str(exc), type="negative")
                return
            # Staged event annotations or media + a reused event: ask (the event form is read-only
            # now, so they can no longer be seen or removed there).
            try:
                if not await confirm_staged_on_existing_event(
                        _sf, event_ann, state["event_id"], media=event_media):
                    return
            except Exception as exc:
                ui.notify(f"Save failed: {exc}", type="negative")
                return
            # Soft completeness confirm (#173) — coordinates / municipality /
            # date / recordedBy are never schema-required, so this only asks;
            # it never blocks. Checked on every save, including a reused event.
            # Its own try/except: it runs before the save's try block below,
            # so an error here (e.g. a client disconnect mid-dialog) would
            # otherwise escape unhandled instead of reporting like any other
            # save failure.
            try:
                proceed = await confirm_incomplete_event(
                    ce["collect_fields"](), recorded_by=bool(ce["recby_get"]()),
                    identification=lacks or det_state["missing"]()[0])
            except Exception as exc:
                ui.notify(f"Save failed: {exc}", type="negative")
                return
            if not proceed:
                return
            try:
                active = _active_spec[0]
                is_visiting = active["policy"] == "visiting"
                dets = det_state["get_dets"]()
                cur_det = next((d for d in dets if d["is_current"]), dets[0])
                with _sf() as session:
                    with session.begin():
                        # Determiner names are resolved HERE, in the save
                        # transaction — the identification card no longer creates a
                        # person the moment one is typed, so abandoning the specimen
                        # leaves no stray name in the People list (#60).
                        def _det_person_id(d: dict) -> int | None:
                            if d.get("identified_by_id"):
                                return d["identified_by_id"]
                            name = (d.get("identified_by") or "").strip()
                            if not name:
                                return None
                            return persons_svc.get_or_create_person(
                                session, full_name=name).id

                        def _det_fields(d: dict) -> dict:
                            return {"identified_by_id": _det_person_id(d)} | {k: d.get(k) for k in (
                                "sex", "date_identified", "identification_qualifier",
                                "identification_remarks", "verbatim_identification")}

                        event_ids = ce["commit"](session)
                        event = {"event_id": state["event_id"],
                                 "event_fields": {**ce["collect_fields"](), **event_ids}}
                        created_assocs = []
                        if active is obs:
                            record = fo_svc.save_observation_entry(
                                session, **event, observation_fields=obs["get_fields"](),
                                determinations=[{"taxon_id": d["taxon_id"], "is_current": int(d is cur_det),
                                                 **_det_fields(d)} for d in dets])
                            saved = "Saved — field occurrence"
                        else:
                            code = active["get_identifier_fields"]()["catalog_number"]
                            record = svc.save_specimen_entry(
                                session,
                                taxon_id=cur_det["taxon_id"],
                                **event,
                                specimen_fields=_collect_specimen_fields(session),
                                determination_fields=_det_fields(cur_det) | {
                                    "type_status": cur_det.get("type_status")},
                            )
                            for d in dets:
                                if d is not cur_det:
                                    svc.create_determination(
                                        session, collection_object_id=record.id,
                                        taxon_id=d["taxon_id"], type_status=d.get("type_status"),
                                        is_current=0, **_det_fields(d))
                            active["other_numbers"]["commit"](session, record.id)
                            saved = f"Saved — collection object #{record.id}  [{id_svc.catalog_label(code)}]"
                            # Shared finalization seam (see finalize_specimen):
                            # Standard binds the reserved code but queues no
                            # labels — the identifier is pre-printed and pinned
                            # by hand, and the specimen carries its own data
                            # labels. Visiting passes code=None (foreign
                            # catalogNumber, no reserved code). Both still
                            # persist any bio associations atomically.
                            created_assocs = svc.finalize_specimen(
                                session,
                                collection_object_id=record.id,
                                code=None if is_visiting else code,
                                queue_labels=False,
                                associations=bio_state["associations"],
                                permit_ids=active["permit_field"]["get_ids"](),
                                loan_id=spec_visiting["loan_field"]["get_id"]() if is_visiting else None,
                            )
                        saved_id = record.id
                        # Attach what was staged during digitize, in the same
                        # transaction → atomic with the save: the specimen's own to
                        # the new specimen, the event's to its event, and each
                        # association's to its freshly-created row.
                        for x in _staged():
                            x["commit"](session, record.id)
                        if _active_spec[0] is obs:
                            obs_import["commit"](session, record.id)    # photos from iNaturalist
                        if record.collecting_event_id:
                            event_media["commit"](session, record.collecting_event_id)
                            event_ann["commit"](session, record.collecting_event_id)
                        for _assoc, _ba in zip(bio_state["associations"], created_assocs):
                            if _assoc.get("annotation_items"):
                                ann_svc.add_annotations(
                                    session, "association", _ba.id,
                                    [ann_svc.AnnotationItem(i["term_id"], i["value"])
                                     for i in _assoc["annotation_items"]])
                            for _it in _assoc.get("media_items", []):
                                media_svc.attach_stored(
                                    session,
                                    target_kind="biological_association",
                                    target_id=_ba.id, meta=_it["meta"],
                                    caption=_it["caption"] or None,
                                    category=_it["category"],
                                    license=_it["license"] or None,
                                    rights_holder_id=_it["rights_holder_id"],
                                    is_primary=_it["is_primary"],
                                )
                            # The iNaturalist URL / resource identifier belongs to
                            # the observation (the field occurrence), not the
                            # association; media above stays on the association.
                            for _ex in _assoc.get("extid_items", []):
                                extid_svc.add_identifier(
                                    session,
                                    target_kind="field_occurrence",
                                    target_id=_ba.object_field_occurrence_id,
                                    value=_ex["value"],
                                )
                _refresh_search()
                spec["refresh_codes"]()
                ui.notify(saved, type="positive")
                status_lbl.set_text(f"Last saved: #{saved_id}")
            except Exception as exc:
                ui.notify(f"Save failed: {exc}", type="negative")
                return
            _clear_staged()                     # it is saved
            _refresh_table()
            active["sync_lock"]()               # a collection that was new now has its row
            _clear_after_save()
            # In single-card mode, return to the first step for the next
            # specimen (no-op in normal mode).
            _step_idx[0] = 0
            _visited.clear()
            _refresh_card_visibility()
            _mark_form_clean("Digitization")
            active["shake_lock"]()
            if active["counting"]() is not None:
                active["bump_count"]()
            for fn in _refreshers.values():
                fn()

        save_btn.on_click(_on_save)

        # ── Check panel findings ──────────────────────────────────
        # What the panel beside the form shows (see app/ui/check_panel.py). Read from
        # the same sources the Save path uses, so the two cannot disagree:
        # missing_event_fields is the Save-time "event is missing…" dialog's own check.
        _ev_match = {"key": None, "rows": []}

        def _matching_events() -> list[dict]:
            """Existing events at the form's coordinates + date (nothing else compared).
            Queried only when that triple changes; a number still being typed simply
            matches nothing — validation, not this panel, reports a malformed one."""
            f = ce["collect_fields"]()
            try:
                key = (float(f["decimal_latitude"]), float(f["decimal_longitude"]),
                       (f["event_date"] or "").strip())
            except (TypeError, ValueError):
                key = None
            if key is None or not key[2]:
                _ev_match.update(key=None, rows=[])
            elif key != _ev_match["key"]:
                _ev_match.update(key=key, rows=_with_session(
                    lambda s: ev_svc.find_events_at(s, *key)))
            return _ev_match["rows"]

        def _check_findings() -> list[dict]:
            out: list[dict] = []
            is_mounting = _mode_state["value"] == "mounting"
            if is_mounting:
                assoc = _assoc_blocker()
                blockers = [assoc] if assoc else []
                # Mounting has no identifier field (codes are reserved at Save) and
                # no add row; an identification per row is recommended (Save asks).
                for n in ms_state["rows_without_identification"]():
                    out.append({"group": "Identifications", "key": f"ms-det-{n}",
                                "text": f"Row {n} has no identification",
                                "missing": "Identification"})
            else:
                blockers = _blockers()
            single = _is_stepper()
            for b in blockers:
                # A malformed value is said at the button; here it would flicker while typing.
                if b["key"] != "ev-invalid":
                    out.append({"group": b["group"], "key": b["key"], "text": b["text"],
                                "missing": b["what"], "at_button": not is_mounting})
            for label in [] if is_mounting else det_state["missing"]()[0]:
                out.append({"group": "Identifications", "key": f"det-missing-{label}",
                            "text": f"{label} is missing", "missing": label,
                            "at_button": single or not blockers})
            for label in _recommended():
                # "Coordinates" is the one plural label.
                verb = "are" if label == "Coordinates" else "is"
                out.append({"group": "Collecting Event", "key": f"ev-missing-{label}",
                            "text": f"{label} {verb} missing", "missing": label,
                            "at_button": not is_mounting and (single or not blockers)})
            # Suggest only while a NEW event is being entered; a reused event is
            # already one of them.
            if state["event_id"] is None:
                for m in _matching_events():
                    n = m["n_specimens"]
                    out.append({
                        "group": "Existing event at these coordinates and date",
                        "key": f"ev-match-{m['id']}",
                        "text": f"{m['label']} · {n} collection object{'' if n == 1 else 's'}",
                        "strip_text": f"Same place and date: {m['label']}",
                        "on_click": lambda eid=m["id"]: on_open_event(eid),
                        "tooltip": "Examine this event in Records",
                        "fix": ("Use", lambda eid=m["id"]: _use_event(eid)),
                    })
            return out + permit_findings.findings(*_permit_facts())

        permit_findings = PermitFindings(_sf)

        def _permit_facts() -> tuple[list, list]:
            """The specimens being entered, as the conditions of a permit see them, and the
            permits chosen for them."""
            ev = ce["collect_fields"]()
            event = {"lat": ev["decimal_latitude"], "lon": ev["decimal_longitude"],
                     "uncertainty_m": ev["coordinate_uncertainty_in_meters"],
                     "event_date": ev["event_date"], "people": ce["recby_get"]()}
            if _mode_state["value"] == "mounting":
                return [{**event, "count": row["n"], **(
                    {"taxon_id": row["det"]["taxon_id"], "qualifier": row["det"]["qualifier"]}
                    if row["det"] else {})} for row in ms_state["rows"]], ms_state["permit_ids"]()
            det = next((d for d in det_state["get_dets"]() if d["is_current"]), None) \
                or det_state["entry"]()
            active = _active_spec[0]
            if active is obs:                   # permits are about what is taken
                return [], []
            return [{**event, "count": active["count_in"].value or 1,
                     "taxon_id": det["taxon_id"],
                     "qualifier": det["identification_qualifier"]}], \
                active["permit_field"]["get_ids"]()

        def _refresh_permits():
            for form in (spec, spec_visiting):
                form["permit_field"]["refresh"]()
            ms_state["refresh_permits"]()
            _refresh_checks()

        _refreshers["permit_opts"] = _refresh_permits
        _refreshers["loan_opts"] = spec_visiting["loan_field"]["refresh"]

        def _refresh_checks():
            # Events may have been created, edited or merged elsewhere: drop the
            # cached match so the next evaluation re-queries.
            _ev_match["key"] = None
            permit_findings.forget()
            _check["refresh"]()

        _refreshers["digitize_checks"] = _refresh_checks

        def _refresh_table():
            recent_box.set_content(_recent_html())

        def _ms_on_saved():
            event_ann["clear"](); event_media["clear"]()
            _refresh_search()
            _refresh_table()
            _mark_form_clean("Digitization")
            for fn in _refreshers.values():
                fn()

        def _ms_on_event_saved(eid: int):
            # "Save event only": the staged event annotations and media are now on the event; link
            # the form to the saved event (read-only + reuse banner) so a later "Save
            # Specimens" reuses it rather than creating a second, identical event.
            event_ann["clear"](); event_media["clear"]()
            _refresh_search()
            _use_event(eid)
            _mark_form_clean("Digitization")
            for fn in _refreshers.values():
                fn()

        def _on_mode_toggle(mode):
            is_visiting = mode == "visiting"
            # Standard and Visiting share the identification card, event
            # card, bio card and save bar; only the specimen card swaps. An
            # observation swaps it too and has no associations.
            # Mounting replaces the specimen + identification section with
            # its own row table. Card visibility (and the single-card
            # stepper) is computed in one place — _refresh_card_visibility.
            _active_spec[0] = {"visiting": spec_visiting, "observation": obs}.get(mode, spec)
            _step_idx[0] = 0
            _visited.clear()
            _apply_digitize_layout()
            # Full wipe on every toggle to avoid unsaved state leaking
            spec["unlock"]()
            spec_visiting["unlock"]()
            spec["reset"]()
            spec_visiting["reset"]()
            obs["reset"]()
            det_state["clear"]()
            det_state["show_type"](mode != "observation")
            bio_state["associations"].clear()
            bio_obj_state["clear"]()
            rel_field["set_value"](None)
            bio_qual["set_value"](None)
            _refresh_assoc_list()
            _clear_staged()
            _close_search()
            state["event_id"] = None
            _set_origin(None)
            ce["set_readonly"](False)
            _hide_reuse_banner()
            ce["reset"]()
            ms_state["wipe"]()
            _show_kind()
            _mark_form_clean("Digitization")

        def _show_kind() -> None:
            """The words and the recent list for what is being entered."""
            observing = _active_spec[0] is obs
            save_btn.set_text("Save field occurrence" if observing else "Save collection object")
            recent_title.set_text("Recent field occurrences" if observing else "Recent collection objects")
            _step_names[0].set_text(_step_label(0))
            _refresh_table()

        # ── Layout: normal multi-card vs single-card stepper ──────
        # One specimen = one Save; the stepper never commits per card,
        # it only changes which card is visible (the real Save stays on
        # the last step). Mounting keeps its own staging layout and
        # ignores the stepper regardless of the config setting.
        _step_idx = [0]
        _STEP_LABELS = ["Collection object", "Identifications",
                        "Collecting Event", "Biological Associations"]

        def _step_label(step: int) -> str:
            return "Field occurrence" if step == 0 and _active_spec[0] is obs else _STEP_LABELS[step]

        _visited: set[int] = set()        # steps left once since the last save

        def _is_stepper() -> bool:
            return (get_config().digitize_layout == "single_card"
                    and _mode_state["value"] != "mounting")

        def _step_cards():
            cards = [_active_spec[0]["card"], identification_card, event_card, bio_card]
            return cards[:3] if _active_spec[0] is obs else cards

        # Build the step chips once; _refresh_step_chips toggles `active`.
        _step_chip_els: list = []
        _step_names: list = []
        with step_header_row:
            for _i, _lbl in enumerate(_STEP_LABELS):
                if _i:
                    _sep = ui.label("›").classes("tp-step-sep")
                _chip = ui.element("div").classes("tp-step-chip") \
                    .on("click", lambda _e, idx=_i: _go_to_step(idx))
                with _chip:
                    _num = ui.label(str(_i + 1)).classes("tp-step-num")
                    _step_names.append(ui.label(_lbl))
                _step_chip_els.append((_chip, _num))

        def _refresh_card_visibility():
            mode = _mode_state["value"]
            is_ms       = mode == "mounting"
            is_standard = mode == "standard"
            is_visiting = mode == "visiting"
            single = _is_stepper()
            cards = _step_cards()
            _step_idx[0] = max(0, min(_step_idx[0], len(cards) - 1))
            cur_card = cards[_step_idx[0]]
            # Base visibility from create mode; in single-card mode a base-
            # visible card is only shown when it is the current step.
            base = {
                specimen_card:          is_standard,
                spec_visiting["card"]:  is_visiting,
                obs["card"]:            mode == "observation",
                identification_card:    not is_ms,
                event_card:             True,
                bio_card:               mode != "observation",
            }
            for card, vis in base.items():
                card.set_visibility(vis and (not single or card is cur_card))
            # An empty row would still take the column's gap.
            spec_row.set_visibility(
                any(c.visible for c in (specimen_card, spec_visiting["card"], obs["card"], identification_card)))
            ms_section.set_visibility(is_ms)
            last = _step_idx[0] == len(cards) - 1
            step_header_row.set_visibility(single)
            step_nav_row.set_visibility(single and not last)
            std_save_row.set_visibility((not is_ms) and (not single or last))
            # Single-card: the nav row / Save bar stay anchored to the bottom of the
            # window, so a long card (Collecting Event) never scrolls them away.
            (std_save_row.classes(add="tp-sticky-bar") if single
             else std_save_row.classes(remove="tp-sticky-bar"))
            _sync_ready()
            for i, (chip, _num) in enumerate(_step_chip_els):
                (chip.classes(add="active") if i == _step_idx[0]
                 else chip.classes(remove="active"))
            for el in (_sep, _step_chip_els[-1][0]):            # the associations
                el.set_visibility(len(cards) == len(_step_chip_els))
            back_btn.set_enabled(_step_idx[0] > 0)

        show_outlines = field_outlines(".tp-dig-root")
        _chip_marks: list = [None] * len(_step_chip_els)

        def _sync_ready() -> None:
            """Colour and text of Next and Save, the outlines of the empty fields and the
            marks on the step chips."""
            is_mounting = _mode_state["value"] == "mounting"
            assoc = _assoc_blocker()
            blockers = ([assoc] if assoc else []) if is_mounting else _blockers()
            recommended = _recommended()
            ident, ident_in_form = ([], False) if is_mounting else det_state["missing"]()
            values = ce["collect_fields"]()
            show_outlines(
                [b["field"] for b in blockers if b["field"]],
                ([_RECOMMENDED_IDENT[label] for label in ident] if ident_in_form else []) +
                # A reused event is read-only here: nothing to fill in.
                ([] if state["event_id"] is not None else
                 [field for label in recommended for key, field in _RECOMMENDED_FIELDS[label]
                  if key is None or values.get(key) in (None, "")]))
            if is_mounting:
                return
            locked = " · ".join(_active_spec[0]["locked"]())
            locked_btn.set_text(f"Locked: {locked}")
            locked_btn.set_visibility(bool(locked))
            number = _active_spec[0]["counting"]()
            count_chip.set_text(f"{number or 'no number'}  +1")
            count_chip.set_visibility(number is not None)
            step = _step_idx[0]
            here = [b for b in blockers if b["step"] == step]
            show_next_state(next_btn, *summary(here, {1: ident, 2: recommended}.get(step, []),
                                                # Not outlined once added, or on a reused
                                                # event: name them.
                                                in_view=ident_in_form if step == 1
                                                else state["event_id"] is None),
                            any(b["clear"] for b in here))
            show_save_state(save_btn, *summary(blockers, ident + recommended),
                            any(b["clear"] for b in blockers))
            for i, (chip, num) in enumerate(_step_chip_els):
                mark = ("" if i == step or i not in _visited
                        else "required" if any(b["step"] == i for b in blockers)
                        else "recommended" if {1: ident, 2: recommended}.get(i) else "ok")
                if mark != _chip_marks[i]:
                    _chip_marks[i] = mark
                    chip.classes(remove="step-ok step-recommended step-required")
                    if mark:
                        chip.classes(add=f"step-{mark}")
                    num.set_text("✓" if mark == "ok" else str(i + 1))

        def _apply_digitize_layout():
            single = _is_stepper()
            # Mounting is a row table plus the event card — it needs no more than 5xl.
            width = ("max-w-4xl" if single
                     else "max-w-5xl" if _mode_state["value"] == "mounting"
                     else "max-w-7xl")
            dig_container.classes(remove="max-w-7xl max-w-5xl max-w-4xl")
            dig_container.classes(add=width)
            _refresh_card_visibility()

        def _go_to_step(i: int):
            if i != _step_idx[0]:
                _visited.add(_step_idx[0])
            _step_idx[0] = max(0, min(i, len(_step_cards()) - 1))
            _refresh_card_visibility()

        def _step_nav(delta: int):
            if not _is_stepper():
                return
            _go_to_step(_step_idx[0] + delta)

        def _on_next():
            # Next means "this step is done": it adds a complete identification and stays,
            # with the cursor in the field, while something required is missing.
            step = _step_idx[0]
            here = [b for b in _blockers() if b["step"] == step]
            if here:
                _sync_ready()
                if here[0]["field"]:
                    focus_field(here[0]["field"])
                return
            if (_step_cards()[step] is identification_card and det_state["has_pending"]()
                    and not det_state["add_pending"]()):
                return
            _step_nav(1)

        back_btn.on_click(lambda: _step_nav(-1))
        next_btn.on_click(_on_next)
        # Value-based, like the unsaved-changes poll: picking a taxon fires no event
        # this tab sees.
        ui.timer(0.5, _sync_ready)
        # The arrow keys and the chips only move: they are the way past an unfinished step.
        with step_header_row:
            _forward = ui.element("span").classes("hidden").on("click", lambda: _step_nav(1))
        step_keys.mark("digitize", step_header_row, back_btn, _forward)

        # Apply the configured layout now (also re-applied on mode switch
        # and after saving the Settings dialog).
        _apply_digitize_layout()

        _mode_state["handler"] = _on_mode_toggle
        _mode_state["has_content"] = _has_any_content

        # State-based unsaved-changes detection for Digitize: poll the
        # real field values (not DOM events) so map/push-pin/geocode fills
        # are seen too. Push to the banner only when the state flips.
        _dig_dirty = [False]

        def _sync_dig_dirty():
            cur = _has_any_content()
            if cur != _dig_dirty[0]:
                _dig_dirty[0] = cur
                ui.run_javascript(
                    "window.tpSetScope && window.tpSetScope("
                    f"'Digitization', {'true' if cur else 'false'})"
                )

        ui.timer(1.0, _sync_dig_dirty)

    with dig_root:
        _check = build_check_panel(
            findings_fn=_check_findings,
            strips=(save_strip, nav_strip, ms_state["check_strip"]))

    def _reset_layout():
        """Re-apply the configured layout from its first step (Settings changed it)."""
        _step_idx[0] = 0
        _visited.clear()
        _apply_digitize_layout()

    return {"reset_layout": _reset_layout,
            "start_loan": spec_visiting["loan_field"]["start"]}
