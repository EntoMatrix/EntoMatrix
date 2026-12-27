"""The window that attaches several field observations to one collecting event (#193): from
iNaturalist links or by name, with what they share entered once in its header.

Nothing is stored before "Save all", and then all of them or none.
"""
from __future__ import annotations

import html
from collections.abc import Callable

from nicegui import ui

import app.services.external_ids as ext_svc
import app.services.field_occurrence as fo_svc
import app.services.inaturalist as inat
from app.models import CollectingEvent, Taxon
from app.services.label_text import format_place
from app.services.persons import USED_AS_IDENTIFIED_BY
from app.services.taxa import render_full_name_of
from app.ui import dialog_keys, ready_button
from app.ui.choice_field import build_choice_field
from app.ui.confirm_dialog import confirm
from app.ui.date_input import append_today_pin, attach_date_validation
from app.ui.form_section import boxed_button, field_grid, form_section, text_field
from app.ui.inat_files import build_inat_files
from app.ui.person_field import build_person_field
from app.ui.taxon_search import build_taxon_search
from app.vocab import IDENTIFICATION_QUALIFIER_OPTIONS, LIFE_STAGE_OPTIONS, SEX_OPTIONS

CSS = """<style>
.ao-window { width: 860px; max-width: 96vw !important; }
.ao-list { display: flex; flex-direction: column; gap: 8px; width: 100%; }
.ao-row { border: 1px solid var(--tp-base-border); border-radius: 8px; padding: 8px 10px; width: 100%;
          display: grid; grid-template-columns: minmax(0,1fr) 88px 128px 36px; gap: 4px 10px; align-items: center; }
.ao-row--open { border-color: var(--tp-danger); }
.ao-name { font-size: 1rem; }
.ao-from { grid-column: 1 / -1; font-size: .82rem; color: var(--tp-base-soft); }
.ao-files { grid-column: 1 / -1; display: flex; flex-direction: column; gap: 6px; }
.ao-off { color: var(--tp-warning); font-weight: 600; }
@media (max-width: 640px) { .ao-row { grid-template-columns: minmax(0,1fr) 36px; } }
</style>"""


def _picked(search: dict) -> int | None:
    """The taxon chosen in a search field; -1 there is one that is still being imported."""
    return search["taxon_id"] if (search["taxon_id"] or 0) > 0 else None


