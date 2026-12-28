"""Records tab — view and edit existing specimens, collecting events and field observations."""
from __future__ import annotations

from nicegui import ui

import app.services.person_defaults as pd_svc
from app.models import CollectingEvent
import app.services.explore as explore_svc
import app.services.specimens as sp_svc
import app.services.events as ev_svc
import app.services.identifiers as id_svc
import app.ui.record_summary as rs
import app.ui.record_sheet as record_sheet
import app.ui.record_windows as record_windows
from app.ui.card_heading import card_heading
from app.ui.collecting_event_form import build_collecting_event_form
from app.ui.record_windows import unless_unchanged
from app.ui.event_reuse import build_event_share_banner
from app.ui.media_panel import build_media_button
from app.ui.annotation_panel import build_annotation_button
from app.services import deleting
from app.ui.delete_record import delete_record

_FLOAT_ATTRS = frozenset({
    "decimal_latitude", "decimal_longitude",
    "coordinate_uncertainty_in_meters", "coordinate_precision",
    "minimum_elevation_in_meters", "maximum_elevation_in_meters",
})


def _norm(v):
    """Normalise a field value for unsaved-changes comparison (#47): None and an
    empty/whitespace string are the same 'empty', strings are stripped, so a field
    edited back to its loaded value is correctly seen as no longer dirty."""
    if isinstance(v, dict):
        return {k: _norm(x) for k, x in v.items()}
    if v is None:
        return ""
    if isinstance(v, str):
        return v.strip()
    return v


def _media_btn(session_factory, *, target_kind, target_id, tooltip="Media"):
    """A compact media icon+popup button (bound mode) for one saved record. The button
    badge indicates how many files are attached (progressive disclosure — the gallery is
    behind the click)."""
    return build_media_button(
        session_factory, target_kind=target_kind,
        target_id_getter=lambda: target_id, tooltip=tooltip,
    )["button"]


