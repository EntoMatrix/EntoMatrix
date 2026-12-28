"""otherCatalogNumbers in the forms: the numbers a collection object had elsewhere, each in its namespace
(`services/catalog_numbers.py`). A line to add one and the pills below it, like identifications; all of it is saved with
the form, a complete line that was not added too."""
from __future__ import annotations

import html

from nicegui import ui

from app.services import catalog_numbers
from app.services.vocabularies import namespace_vocab
from app.ui.added_rows import added_list, added_row, added_text
from app.ui.dwc_help import mark
from app.ui.form_section import boxed_button, field_grid
from app.ui.number_field import build_number_field
from app.ui.vocab_field import build_vocab_field


def build_other_numbers(session_factory, *, collection, known=(), object_id: int | None = None, head=None) -> dict:
    """``collection()``: the id of the collection chosen in the form. ``known``: (id, namespace id, namespace, number,
    whether it was given in the app) of the object so far. ``head``: the header of a section of its own; the line to add
    one then opens with a button there, and the section is closed to its heading while there is nothing in it.
    Returns commit(session, co_id) / problem() / texts() / value() / reset() / leave_out(namespace id, number): that one
    is shown elsewhere."""
    rows: list[dict] = [{"id": i, "namespace_id": namespace_id, "namespace": namespace, "number": number, "stays": given}
                        for i, namespace_id, namespace, number, given in known]
    removed: list[int] = []
    left_out: list = [None]

    with ui.element("div").classes("ce-grid ce-g1") as body:
        with field_grid("ce-g11a").classes("items-start") as entry:
            namespace_in = build_vocab_field(session_factory, namespace_vocab, "Namespace",
                                             notes=catalog_numbers.collections_of, on_change=lambda: _namespace_chosen())
            number_in = build_number_field(
                "otherCatalogNumbers",
                tooltip="A catalog number this collection object had in another collection. Its own catalogNumber is not changed.")
            boxed_button("Add catalog number", "add", lambda: _add()).style("height:40px")
        shown = added_list()
    if head is not None:
        entry.set_visibility(False)
        with head:
            opener = boxed_button("Add catalog number", "add", lambda: _open())

    def _open() -> None:
        entry.set_visibility(True)
        opener.set_visibility(False)
        _draw()

    def _namespace_chosen() -> None:
        with session_factory() as s:
            number_in["set_prefix"](catalog_numbers.prefix(s, _namespace_id(s)))

    def _namespace_id(session) -> int | None:
        """None: nothing chosen, or one that is only created with the save."""
        return next((r.id for r in namespace_vocab.list(session) if r.name == namespace_in["get_value"]()), None)

    def _entered() -> dict | None:
        namespace, number = (namespace_in["get_value"]() or "").strip(), number_in["get"]()
        return {"id": None, "namespace": namespace, "number": number, "stays": False} if namespace or number else None

    def _refused() -> str | None:
        """Why the entered number cannot be used in its namespace; said below the field."""
        new, why = _entered(), None
        if new and new["namespace"] and new["number"]:
            if any((r["namespace"], r["number"]) == (new["namespace"], new["number"]) for r in rows):
                why = f"{new['number']} is in the list already"
            else:
                with session_factory() as s:
                    if (namespace := _namespace_id(s)) is not None:
                        why = catalog_numbers.why_not_other(s, namespace, new["number"], co_id=object_id,
                                                            repository_id=collection())
        number_in["say"](why)
        return why

    def problem() -> str | None:
        refused = _refused()
        if typed := namespace_in["unpicked"]():
            return f"Choose the namespace {typed} from its list, or clear it"
        new = _entered()
        if new and not new["namespace"]:
            return f"Choose the namespace of {new['number']}"
        if new and not new["number"]:
            return f"Enter the number of the namespace {new['namespace']}, or clear it"
        return refused

    def _clear() -> None:
        namespace_in["set_value"](None)
        number_in["set"]("")
        number_in["set_prefix"]("")

    def _add() -> None:
        new = _entered()
        why = problem() or (None if new else "Enter a namespace and a number")
        if why:
            ui.notify(f"{why}.", type="warning")
            return
        rows.append(new)
        _clear()
        _draw()

    def _remove(row: dict) -> None:
        rows.remove(row)
        if row["id"] is not None:
            removed.append(row["id"])
        _draw()

    def _draw() -> None:
        there = [r for r in rows if r["id"] is None or (r["namespace_id"], r["number"]) != left_out[0]]
        with session_factory() as s:
            whose = catalog_numbers.collections_of(s)
        shown.clear()
        shown.set_visibility(bool(there))
        if head is not None:
            section = body.parent_slot.parent.parent_slot.parent
            section.classes(**{"remove" if there or entry.visible else "add": "ce-section--closed"})
        with shown:
            for row in there:
                with added_row("earlier"):
                    ui.icon("tag", size="20px")
                    added_text(mark("otherCatalogNumbers", html.escape(row["number"])),
                               note=" · ".join(filter(None, (row["namespace"], whose.get(row["namespace"])))))
                    if row["stays"]:
                        ui.icon("lock", size="18px").classes("mr-2").style("color:var(--tp-base-soft)") \
                            .tooltip("Given in the app. It stays with this collection object.")
                    else:
                        ui.button("", icon="close", on_click=lambda _, r=row: _remove(r)) \
                            .props("flat dense round size=sm color=secondary").tooltip("Remove this number")

    def commit(session, co_id: int) -> None:
        if why := problem():
            raise ValueError(f"{why}.")
        for row_id in removed:
            catalog_numbers.remove_other(session, row_id)
        for row in [*rows, _entered()]:
            if row and row["id"] is None:
                namespace = namespace_vocab.get_or_create(session, row["namespace"])
                catalog_numbers.add_other(session, co_id, namespace.id, row["number"])

    def reset() -> None:
        rows.clear()
        removed.clear()
        _clear()
        _draw()

    def leave_out(namespace_id: int | None, number: str | None) -> None:
        left_out[0] = (namespace_id, number)
        _draw()

    _draw()
    return {"commit": commit, "problem": problem, "reset": reset, "leave_out": leave_out,
            "value": lambda: (list(removed), [r for r in [*rows, _entered()] if r and r["id"] is None]),
            "texts": lambda: [r["number"] for r in [*rows, _entered()] if r and r["number"]]}
