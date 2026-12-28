"""The field for a catalog number, in every form: what all numbers of its namespace begin with stands in front of it and
cannot be deleted, one types the rest (`services/catalog_numbers.py`; docs/design.md "Catalog number prefix")."""
from __future__ import annotations

from nicegui import ui

from app.services import catalog_numbers
from app.ui.form_section import text_field


def build_number_field(label: str, *, placeholder: str = "", tooltip: str = "", hint: str = "") -> dict:
    """``hint``: shown below it as long as a number is entered. Keys: ``box``, ``input``, ``get()`` / ``set(number)`` (the
    whole number, "" = none), ``prefix()``, ``set_prefix(prefix, whole)`` (``whole``: numbers
    that are taken as they are, without it), ``say(why, note)`` (why it cannot be used, or None; what else to
    tell)."""
    prefix = [""]
    whole: list[frozenset[str]] = [frozenset()]
    rest = [""]             # what is known to stand behind the prefix: never cut, it may begin like the prefix itself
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
        behind = field.value or ""
        if behind.strip() in whole[0]:
            return behind.strip()
        return prefix[0] + behind if behind and behind == rest[0] else catalog_numbers.full(prefix[0], behind)

    def set_(number: str) -> None:
        rest[0] = number.removeprefix(prefix[0])
        field.value = rest[0]

    def tidy() -> None:
        """Pasted with its prefix: the field shows at once what is taken for the number."""
        if (field.value or "") != rest[0] and (field.value or "").strip() not in whole[0]:
            rest[0] = catalog_numbers.without_prefix(prefix[0], field.value)
            field.value = rest[0]

    def show_prefix() -> None:
        shown.set_visibility(bool(prefix[0]) and (field.value or "").strip() not in whole[0])

    def set_prefix(new: str, as_they_are: frozenset[str] = frozenset()) -> None:
        whole[0] = as_they_are
        if new != prefix[0]:
            rest[0] = ""                                # typed in full before its collection was chosen
        prefix[0] = new
        shown.set_text(new)
        show_prefix()

    def say(why: str | None, note_: str = "") -> None:
        text = why or note_ or (hint if get() else "")
        box.classes(**{"add" if why else "remove": "count-taken"})
        note.classes(**{"remove" if why else "add": "count-hint"})
        note.set_text(text)
        note.set_visibility(bool(text))

    field.on("blur", lambda _: tidy())
    field.on_value_change(lambda _: show_prefix())
    set_prefix("")
    say(None)
    return {"box": box, "input": field, "get": get, "set": set_, "prefix": lambda: prefix[0], "set_prefix": set_prefix,
            "say": say}
