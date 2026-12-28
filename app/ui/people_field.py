"""Several people in one field (recordedBy; people of a permit): person fields, stacked.

The first is an ordinary ``build_person_field``, so with one person — the usual case —
nothing looks or works differently. Once it is filled, a button beside it opens a field for
the next person; clearing that field removes it again, and clearing the first moves the next
person up. The value is one text, "A | B", as Darwin Core writes recordedBy.
"""
from __future__ import annotations

from nicegui import ui

import app.services.persons as persons_svc
from app.models.collecting_event import PEOPLE_SEPARATOR
from app.ui.person_field import build_person_field


def build_people_field(session_factory, label: str, *, used_in, further_label: str,
                       default_fn=None, on_change=None) -> dict:
    """Render into the current context. ``further_label``: label of the second, third … field.

    Returns get_value() → "A | B" or None, set_value(text), commit(session) → [person ids],
    refresh(), set_readonly(bool)."""
    further: list[dict] = []           # {"row": element, "field": person-field handle}
    readonly = [False]

    def _changed() -> None:
        _refresh_button()
        if on_change:
            on_change()

    def _names() -> list[str]:
        return [n for n in (f["get_value"]() for f in [first, *(x["field"] for x in further)]) if n]

    def _first_changed() -> None:
        # The first one was cleared: the next person moves up, never "somebody, then nobody".
        while not first["get_value"]() and further:
            entry = further.pop(0)
            first["set_value"](entry["field"]["get_value"]())
            entry["row"].delete()
        _changed()

    def _further_changed(entry: dict) -> None:
        name = entry["field"]["get_value"]()
        if name and _names().count(name) > 1:
            ui.notify(f"{name} is already listed.", type="info")
            entry["field"]["set_value"](None)
        elif not name:
            further.remove(entry)
            entry["row"].delete()
        _changed()

    def _add(value: str | None = None, *, focus: bool = False) -> None:
        entry: dict = {}
        with rows:
            entry["row"] = ui.element("div").classes("w-full")
            with entry["row"]:
                entry["field"] = build_person_field(
                    session_factory, further_label, used_in=used_in, initial_value=value,
                    on_change=lambda: _further_changed(entry), classes="w-full")
        entry["field"]["set_readonly"](readonly[0])
        further.append(entry)
        _refresh_button()
        if focus:
            ui.run_javascript(
                f"setTimeout(() => getHtmlElement({entry['row'].id})?.querySelector('input')?.focus(), 80)")

    def _refresh_button() -> None:
        rows.set_visibility(bool(further))
        add_button.set_visibility(
            not readonly[0] and bool(first["get_value"]())
            and all(x["field"]["get_value"]() for x in further))

    with ui.element("div").classes("ce-grid ce-g1 w-full"):
        with ui.row().classes("w-full items-center gap-1 no-wrap"):
            first = build_person_field(session_factory, label, used_in=used_in,
                                       default_fn=default_fn, on_change=_first_changed)
            add_button = ui.button(icon="person_add", on_click=lambda: _add(focus=True)) \
                .props('flat dense round size=sm aria-label="Add another person"') \
                .tooltip("Add another person")
        rows = ui.element("div").classes("ce-grid ce-g1")
        rows.set_visibility(False)      # empty, it would still take the grid's gap
    _refresh_button()

    def get_value() -> str | None:
        return PEOPLE_SEPARATOR.join(_names()) or None

    def set_value(value: str | None, names: list[str] | None = None) -> None:
        """``names``: the people one by one, for a stored list; the text alone cannot tell the
        persons "A" and "B" from one old entry "A | B"."""
        for entry in further:
            entry["row"].delete()
        further.clear()
        if names is None:
            with session_factory() as s:
                names = persons_svc.split_people(s, value)
        first["set_value"](names[0] if names else None)
        for name in names[1:]:
            _add(name)
        _refresh_button()

    def commit(session) -> list[int]:
        # Field by field, never through the joined text: a known name can have a "|" in it.
        # Two people typed into one field are still two people.
        return list(dict.fromkeys(
            p.id for n in _names() for p in persons_svc.resolve_people(session, n)))

    def refresh() -> None:
        for f in [first, *(x["field"] for x in further)]:
            f["refresh"]()

    def set_readonly(ro: bool) -> None:
        readonly[0] = ro
        for f in [first, *(x["field"] for x in further)]:
            f["set_readonly"](ro)
        _refresh_button()

    return {"get_value": get_value, "names": _names, "set_value": set_value, "commit": commit,
            "refresh": refresh, "set_readonly": set_readonly}
