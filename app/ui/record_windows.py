"""The windows of Records in which one part of a saved record is edited: what it is itself, its identifications, its
collecting event, its biological associations. Each saves for itself, in one transaction (docs/design.md "A button at each
card"). What stands in them are the forms of Digitize."""
from __future__ import annotations

from collections.abc import Callable
from functools import partial

from nicegui import ui

import app.services.biological as bio_svc
import app.services.events as ev_svc
import app.services.identifiers as id_svc
import app.services.media as media_svc
import app.services.permits as permits_svc
import app.services.specimens as sp_svc
from app.config import get_config
from app.models import CollectingEvent, CollectionObject
from app.services import catalog_numbers, deleting
from app.ui import dialog_keys, ready_button
from app.ui.annotation_panel import build_annotation_button
from app.ui.association_entry import build_association_list
from app.ui.card_heading import card_heading
from app.ui.confirm_dialog import choose, confirm
from app.ui.external_id_panel import build_external_id_button
from app.ui.field_occurrence_editor import open_field_occurrence_editor
from app.ui.form_section import boxed_button
from app.ui.life_stage_panel import build_life_stage_button
from app.ui.live_select import set_options_if_changed
from app.ui.media_panel import build_media_button
from app.ui.observation_form import build_observation_editor, identification_blockers, refuse
from app.ui.identification_list import build_identification_list
from app.ui.specimen_form import build_specimen_form

OBJECT, OCCURRENCE = deleting.OBJECT, deleting.OCCURRENCE
_WHAT = {OBJECT: "collection object", OCCURRENCE: "field occurrence"}
_SOFT = "color:var(--tp-base-soft)"


def unless_unchanged(fields: dict, loaded) -> dict:
    """``fields`` without ``confidential`` where the form still shows the loaded value. The mark
    may have been set elsewhere (Batch tools) while the form was open, and saving another field
    must not take it away: the record could then be exported."""
    if bool(fields.get("confidential")) == bool(loaded):
        return {k: v for k, v in fields.items() if k != "confidential"}
    return fields


def _window(session_factory, title: str, aside: str, draw: Callable[[Callable], dict | None], *, on_saved: Callable,
            track: Callable) -> None:
    """``draw(close)`` fills it and returns ``blockers()``, ``add_entered()`` (what is complete but still in its entry
    line; False: it said why not), ``has_changes()`` and ``commit(session)`` → files to delete afterwards; if some of its
    buttons save at once, ``wrote()``; None: the record is gone. ``track(fn or None)``: who is asked for unsaved changes before the page is left."""
    dlg = ui.dialog().props("persistent")

    def close() -> None:
        track(None)
        dlg.close()

    async def cancel() -> None:
        if part["has_changes"]() and not await confirm(
                title="Drop the changes?", body="What you entered here and did not save is lost.", action_label="Drop"):
            return
        close()
        if part.get("wrote", bool)():
            on_saved()                          # show what was saved by a button already

    def save() -> None:
        if refuse(part["blockers"]()) or not part["add_entered"]():
            return
        try:
            with session_factory() as s, s.begin():
                orphans = part["commit"](s)
        except Exception as exc:
            ui.notify(f"Save failed: {exc}", type="negative")
            return
        # Committed: a hiccup from here on is no "Save failed" (#59), and files go only now (#63).
        try:
            media_svc.delete_unused_files(session_factory, orphans)
            ui.notify("Changes saved.", type="positive")
        finally:
            close()
            on_saved()

    def check() -> None:
        found = part["blockers"]()
        note(save_btn, *ready_button.summary(found, []), False)
        outlines([b["field"] for b in found if b["field"]], [])

    with dlg, ui.card().classes("max-w-full gap-2 part-window").style("width:860px;max-width:95vw"):
        with ui.row().classes("items-center gap-2 mb-1 w-full"):
            card_heading(title)
            ui.label(aside).classes("text-sm font-mono").style(_SOFT)
        ui.separator()
        part = draw(close)
        if part is None:
            dlg.delete()
            ui.notify("This record no longer exists.", type="negative")
            return
        with ui.row().classes("w-full justify-end items-center gap-2 mt-1"):
            note = ready_button.ready_note(lambda: None)
            ui.button("Cancel", on_click=cancel).props("flat no-caps").classes(dialog_keys.ESC)
            save_btn = ui.button("Save", on_click=save).props("no-caps unelevated").classes(f"btn-save {dialog_keys.ENTER}")
        outlines = ready_button.field_outlines(".part-window")
        check()
        ui.timer(0.5, check)                    # goes with the window
    dlg.on_value_change(lambda e: dlg.delete() if not e.value else None)
    track(part["has_changes"])
    dlg.open()


