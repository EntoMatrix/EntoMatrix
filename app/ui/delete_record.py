"""The one question before a collection object, a field occurrence or a collecting event is deleted, and the deleting
(`app/services/deleting.py`). It says what goes along, that the number stays used, and whether TaxonWorks has the object."""
from __future__ import annotations

import asyncio
import logging

from nicegui import ui

from app.services import deleting, media as media_svc, taxonworks as tw, tw_compare

_log = logging.getLogger(__name__)
_SOFT = "color:var(--tp-base-soft)"
_TW_SECONDS = 15
ADVICE = ("Delete is meant for records entered by mistake. If a real specimen is lost, destroyed or given away, it's better "
          "to keep the record and set its disposition/move it to another collection.")
_DONE = {deleting.OBJECT: "Collection object", deleting.EVENT: "Collecting event", deleting.OCCURRENCE: "Field occurrence"}


async def on_taxonworks(numbers: tuple[str, ...]) -> tuple[str, bool]:
    """(what the question says, whether it is a warning). Asked now: the app keeps no record of what is there."""
    try:
        index = await asyncio.wait_for(tw_compare.fetch_catalog_index(), _TW_SECONDS)
    except Exception:
        _log.warning("TaxonWorks could not be asked for a number before deleting", exc_info=True)
        return "TaxonWorks did not answer, so it is not known whether it has this collection object.", True
    if any(index.has(n) for n in numbers):
        return ("It is on TaxonWorks, too. The app cannot delete it there: do that on the TaxonWorks website.", True)
    return "It is not on TaxonWorks.", False


async def delete_record(session_factory, kind: str, record_id: int) -> bool:
    """Ask, then delete. True if it was deleted."""
    try:
        with session_factory() as s:
            plan = deleting.plan(s, kind, record_id)
    except ValueError as exc:
        ui.notify(str(exc), type="negative")
        return False
    with ui.dialog() as dlg, ui.card().classes("gap-3").style("max-width:560px"):
        ui.label(f"{plan.name[0].upper()}{plan.name[1:]} cannot be deleted" if plan.refused else f"Delete {plan.name}?") \
            .classes("text-lg font-medium")
        with_event = None
        if plan.refused:
            ui.label(plan.refused).classes("text-sm").style(_SOFT)
        else:
            if kind == deleting.EVENT:
                ui.label(plan.event).classes("text-sm").style("white-space:pre-line")
            if plan.goes:
                ui.label("Deleted with it: " + ", ".join(plan.goes) + ".").classes("text-sm")
            if plan.catalog_number:
                ui.label(f"The number {plan.catalog_number} stays used and is never given to another collection object.") \
                    .classes("text-sm")
            ui.label("This cannot be undone.").classes("text-sm")
            if kind == deleting.OBJECT:
                ui.label(ADVICE).classes("text-sm").style(_SOFT)
            if kind != deleting.EVENT and plan.event_id is not None:
                with_event = ui.checkbox("Also delete its collecting event, nothing else uses it").props("dense") \
                    .classes("text-sm")
                ui.label(plan.event + (f" (with {', '.join(plan.event_goes)})" if plan.event_goes else "")) \
                    .classes("text-xs").style(_SOFT + ";margin:-8px 0 0 28px")
        told = ui.label("Asking TaxonWorks …").classes("text-sm").style(_SOFT)
        ask = bool(kind == deleting.OBJECT and plan.catalog_number and not plan.refused and tw.is_configured())
        told.set_visibility(ask)
        with ui.row().classes("w-full justify-end gap-2"):
            ui.button("Close" if plan.refused else "Cancel", on_click=lambda: dlg.submit(False)).props("flat")
            if not plan.refused:
                go = ui.button("Delete", on_click=lambda: dlg.submit(True)).props("color=negative")

        async def _ask() -> None:
            text, warning = await on_taxonworks(plan.numbers)
            if dlg.is_deleted:
                return
            told.set_text(text)
            if warning:
                told.style("color:var(--tp-warning)")
            go.enable()
        if ask:
            go.disable()                        # until it is known, or known not to be found out
            ui.timer(0.05, _ask, once=True)
    sure = await dlg
    event_too = with_event is not None and with_event.value
    dlg.delete()
    if not sure:
        return False
    try:
        with session_factory() as s, s.begin():
            files = deleting.delete(s, kind, record_id, with_event=event_too, shown=plan)
    except Exception as exc:
        ui.notify(f"Not deleted: {exc}", type="negative")
        return False
    if left := media_svc.delete_unused_files(session_factory, files):
        ui.notify(f"{len(left)} of its files could not be deleted, perhaps another program has them open. They stay in the "
                  f"data folder: {', '.join(left)}", type="warning")
    ui.notify(_DONE[kind] + (" and its collecting event" if event_too else "") + " deleted.", type="positive")
    return True
