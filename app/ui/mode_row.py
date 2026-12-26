"""The buttons in the bar below the tabs, for a tab with several ways of working (Specimen
Digitization, Import, Taxonomy). One control for all of them; its look is `.seg-toggle` in `main.py`."""
from __future__ import annotations

from typing import Callable

from nicegui import ui


def build_mode_row(modes: list[tuple[str, str, str, str]], active: str, on_pick: Callable
                   ) -> tuple[ui.row, Callable[[str], None]]:
    """``modes``: (value, label, icon, colour). ``on_pick(value)`` is called on a click and
    decides. Returns the row and ``mark(value)``, which lights the button of that mode."""
    buttons: dict[str, ui.element] = {}

    def mark(value: str) -> None:
        for v, button in buttons.items():
            button.classes(add="active") if v == value else button.classes(remove="active")

    # Full width, so the grey header doesn't show through at its sides (#142).
    with ui.row().classes("app-mode-row w-full") as row:
        with ui.element("div").classes("w-full flex justify-center"):
            with ui.element("div").classes("seg-toggle"):
                for value, label, icon, colour in modes:
                    with ui.element("div").classes("seg-btn").props("tabindex=0 role=button") \
                            .style(f"--seg-color:{colour}") as buttons[value]:
                        if icon:
                            ui.icon(icon).classes("seg-ico")
                        ui.label(label)
                    for event in ("click", "keydown.enter", "keydown.space.prevent"):
                        buttons[value].on(event, lambda _, v=value: on_pick(v))
    mark(active)
    return row, mark