def _name(session_factory, kind: str, record_id: int) -> str:
    if kind == OCCURRENCE:
        return f"#{record_id}"
    with session_factory() as s:
        co = s.get(CollectionObject, record_id)
        return f"#{record_id}  {id_svc.catalog_label(co.catalog_number)}" if co else ""


def edit_record(session_factory, kind: str, record_id: int, *, on_saved: Callable, track: Callable) -> None:
    """What the record is itself, with its links, media, life stages and tags."""
    draw = partial(_object if kind == OBJECT else _occurrence, session_factory, record_id)
    _window(session_factory, _WHAT[kind].capitalize(), _name(session_factory, kind, record_id), draw, on_saved=on_saved,
            track=track)


def _occurrence(session_factory, fo_id: int, close) -> dict | None:
    return build_observation_editor(session_factory, fo_id, parts=("fields",))


def _object(session_factory, co_id: int, close) -> dict | None:
    with session_factory() as s:
        co = s.get(CollectionObject, co_id)
        if co is None:
            return None
        initial = {
            "id": co_id,
            "numbers": [(r.id, r.namespace_id, r.namespace.name, r.number, r.repository_id is not None)
                        for r in co.catalog_numbers],
            "number_there": catalog_numbers.number_there(co),
            "collection_name": co.repository.collection_full_name,
            "preparations": co.preparation.name if co.preparation else None,
            "disposition": co.disposition.name if co.disposition else None,
            "permit_ids": permits_svc.added_to(s, co_id),
            **{k: getattr(co, k) for k in ("individual_count", "life_stage", "basis_of_record", "occurrence_remarks",
                                           "other_catalog_numbers", "confidential")}}
    staged: list[dict] = []

    def footer() -> None:
        target = dict(target_id_getter=lambda: co_id, deferred=True)
        staged.extend((
            build_life_stage_button(session_factory, **target),
            build_external_id_button(session_factory, target_kind=OBJECT, tooltip="Collection object resource identifiers",
                                     **target),
            build_media_button(session_factory, target_kind=OBJECT, tooltip="Collection object media", **target),
            build_annotation_button(session_factory, target="specimen", tooltip="Collection object annotations", **target)))

    form = build_specimen_form(session_factory, identifier_policy="edit", initial=initial, footer_slot=footer)
    loaded = form["values"]()

    def commit(session) -> list[str]:
        sp_svc.update_collection_object(session, co_id, **unless_unchanged(form["collect"](session), loaded["confidential"]))
        form["other_numbers"]["commit"](session, co_id)
        permits_svc.set_added(session, co_id, form["permit_field"]["get_ids"](), loaded=form["permit_field"]["loaded"])
        return [path for x in staged for path in x["commit"](session, co_id) or []]

    return {"blockers": form["blockers"], "add_entered": lambda: True, "commit": commit,
            "has_changes": lambda: form["values"]() != loaded or any(x["has_changes"]() for x in staged)}


def edit_identifications(session_factory, kind: str, record_id: int, *, on_saved: Callable, track: Callable) -> None:
    def draw(close) -> dict | None:
        if kind == OCCURRENCE:
            return build_observation_editor(session_factory, record_id, parts=("identifications",))
        dets = build_identification_list(session_factory, co_id=record_id, deferred=True)
        return {"blockers": lambda: identification_blockers(dets),
                "add_entered": lambda: dets["add_pending" if dets["has_pending"]() else "edits_done"](),
                "has_changes": lambda: (dets["has_changes"]() or dets["has_pending"]() or dets["half_entered"]()
                                        or dets["editing"]()),
                "commit": lambda session: dets["commit"](session) or []}
    _window(session_factory, "Identifications", _name(session_factory, kind, record_id), draw, on_saved=on_saved, track=track)


