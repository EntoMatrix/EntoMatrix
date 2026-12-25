"""Keep a DB-backed ``ui.select`` live without disturbing whoever is typing in it."""
from __future__ import annotations


def set_options_if_changed(select, options) -> None:
    """``select.set_options(options)``, but only when they differ from what it offers.

    NiceGUI's select drops its typed filter on every new options object (nicegui 2.24.2,
    ``elements/select.js``, ``watch.options``), even an equal one. Pushed by a 2 s timer,
    that puts the FULL list back under the typed text, with another entry on top — and a
    click or Enter takes the wrong record."""
    same = (list(select.options.items()) == list(options.items())
            if isinstance(options, dict) and isinstance(select.options, dict)
            else select.options == options)
    if not same:
        select.set_options(options)
