"""Records tab — view and edit existing specimens, collecting events and field observations."""
from __future__ import annotations

from nicegui import ui

from app.config import get_config
import app.services.permits as permits_svc
import app.services.person_defaults as pd_svc
from app.models import CollectionObject, CollectingEvent, FieldOccurrence, TaxonDetermination, Taxon
import app.services.explore as explore_svc
import app.services.field_occurrence as fo_svc
import app.services.specimens as sp_svc
import app.services.events as ev_svc
import app.services.identifiers as id_svc
import app.services.biological as bio_svc
import app.services.repositories as repo_svc
import html as _html
import app.services.taxa as svc_taxa
import app.ui.record_summary as rs
import app.ui.record_sheet as record_sheet
from app.services.taxa import (
    compose_full_name,
    format_scientific_name,
    split_scientific_name_authorship,
)
from app.ui.added_rows import added_list, added_row, added_text, taxon_html
from app.ui.card_heading import card_heading
from app.ui.association_entry import build_association_entry
from app.ui.field_occurrence_editor import open_field_occurrence_editor
from app.ui.taxon_search import _local_item_html
from app.ui.identification_list import build_identification_list
from app.ui.collecting_event_form import build_collecting_event_form
from app.ui.confirm_dialog import confirm
from app.ui.observation_form import build_observation_editor, refuse
from app.ui.specimen_form import build_specimen_form
from app.ui.event_reuse import build_event_share_banner
from app.ui.media_panel import build_media_button
from app.ui.annotation_panel import build_annotation_button
import app.services.media as media_svc
from app.services import catalog_numbers, deleting
from app.ui.delete_record import delete_record
from app.ui.external_id_panel import build_external_id_button
from app.ui.life_stage_panel import build_life_stage_button

_FLOAT_ATTRS = frozenset({
    "decimal_latitude", "decimal_longitude",
    "coordinate_uncertainty_in_meters", "coordinate_precision",
    "minimum_elevation_in_meters", "maximum_elevation_in_meters",
})


def _unless_unchanged(fields: dict, loaded) -> dict:
    """``fields`` without ``confidential`` where the form still shows the loaded value. The mark
    may have been set elsewhere (Batch tools) while the form was open, and saving another field
    must not take it away: the record could then be exported."""
    if fields.get("confidential") == loaded:
        return {k: v for k, v in fields.items() if k != "confidential"}
    return fields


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


def _ext_btn(session_factory, *, target_kind, target_id, tooltip="Resource identifiers"):
    """A compact external-resource-identifier icon+popup button (bound mode)."""
    return build_external_id_button(
        session_factory, target_kind=target_kind,
        target_id_getter=lambda: target_id, tooltip=tooltip,
    )["button"]


def _ls_btn(session_factory, *, target_id):
    """A compact rearing / life-stage-history icon+popup button (bound mode)."""
    return build_life_stage_button(
        session_factory, target_id_getter=lambda: target_id,
    )["button"]


