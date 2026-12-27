"""The window with the whole observation of a specimen's host, opened from its association.

Entering an association only asks for the host and a qualifier; here everything else can be
filled in. The same fields as an observation has in Records (`observation_form`).
"""
from __future__ import annotations

from nicegui import ui

import app.services.media as media_svc
from app.ui import dialog_keys, ready_button
from app.ui.media_panel import build_media_button
from app.ui.observation_form import build_observation_editor, refuse


def open_field_occurrence_editor(session_factory, fo_id: int, *,
                                 association_id: int | None = None,
                                 on_saved=None) -> None:
    """``association_id``: the association this observation is the object of; the media button is
    then that of the association, which saves at once."""
    dlg = ui.dialog()
    with dlg, ui.card().classes("w-[760px] max-w-full gap-2 fo-window"):
        ui.label("Edit field occurrence").classes("section-label")
        editor = build_observation_editor(
            session_factory, fo_id, framed=False,
            media=association_id and (lambda: build_media_button(
                session_factory, target_kind="biological_association",
                target_id_getter=lambda: association_id, tooltip="Association media")))
        if editor is None:
            dlg.delete()
            ui.notify("Field occurrence not found.", type="negative")
            return

        def _check() -> None:
            found = editor["blockers"]()
            note(save, *ready_button.summary(found, []), False)
            outlines([b["field"] for b in found if b["field"]], [])

        def _save() -> None:
            if refuse(editor["blockers"]()) or not editor["add_entered"]():
                return
            try:
                with session_factory() as s, s.begin():
                    orphans = editor["commit"](s)
            except Exception as exc:
                ui.notify(f"Not saved: {exc}", type="negative")
                return
            media_svc.delete_unused_files(session_factory, orphans)
            ui.notify("Field occurrence saved.", type="positive")
            dlg.close()
            if on_saved:
                on_saved()

        with ui.row().classes("w-full justify-end items-center gap-2 mt-1"):
            note = ready_button.ready_note(lambda: None)
            ui.button("Cancel", on_click=dlg.close).props("flat no-caps")
            save = ui.button("Save", on_click=_save).props("no-caps unelevated") \
                .classes(f"btn-save {dialog_keys.ENTER}")
        outlines = ready_button.field_outlines(".fo-window")
        _check()
        ui.timer(0.5, _check)                   # goes with the window

    # Delete the dialog when it closes, per the timer-leak rule.
    dlg.on_value_change(lambda e: dlg.delete() if not e.value else None)
    dlg.open()
