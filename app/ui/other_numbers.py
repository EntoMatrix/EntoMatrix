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
from app.ui.form_section import boxed_button, field_grid, text_field
from app.ui.vocab_field import build_vocab_field


def build_other_numbers(session_factory, *, known=(), current: str | None = None) -> dict:
    """``known``: (id, namespace, number, whether it was given in the app) of the object so far, ``current`` the one it goes
    by. Returns commit(session, co_id) / problem() / texts() / value() / reset()."""
    rows: list[dict] = [{"id": i, "namespace": namespace, "number": number, "stays": given}
                        for i, namespace, number, given in known if number != current]
    removed: list[int] = []

    with ui.element("div").classes("ce-grid ce-g1"):
        with field_grid("ce-g11a"):
            namespace_in = build_vocab_field(session_factory, namespace_vocab, "Namespace")
            number_in = text_field("otherCatalogNumbers").tooltip(
                "A catalog number this collection object had in another collection. Its own catalogNumber is not changed.")
            boxed_button("Add number", "add", lambda: _add())
        shown = added_list()

    def _entered() -> dict | None:
        namespace, number = (namespace_in["get_value"]() or "").strip(), (number_in.value or "").strip()
        return {"id": None, "namespace": namespace, "number": number, "stays": False} if namespace or number else None

    def problem() -> str | None:
        if typed := namespace_in["unpicked"]():
            return f"Choose the namespace {typed} from its list, or clear it"
        new = _entered()
        if new and not new["namespace"]:
            return f"Choose the namespace of {new['number']}"
        if new and not new["number"]:
            return f"Enter the number of the namespace {new['namespace']}, or clear it"
        return None

    def _clear() -> None:
        namespace_in["set_value"](None)
        number_in.value = ""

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
        shown.clear()
        shown.set_visibility(bool(rows))
        with shown:
            for row in rows:
                with added_row("earlier"):
                    ui.icon("tag", size="20px")
                    added_text(mark("otherCatalogNumbers", html.escape(row["number"])), note=row["namespace"])
                    if not row["stays"]:            # one the app gave stays used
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

    _draw()
    return {"commit": commit, "problem": problem, "reset": reset,
            "value": lambda: (list(removed), [r for r in [*rows, _entered()] if r and r["id"] is None]),
            "texts": lambda: [r["number"] for r in [*rows, _entered()] if r and r["number"]]}
