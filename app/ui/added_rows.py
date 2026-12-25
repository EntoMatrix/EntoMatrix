"""What has been added to a record (identifications, biological associations), shown as bands
across the whole card, directly under its title.

A form is made of framed boxes set into the card; a band has no frame and reaches both edges,
so an entry that is already there is not taken for one more section to fill in. See
docs/design.md "Added entries".
"""
from __future__ import annotations

import html

from nicegui import ui

from app.models import Taxon
from app.services.taxa import render_full_name_of

# The green of what is there; the current identification is filled with it.
CSS = """<style>
.added-list { display: flex; flex-direction: column; margin: -8px -16px 4px;
              width: calc(100% + 32px) !important; max-width: none; align-self: stretch; }
.q-separator:has(+ .added-list:not(.hidden)) { visibility: hidden; }
.added { display: flex; align-items: center; gap: 12px; padding: 8px 16px;
         background: color-mix(in srgb, #22c55e 15%, var(--tp-base-foreground));
         border-bottom: 1px solid var(--tp-base-foreground); }
.added > .q-icon { color: #15803d; } .dark .added > .q-icon { color: #4ade80; }
.added-text { flex: 1; min-width: 0; line-height: 1.35; overflow-wrap: anywhere; }
.added-name { font-size: 1rem; font-weight: 500; }
.added-note { font-size: .8rem; }
.added--current { background: #15803d; color: #fff; padding-block: 12px; }
.added--current .added-name { font-size: 1.15rem; }
.added--current > .q-icon, .dark .added--current > .q-icon,
.added--current .q-btn { color: #fff !important; }
.added--earlier { background: var(--tp-base-muted); padding-block: 5px; }
.added--earlier > .q-icon, .dark .added--earlier > .q-icon { color: var(--tp-base-soft); }
.added--earlier .added-name { font-size: .92rem; font-weight: 400; }
.added-edit { padding: 12px 16px; }
</style>"""


def added_list():
    """The place for the bands; it belongs directly after the separator under a card's title.
    Hide it while it is empty."""
    ui.add_head_html(CSS)
    return ui.element("div").classes("added-list")


def added_row(look: str = ""):
    """One band; ``look``: "current", "earlier" or "". Fill it with an icon, ``added_text``
    and the row's buttons."""
    return ui.element("div").classes("added" + (f" added--{look}" if look else "")).props("role=group")


def added_text(name_html: str, *, above: str = "", below: str = "") -> None:
    with ui.element("div").classes("added-text"):
        if above:
            ui.label(above).classes("added-note")
        ui.html(name_html).classes("added-name")
        if below:
            ui.label(below).classes("added-note")


def taxon_html(session_factory, taxon_id: int, qualifier: str | None, fallback: str) -> str:
    """The name of an associated taxon as every name is written: species in italics, author
    upright."""
    with session_factory() as s:
        taxon = s.get(Taxon, taxon_id)
        return render_full_name_of(taxon, qualifier=qualifier) if taxon else html.escape(fallback)
