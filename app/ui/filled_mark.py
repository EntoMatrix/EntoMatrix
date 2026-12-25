"""The small grey wand on a field whose value the app filled in, not the user.

It says on hover where the value came from, and goes as soon as the value is another one.
Only where that is not obvious: not for "pinned", nor for a value a pin button inserted.
"""
from __future__ import annotations

from contextlib import contextmanager

from nicegui import ui

CSS = """<style>
.filled-wrap { position: relative; align-self: center; }
.filled-mark { position: absolute; top: -7px; right: 6px; z-index: 2; font-size: 14px;
               padding: 0 2px; border-radius: 4px; cursor: help;
               color: var(--tp-base-soft); background: var(--tp-base-foreground); }
</style>"""


def filled_mark(why: str):
    """The wand, hidden, on the current parent (which needs the class ``filled-wrap``)."""
    ui.add_head_html(CSS)
    with ui.icon("auto_fix_high").classes("filled-mark") as mark:
        ui.tooltip(why)
    mark.set_visibility(False)
    return mark


@contextmanager
def filled_field(why: str, value, current):
    """Wrap one field that starts with ``value``; the wand shows while ``current()`` is it."""
    with ui.element("div").classes("filled-wrap w-full"):
        yield
        if value:
            mark = filled_mark(why)
            ui.timer(0.3, lambda: mark.set_visibility(current() == value))