def build_records_tab(session_factory, *, on_saved: callable | None = None, on_add_objects: callable | None = None) -> None:
    """Render the Records tab content into the current NiceGUI container.

    on_saved: called after any successful save so other tabs can refresh.
    """

    def _with_session(fn):
        with session_factory() as s:
            return fn(s)

    def _default_recby() -> str | None:
        with session_factory() as s:
            return pd_svc.get_defaults(s)[1]

    _mode = {"kind": "specimen"}

    # ── Search card ─────────────────────────────────────────────────────────
    with ui.card().classes("w-full shadow-sm"):
        with ui.row().classes("items-center gap-3 mb-3"):
            ui.label("Find record").classes("section-label")
            ui.space()
            mode_spec_btn = ui.button("Collection objects", icon="bug_report") \
                .props("no-caps color=secondary dense")
            mode_ev_btn = ui.button("Collecting events", icon="place") \
                .props("no-caps flat dense")
            mode_obs_btn = ui.button("Field occurrences", icon="visibility") \
                .props("no-caps flat dense").tooltip("Seen, not collected")

        # The picker row carries what actually identifies a specimen in the hand — the name, but
        # also where and when it was collected and by whom, because several specimens share a
        # name and only the event tells them apart. Two strings per row, deliberately:
        #
        #   label — PLAIN text. Quasar filters `with_input` against it and shows it in the input
        #           once selected, so it must not contain markup. It carries every searchable
        #           datum (catalog, name, authorship, locality, country, date, collector), which
        #           is what makes the box a search over all of them and not just the name.
        #   html  — the RICH row shown in the dropdown, with the name italicised BY RANK and the
        #           authorship left roman (taxa.scientific_name_html owns that convention).
        def _specimen_rows(also: int | None = None) -> list[dict]:
            """One row per specimen: a PLAIN label (Quasar filters + echoes it) and the RICH
            html (record_summary — the single owner of how a record is summarised)."""
            rows = _with_session(lambda s: sp_svc.recent_specimens(s, limit=1000, also=also))
            out: list[dict] = []
            for r in rows:
                common = dict(
                    catalog=id_svc.format_catalog_display(r.collection_code, r.catalog_number, r.prefix),
                    name=r.scientific_name or "",
                    authorship=r.authorship,
                    qualifier=r.identification_qualifier,
                    hosts=r.hosts,
                    sex=r.sex,
                    count=r.individual_count,
                    locality=r.place,   # Country: state, municipality, locality (format_place)
                    event_date=r.event_date,
                    recorded_by=r.recorded_by,
                    identified_by=r.identified_by,
                    date_identified=r.date_identified,
                )
                out.append({
                    "value": r.collection_object_id,
                    "label": rs.specimen_plain(**common)
                    + (f"  (also {', '.join(r.other_numbers)})" if r.other_numbers else ""),
                    "html":  rs.specimen_html(rank=r.taxon_rank,
                                              confidential=r.confidential,
                                              event_confidential=r.event_confidential,
                confidential_taxon=r.confidential_taxon,
                                              recorded_by_state=r.recorded_by_state,
                                              determination_reasons=r.determination_reasons,
                                              **common),
                })
            return out

        _obs_seen: dict = {}

        def _observation_rows(also: int | None = None) -> list[dict]:
            """Asked every two seconds, so nothing is built while nothing has changed."""
            now = _with_session(explore_svc.observations_signature), also
            if _obs_seen.get("signature") != now:
                _obs_seen["rows"] = [
                    {"value": r.fo_id, "label": rs.explore_row_plain(r), "html": rs.explore_row_html(r)}
                    for r in _with_session(lambda s: explore_svc.recent_observations(s, limit=1000, also=also))]
                _obs_seen["signature"] = now
            return _obs_seen["rows"]

        _recent_box: list = [None]     # the start list, while it is on the page

        def _rich_select(label: str, load_rows, *, active) -> tuple:
            """A search box whose list shows the rich rows of ``load_rows``. Returns it and its
            rows. Kept up to date while ``active()``. ``load_rows`` is given the open record and
            includes it however old it is: a value that is not in the list is dropped by
            NiceGUI, and the form would close with what was typed in it.

            Two NiceGUI facts make this awkward, and both bite silently:
              * Select maps option values to their INDEX in the props
                (`{"value": 0, "label": …}`) and keeps the real keys in `.options` — so writing
                `_props["options"]` by hand breaks the model-value mapping and the select shows
                NOTHING.
              * `Select.update()` calls `_update_options()`, which REBUILDS `_props["options"]`
                from the plain labels on every update — so an extra key written once is wiped on
                the next interaction (a keystroke, the 2 s refresh timer).
            There is no supported hook, so `_update_options` is wrapped on this instance to
            re-attach the html each time it rebuilds.

            **Only re-set the options when the rows actually changed.** `set_options` resets the
            frontend q-select, discarding whatever the user has typed to filter — so an
            unconditional 2 s refresh made a typed search ("Otiorhynchus") snap back to the full
            list on the next tick. The list rarely changes, so the timer is now almost always a
            no-op and the active filter survives.
            """
            rows: list[dict] = []
            select = ui.select(options={}, with_input=True, clearable=True, label=label).classes("w-full")
            # The dropdown row is HTML (italics by rank); the input keeps the plain label.
            select.add_slot("option", r"""
                <q-item v-bind="props.itemProps">
                  <q-item-section>
                    <div v-html="props.opt.html"></div>
                  </q-item-section>
                </q-item>
            """)
            rebuild = select._update_options            # NiceGUI internal (2.24)

            def _keeping_html() -> None:
                rebuild()                       # NiceGUI rebuilds options from the labels …
                for opt, row in zip(select._props.get("options", []), rows):
                    opt["html"] = row["html"]   # … and we put the rich row back on each of them.

            select._update_options = _keeping_html

            def apply() -> None:
                new_rows = load_rows(select.value)
                same = [(r["value"], r["label"]) for r in new_rows] == \
                    [(r["value"], r["label"]) for r in rows]
                rows[:] = new_rows              # marks such as "confidential" are only in the html
                if not same:                    # unchanged → don't clobber the user's filter typing
                    select.set_options({r["value"]: r["label"] for r in rows})

            apply()
            ui.timer(2.0, lambda: active() and apply())
            return select, rows, apply

        spec_select, _rows_cache, _ = _rich_select(
            "Search collection objects…  (catalog, taxon, locality, date, collector)", _specimen_rows,
            active=lambda: True)
        obs_select, _obs_rows, _apply_obs_rows = _rich_select(
            "Search field occurrences…  (taxon, locality, date, observer)", _observation_rows,
            active=lambda: _mode["kind"] == "observation")
        obs_select.style("display:none")

        def _event_opts() -> dict:
            rows = _with_session(lambda s: ev_svc.search_collecting_events(s, "", limit=500))
            return {r.id: r.summary for r in rows}

        ev_select = (
            ui.select(
                options=_event_opts(),
                with_input=True,
                clearable=True,
                label="Search events…",
            )
            .classes("w-full")
            .style("display:none")
        )
        _ev_opts_cache: dict = {}

        def _apply_event_opts() -> None:
            opts = _event_opts()
            open_id = ev_select.value           # stays in the list, see _rich_select
            if open_id is not None and open_id not in opts:
                with session_factory() as s:
                    if ev := s.get(CollectingEvent, open_id):
                        opts[open_id] = ev_svc.format_event_summary(ev)
            # Order-sensitive: plain dict `==` ignores insertion order, so an event
            # reordered to the top by an edit that doesn't change its summary text
            # (e.g. only county or elevation, neither shown by format_locality_label)
            # would compare "unchanged" and never actually resurface (#145).
            if list(opts.items()) == list(_ev_opts_cache.items()):
                return                      # unchanged → keep the user's typed event filter
            _ev_opts_cache.clear(); _ev_opts_cache.update(opts)
            ev_select.set_options(opts)

        _apply_event_opts()
        ui.timer(2.0, _apply_event_opts)

    # ── Detail area ─────────────────────────────────────────────────────────
    detail = ui.column().classes("w-full gap-4")

    # Value-based unsaved-changes detection (#47). After each load we snapshot the
    # loaded form's editable widget values as a baseline; "dirty" is current !=
    # baseline. Unlike DOM-event detection this catches programmatic fills (the map
    # picker / reverse-geocode in the collecting-event form) and clears the moment
    # the form matches what was loaded again. `fn` is None when nothing is loaded.
    _dirty = {"fn": None}
    _RECENT_LIMIT = 10

    _recent_shown: list = [None]             # (mode, rows) as drawn

    def _recent_rows() -> tuple[str, list[tuple[int, str]]]:
        """Mode and (id, html) of the 10 records updated last, as the start list shows them.

        Specimens reuse `_rows_cache` (the search dropdown's own cache, no extra query).
        Events are read fresh: `_ev_opts_cache` holds only the summary, without the
        confidentiality flag and the specimen count."""
        if _mode["kind"] != "event":
            rows = _rows_cache if _mode["kind"] == "specimen" else _obs_rows
            return _mode["kind"], [(r["value"], r["html"]) for r in rows[:_RECENT_LIMIT]]
        events = _with_session(lambda s: ev_svc.recent_events(s, limit=_RECENT_LIMIT))
        return "event", [(e.id, rs.event_html(summary=e.summary, n_specimens=e.n_specimens,
                                              confidential=e.confidential)) for e in events]

    def _refresh_recent_list() -> None:
        """A record was added or changed elsewhere: the start list must show it. Compares
        what is displayed, so a changed mark counts as well."""
        box = _recent_box[0]
        if box is None or box.is_deleted:        # deleted: a record is open instead
            return
        if _recent_rows() != _recent_shown[0]:
            box.clear()
            with box:
                _render_recent_list()

    def _render_recent_list() -> None:
        """Shown when nothing is selected (#145/#176): a clickable list of the 10
        most-recently-updated records in the active mode, so the user can jump back to
        something they just touched without searching."""
        kind, rows = _recent_shown[0] = _recent_rows()
        open_record = {"specimen": _open_specimen, "event": _open_event,
                       "observation": _open_observation}[kind]
        with ui.card().classes("w-full shadow-sm"):
            ui.label("Recently updated " + {"specimen": "collection objects", "event": "collecting events",
                                               "observation": "field occurrences"}[kind]).classes("section-label")
            if not rows:
                ui.label("Nothing yet.").classes("text-caption text-grey")
                return
            with ui.column().classes("w-full gap-0"):
                for record_id, html in rows:
                    with ui.row().classes(
                        "tp-recent-row w-full items-start gap-2 px-2 py-1 rounded "
                        "cursor-pointer hover:bg-[var(--tp-hover)]"
                    ).on("click", lambda record_id=record_id: open_record(record_id)):
                        ui.html(html).classes("flex-1")

    ui.timer(2.0, _refresh_recent_list)

    _sheet: dict = {"again": None, "stale": False}      # draws the open sheet anew; whether something was saved since

    def _drawn(again) -> None:
        _sheet.update(again=again, stale=False)

    def _on_shown() -> None:
        """Back on this page: what was saved elsewhere meanwhile, e.g. objects added to the event."""
        if _sheet["stale"] and _sheet["again"]:
            _sheet["again"]()

    def _clear_detail():
        _drawn(None)
        detail.clear()
        _dirty["fn"] = None
        with detail:
            _recent_box[0] = ui.column().classes("w-full")
            with _recent_box[0]:
                _render_recent_list()

    # ── Mode toggle ──────────────────────────────────────────────────────────
    _kinds = {"specimen": (mode_spec_btn, spec_select), "event": (mode_ev_btn, ev_select),
              "observation": (mode_obs_btn, obs_select)}

    def _set_mode(kind: str) -> None:
        _mode["kind"] = kind
        if kind == "observation":
            _apply_obs_rows()                   # not refreshed while it was hidden
        for key, (button, select) in _kinds.items():
            # The active mode is filled (color=secondary); the others are flat. `.props()` only
            # ADDS — flat must be explicitly removed or both end up filled+flat and the
            # highlight stops toggling.
            if key == kind:
                button.props(add="color=secondary", remove="flat")
                select.style(remove="display:none")
            else:
                button.props(add="flat", remove="color=secondary")
                select.style(add="display:none")
        _clear_detail()
        _kinds[kind][1].value = None

    for _kind, (_button, _) in _kinds.items():
        _button.on_click(lambda _, kind=_kind: _set_mode(kind))

    def _added(load, record_id: int) -> None:
        """Something was added on a sheet, which saves at once: show it, here and elsewhere."""
        if on_saved:
            on_saved()                  # first: `load` deletes the button this runs under
        load(record_id)

    async def _delete(kind: str, record_id: int) -> None:
        if await delete_record(session_factory, kind, record_id):
            with detail:                    # the sheet the clicked button was on goes now
                if on_saved:
                    on_saved()
                _set_mode({deleting.OBJECT: "specimen", deleting.EVENT: "event", deleting.OCCURRENCE: "observation"}[kind])

    # ── One collection object or field occurrence ─────────────────────────────
    def _edit(kind: str, record_id: int, part: str) -> None:
        """One part of it, in a window over its sheet."""
        load = _load_specimen if kind == deleting.OBJECT else _load_observation
        open_it = _open_specimen if kind == deleting.OBJECT else _open_observation

        def track(fn) -> None:
            _dirty["fn"] = fn

        def edit_event(ev_id: int) -> None:
            with detail:                        # the window the clicked button was in goes now
                if on_saved:
                    on_saved()                  # "Detach and copy" has written already
                _open_event(ev_id)
                _load_event(ev_id, edit=True, back=lambda: open_it(record_id))

        how = dict(on_saved=lambda: _added(load, record_id), track=track)
        with detail:
            if part == record_sheet.OBJECT:
                record_windows.edit_record(session_factory, kind, record_id, **how)
            elif part == record_sheet.IDENTIFICATIONS:
                record_windows.edit_identifications(session_factory, kind, record_id, **how)
            elif part == record_sheet.EVENT:
                record_windows.change_event(session_factory, kind, record_id, on_edit_event=edit_event, **how)
            else:
                record_windows.edit_associations(session_factory, record_id, **how)

    def _load_specimen(co_id: int) -> None:
        _drawn(lambda: _load_specimen(co_id))
        detail.clear()
        _dirty["fn"] = None         # the form it asked is gone
        with detail:
            record_sheet.build_specimen_sheet(
                session_factory, co_id,
                on_edit=lambda part: _edit(deleting.OBJECT, co_id, part),
                on_changed=lambda: _added(_load_specimen, co_id),
                on_delete=lambda: _delete(deleting.OBJECT, co_id),
                on_open_event=_open_event)

    def _load_observation(fo_id: int) -> None:
        _drawn(lambda: _load_observation(fo_id))
        detail.clear()
        _dirty["fn"] = None
        with detail:
            record_sheet.build_observation_sheet(
                session_factory, fo_id,
                on_edit=lambda part: _edit(deleting.OCCURRENCE, fo_id, part),
                on_delete=lambda: _delete(deleting.OCCURRENCE, fo_id),
                on_changed=lambda: _added(_load_observation, fo_id),
                on_open_event=_open_event, on_open_specimen=_open_specimen)

    # ── Event loader ─────────────────────────────────────────────────────────
    def _load_event(ev_id: int, edit: bool = False, back=None) -> None:
        """``back``: where its form leads, if not to its own sheet."""
        _drawn(None if edit else lambda: _load_event(ev_id))
        detail.clear()
        _dirty["fn"] = None

        # Read-only event sheet by default (#137): the place + habitat media + the specimens
        # collected there (each linking to its record). "Edit" reveals the event form.
        if not edit:
            with detail:
                record_sheet.build_event_sheet(
                    session_factory, ev_id,
                    on_edit=lambda eid=ev_id: _load_event(eid, edit=True),
                    on_changed=lambda eid=ev_id: _added(_load_event, eid),
                    on_delete=lambda eid=ev_id: _delete(deleting.EVENT, eid),
                    on_open_specimen=_open_specimen,
                    on_open_observation=_open_observation,
                    on_open_event=_open_event,
                    on_add_objects=on_add_objects)
            return

        with session_factory() as s:
            ev = s.get(CollectingEvent, ev_id)
            if ev is None:
                with detail:
                    ui.label("Event not found.").classes("text-sm text-negative")
                return
            users = _users(s, ev_id)
            ev_snap = ev_svc.event_form_snapshot(s, ev_id)

        with detail:
            _build_event_form(ev_id, users, ev_snap, back)

    spec_select.on_value_change(
        lambda e: _load_specimen(e.value) if e.value else _clear_detail()
    )
    ev_select.on_value_change(
        lambda e: _load_event(e.value) if e.value else _clear_detail()
    )
    obs_select.on_value_change(
        lambda e: _load_observation(e.value) if e.value else _clear_detail()
    )

    # Programmatic open (used by the Print queue "open in Records" link, #37):
    # switch to specimen mode and select the specimen, which loads its detail
    # (event + determinations) for substantial edits — the record is master.
    def _open_specimen(co_id: int) -> None:
        _set_mode("specimen")
        spec_select.value = co_id

    def _open_event(ev_id: int) -> None:
        """Programmatic open (Explore drill-in): switch to event mode + load it."""
        _set_mode("event")
        ev_select.value = ev_id

    def _open_observation(fo_id: int) -> None:
        _set_mode("observation")
        obs_select.value = fo_id

    def _users(s, ev_id: int) -> tuple[int, int]:
        """(specimens, sightings) at the event."""
        return ev_svc.count_co_at_event(s, ev_id), ev_svc.count_sightings_at_event(s, ev_id)

    # ── The form of an event ──────────────────────────────────────────────────
    def _build_event_card(ev_id, users, ev_snap, *, on_unlock) -> dict:
        """``users``: (specimens, sightings) at the event. A shared event opens read-only ("view") and is only
        written on Save once the user deliberately unlocks it ("Edit all").
        Keys: ``commit(session)``, ``has_changes()``."""
        n, used_by, shared = sum(users), ev_svc.users_text(*users), sum(users) > 1
        with ui.card().classes("w-full shadow-sm"):
            with ui.row().classes("items-center gap-3 mb-1 flex-wrap"):
                card_heading("Collecting Event")
                ui.label(f"Event #{ev_id}" + (f" — shared by {used_by}" if shared else "")) \
                    .classes("text-sm").style(
                        "color:var(--tp-warning)" if shared
                        else "color:var(--tp-base-soft)")
            ui.separator()

            editable = [not shared]
            if shared:
                def _unlock_shared(e):
                    ev_ce["set_readonly"](False)
                    editable[0] = True
                    e.sender.disable()
                    on_unlock()

                build_event_share_banner(
                    message=f"This event is shared by {used_by} — editing changes all of them.",
                    actions=[
                        {"label": f"Edit all {n}", "icon": "edit_note", "on_click": _unlock_shared},
                    ],
                )

            ann: list = []

            # Shared widget (same form as Digitize); seeded from the snapshot.
            # Event media shares the form's Confidential footer line.
            def _ev_footer():
                _media_btn(session_factory, target_kind="collecting_event",
                           target_id=ev_id, tooltip="Event media")
                ann.append(build_annotation_button(
                    session_factory, target="event",
                    target_id_getter=lambda: ev_id, deferred=True,
                    tooltip="Event annotations"))
            ev_ce = build_collecting_event_form(
                session_factory, default_recby_fn=_default_recby,
                footer_slot=_ev_footer)
            ev_ce["load"](ev_snap)
            if shared:
                # say WHY on every locked control, not only in the banner above.
                ev_ce["set_readonly"](
                    True,
                    f"Shared event — {used_by} use it. Press “Edit all {n}” above "
                    f"to change it (that changes all of them).")

        def _values() -> dict:
            return _norm(ev_ce["collect_fields"]() | {
                "recorded_by": ev_ce["recby_get"](), "habitat": ev_ce["habitat_get"](),
                "sampling_protocol": ev_ce["protocol_get"]()})
        baseline = _values()

        def commit(s) -> None:
            """Only an unlocked event is written; in view mode the save is of the record alone."""
            if not editable[0]:
                return
            event_ids = ev_ce["commit"](s)
            ev_svc.update_collecting_event(s, ev_id, **event_ids, **unless_unchanged(
                ev_ce["collect_fields"](), baseline["confidential"]))
            ann[0]["commit"](s, ev_id)

        return {"commit": commit,
                "has_changes": lambda: _values() != baseline or ann[0]["has_changes"]()}

    # ── Event form ─────────────────────────────────────────────────────────────
    def _build_event_form(ev_id, users, ev_snap, back=None):
        leave = back or (lambda: _load_event(ev_id))
        leave_text = "Drop changes, back to " + ("the record" if back else "overview")
        # Discard edits and return to the read-only event sheet (top + beside Save, #137).
        with ui.row().classes("w-full px-1"):
            ui.button(leave_text, icon="arrow_back", on_click=leave).props("flat no-caps")

        # The specimens-collected list lives on the read-only event PAGE, not the form.
        shared = sum(users) > 1
        event = _build_event_card(ev_id, users, ev_snap, on_unlock=lambda: save_btn.set_enabled(True))

        def _save_event():
            try:
                with session_factory() as s:
                    with s.begin():
                        event["commit"](s)
            except Exception as exc:
                ui.notify(f"Save failed: {exc}", type="negative")
                return
            # Post-commit cleanup OUTSIDE the try (#59): committed already.
            try:
                ui.notify(f"Event #{ev_id} saved.", type="positive")
                if on_saved:
                    on_saved()
            finally:
                leave()                        # back to the read-only sheet

        with ui.row().classes("w-full items-center gap-4 px-1 mt-2"):
            ui.button(leave_text, icon="arrow_back", on_click=leave).props("flat no-caps")
            ui.space()
            save_btn = ui.button("Save event", icon="save", on_click=_save_event).classes("btn-save")
            if shared:
                save_btn.set_enabled(False)   # enabled by the "Edit all" unlock
        _dirty["fn"] = event["has_changes"]

    def _has_content() -> bool:
        return bool(_dirty["fn"]) and _dirty["fn"]()

    # Nothing is selected on first render either (#145/#176) — show the recent list
    # immediately rather than a blank detail area.
    _clear_detail()

    return {"open_specimen": _open_specimen, "open_event": _open_event,
            "open_observation": _open_observation,
            "has_content": _has_content, "on_shown": _on_shown, "changed_elsewhere": lambda: _sheet.update(stale=True)}
