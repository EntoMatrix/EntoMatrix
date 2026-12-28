"""The field for a catalog number, in every form: what all numbers of its namespace begin with stands in front of it and
cannot be deleted, one types the rest (`services/catalog_numbers.py`; docs/design.md "Catalog number prefix")."""
from __future__ import annotations

from nicegui import ui

from app.services import catalog_numbers
from app.ui.form_section import text_field


def build_number_field(label: str, *, placeholder: str = "", tooltip: str = "", hint: str = "") -> dict:
    """``hint``: shown below it as long as a number is entered. Keys: ``box``, ``input``, ``get()`` / ``set(number)`` (the
    whole number, "" = none), ``prefix()``, ``set_prefix(prefix)``, ``say(why, note)`` (why it cannot be used, or None; what else to
    tell)."""
    prefix = [""]
    with ui.element("div").classes("count-in w-full min-w-0") as box:
        field = text_field(label, placeholder=placeholder).classes("w-full")
        # An element of its own: an update of the field would send its value along, over what is being typed (#187).
        with field.add_slot("prepend"):
            shown = ui.label("").classes("number-prefix")
        if tooltip:
            with field:
                ui.tooltip(tooltip)
        note = ui.label("").classes("count-taken-note")

    def get() -> str:
        return catalog_numbers.full(prefix[0], field.value)

    def set_(number: str) -> None:
        field.value = number.removeprefix(prefix[0])

    def set_prefix(new: str) -> None:
        prefix[0] = new
        shown.set_text(new)
        shown.set_visibility(bool(new))

    def say(why: str | None, note_: str = "") -> None:
        text = why or note_ or (hint if get() else "")
        box.classes(**{"add" if why else "remove": "count-taken"})
        note.classes(**{"remove" if why else "add": "count-hint"})
        note.set_text(text)
        note.set_visibility(bool(text))

    # Pasted with its prefix: the field shows at once what is taken for the number.
    field.on("blur", lambda _: field.set_value(catalog_numbers.without_prefix(prefix[0], field.value)))
    set_prefix("")
    say(None)
    return {"box": box, "input": field, "get": get, "set": set_, "prefix": lambda: prefix[0], "set_prefix": set_prefix,
            "say": say}
