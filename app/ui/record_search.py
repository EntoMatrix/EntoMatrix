"""The search field that adds records: to a permit or project, to a loan. One field, defined once.

It finds what `record_find` finds, shown as in Explore and Records; a click adds. An existing catalog
number typed or scanned stands first and lit, so Enter adds it; several pasted ones are one row.
"""
from __future__ import annotations

import asyncio

from nicegui import ui

from app.services import permits as permits_svc
from app.services import record_find
from app.ui import record_summary as rs
from app.ui.person_field import _NAV_SCRIPT, keep_cursor, mark_term
from app.ui.taxon_search import _TW_CSS

_LIT = "dropdown-item--active"


def add_assets() -> None:
    """While the page is built: a script added to an open page does not run."""
    ui.add_head_html(_TW_CSS)
    ui.add_head_html(_NAV_SCRIPT)


def build_record_search(session_factory, on_pick, *, repository_id: int | None = None,
                        observations: bool = False):
    """``on_pick(co_ids, observation_ids)`` returns False if it refused any. ``repository_id``: only of
    that collection. Returns the input and ``add()``, for a form that is saved while something is still
    typed: it adds what is certainly meant, catalog numbers, else says so and returns False."""
    st: dict = {"task": None, "left": False}
    label = "Search collection objects" + (" and field occurrences" if observations else "") + " to add"
    with ui.element("div").classes("tw-search-wrap w-full").style("position:relative"):
        field = ui.input(label, placeholder="catalog number, taxon, locality, date, person") \
            .props("outlined dense clearable autocomplete=off").classes("w-full")
        with field.add_slot("prepend"):
            ui.icon("search")
        listing = ui.element("div").classes("tw-dropdown")
        keep_cursor(listing)

    def _numbers(text: str) -> tuple[list[int], list[str]]:
        with session_factory() as s:
            return permits_svc.find_catalog_numbers(s, text, repository_id=repository_id)

    def _take(co_ids: list[int], observation_ids: list[int]) -> bool:
        listing.style("display:none")
        field.set_value("")                 # first: `on_pick` may draw the page anew
        return on_pick(co_ids, observation_ids) is not False

    def _show(text: str) -> None:
        found, problems = _numbers(text) if len(text.split()) > 1 or "," in text or ";" in text else ([], [])
        with session_factory() as s:
            rows = record_find.find(s, text, repository_id=repository_id, observations=observations)
        listing.clear()
        with listing:
            if len(found) > 1:              # several numbers, not words of one record
                with ui.element("div").classes(f"tw-dropdown-item {_LIT}") as item:
                    ui.label(f"Add these {len(found)} collection objects")
                item.on("click", lambda: _take(found, []))
                for problem in problems:
                    ui.label(problem).classes("tw-dropdown-empty")
            kind = None
            for r in rows:
                if observations and kind != (is_fo := r.co_id is None):
                    kind = is_fo
                    ui.label("Field occurrences" if is_fo else "Collection objects").classes("tw-section-label")
                exact = r.co_id is not None and r.catalog == text and sum(x.catalog == text for x in rows) == 1
                with ui.element("div").classes("tw-dropdown-item" + (f" {_LIT}" if exact else "")) as item:
                    ui.html(rs.explore_row_html(r))
                item.on("click", lambda _, r=r: _take(*(([], [r.fo_id]) if r.co_id is None else ([r.co_id], []))))
            if len([r for r in rows if r.co_id is not None]) >= record_find.LIMIT:
                ui.label("There are more. Type another word.").classes("tw-dropdown-empty")
            if not rows and len(found) < 2:
                ui.label("Nothing found.").classes("tw-dropdown-empty")

    async def _search(e) -> None:
        if st["task"]:
            st["task"].cancel()
        text = (e.value or "").strip()
        if len(text) < 2:
            listing.style("display:none")
            listing.clear()
            mark_term(listing, text)
            return

        async def _do() -> None:
            await asyncio.sleep(0.2)
            if listing.is_deleted:
                return
            _show(text)
            mark_term(listing, text)
            if not st["left"]:
                listing.style("display:block")
        st["task"] = asyncio.create_task(_do())
    field.on_value_change(_search)

    async def _blur() -> None:
        st["left"] = True
        await asyncio.sleep(0.2)
        if st["left"] and not listing.is_deleted:
            listing.style("display:none")

    def _focus() -> None:
        st["left"] = False
        if listing.default_slot.children and len((field.value or "").strip()) > 1:
            listing.style("display:block")
    field.on("blur", _blur)
    field.on("focus", _focus)

    def add() -> bool:
        found, problems = _numbers(field.value or "")
        if problems or not found:
            ui.notify(f"“{(field.value or '').strip()}” is not added yet: choose it from the list, "
                      "or empty the field.", type="warning", timeout=8000)
            return False
        return _take(found, [])
    return field, add
