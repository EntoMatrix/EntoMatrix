"""Biological associations in the forms: the "New association" section (relationship, taxon and qualifier in one row)
and the pills of those added below it. The one content of the card in Digitize and of the window in Records.
"""
from __future__ import annotations

from typing import Callable

from nicegui import ui

from app.config import get_config
from app.services.biological import get_relationship_options, recent_relationship_names
from app.ui.added_rows import added_list, added_row, added_text, taxon_html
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


def build_association_list(session_factory, *, codes: list[str], rows: list[dict], buttons: Callable,
                           remove: Callable | None = None) -> dict:
    """The section and its pills. ``rows``: the caller's own list, changed in place, each with rel_id, rel_name,
    taxon_id, qualifier and taxon_label; ``buttons(row)`` draws what else a pill has. ``remove(index)``: what its ✕ does,
    if more than taking it off the list.

    Keys: ``add()`` (False: it said why not), ``add_entered()`` (True also if nothing is entered), ``missing()`` ((what,
    text) of a half-filled entry), ``entered()``, ``clear()`` (the entry), ``draw()``."""
    entry = build_association_entry(session_factory, codes=codes, on_add=lambda: add())
    relationship, taxon, qualifier = entry["relationship"], entry["taxon"], entry["qualifier"]
    pills = added_list()

    def add() -> bool:
        rel_id, taxon_id = entry["rel_id"](), taxon["taxon_id"]
        why = ("Select a relationship first." if not rel_id
               else "Select an associated taxon first." if not taxon_id
               else "Taxon is still being imported — please wait a moment." if taxon_id == -1 else "")
        if why:
            ui.notify(why, type="warning")
            return False
        rows.append({"rel_id": rel_id, "rel_name": relationship["get_value"](), "taxon_id": taxon_id,
                     "qualifier": qualifier["get_value"](), "taxon_label": taxon["label"] or f"taxon #{taxon_id}"})
        entry["clear"]()
        draw()
        return True

    def missing() -> tuple[str, str] | None:
        rel, taxon_id = relationship["get_value"](), taxon["taxon_id"]
        if taxon_id == -1:
            return "Associated taxon", "The associated taxon is still importing"
        if rel and not taxon_id:
            return "Associated taxon", "Associated taxon is missing"
        if not rel and taxon["unpicked"]() and not taxon_id:
            return "Associated taxon", "Associated taxon is not chosen from the list"
        if not rel and (taxon_id or qualifier["get_value"]()):
            return "Relationship", "Relationship is missing"
        return None

    def _take_off(index: int) -> None:
        rows.pop(index)
        draw()

    def draw() -> None:
        pills.clear()
        pills.set_visibility(bool(rows))
        with pills:
            for i, row in enumerate(rows):
                with added_row("association"):
                    ui.icon("eco", size="20px")
                    added_text(taxon_html(session_factory, row["taxon_id"], row.get("qualifier"), row["taxon_label"]),
                               lead=row["rel_name"])
                    buttons(row)
                    ui.button("", icon="close", on_click=lambda _, ix=i: (remove or _take_off)(ix)) \
                        .props('flat dense round size=sm aria-label="Remove association"')

    draw()
    return {"add": add, "missing": missing, "clear": entry["clear"], "draw": draw,
            "add_entered": lambda: not relationship["get_value"]() or add(),
            "entered": lambda: bool(relationship["get_value"]() or qualifier["get_value"]() or taxon["taxon_id"]
                                    or taxon["unpicked"]())}
