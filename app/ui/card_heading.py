"""The heading of a form card, with the icon and colour that mark its kind everywhere."""
from __future__ import annotations

from nicegui import ui

# title → (icon, colour). Leaf and green as for a host in Import & Assign.
_KINDS = {
    "Collecting Event":        ("place", "var(--tp-secondary)"),
    "Biological Associations": ("eco", "var(--tp-leaf)"),
    "Collection object":                ("bug_report", "var(--tp-heading)"),
    "Field occurrence":       ("visibility", "var(--tp-mode-observation)"),
    "Identifications":         ("label", "var(--tp-heading)"),
    "Set identification":      ("label", "var(--tp-heading)"),
    "Collection objects to be labeled": ("bug_report", "var(--tp-heading)"),
}


def card_heading(title: str, classes: str = "") -> None:
    icon, colour = _KINDS[title]
    with ui.row().classes(f"items-center gap-2 no-wrap {classes}"):
        ui.icon(icon, size="20px").style(f"color:{colour}")
        ui.label(title).classes("section-label")
