"""The one Cancel / <action> confirmation dialog shape, shared by every caller.

Before this existed, each caller (Digitize's mode-switch "Discard unsaved data?",
#173's "Save anyway?") hand-rolled its own near-identical dialog — same structure,
copy-pasted. One place now, so a future tweak (Escape-key handling, button props)
lands everywhere at once instead of drifting between copies.
"""
from __future__ import annotations

from app.ui import dialog_keys
from nicegui import ui


async def confirm(*, title: str, body: str, action_label: str,
                   action_color: str = "negative", enter: bool = False) -> bool:
    """Show a Cancel / *action_label* dialog and return True iff the user chose to
    proceed. Deletes the dialog after resolving (per-action dialog — avoids a timer
    leak, see CLAUDE.md's NiceGUI dialog conventions). ``enter``: Enter chooses it, only for what can be undone."""
    with ui.dialog() as dlg, ui.card():
        ui.label(title).classes("text-lg font-medium")
        ui.label(body).classes("text-sm").style("color:var(--tp-base-soft)")
        with ui.row().classes("w-full justify-end gap-2 mt-2"):
            ui.button("Cancel", on_click=lambda: dlg.submit(False)).props("flat no-caps")
            ui.button(action_label, on_click=lambda: dlg.submit(True)) \
                .props(f"no-caps color={action_color}").classes(dialog_keys.ENTER if enter else "")
    proceed = await dlg
    dlg.delete()
    return bool(proceed)


async def choose(*, title: str, body: str,
                 options: list[tuple[str, str, str]],
                 enter: bool = False) -> str | None:
    """Show a Cancel / option… dialog and return the chosen option's key, or None for
    Cancel (and for Escape / a click outside). ``options`` is ``[(key, label, color)]``,
    rendered left to right; the last one is the solid, recommended action.

    For a stop that has more than one way forward — e.g. Save with a row entered but not
    added: add it, or save without it. ``body`` may hold line breaks. ``enter`` lets the
    Enter key take the last option; only where that is the harmless way on (`dialog_keys`)."""
    with ui.dialog() as dlg, ui.card():
        ui.label(title).classes("text-lg font-medium")
        ui.label(body).classes("text-sm").style(
            "color:var(--tp-base-soft); white-space:pre-line")
        with ui.row().classes("w-full justify-end gap-2 mt-2"):
            ui.button("Cancel", on_click=lambda: dlg.submit(None)).props("flat no-caps")
            for i, (key, label, color) in enumerate(options):
                btn = ui.button(label, on_click=lambda _e, k=key: dlg.submit(k))
                btn.props(f"no-caps color={color}"
                          + ("" if i == len(options) - 1 else " flat"))
                if enter and i == len(options) - 1:
                    btn.classes(dialog_keys.ENTER)
    choice = await dlg
    dlg.delete()
    return choice
