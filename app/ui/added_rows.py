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
.added { --added: var(--tp-success); display: flex; align-items: center; gap: 6px; width: 100%;
         padding: 5px 10px; min-height: 40px; border-radius: 24px; border: 1.5px solid var(--added);
         background: color-mix(in srgb, var(--added) 9%, transparent); }
.added--current { --added: var(--tp-secondary); }
.added--earlier { --added: var(--tp-base-soft); background: none; }
.added > .q-icon:first-child { color: var(--added); }
.added-auto { color: var(--tp-base-soft); cursor: help; }
.added > .q-btn { flex-shrink: 0; }
.added-text { flex: 1; min-width: 0; margin-left: 3px; line-height: 1.3; overflow-wrap: anywhere;
              font-size: 1rem; font-weight: 500; }
.added-side { font-weight: 400; color: var(--tp-base-soft); }
/* Scrolled to, it stays clear of the header of the app. */
.added-edit { scroll-margin-top: calc(var(--tp-header-h, 0px) + 8px); }
/* Its form is open above the list. */
.added--editing { background: color-mix(in srgb, var(--added) 24%, transparent); box-shadow: 0 0 0 1.5px var(--added); }
</style>"""


def added_list():
    """The place for the entries, below the form that adds them. Hide it while it is empty."""
    ui.add_head_html(CSS)
    return ui.element("div").classes("added-list")


def added_row(look: str, *, editing: bool = False):
    """One entry, a pill across the line: an icon, ``added_text``, then its buttons.
    ``look``: "association", or for an identification "current" / "earlier".
    ``editing``: it is the one in the form above."""
    return ui.element("div").classes(f"added added--{look}{' added--editing' if editing else ''}").props("role=group")


def added_text(name_html: str, *, lead: str = "", note: str = "") -> None:
    """The name, with ``lead`` before and ``note`` after it, quieter, on the same line."""
    def side(text: str) -> str:
        return f'<span class="added-side">{html.escape(text)}</span>' if text else ""
    ui.html(" ".join(filter(None, (side(lead), name_html, side(note))))).classes("added-text")


def taxon_html(session_factory, taxon_id: int | None, qualifier: str | None, fallback: str) -> str:
    """The name of an associated taxon as every name is written: species in italics, author
    upright; ``fallback`` for a partner without a taxon (a specimen, an unnamed observation)."""
    if taxon_id is None:
        return html.escape(fallback)
    with session_factory() as s:
        taxon = s.get(Taxon, taxon_id)
        return render_full_name_of(taxon, qualifier=qualifier) if taxon else html.escape(fallback)
