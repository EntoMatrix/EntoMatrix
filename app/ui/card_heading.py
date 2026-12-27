"""The heading of a form card, with the icon and colour that mark its kind everywhere."""
from __future__ import annotations

from nicegui import ui

# title → (icon, colour). Leaf and green as for a host in Import & Assign.
_KINDS = {
    "Collecting Event":        ("place", "var(--tp-secondary)"),
    "Biological Associations": ("eco", "rgb(22,163,74)"),
    "Specimen":                ("bug_report", "var(--tp-base-content)"),
    "Field observation":       ("visibility", "var(--mode-observation)"),
    "Identifications":         ("label", "var(--tp-base-content)"),
    "Set identification":      ("label", "var(--tp-base-content)"),
    "Specimens to be labeled": ("bug_report", "var(--tp-base-content)"),
}


def card_heading(title: str, classes: str = "") -> None:
    icon, colour = _KINDS[title]
    with ui.row().classes(f"items-center gap-2 no-wrap {classes}"):
        ui.icon(icon, size="20px").style(f"color:{colour}")
        ui.label(title).classes("section-label")
