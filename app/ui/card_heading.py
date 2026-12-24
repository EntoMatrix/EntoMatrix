"""The heading of a form card, with the icon and colour that mark its kind everywhere."""
from __future__ import annotations

from nicegui import ui

# title → (icon, classes for its colour). Leaf and green as for a host in Import & Assign.
_KINDS = {
    "Collecting Event":        ("place", "text-sky-600"),
    "Biological Associations": ("eco", "text-green-600"),
    "Identifications":         ("label", "text-violet-500"),
}


def card_heading(title: str, classes: str = "") -> None:
    icon, colour = _KINDS[title]
    with ui.row().classes(f"items-center gap-2 no-wrap {classes}"):
        ui.icon(icon, size="20px").classes(colour)
        ui.label(title).classes("section-label")
