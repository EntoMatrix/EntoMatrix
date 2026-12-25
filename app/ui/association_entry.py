"""The "New association" section: relationship, taxon and qualifier in one row.

Shared by Digitize and the Records edit form. It only holds what is being entered; the
caller's ``on_add`` reads it, stages the association in its own list and calls ``clear``.
"""
from __future__ import annotations

from typing import Callable

from nicegui import ui

from app.config import get_config
from app.services.biological import get_relationship_options, recent_relationship_names
from app.ui.choice_field import build_choice_field
from app.ui.form_section import boxed_button, field_grid, form_section
from app.ui.taxon_search import build_taxon_search
from app.vocab import IDENTIFICATION_QUALIFIER_OPTIONS


def build_association_entry(session_factory, *, codes: list[str], on_add: Callable) -> dict:
    """``codes``: the nomenclatural codes searched, read on each keystroke and changed in
    place by "Show animals too" (empty = all). Returns the three field states, ``rel_id()``
    and ``clear()``."""
    def _relationships() -> dict[str, int]:
        with session_factory() as s:
            return {r.name: r.id for r in get_relationship_options(s)}

    def _recent() -> list[str]:
        with session_factory() as s:
            return recent_relationship_names(s)

    ids = _relationships()

    header, body = form_section("New association", "add_link", actions_last=True)
    with body, field_grid("ce-g241"):
        relationship = build_choice_field(list(ids), "Relationship", recent_fn=_recent)
        with ui.element("div"):
            taxon = build_taxon_search(
                session_factory,
                nomenclatural_codes=codes,
                sources=("local", "taxonworks", "plants", "datasets"),
                placeholder="Type plant or fungus name…",
            )
        qualifier = build_choice_field(IDENTIFICATION_QUALIFIER_OPTIONS, "Qualifier")

    def _on_show_animals(e) -> None:
        codes[:] = [] if e.value else get_config().bio_assoc_default_codes
        taxon["clear"]()

    # Add comes first for the keyboard: it is where Enter in the qualifier leads.
    with header.classes("flex-row-reverse"):
        boxed_button("Add association", "add", lambda: on_add())
        ui.checkbox("Show animals too", on_change=_on_show_animals).props("dense size=sm") \
            .classes("mr-2")

    def _refresh_relationships() -> None:
        """Relationships can be created / renamed / merged / deleted in Controlled
        Vocabularies: re-query so this form never offers a stale one."""
        fresh = _relationships()
        ids.clear()
        ids.update(fresh)
        relationship["set_options"](list(fresh))

    ui.timer(2.0, _refresh_relationships)

    def clear() -> None:
        taxon["clear"]()
        relationship["set_value"](None)
        qualifier["set_value"](None)

    return {"relationship": relationship, "taxon": taxon, "qualifier": qualifier,
            "rel_id": lambda: ids.get(relationship["get_value"]()), "clear": clear}
