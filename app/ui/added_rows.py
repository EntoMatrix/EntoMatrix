"""What has been added to a record (identifications, biological associations), shown as
outlined pills below the form that adds them.

No part of a form has this shape, so an entry that is already there is not taken for one more
section to fill in. See docs/design.md "Added entries".
"""
from __future__ import annotations

import html

from nicegui import ui

from app.models import Taxon
from app.services.taxa import render_full_name_of

CSS = """<style>
.added-list { display: flex; flex-direction: column; gap: 6px; width: 100%; }
.added { --added: #16a34a; display: flex; align-items: center; gap: 6px; width: 100%; }
.dark .added { --added: #4ade80; }
.added--current, .dark .added--current { --added: var(--tp-secondary); }
.added--earlier, .dark .added--earlier { --added: var(--tp-base-soft); }
.added-pill { display: flex; align-items: center; gap: 9px; min-width: 0; margin-right: auto;
              padding: 5px 16px 5px 10px; border-radius: 24px; border: 1.5px solid var(--added);
              background: color-mix(in srgb, var(--added) 9%, transparent); }
.added-pill > .q-icon { color: var(--added); }
.added-text { min-width: 0; line-height: 1.3; overflow-wrap: anywhere; }
.added-name { font-size: 1rem; font-weight: 500; }
.added-lead { font-weight: 400; margin-right: .35em; color: var(--tp-base-soft); }
.added-note { font-size: .8rem; }
.added--current .added-pill { border-width: 2px; padding-block: 7px;
              background: color-mix(in srgb, var(--added) 14%, transparent); }
.added--current .added-name { font-size: 1.08rem; font-weight: 600; }
.added--earlier .added-pill { border-width: 1px; padding-block: 3px; background: none;
              border-color: color-mix(in srgb, var(--added) 55%, transparent); }
.added--earlier .added-name { font-size: .92rem; font-weight: 400; }
/* The whole line is the pill, buttons included. */
.added--line { padding: 2px 10px 2px 0; border-radius: 24px; border: 1.5px solid var(--added);
              background: color-mix(in srgb, var(--added) 9%, transparent); }
.added--line > .added-pill { border: 0; background: none; }
.added > .q-btn { flex-shrink: 0; }
.added-edit { padding: 10px 0; }
</style>"""


def added_list():
    """The place for the entries, below the form that adds them. Hide it while it is empty."""
    ui.add_head_html(CSS)
    return ui.element("div").classes("added-list")


def added_row(look: str):
    """One entry: an ``added_pill``, then its buttons. ``look``: "current", "earlier", or
    "line" for a pill that holds the buttons too."""
    return ui.element("div").classes(f"added added--{look}").props("role=group")


def added_pill():
    """Holds the entry's icon and ``added_text``."""
    return ui.element("div").classes("added-pill")


def added_text(name_html: str, *, lead: str = "", note: str = "") -> None:
    """The name with ``lead`` before it on the same line and ``note`` below."""
    with ui.element("div").classes("added-text"):
        before = f'<span class="added-lead">{html.escape(lead)}</span>' if lead else ""
        ui.html(before + name_html).classes("added-name")
        if note:
            ui.label(note).classes("added-note")


def taxon_html(session_factory, taxon_id: int | None, qualifier: str | None, fallback: str) -> str:
    """The name of an associated taxon as every name is written: species in italics, author
    upright; ``fallback`` for a partner without a taxon (a specimen, an unnamed observation)."""
    if taxon_id is None:
        return html.escape(fallback)
    with session_factory() as s:
        taxon = s.get(Taxon, taxon_id)
        return render_full_name_of(taxon, qualifier=qualifier) if taxon else html.escape(fallback)
