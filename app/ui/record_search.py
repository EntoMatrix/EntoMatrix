"""What adds records to a permit or project, to a loan or to the set of Batch tools: a search field, and "Add from Explore". Defined once.

It finds what `record_find` finds, shown as in Explore and Records; a click adds. An existing catalog
number typed or scanned stands first and lit, so Enter adds it; several pasted ones are one row.
"""
from __future__ import annotations

import asyncio

from nicegui import ui

from app.services import permits as permits_svc
from app.services import record_find
from app.ui import record_summary as rs
from app.ui.confirm_dialog import confirm
from app.ui.dwc_help import explain
from app.ui.form_section import boxed_button
from app.ui.person_field import _NAV_SCRIPT, keep_cursor, mark_term
from app.ui.taxon_search import _TW_CSS

_LIT = "dropdown-item--active"


def add_assets() -> None:
    """While the page is built: a script added to an open page does not run."""
    ui.add_head_html(_TW_CSS)
    ui.add_head_html(_NAV_SCRIPT)


def add_from_explore(explore_records, on_add, *, to: str, observations: bool = False, why_not: str = "lent") -> None:
    """The button that adds everything filtered in Explore, after asking with the numbers.
    ``explore_records()``: (co_ids, observation_ids), None while nothing is filtered there.
    ``on_add`` as in `build_record_search`. Without ``observations`` field occurrences stay out, and it says so:
    they cannot be ``why_not``."""
    def many(n: int, what: str) -> str:
        return f"{n:,} {what}{'' if n == 1 else 's'}"

    # REVIEW 0.2.1: Takes what Explore shows at this moment. What if the filter there is empty, temporary, or
    # finds field occurrences only?
    async def _ask() -> None:
        found = explore_records()
        if found is None:
            ui.notify("Nothing is filtered in Explore yet.", type="info")
            return
        co_ids, seen = found
        kept_out, seen = ([], seen) if observations else (seen, [])
        if not co_ids and not seen:
            ui.notify("No collection object matches the filters in Explore." if kept_out or not observations else
                      "No record matches the filters in Explore.", type="info")
            return
        what = " and ".join(many(len(ids), name) for ids, name in (
            (co_ids, "collection object"), (seen, "field occurrence")) if ids)
        out = f" {many(len(kept_out), 'field occurrence')} found there cannot be {why_not}." if kept_out else ""
        if await confirm(title="Add from Explore?", action_label="Add", action_color="secondary", enter=True,
                         body=f"{what} filtered in Explore will be added to “{to}”.{out}"):
            on_add(co_ids, seen)
    explain(boxed_button("Add from Explore", "travel_explore", _ask), "Add from Explore",
            "Add all records that are currently selected by the filters in Explore.")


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

    def _take(co_ids: list[int], observation_ids: list[int], problems: list[str] = ()) -> bool:
        for text in problems:
            ui.notify(text, type="warning", timeout=8000)
        listing.style("display:none")
        field.set_value("")                 # before `on_pick`, which may draw the page anew
        return on_pick(co_ids, observation_ids) is not False

    def _row(sure: bool):
        """Enter takes the lit row, and never one that is only like what was typed (`_NAV_SCRIPT`)."""
        return ui.element("div").classes("tw-dropdown-item" + (f" {_LIT}" if sure else "")) \
            .props("" if sure else "data-unsure")

    def _show(text: str) -> None:
        found, problems = _numbers(text)
        several = len(found) + len(problems) > 1 and bool(found)
        with session_factory() as s:
            meant = found[0] if len(found) == 1 and not problems else None
            rows = record_find.find(s, text, repository_id=repository_id, observations=observations, first=meant)
        listing.clear()
        with listing:
            if several:                     # several numbers, not words of one record
                # Beside something unclear a hit may be a word like any other: "Mittenwald 2024 12".
                with _row(sure=not problems) as item:
                    ui.label(f"Add these {len(found)} collection objects" if len(found) > 1 else
                             "Add the one collection object with such a number")
                item.on("click", lambda: _take(found, [], problems))
                for problem in problems:
                    ui.label(problem).classes("tw-dropdown-empty")
            for is_fo, heading in ((False, "Collection objects"), (True, "Field occurrences")):
                some = [r for r in rows if (r.co_id is None) == is_fo]
                if some and observations:
                    ui.label(heading).classes("tw-section-label")
                for r in some:
                    with _row(sure=not is_fo and r.co_id == meant) as item:
                        ui.html(rs.explore_row_html(r))
                    item.on("click", lambda _, r=r: _take(*(([], [r.fo_id]) if r.co_id is None else ([r.co_id], []))))
                if len(some) >= record_find.LIMIT:
                    ui.label("There are more. Type another word.").classes("tw-dropdown-empty")
            if not rows and not several:
                too_many = len(record_find.words_of(text)) > record_find.MAX_WORDS      # not searched: a list
                for line in ["Too many words for a search. Type fewer.", *problems] if too_many else ["Nothing found."]:
                    ui.label(line).classes("tw-dropdown-empty")

    def _not_taken() -> None:
        """Enter that chose nothing: the script swallows it otherwise."""
        if text := (field.value or "").strip():
            ui.notify(f"“{text[:60]}” is not certain to mean what is there. Choose a row from the list."
                      if _numbers(text)[0] else
                      f"“{text[:60]}” is no catalog number of one collection object. Choose a row from the list.",
                      type="warning", timeout=8000)
    field.on("keydown.enter", _not_taken)

    async def _search(e) -> None:
        if st["task"]:
            st["task"].cancel()
        text = (e.value or "").strip()
        if not text:                        # one character may be a whole number: "7"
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
        if listing.default_slot.children and (field.value or "").strip():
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
