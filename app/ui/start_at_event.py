"""From a collecting event in Records to Digitize, to add collection objects to it (#203)."""
from __future__ import annotations

from typing import Callable

from nicegui import ui

from app.ui import dialog_keys
from app.ui.form_section import boxed_button

_FOR = {"standard": "One after another, for your own collection.",
        "mounting": "Several at once, with their labels put in the print queue.",
        "visiting": "Held in another collection, or on loan."}


async def _pick_mode(modes: list[tuple[str, str, str, str]], now: str) -> str | None:
    """``modes`` as in the bar of Digitize: (value, label, icon, colour). Enter takes the one that is open there (``now``):
    another one lets go of what is locked."""
    now = now if now in _FOR else "standard"
    with ui.dialog() as dlg, ui.card().classes("mode-window gap-2 w-[520px] max-w-full"):
        ui.label("Add collection objects").classes("text-lg font-medium")
        ui.label("Opens Digitization with this collecting event. How do you want to work?") \
            .classes("text-sm").style("color:var(--tp-base-soft)")
        with ui.element("div").classes("w-full grid items-center gap-x-4 gap-y-2 mt-1") \
                .style("grid-template-columns: max-content 1fr"):
            for value, label, icon, _ in modes:
                if value not in _FOR:                           # field occurrences have a button of their own
                    continue
                boxed_button(label, icon, lambda v=value: dlg.submit(v)) \
                    .classes("w-full" + (f" {dialog_keys.ENTER}" if value == now else ""))
                ui.label(_FOR[value]).classes("text-sm").style("color:var(--tp-base-soft)")
        with ui.row().classes("w-full justify-end"):
            ui.button("Cancel", on_click=lambda: dlg.submit(None)).props("flat no-caps")
    picked = await dlg
    dlg.delete()
    return picked


async def start_at_event(ev_id: int, *, digitize: dict, modes: list, set_mode: Callable[[str], None],
                         show: Callable[[], None]) -> None:
    """``digitize``: the handle of the page. ``set_mode(mode)`` does nothing in the mode that is open, so a locked
    collection, loan or permit stays there; ``show`` opens the page. What is entered there and not saved is never dropped
    from here: that is refused."""
    def busy() -> bool:
        if not digitize["has_entries"]():
            return False
        ui.notify("Digitization holds data that is not saved. Save or clear it first.", type="warning")
        return True

    if busy() or (mode := await _pick_mode(modes, digitize["mode"]())) is None or busy():
        return
    if not digitize["event_exists"](ev_id):                     # said before anything there is changed
        ui.notify("That event no longer exists.", type="warning")
        return
    set_mode(mode)
    if digitize["use_event"](ev_id):
        show()
        ui.notify(f"Collecting event #{ev_id} is chosen.", type="positive")     # with one card at a time it is not in view
