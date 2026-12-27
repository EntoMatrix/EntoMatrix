"""The Next / Save button that says whether what it stands for is ready.

Blue: ready. Orange outline: something recommended is missing, the button still works. Red
outline: something required is missing, or an entry is half filled in. The text beside the
button names what; "Clear entry" empties a half-filled entry. The empty fields themselves
have an outline in the same colour (``field_outlines``). See docs/design.md.
"""
from __future__ import annotations

import json
from typing import Callable

from nicegui import ui

CSS = """<style>
.btn-save       { background: var(--tp-secondary) !important; color: var(--tp-on-fill) !important; }
.btn-save:hover { background: var(--tp-secondary-hover) !important; }
.btn-save.btn-required, .btn-save.btn-recommended {
    background: transparent !important; box-shadow: inset 0 0 0 1.5px currentColor; }
.btn-save.btn-required:hover, .btn-save.btn-recommended:hover {
    background: color-mix(in srgb, currentColor 10%, transparent) !important; }
.btn-save.btn-required    { color: var(--tp-danger) !important; }
.btn-save.btn-recommended { color: var(--tp-warning) !important; }
.ready-note { display: flex; align-items: center; gap: 6px; flex: 0 1 auto; min-width: 0;
              font-size: .875rem; font-weight: 500; line-height: 1.25; }
.ready-note .q-icon { flex: none; }
.ready-note--required    { color: var(--tp-danger); }
.ready-note--recommended { color: var(--tp-warning); }
</style>"""

_FOCUS_JS = """setTimeout(() => {
  const now = document.activeElement;
  if (%s && now && now.closest('.q-dialog') && now.matches('input, textarea')) return;
  const f = [...document.querySelectorAll('input')].find(e => e.getClientRects().length &&
    !e.readOnly && [e.getAttribute('aria-label'), e.placeholder].some(t => t && t.startsWith(%s)));
  if (f) { f.focus(); f.closest('.q-field').scrollIntoView({block: 'nearest'}); }
}, 150);"""


def focus_field(label: str, *, opening: bool = False) -> None:
    """Put the cursor in the visible field whose label or placeholder starts with ``label``.
    ``opening``: a window that just opened; not if the user is in one of its fields already."""
    ui.run_javascript(_FOCUS_JS % (json.dumps(opening), json.dumps(label)))


def summary(blockers: list[dict], recommended: list[str], *,
            in_view: bool = False) -> tuple[str, str]:
    """(kind, text) for ``ready_note``: what is required comes first, alone. ``in_view``: the
    recommended fields are on the page, outlined, so their number is enough."""
    if len(blockers) == 1:
        return "required", blockers[0]["text"]
    if blockers:
        return "required", "Missing: " + " · ".join(b["what"] for b in blockers)
    if recommended and in_view:
        n = len(recommended)
        return "recommended", (f"{n} recommended fields are empty" if n > 1
                               else "1 recommended field is empty")
    if recommended:
        return "recommended", "Recommended: " + ", ".join(
            [recommended[0], *(r[0].lower() + r[1:] for r in recommended[1:])])
    return "", ""


def field_outlines(scope: str) -> Callable:
    """Outline empty fields inside ``scope`` (a CSS selector). Returns ``show(required,
    recommended)``, each a list of label or placeholder beginnings.

    A style sheet, not a class on the fields: Quasar rewrites a field's classes on focus."""
    sheet = ui.html("").classes("hidden")
    last: list = [None]

    def _rule(fields: list[str], colour: str) -> str:
        if not fields:
            return ""
        has = ", ".join(f'[{a}^="{f}"]' for f in fields for a in ("aria-label", "placeholder"))
        field = f"{scope} .q-field:has({has})"
        return (f"{field} .q-field__control:before, "
                f"{field}.q-field--focused .q-field__control:after "
                f"{{ border-color: var({colour}) !important; }} "
                f"{field} .q-field__label {{ color: var({colour}) !important; }}")

    def show(required: list[str], recommended: list[str]) -> None:
        if last[0] != (required, recommended):
            last[0] = (required, recommended)
            sheet.set_content(f"<style>{_rule(recommended, '--tp-warning')} "
                              f"{_rule(required, '--tp-danger')}</style>")

    return show


def ready_note(on_clear: Callable[[], None]) -> Callable:
    """The text before the button, in the current row. Returns ``show(button, kind, text,
    clearable)``; it touches the page only when something changed."""
    note = ui.element("div").classes("ready-note")
    with note:
        icon = ui.icon("error_outline", size="18px")
        label = ui.label()
    clear = ui.button("Clear entry", on_click=on_clear).props("flat no-caps dense") \
        .classes("boxed-btn shrink-0")
    note.set_visibility(False)
    clear.set_visibility(False)
    last: list = [None]

    def show(button, kind: str, text: str, clearable: bool) -> None:
        if last[0] == (kind, text, clearable):
            return
        last[0] = (kind, text, clearable)
        for k in ("required", "recommended"):
            button.classes(**{"add" if k == kind else "remove": f"btn-{k}"})
            note.classes(**{"add" if k == kind else "remove": f"ready-note--{k}"})
        icon.props(f"name={'error_outline' if kind == 'required' else 'warning_amber'}")
        label.set_text(text)
        note.set_visibility(bool(kind))
        clear.set_visibility(clearable)

    return show