def build_records_tab(session_factory, *, on_saved: callable | None = None) -> None:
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
                    catalog=id_svc.format_catalog_display(r.collection_code, r.catalog_number),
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

    def _clear_detail():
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

    # ── Specimen loader ──────────────────────────────────────────────────────
    def _load_specimen(co_id: int, edit: bool = False) -> None:
        detail.clear()
        _dirty["fn"] = None         # the form it asked is gone; the one below sets its own

        # Read-only condensed sheet by default (#137); "Edit" reveals the editable form.
        # A successful save (below) reloads without edit → returns to the sheet.
        if not edit:
            with detail:
                record_sheet.build_specimen_sheet(
                    session_factory, co_id,
                    on_edit=lambda cid=co_id: _load_specimen(cid, edit=True),
                    on_changed=lambda cid=co_id: _added(_load_specimen, cid),
                    on_delete=lambda cid=co_id: _delete(deleting.OBJECT, cid),
                    on_open_event=_open_event)
            return

        with session_factory() as s:
            co = s.get(CollectionObject, co_id)
            if co is None:
                with detail:
                    ui.label("Collection object not found.").classes("text-sm text-negative")
                return

            ev_id = co.collecting_event_id
            ev_users = _users(s, ev_id) if ev_id else (0, 0)

            assocs      = bio_svc.get_associations_for_specimen(s, co_id)

            co_snap = {
                "catalog_number":    co.catalog_number,
                "numbers":           [(r.id, r.namespace.name, r.number, r.repository_id is not None)
                                      for r in co.catalog_numbers],
                "namespaces":        catalog_numbers.numbered_in(co),
                "collection_code": co.repository.collection_code,
                "collection_name": co.repository.collection_full_name,
                "individual_count":  co.individual_count,
                "preparations":      co.preparation.name if co.preparation else None,
                "life_stage":        co.life_stage,
                "disposition":       co.disposition.name if co.disposition else None,
                "basis_of_record":   co.basis_of_record,
                "occurrence_remarks":co.occurrence_remarks,
                "other_catalog_numbers": co.other_catalog_numbers,
                "confidential":      co.confidential,
                "permit_ids":        permits_svc.added_to(s, co_id),
            }

            # Snapshot all determinations as plain dicts while session is open (avoids DetachedInstanceError).
            det_snaps: list[dict] = []
            for d in sp_svc.get_determination_history(s, co_id):
                t = d.taxon
                verbatim = d.verbatim_identification or (
                    compose_full_name(s, t) if t else ""
                )
                name_bare, authorship = split_scientific_name_authorship(verbatim)
                if t:
                    is_syn = t.accepted_name_usage_id is not None
                    acc_label = acc_name = acc_rank = acc_auth = None
                    if is_syn and t.accepted_name_usage_id:
                        acc = s.get(Taxon, t.accepted_name_usage_id)
                        if acc:
                            acc_label = format_scientific_name(acc)
                            acc_name, acc_rank = acc.scientific_name, acc.taxon_rank
                            acc_auth = acc.scientific_name_authorship
                else:
                    is_syn = False
                    acc_label = acc_name = acc_rank = acc_auth = None
                det_snaps.append({
                    "id":                       d.id,
                    "taxon_label":              verbatim,   # plain text for the search-box seed
                    "taxon_name":               name_bare,  # bare name for the renderer
                    "authorship":               authorship,
                    "verbatim_identification":  verbatim,
                    "is_synonym":               is_syn,
                    "accepted_label":           acc_label,
                    "taxon_rank":               t.taxon_rank if t else None,
                    "accepted_name":            acc_name,
                    "accepted_rank":            acc_rank,
                    "accepted_authorship":      acc_auth,
                    "sex":                      d.sex,
                    "type_status":              d.type_status,
                    "identified_by":            d.identified_by_person.full_name if d.identified_by_person else None,
                    "identified_by_id":         d.identified_by_id,
                    "date_identified":          d.date_identified,
                    "identification_qualifier": d.identification_qualifier,
                    "identification_remarks":   d.identification_remarks,
                    "is_current":               bool(d.is_current),
                })

            ev_snap = ev_svc.event_form_snapshot(s, ev_id) if ev_id else {}

        # Build form inside the detail column
        with detail:
            _build_specimen_form(
                co_id, ev_id, ev_users,
                co_snap, det_snaps, ev_snap, assocs,
            )

    # ── Event loader ─────────────────────────────────────────────────────────
    def _load_event(ev_id: int, edit: bool = False) -> None:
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
                    on_open_event=_open_event)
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
            _build_event_form(ev_id, users, ev_snap)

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

    # ── The event on the form of a specimen or an observation ─────────────────
    def _build_event_card(ev_id, users, ev_snap, *, others: int, what: str, detach=None,
                          on_unlock=lambda: None) -> dict:
        """``users``: (specimens, sightings) at the event; ``others``: how many of them are not
        the ``what`` being edited. A shared event opens read-only ("view") and is only
        written on Save once the user deliberately unlocks it ("Edit all").
        Keys: ``commit(session)``, ``has_changes()``."""
        n, used_by, shared = sum(users), ev_svc.users_text(*users), others > 0
        with ui.card().classes("w-full shadow-sm"):
            with ui.row().classes("items-center gap-3 mb-1 flex-wrap"):
                card_heading("Collecting Event")
                if ev_id:
                    ui.label(f"Event #{ev_id}" + (f" — shared by {used_by}" if n > 1 else "")) \
                        .classes("text-sm").style(
                            "color:var(--tp-warning)" if shared
                            else "color:var(--tp-base-soft)")
            ui.separator()
            if ev_id is None:
                ui.label("No collecting event linked.").classes("text-sm italic") \
                    .style("color:var(--tp-base-faint)")
                return {"commit": lambda s: None, "has_changes": lambda: False}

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
                    ] + ([{"label": "Detach & copy event", "icon": "fork_right",
                           "on_click": detach, "primary": True}] if detach else []),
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
                    f"to change it (that changes all of them)"
                    + (f", or “Detach & copy” to give this {what} its own event." if detach else "."))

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
            ev_svc.update_collecting_event(s, ev_id, **event_ids, **_unless_unchanged(
                ev_ce["collect_fields"](), baseline["confidential"]))
            ann[0]["commit"](s, ev_id)

        return {"commit": commit,
                "has_changes": lambda: _values() != baseline or ann[0]["has_changes"]()}

    def _changes_first() -> bool:
        """A detach shows the form anew, so what is changed in it must be saved before."""
        if _dirty["fn"] and _dirty["fn"]():
            ui.notify("Save or drop your other changes first, then detach the event.", type="warning")
            return True
        return False

    # ── Field observation ─────────────────────────────────────────────────────
    def _load_observation(fo_id: int, edit: bool = False) -> None:
        detail.clear()
        _dirty["fn"] = None
        with detail:
            if edit:
                _build_observation_form(fo_id)
            else:
                record_sheet.build_observation_sheet(
                    session_factory, fo_id,
                    on_edit=lambda: _load_observation(fo_id, edit=True),
                    on_delete=lambda: _delete(deleting.OCCURRENCE, fo_id),
                    on_changed=lambda: _added(_load_observation, fo_id),
                    on_open_event=_open_event, on_open_specimen=_open_specimen)

    def _build_observation_form(fo_id: int) -> None:
        def _back_button() -> None:
            ui.button("Drop changes, back to overview", icon="arrow_back",
                      on_click=lambda: _load_observation(fo_id)).props("flat no-caps")

        with ui.row().classes("w-full px-1"):
            _back_button()
        editor = build_observation_editor(session_factory, fo_id)
        if editor is None:
            ui.label("Field occurrence not found.").classes("text-sm text-negative")
            return
        with session_factory() as s:
            fo = s.get(FieldOccurrence, fo_id)
            ev_id, host = fo.collecting_event_id, bool(fo.object_associations)
            users, ev_snap = _users(s, ev_id), ev_svc.event_form_snapshot(s, ev_id)

        def _detach():
            if _changes_first():
                return
            try:
                with session_factory() as s, s.begin():
                    new_id = ev_svc.copy_event_for_observation(s, fo_id)
            except Exception as exc:
                ui.notify(f"Failed: {exc}", type="negative")
                return
            ui.notify(f"Detached — new Event #{new_id} created for this field occurrence.", type="positive")
            _load_observation(fo_id, edit=True)

        # The host of a specimen is not counted itself and stays at the specimen's event.
        event = _build_event_card(ev_id, users, ev_snap, others=sum(users) - (not host),
                                  what="observation", detach=None if host else _detach)

        def _save():
            if refuse(editor["blockers"]()) or not editor["add_entered"]():
                return
            try:
                with session_factory() as s, s.begin():
                    orphans = editor["commit"](s)
                    event["commit"](s)
            except Exception as exc:
                ui.notify(f"Save failed: {exc}", type="negative")
                return
            try:                        # as for a specimen: always back to the sheet
                media_svc.delete_unused_files(session_factory, orphans)
                ui.notify("Changes saved.", type="positive")
                if on_saved:
                    on_saved()
            finally:
                _load_observation(fo_id)

        with ui.row().classes("w-full items-center gap-4 px-1"):
            _back_button()
            ui.space()
            ui.button("Save changes", icon="save", on_click=_save).classes("btn-save")
        _dirty["fn"] = lambda: editor["has_changes"]() or event["has_changes"]()

    # ── Specimen form ─────────────────────────────────────────────────────────
    def _build_specimen_form(
        co_id, ev_id, ev_users, co_snap, det_snaps, ev_snap, assocs
    ):
        # Discard edits and return to the read-only sheet (top + beside Save, #137).
        with ui.row().classes("w-full px-1"):
            ui.button("Drop changes, back to overview", icon="arrow_back",
                      on_click=lambda: _load_specimen(co_id)).props("flat no-caps")

        # ── Specimen card ────────────────────────────────────────────────
        # Shared specimen-field block (see app/ui/specimen_form.py), edit policy:
        # catalog_number is immutable (shown read-only in the header) — except that a
        # specimen saved WITHOUT one can be given one once; the collection is
        # editable (gifting). Remaining fields are seeded from the DB snapshot.
        # Widgets are unpacked into locals so the save path references them unchanged.
        # The specimen's life-stage history and resource identifiers are STAGED like the
        # identifications: the handles are kept so "Save changes" can commit them in the
        # same transaction. (Media is still bound — see C2.)
        _sub: dict = {}

        def _build_spec_footer():
            _sub["ls"] = build_life_stage_button(
                session_factory, target_id_getter=lambda: co_id, deferred=True)
            _sub["ext"] = build_external_id_button(
                session_factory, target_kind="collection_object",
                target_id_getter=lambda: co_id,
                tooltip="Collection object resource identifiers", deferred=True)
            _sub["media"] = build_media_button(
                session_factory, target_kind="collection_object",
                target_id_getter=lambda: co_id, tooltip="Collection object media", deferred=True)
            _sub["ann"] = build_annotation_button(
                session_factory, target="specimen", target_id_getter=lambda: co_id,
                deferred=True, tooltip="Collection object annotations")
            return (
                _sub["ann"]["button"],
                _sub["ls"]["button"],
                _sub["ext"]["button"],
                _sub["media"]["button"],
            )

        spec = build_specimen_form(
            session_factory,
            identifier_policy="edit",
            initial=co_snap,
            identity_label=f"#{co_id}  {id_svc.catalog_label(co_snap['catalog_number'])}",
            footer_slot=lambda: _build_spec_footer(),
        )
        count_in     = spec["count_in"]
        prep_field   = spec["prep_field"]
        stage_sel    = spec["stage_sel"]
        disp_field   = spec["disp_field"]
        basis_sel    = spec["basis_sel"]
        rem_in       = spec["rem_in"]
        othercat_in  = spec["othercat_in"]
        conf_chk     = spec["conf_chk"]
        repo_field   = spec["repo_field"]
        cat_num_in   = spec["cat_num"]   # empty and hidden if it has one of its collection

        def _new_catalog_number() -> str:
            return (cat_num_in.value or "").strip()

        # ── Identifications card ──────────────────────────────────────────
        with ui.card().classes("w-full shadow-sm"):
            card_heading("Identifications")
            ui.separator()
            # Staged: identification edits live in memory until "Save changes" runs
            # id_state["commit"](s). on_changed only nudges the dirty poll — nothing is
            # written, so the cross-tab refresh must not fire here either (#54).
            id_state = build_identification_list(
                session_factory,
                co_id=co_id,
                initial_dets=det_snaps,
                deferred=True,
            )

        def _detach():
            if _changes_first():
                return
            try:
                with session_factory() as s:
                    with s.begin():
                        new_id = ev_svc.copy_and_relink_event(s, co_id)
            except Exception as exc:
                ui.notify(f"Failed: {exc}", type="negative")
                return
            # Post-commit cleanup OUTSIDE the try (#59): the new event is
            # already created+relinked; a hiccup in the reload must not be
            # reported as a failure (a retry would detach a SECOND copy).
            ui.notify(f"Detached — new Event #{new_id} created for this collection object.", type="positive")
            _load_specimen(co_id, edit=True)   # stay in the editor mid-edit

        event = _build_event_card(ev_id, ev_users, ev_snap, others=sum(ev_users) - 1,
                                  what="specimen", detach=_detach)

        # ── Biological Associations card ───────────────────────────────────
        with ui.card().classes("w-full shadow-sm"):
            card_heading("Biological Associations")
            ui.separator()

            assoc_col = added_list()

            # Staged, like the identifications above: the rows loaded from the DB, plus any
            # added in this session (id=None), minus any removed (their ids queued in
            # _assoc_deleted). Nothing is written until "Save changes" calls _assoc_commit.
            def _load_assoc_rows(s) -> list[dict]:
                return [{"id": a.id, "rel_id": a.rel_id, "rel_name": a.rel_name,
                         "taxon_id": a.object_taxon_id, "object_label": a.object_label,
                         "qualifier": a.identification_qualifier,
                         "fo_id": a.object_field_occurrence_id}
                        for a in bio_svc.get_associations_for_specimen(s, co_id)]

            _assoc_rows: list[dict] = _with_session(_load_assoc_rows)
            _assoc_deleted: list[int] = []
            _assoc_baseline = [(r["id"], r["rel_id"], r["taxon_id"]) for r in _assoc_rows]

            def _assoc_has_changes() -> bool:
                return (bool(_assoc_deleted)
                        or [(r["id"], r["rel_id"], r["taxon_id"]) for r in _assoc_rows]
                        != _assoc_baseline)

            def _reload_assoc_from_db():
                """After the full observation editor commits directly to the DB, refresh
                the saved rows' labels/qualifiers while keeping any staged (unsaved) adds."""
                staged = [r for r in _assoc_rows if r["id"] is None]
                _assoc_rows[:] = _with_session(_load_assoc_rows) + staged
                _refresh_assoc_list()

            def _refresh_assoc_list():
                assoc_col.clear()
                assoc_col.set_visibility(bool(_assoc_rows))
                with assoc_col:
                    for i, a in enumerate(_assoc_rows):
                        with added_row("association"):
                            ui.icon("eco", size="20px")
                            added_text(taxon_html(session_factory, a["taxon_id"], a.get("qualifier"),
                                                  a["object_label"]), lead=a["rel_name"])
                            if a["id"] is not None:
                                if a.get("fo_id"):
                                    ui.button("", icon="edit_note") \
                                        .props("flat dense round size=sm color=secondary") \
                                        .tooltip("Edit the whole field occurrence") \
                                        .on_click(lambda _, fid=a["fo_id"], aid=a["id"]:
                                                  open_field_occurrence_editor(
                                                      session_factory, fid,
                                                      association_id=aid,
                                                      on_saved=_reload_assoc_from_db))
                                    # The iNaturalist URL / resource identifier belongs to
                                    # the observation (the field occurrence it came from);
                                    # media stays on the association.
                                    _ext_btn(session_factory,
                                             target_kind="field_occurrence",
                                             target_id=a["fo_id"],
                                             tooltip="Field occurrence resource identifier (iNaturalist URL)")
                                build_annotation_button(
                                    session_factory, target="association",
                                    target_id_getter=lambda aid=a["id"]: aid,
                                    tooltip="Association annotations (stay local)")
                                _media_btn(session_factory,
                                           target_kind="biological_association",
                                           target_id=a["id"], tooltip="Association media")
                            else:
                                # A staged association has no id yet, so nothing can be
                                # attached to it. Say so rather than showing dead buttons.
                                ui.icon("schedule", size="xs") \
                                    .style("color:var(--tp-base-soft)") \
                                    .tooltip("Saved with the collection object — attach media, a "
                                             "resource identifier or annotations afterwards")
                            (
                                ui.button("", icon="close")
                                .props('flat dense round size=sm aria-label="Remove association"')
                                .on_click(lambda _, ix=i: _remove_assoc(ix))
                            )

            def _remove_assoc(ix: int):
                row = _assoc_rows.pop(ix)
                if row["id"] is not None:      # existing row: delete it on commit
                    _assoc_deleted.append(row["id"])
                _refresh_assoc_list()

            def _assoc_commit(s) -> list[str]:
                """Apply staged associations inside the card's Save transaction. The list
                stays as it is: the save may still fail and be repeated. Returns the files to
                delete after the commit."""
                orphans = [path for ba_id in _assoc_deleted
                           for path in bio_svc.remove_biological_association(s, ba_id)]
                for row in _assoc_rows:
                    if row["id"] is None:
                        # The object taxon is recorded as its own HumanObservation
                        # field_occurrence sharing the specimen's event (decided
                        # 2026-07-11); only the qualifier is exposed here.
                        bio_svc.save_association_as_field_occurrence(
                            s,
                            collection_object_id=co_id,
                            biological_relationship_id=row["rel_id"],
                            taxon_id=row["taxon_id"],
                            identification_qualifier=row.get("qualifier"),
                        )
                return orphans

            _refresh_assoc_list()

            entry = build_association_entry(
                session_factory, codes=list(get_config().bio_assoc_default_codes),
                on_add=lambda: _add_assoc())
            assoc_col.move()            # below the input
            assoc_rel, bio_state = entry["relationship"], entry["taxon"]
            assoc_qual = entry["qualifier"]

            def _assoc_entered() -> bool:
                return bool(assoc_rel["get_value"]() or bio_state["taxon_id"]
                            or bio_state["unpicked"]()
                            or assoc_qual["get_value"]())

            def _add_assoc() -> bool:
                rel_name = assoc_rel["get_value"]()
                rel_id   = entry["rel_id"]()
                taxon_id = bio_state["taxon_id"]
                if not rel_id:
                    ui.notify("Select a relationship first.", type="warning")
                    return False
                if not taxon_id:
                    ui.notify("Select a taxon first.", type="warning")
                    return False
                if taxon_id == -1:
                    ui.notify("Taxon is still importing — wait a moment.", type="warning")
                    return False
                try:
                    # Staged: created by _assoc_commit inside "Save changes".
                    _assoc_rows.append({
                        "id":           None,
                        "rel_id":       rel_id,
                        "rel_name":     rel_name,
                        "taxon_id":     taxon_id,
                        "qualifier":    assoc_qual["get_value"](),
                        "fo_id":        None,
                        "object_label": bio_state["label"] or f"taxon #{taxon_id}",
                    })
                    entry["clear"]()
                    _refresh_assoc_list()
                except Exception as exc:
                    ui.notify(f"Failed: {exc}", type="negative")
                    return False
                return True

        def _add_entered() -> bool:
            """As in Digitize: a complete entry still in its form is added, a half-filled one
            refuses the save. Never dropped without a word."""
            if id_state["half_entered"]():
                ui.notify("Choose a taxon for the identification you started, or clear it.",
                          type="negative")
                return False
            if not id_state["add_pending" if id_state["has_pending"]() else "edits_done"]():
                return False
            return not _assoc_entered() or _add_assoc()

        # ── Save bar ─────────────────────────────────────────────────────────
        def _collect_co_fields(session) -> dict:
            # session: resolves the preparations controlled-vocab name → preparation_id
            # (get_or_create), like the person fields.
            return {
                # Re-homing to another collection (gifting) re-points the repository
                # FK (#75) — the in-app equivalent of editing ownerInstitutionCode.
                # _save rejects an empty collection up front; the picker resolves
                # (or creates by name) the target repository. catalog_number is only
                # entered for a specimen that has none from there (`catalog_numbers.place`).
                "repository_id":     spec["commit_repository"](session),
                "catalog_number":    _new_catalog_number(),
                "individual_count":  int(count_in.value or 1),
                "preparation_id":    prep_field["commit"](session),
                "life_stage":        stage_sel.value,
                "disposition_id":    disp_field["commit"](session),
                "basis_of_record":   basis_sel.value,
                "occurrence_remarks":rem_in.value,
                "other_catalog_numbers": othercat_in.value,
                "confidential":      1 if conf_chk.value else 0,
            }

        def _save():
            if not (repo_field["get_value"]() or "").strip():
                ui.notify("A collection object must belong to a collection.", type="warning")
                return
            if not _add_entered():
                return
            _media_orphans: list[str] = []
            try:
                with session_factory() as s:
                    with s.begin():
                        sp_svc.update_collection_object(s, co_id, **_unless_unchanged(
                            _collect_co_fields(s), _baseline["confidential"]))
                        # Staged identifications (add / edit / delete / set-current, and any
                        # new determiner name) are applied in the SAME transaction, so the
                        # card saves atomically or not at all.
                        id_state["commit"](s)
                        spec["other_numbers"]["commit"](s, co_id)
                        permits_svc.set_added(s, co_id, spec["permit_field"]["get_ids"](),
                                              loaded=spec["permit_field"]["loaded"])
                        _assoc_orphans = _assoc_commit(s)
                        _sub["ls"]["commit"](s, co_id)
                        _sub["ext"]["commit"](s, co_id)
                        _sub["ann"]["commit"](s, co_id)
                        _media_orphans = _assoc_orphans + (_sub["media"]["commit"](s, co_id) or [])
                        event["commit"](s)
            except Exception as exc:
                ui.notify(f"Save failed: {exc}", type="negative")
                return
            # Post-commit cleanup goes OUTSIDE the try: the data is already
            # committed, so a hiccup in on_saved()/reload must not be reported as a
            # "Save failed" (which would prompt a duplicate re-save). #59
            # Bytes are unlinked only now, after the commit succeeded — a rolled-back save
            # must never destroy a still-referenced file (#63).
            try:
                media_svc.delete_unused_files(session_factory, _media_orphans)
                ui.notify("Changes saved.", type="positive")
                if on_saved:
                    on_saved()
            finally:
                # Always: the form still holds what was just stored, and a second Save
                # would store it again.
                _load_specimen(co_id)

        with ui.row().classes("w-full items-center gap-4 px-1"):
            ui.button("Drop changes, back to overview", icon="arrow_back",
                      on_click=lambda: _load_specimen(co_id)).props("flat no-caps")
            ui.space()
            ui.button("Save changes", icon="save", on_click=_save).classes("btn-save")

        # Baseline for unsaved-changes detection (#47): the editable specimen
        # field VALUES as just loaded (the event card keeps its own). The determination /
        # association sub-cards save immediately on their own, so they are not part
        # of this "Save changes" dirty check.
        #
        # NB: reads field values directly (controlled-vocab fields by NAME via
        # get_value), NOT _collect_co_fields()/commit() — the dirty poll must never
        # open a session or get_or_create a vocab row. FK ids are resolved only on
        # real Save.
        def _current_values() -> dict:
            co = {
                "collection":         (repo_field["get_value"]() or "").strip(),
                "catalog_number":     _new_catalog_number(),
                "individual_count":   int(count_in.value or 1),
                "preparations":       prep_field["get_value"](),
                "life_stage":         stage_sel.value,
                "disposition":        disp_field["get_value"](),
                "basis_of_record":    basis_sel.value,
                "occurrence_remarks": rem_in.value,
                "other_catalog_numbers": othercat_in.value,
                "other_numbers":      str(spec["other_numbers"]["value"]()),
                "confidential":       1 if conf_chk.value else 0,
                "permits":            sorted(spec["permit_field"]["get_ids"]()),
            }
            return _norm(co)
        _baseline = _current_values()
        # Staged identifications count as unsaved changes too — the whole point of #54.
        _dirty["fn"] = lambda: (_current_values() != _baseline
                                or id_state["has_changes"]()
                                or _assoc_has_changes()
                                or _assoc_entered()
                                or id_state["half_entered"]() or id_state["has_pending"]()
                                or id_state["editing"]()
                                or _sub["ls"]["has_changes"]()
                                or _sub["ext"]["has_changes"]()
                                or _sub["ann"]["has_changes"]()
                                or event["has_changes"]()
                                or _sub["media"]["has_changes"]())

    # ── Event form ─────────────────────────────────────────────────────────────
    def _build_event_form(ev_id, users, ev_snap):
        # Discard edits and return to the read-only event sheet (top + beside Save, #137).
        with ui.row().classes("w-full px-1"):
            ui.button("Drop changes, back to overview", icon="arrow_back",
                      on_click=lambda: _load_event(ev_id)).props("flat no-caps")

        # The specimens-collected list lives on the read-only event PAGE, not the form.
        shared = sum(users) > 1
        event = _build_event_card(ev_id, users, ev_snap, others=sum(users) - 1, what="event",
                                  on_unlock=lambda: save_btn.set_enabled(True))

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
                _load_event(ev_id)             # back to the read-only event sheet

        with ui.row().classes("w-full items-center gap-4 px-1 mt-2"):
            ui.button("Drop changes, back to overview", icon="arrow_back",
                      on_click=lambda: _load_event(ev_id)).props("flat no-caps")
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
            "has_content": _has_content}