def edit_associations(session_factory, co_id: int, *, on_saved: Callable, track: Callable) -> None:
    def load() -> list[dict]:
        with session_factory() as s:
            return [{"id": a.id, "rel_id": a.rel_id, "rel_name": a.rel_name, "taxon_id": a.object_taxon_id,
                     "taxon_label": a.object_label, "qualifier": a.identification_qualifier,
                     "fo_id": a.object_field_occurrence_id} for a in bio_svc.get_associations_for_specimen(s, co_id)]

    def draw(close) -> dict:
        rows, removed = load(), {}                  # id of a removed one → whether its field occurrence stays
        wrote: list = []                            # filled by the buttons that save at once

        def note_write() -> None:
            wrote.append(True)

        def reload() -> None:
            """The window of the field occurrence saves at once: show it, keep what is only entered here."""
            rows[:] = [r for r in load() if r["id"] not in removed] + [r for r in rows if r.get("id") is None]
            note_write()
            part["draw"]()

        def buttons(row: dict) -> None:
            if row.get("id") is None:               # nothing can be attached to it yet: say so
                ui.icon("schedule", size="xs").style(_SOFT).tooltip(
                    "Saved with this window — attach media, a resource identifier or annotations afterwards")
                return
            if row["fo_id"]:
                ui.button("", icon="edit_note", on_click=lambda: open_field_occurrence_editor(
                    session_factory, row["fo_id"], association_id=row["id"], on_saved=reload)) \
                    .props("flat dense round size=sm color=secondary").tooltip("Edit the whole field occurrence")
                # The iNaturalist page is one of the observation; media stay on the association.
                build_external_id_button(session_factory, target_kind=OCCURRENCE, target_id_getter=lambda: row["fo_id"],
                                         tooltip="Field occurrence resource identifier (iNaturalist URL)", on_close=note_write)
            build_annotation_button(session_factory, target="association", target_id_getter=lambda: row["id"],
                                    tooltip="Association annotations (stay local)", on_close=note_write)
            build_media_button(session_factory, target_kind="biological_association", target_id_getter=lambda: row["id"],
                               tooltip="Association media", on_close=note_write)

        async def remove(index: int) -> None:
            row, keep = rows[index], False
            if row.get("id") is not None:
                with session_factory() as s:
                    goes = deleting.goes_with_host(s, row["id"])
                if goes is not None:
                    answer = await choose(
                        title="Delete the field occurrence as well?",
                        body=f"{row['rel_name']} {row['taxon_label']}\n\nThe association is removed in any case. If you keep "
                             "the field occurrence, it stays at the collecting event as a record of its own"
                             + (f", with {', '.join(goes[0])}." if goes[0] else ".")
                             + (f"\nDeleted in any case: {goes[1][0]} of the association." if goes[1] else ""),
                        options=[("keep", "Keep it", "secondary"), ("delete", "Delete it", "negative")])
                    if answer is None or row not in rows:
                        return
                    keep = answer == "keep"
                removed[row["id"]] = keep
            rows.remove(row)
            part["draw"]()

        def commit(session) -> list[str]:
            orphans = [path for ba_id, keep in removed.items()
                       for path in bio_svc.remove_biological_association(session, ba_id, keep_occurrence=keep)]
            for row in rows:
                if row.get("id") is None:           # its taxon becomes a field occurrence at the same event
                    bio_svc.save_association_as_field_occurrence(
                        session, collection_object_id=co_id, biological_relationship_id=row["rel_id"],
                        taxon_id=row["taxon_id"], identification_qualifier=row.get("qualifier"))
            return orphans

        def blockers() -> list[dict]:
            lacks = part["missing"]()
            return [{"what": lacks[0], "text": lacks[1], "field": "Relationship" if lacks[0] == "Relationship" else "Type"}] \
                if lacks else []

        part = build_association_list(session_factory, codes=list(get_config().bio_assoc_default_codes), rows=rows,
                                      buttons=buttons, remove=remove)
        return {"blockers": blockers, "add_entered": part["add_entered"], "commit": commit, "wrote": lambda: bool(wrote),
                "has_changes": lambda: bool(removed) or part["entered"]() or any(r.get("id") is None for r in rows)}

    _window(session_factory, "Biological Associations", _name(session_factory, OBJECT, co_id), draw, on_saved=on_saved,
            track=track)