def open_add_observations(session_factory, event_id: int, *, on_saved: Callable) -> None:
    with session_factory() as s:
        event = s.get(CollectingEvent, event_id)
        if event is None:
            ui.notify("That event no longer exists.", type="negative")
            return
        where = " · ".join(filter(None, (format_place(event), event.event_date)))
        people = [p.full_name for p in event.collectors]
    entries: list[dict] = []        # what was added, in the order of the list

    ui.add_head_html(CSS)
    dlg = ui.dialog().props("persistent")
    with dlg, ui.card().classes("ao-window gap-3 p-4"):
        with ui.column().classes("w-full gap-0"):
            ui.label("Add field occurrences").classes("section-label")
            ui.label(where or f"Event #{event_id}").classes("text-sm").style("color:var(--tp-base-soft)")
        with ui.element("div").classes("ce-form"):
            _, body = form_section("For all of them", "done_all")
            with body, field_grid("ce-g3"):
                by = build_person_field(session_factory, "identifiedBy", used_in=USED_AS_IDENTIFIED_BY,
                                        default_fn=lambda: people[0] if people else None,
                                        initial_value=people[0] if people else None)
                date_in = text_field("dateIdentified", placeholder="YYYY-MM-DD").classes("w-full")
                append_today_pin(date_in, visible_when_empty=False)
                attach_date_validation(date_in, no_future=True)
                stage_in = ui.input("lifeStage", autocomplete=[x for x in LIFE_STAGE_OPTIONS if x]) \
                    .props("outlined dense")
            with body:
                confidential = ui.checkbox("Confidential").props("dense") \
                    .tooltip("Withhold from public export. Local-only flag.")
            _, body = form_section("From iNaturalist", "link")
            with body, ui.row().classes("w-full items-start no-wrap gap-2"):
                links_in = ui.textarea("iNaturalist links, one or several").classes("flex-1") \
                    .props("outlined dense autogrow input-style=max-height:120px")
                look_up = boxed_button("Look up", "travel_explore", lambda: _look_up())
            _, body = form_section("By name", "account_tree")
            with body, ui.row().classes("w-full items-start no-wrap gap-2"):
                with ui.element("div").classes("flex-1 min-w-0"):
                    taxon = build_taxon_search(session_factory, sources=("local", "taxonworks", "plants", "datasets"))
                with ui.element("div").style("width:130px"):
                    qualifier = build_choice_field(IDENTIFICATION_QUALIFIER_OPTIONS, "qualifier")
                boxed_button("Add", "add", lambda: _add_named())
        box = ui.element("div").classes("ao-list")

        with ui.row().classes("w-full justify-end items-center gap-2"):
            note = ready_button.ready_note(lambda: None)
            ui.button("Cancel", on_click=lambda: _cancel()).props("flat no-caps").classes(dialog_keys.ESC)
            save = ui.button("Save all", icon="save", on_click=lambda: _save()).props("no-caps unelevated") \
                .classes("btn-save")

        # ── the list ──
        def _show(e: dict) -> None:
            """One entry; its fields are its own and stay when others come or go."""
            with box:
                e["row"] = ui.element("div").classes("ao-row").props("role=group")
            seen: inat.Observation | None = e["seen"]
            with e["row"]:
                if e["taxon_id"]:
                    with session_factory() as s:
                        name = render_full_name_of(s.get(Taxon, e["taxon_id"]), qualifier=e["qualifier"])
                    ui.html(name).classes("ao-name")
                    e["search"] = None
                else:
                    # iNaturalist's name is not here, or not beyond doubt: the user picks it.
                    with ui.element("div").classes("min-w-0"):
                        e["search"] = build_taxon_search(
                            session_factory, sources=("local", "taxonworks", "plants", "datasets"),
                            placeholder=f"Choose the name for {seen.name or 'this field occurrence'}…")
                        if seen.name:
                            e["search"]["suggest"](seen.name)
                e["count"] = ui.number("count", value=1, min=1, precision=0).props("outlined dense")
                e["sex"] = ui.select(SEX_OPTIONS, label="sex").props("outlined dense")
                ui.button(icon="close", on_click=lambda: _remove(e)) \
                    .props('flat dense round size=sm aria-label="Remove"').tooltip("Remove")
                if seen:
                    off = e["offset"]
                    parts = [f'<a href="{seen.url}" target="_blank" rel="noopener">iNaturalist {seen.id}</a>',
                             f'<span class="{"ao-off" if off.far else ""}">{html.escape(off.place)}</span>',
                             f'<span class="{"ao-off" if off.other_day else ""}">{html.escape(off.time)}</span>']
                    if not e["taxon_id"]:
                        parts.append(f"there: <i>{html.escape(seen.name)}</i>{html.escape(seen.rank_note)}" if seen.name
                                     else "not identified there")
                    if seen.observer:
                        parts.append(f"by {html.escape(seen.observer)}")
                    ui.html(" · ".join(parts)).classes("ao-from")
                    if seen.files:
                        with ui.element("div").classes("ao-files"):
                            e["files"] = build_inat_files(session_factory, seen, small=True)

        def _remove(e: dict) -> None:
            entries.remove(e)
            if e["files"]:
                e["files"]["close"]()
            if e["search"]:
                e["search"]["clear"]()          # no search answers into a deleted row
            with dlg:
                e["row"].delete()
                _check()

        def _add(taxon_id: int | None, qualifier_: str | None = None, seen=None, offset=None) -> None:
            entries.append(e := {"taxon_id": taxon_id, "qualifier": qualifier_, "seen": seen, "offset": offset,
                                 "files": None})
            _show(e)
            _check()

        def _add_named() -> bool:
            if _picked(taxon) is None:
                ui.notify("The taxon is still importing. Wait a moment." if taxon["taxon_id"]
                          else "Choose a taxon first.", type="negative")
                return False
            _add(taxon["taxon_id"], qualifier["get_value"]() or None)
            taxon["clear"]()
            qualifier["set_value"](None)
            return True

        async def _look_up() -> None:
            ids, wrong = inat.read_links(links_in.value or "")
            if wrong or not ids:
                ui.notify(f"Not a link to an iNaturalist observation: {wrong[0]}" if wrong
                          else "Paste a link to an iNaturalist observation.", type="negative")
                return
            listed = {e["seen"].id for e in entries if e["seen"]}
            with session_factory() as s:
                known = {i: what for i in ids if (what := "this list" if i in listed else inat.recorded_as(s, i))}
            asked = [i for i in ids if i not in known]
            look_up.props(add="loading")
            links_in.disable()                  # what is typed now would be overwritten below
            try:
                found, unknown = await inat.fetch(asked) if asked else ([], [])
            except inat.LookupFailed as exc:
                ui.notify(str(exc), type="negative", multi_line=True)
                return                          # the links stay, to try again
            finally:
                if not look_up.is_deleted:
                    look_up.props(remove="loading")
                    links_in.enable()
            if look_up.is_deleted:
                return                          # closed meanwhile
            with session_factory() as s:
                here = s.get(CollectingEvent, event_id)
                matched = [(o, (t := inat.local_taxon(s, o)) and t.id, here and inat.offset(o, here)) for o in found]
            if any(here is None for _, _, here in matched):
                ui.notify("That event no longer exists.", type="negative")
                return
            for o, taxon_id, offset in matched:
                _add(taxon_id, seen=o, offset=offset)
            # What could not be added stays in the field, and why is said.
            left = [i for i in ids if i in unknown or i in known]
            links_in.value = "\n".join(inat.Observation(i, "", None).url for i in left)
            why = [f"{i} is already recorded on {known[i]}" if known[i] != "this list"
                   else f"{i} is already in the list" for i in left if i in known] \
                + [f"iNaturalist has no public observation {i}" for i in unknown]
            if why:
                ui.notify("Not added: " + "; ".join(why) + ".", type="warning", multi_line=True, timeout=10000)

        # ── saving ──
        def _taxon_of(e: dict) -> int | None:
            return e["taxon_id"] or _picked(e["search"])

        def _blockers() -> list[dict]:
            def b(text: str, field: str | None = None) -> dict:
                return {"what": text, "field": field, "text": text}
            out = []
            n = sum(_taxon_of(e) is None for e in entries)
            if n:
                out.append(b(f"{n} without a name" if n > 1 else "One field occurrence has no name"))
            if any(not e["count"].value for e in entries):
                out.append(b("A count is missing"))
            if (links_in.value or "").strip():
                out.append(b("Links that are not looked up yet"))
            out += next((found for e in entries if e["files"] and (found := e["files"]["blockers"]())), [])
            if taxon["taxon_id"] == -1:
                out.append(b("The taxon is still importing"))
            elif taxon["unpicked"]() or (qualifier["get_value"]() and _picked(taxon) is None):
                out.append(b("Choose a taxon for the name you started, or clear it"))
            if not entries and _picked(taxon) is None and not out:
                out.append(b("Nothing added yet"))
            return out

        def _has_content() -> bool:
            return bool(entries or (links_in.value or "").strip() or taxon["taxon_id"] or taxon["unpicked"]())

        def _guard(on: bool) -> None:
            """The warning before the page is closed or loaded anew."""
            if on != guarded[0]:
                guarded[0] = on
                ui.run_javascript(f"window.tpSetScope && window.tpSetScope('Add field occurrences', {str(on).lower()})")

        guarded = [False]

        def _check() -> None:
            _guard(_has_content())
            for e in entries:
                missing = _taxon_of(e) is None
                e["row"].classes(add="ao-row--open") if missing else e["row"].classes(remove="ao-row--open")
            save.set_text(f"Save all ({len(entries)})" if entries else "Save all")
            note(save, *ready_button.summary(_blockers(), []), False)

        def _save() -> None:
            blockers = _blockers()
            if blockers:
                ui.notify(blockers[0]["text"] + ".", type="negative")
                return
            if _picked(taxon):                  # chosen but not added: never dropped
                _add_named()
            try:
                with session_factory() as s, s.begin():
                    person = by["commit"](s)
                    for e in entries:
                        if e["seen"] and (what := inat.recorded_as(s, e["seen"].id)):
                            raise ValueError(f"iNaturalist {e['seen'].id} is already recorded on {what}.")
                        fo = fo_svc.create_field_occurrence(
                            s, collecting_event_id=event_id, taxon_id=_taxon_of(e),
                            identification_qualifier=e["qualifier"], identified_by_id=person,
                            date_identified=(date_in.value or "").strip() or None, sex=e["sex"].value or None,
                            individual_count=int(e["count"].value),
                            life_stage=(stage_in.value or "").strip() or None,
                            confidential=int(confidential.value))
                        if e["seen"]:
                            ext_svc.add_identifier(s, target_kind="field_occurrence", target_id=fo.id,
                                                   value=e["seen"].url)
                        if e["files"]:
                            e["files"]["commit"](s, fo.id)
            except Exception as exc:
                ui.notify(f"Not saved: {exc}", type="negative")
                return
            n = len(entries)
            ui.notify(f"{n} field occurrence{'s' * (n != 1)} saved.", type="positive")
            _guard(False)
            dlg.close()
            on_saved()

        async def _cancel() -> None:
            if _has_content() and not await confirm(
                    title="Discard these field occurrences?", action_label="Discard",
                    body="What you added here is not saved yet."):
                return
            _guard(False)
            dlg.close()

        _check()
        ui.timer(0.5, _check)                   # goes with the window

    def _closed() -> None:
        for e in entries:
            if e["files"]:
                e["files"]["close"]()
        dlg.delete()
    dlg.on_value_change(lambda e: _closed() if not e.value else None)
    dlg.open()