def change_event(session_factory, kind: str, record_id: int, *, on_saved: Callable, track: Callable,
                 on_edit_event: Callable[[int], None]) -> None:
    """Which event, not what it says: that is edited at the event itself (``on_edit_event``)."""
    what = _WHAT[kind]

    def draw(close) -> dict | None:
        from app.models import FieldOccurrence
        with session_factory() as s:
            row = s.get(CollectionObject if kind == OBJECT else FieldOccurrence, record_id)
            if row is None:
                return None
            before = row.collecting_event_id
            own, shared = ev_svc.hosts_at_its_event(row) if kind == OBJECT and before else ((), ())
            own, shared = len(own), len(shared)

        def about(ev_id: int) -> tuple[str, int, str]:
            """(its line, the other records that have it, "3 collection objects and 1 field occurrence")"""
            with session_factory() as s:
                ev = s.get(CollectingEvent, ev_id)
                if ev is None:
                    return f"Event #{ev_id}, deleted meanwhile", 0, ""
                users = ev_svc.count_co_at_event(s, ev_id), ev_svc.count_sightings_at_event(s, ev_id)
                return ev_svc.format_event_summary(ev), sum(users) - (ev_id == before), ev_svc.users_text(*users)

        def options() -> dict:
            with session_factory() as s:
                found = {o.id: o.summary for o in ev_svc.search_collecting_events(s, "")}
            for ev_id in (before, pick.value if pick else None):        # older than those listed, or deleted meanwhile
                if ev_id is not None and ev_id not in found:
                    found[ev_id] = about(ev_id)[0]
            return found

        def leave(then: Callable[[], None]) -> None:
            if pick.value != before:
                ui.notify("Save the other event first, or undo it.", type="warning")
                return
            close()
            then()

        def detach() -> None:
            try:
                with session_factory() as s, s.begin():
                    new_id = ev_svc.copy_and_relink_event(s, kind, record_id)
            except Exception as exc:
                ui.notify(f"Failed: {exc}", type="negative")
                return
            ui.notify(f"Event #{new_id} is a copy for this {what} alone.", type="positive")
            on_edit_event(new_id)

        pick = None
        pick = ui.select(options(), value=before, with_input=True, label=f"Event of this {what}") \
            .props("outlined dense hide-bottom-space").classes("w-full")
        with ui.row().classes("items-center gap-2 w-full no-wrap") as changed:
            ui.icon("swap_horiz", size="20px").style("color:var(--tp-warning)")
            was = ui.label().classes("text-sm").style("color:var(--tp-warning)")
            ui.button("Undo", icon="undo", on_click=lambda: pick.set_value(before)).props("flat dense no-caps size=sm")
        note = ui.label().classes("text-sm").style(_SOFT)
        with ui.row().classes("items-center gap-2"):
            edit = boxed_button("Edit event", "edit", lambda: leave(lambda: on_edit_event(before)))
            fork = boxed_button("Detach and copy", "fork_right", lambda: leave(detach)).tooltip(
                f"Give this {what} an event of its own, which begins as a copy of this one, and open it to edit")

        def show() -> None:
            now = pick.value
            moved = now != before
            changed.set_visibility(moved)
            text, others, used_by = about(now) if now else ("", 0, "")
            edit.set_visibility(before is not None and not moved)
            fork.set_visibility(before is not None and not moved and others > 0)
            if now is None:
                note.set_text("Choose the collecting event.")
                return
            if not moved:
                note.set_text("Place, date and collectors are edited at the event itself"
                              + (f", for {used_by} at once." if others else "."))
                return
            lines = [f"{used_by} {'has' if others == 1 else 'have'} this event already." if others
                     else "No other record has this event."]
            if own:
                lines.append(f"{own} associated field {'occurrence moves' if own == 1 else 'occurrences move'} along.")
            if shared:
                lines.append(f"{shared} that other collection objects share {'stays' if shared == 1 else 'stay'} at the event "
                             "before.")
            note.set_text(" ".join(lines))
            if before is None:
                was.set_text("Before: no collecting event")
            else:
                old, still, _ = about(before)
                was.set_text(f"Before: {old}" + ("" if still else
                             ". No other record has that event; it stays, and can be deleted on its page."))

        pick.on_value_change(lambda _: show())
        ui.timer(2.0, lambda: set_options_if_changed(pick, options()))
        show()

        return {"blockers": lambda: [] if pick.value is not None else [
                    {"what": "Collecting event", "text": "Collecting event is missing", "field": "Event of this"}],
                "add_entered": lambda: True, "has_changes": lambda: pick.value != before,
                "commit": lambda s: ev_svc.relink_event(s, kind, record_id, pick.value) or []
                if pick.value != before else []}

    _window(session_factory, "Collecting Event", _name(session_factory, kind, record_id), draw, on_saved=on_saved, track=track)
