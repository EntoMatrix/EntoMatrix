"""The framed section every data-entry form is built from, and its field look.

A form card is a ``ce-form`` grid of sections: icon, title and the section's own actions top
right above a thin line, below it a grid of outlined fields. See docs/design.md "Form sections".
"""
from __future__ import annotations

from typing import Callable

from nicegui import ui

from app.ui.dwc_help import explain

# Added once per page by main.py.
CSS = """<style>
/* Include / Exclude: a boxed button in front of a row */
.boxed-btn.pm-in { color: var(--tp-secondary) !important; border-color: currentColor; }
.boxed-btn.pm-ex { color: var(--tp-danger) !important; border-color: currentColor; }
/* A toggle is one choice: what stands beside it is another one, and needs more room than its own halves. */
.q-btn-toggle + .q-btn-toggle, .q-btn-toggle + .q-btn, .q-btn + .q-btn-toggle { margin-left: 16px; }
.ce-form { display: grid; gap: 8px; width: 100%; }
.ce-trio { display: grid; gap: 8px; grid-template-columns: repeat(3, minmax(0, 1fr)); }
.ce-section {
    border: 1px solid var(--tp-section-border); border-radius: 8px; background: var(--tp-section);
    padding: 6px 12px 12px; min-width: 0; width: 100%;
}
/* The heading: over the whole width of the section, with a line below it. */
.ce-head {
    margin: -6px -12px 10px; padding: 3px 12px; width: calc(100% + 24px); min-height: 37px;
    border-bottom: 1px solid var(--tp-section-border); color: var(--tp-heading);
}
.ce-head--fold { cursor: pointer; border-radius: 7px 7px 0 0; user-select: none; }
.ce-section--closed > .ce-head--fold { border-radius: 7px; }
.ce-head--fold:hover { background: var(--tp-hover); }
.ce-section--closed { padding-bottom: 0; }
.ce-section--closed > .ce-head { border-bottom: 0; margin-bottom: 0; }
.ce-section--actions-last { display: flex; flex-direction: column-reverse; }
.ce-section .q-field__control, .ce-section .pf-selected-display {
    background: var(--tp-base-foreground);
}
/* Quasar only fades a disabled button, which leaves it blue like the clickable ones. */
.ce-section .q-btn.disabled { color: var(--tp-base-soft) !important; opacity: .55 !important; }
.ce-title { font-size: .9rem; font-weight: 500; white-space: nowrap; }
.ce-grid { display: grid; gap: 8px; }
.ce-grid > * { min-width: 0; }
.ce-g1 { grid-template-columns: minmax(0, 1fr); }
.ce-g3 { grid-template-columns: repeat(3, minmax(0, 1fr)); }
.ce-g5 { grid-template-columns: repeat(5, minmax(0, 1fr)); }
.ce-g221 { grid-template-columns: 2fr 2fr 1fr; }
.ce-g212 { grid-template-columns: 2fr minmax(92px, 1fr) 2fr; }
.ce-g32 { grid-template-columns: 3fr 2fr; }
.ce-g11 { grid-template-columns: repeat(2, minmax(0, 1fr)); }
.ce-g11a { grid-template-columns: minmax(0, 1fr) minmax(0, 1fr) auto; }
.ce-g14 { grid-template-columns: minmax(92px, 1fr) 4fr; }
.ce-g241 { grid-template-columns: 2fr 4fr 1fr; }
/* A line of a list that is typed in: a number, its text and the button that removes it. */
.ce-line { grid-template-columns: minmax(230px, 1fr) 4fr auto; align-items: center; }
.ce-name { grid-template-columns: minmax(0, 1fr) 110px; }
@media (max-width: 900px) {
    .ce-trio { grid-template-columns: minmax(0, 1fr); }
    .ce-g5, .ce-g221 { grid-template-columns: repeat(2, minmax(0, 1fr)); }
    .ce-g241 { grid-template-columns: minmax(0, 1fr); }
}
/* A value that stays for the next record (Digitize: the locked collection). */
.field-locked .pf-selected-display, .count-on .q-field.q-field--outlined .q-field__control {
    background: color-mix(in srgb, var(--tp-secondary) 20%, var(--tp-base-foreground)) !important;
    box-shadow: 0 0 0 2px var(--tp-secondary);
}
.lock-in, .count-in { position: relative; }
.lock-in .pf-selected-display { padding-right: 40px; }
.lock-in .pf-selected-label { right: 64px; }
.permit-select.q-field--dense .q-field__control { min-height: 40px; }
.lock-in .permit-select .q-field__control { padding-right: 40px; }
.field-locked .permit-select .q-field__control {
    background: color-mix(in srgb, var(--tp-secondary) 20%, var(--tp-base-foreground)) !important;
    box-shadow: 0 0 0 2px var(--tp-secondary); }
.lock-in > .q-btn { position: absolute; right: 4px; top: 4px; }
/* "+1" in catalogNumber: it changes a value at every save, so it is loud when on. */
.count-in > .count-btn { position: absolute; right: 4px; top: 4px; height: 32px; min-width: 36px;
    color: var(--tp-secondary) !important; font-weight: 700; }
.count-in:has(> .count-btn:not(.hidden)) .q-field__native { padding-right: 36px; }
.count-on > .count-btn { background: var(--tp-secondary) !important; color: var(--tp-on-fill) !important;
    right: 0; top: 0; height: 40px; min-width: 48px; font-size: 1rem; border-radius: 0 4px 4px 0; }
.count-tab { display: none; position: absolute; right: -2px; top: -15px; z-index: 1;
    background: var(--tp-secondary); color: var(--tp-on-fill); font-size: 11px; line-height: 15px;
    font-weight: 700; padding: 0 8px; border-radius: 6px 6px 0 0; }
.count-on .count-tab { display: block; }
.count-taken .q-field.q-field--outlined .q-field__control { box-shadow: 0 0 0 2px var(--tp-danger) !important; }
.count-taken-note { color: var(--tp-danger); font-size: .8rem; font-weight: 500; padding-top: 4px; }
.count-taken-note.count-hint { color: var(--tp-base-soft); font-weight: 400; }
/* The fixed beginning of a catalog number, in line with what is typed behind it. */
.q-field .q-field__prepend:has(> .number-prefix) { padding-right: 2px; }
.q-field .number-prefix { font-size: 14px; line-height: 24px; color: var(--tp-base-soft); white-space: pre; }
.q-field--float .number-prefix { align-self: flex-end; padding-bottom: 2px; }
.count-chip { background: var(--tp-secondary) !important; color: var(--tp-on-fill) !important;
    font-size: 1rem; font-weight: 600; border-radius: 8px; padding: 2px 12px; }
.boxed-btn { flex-shrink: 0; }
.boxed-btn .q-btn__content { flex-wrap: nowrap; }
.boxed-btn { border: 1px solid var(--tp-control-border); border-radius: 8px; padding: 0 6px; }
.boxed-btn.boxed-recommended { border-color: var(--tp-warning); color: var(--tp-warning) !important; }
.boxed-btn.active { background: var(--tp-secondary) !important; color: var(--tp-on-fill) !important; }
/* A warning at the right of a section's heading, beside its actions. */
.head-warning { display: flex; align-items: center; gap: 6px; min-width: 0; padding: 3px 10px; border-radius: 14px;
    border: 1px solid var(--tp-warning); color: var(--tp-warning); font-size: .75rem; font-weight: 500; line-height: 1.25;
    background: color-mix(in srgb, var(--tp-warning) 10%, transparent); }
.head-warning .q-icon { flex: none; }
</style>"""


def form_section(title: str, icon: str, *, actions_last: bool = False, help: str | None = None) -> tuple:
    """A framed form section in the current context. Returns (header, body): the header row
    takes the section's own actions (right-aligned), the body its field grids.

    ``actions_last``: Tab and Enter reach the header's actions after the fields, as an
    "Add" button needs; it looks the same. ``help``: the text of its heading behind the "?"."""
    header, body, frame = _build(title, icon)
    if help:
        explain(header.parent_slot.parent.default_slot.children[1], title, help)
    if actions_last:
        header.parent_slot.parent.move(target_index=1)
        frame.classes(add="ce-section--actions-last")
    return header, body


def _build(title: str, icon: str) -> tuple:
    with ui.element("div").classes("ce-section") as frame:
        with ui.row().classes("ce-head items-center gap-2 no-wrap"):
            ui.icon(icon, size="18px")
            ui.label(title).classes("ce-title")
            ui.space()
            header = ui.row().classes("items-center gap-1 no-wrap min-w-0")
        body = ui.element("div").classes("ce-grid ce-g1")
    return header, body, frame


def collapsed_section(title: str, icon: str, summary_fn: Callable[[], str]) -> tuple:
    """A section that starts closed and then shows ``summary_fn()`` — what its hidden fields
    hold — in its header. Returns (body, refresh); call refresh after setting fields in code."""
    header, body, frame = _build(title, icon)
    with header:
        summary = ui.label().classes("text-sm ellipsis").style("color:var(--tp-base-soft)")
        button = ui.button(icon="expand_more").props(f'flat dense round size=sm aria-label="{title}"')

    def refresh() -> None:
        summary.set_text("" if body.visible else summary_fn())

    def show(is_open: bool) -> None:
        body.set_visibility(is_open)
        button.props(f"icon={'expand_less' if is_open else 'expand_more'}")
        frame.classes(remove="ce-section--closed") if is_open \
            else frame.classes(add="ce-section--closed")
        refresh()

    # The whole bar opens and closes it; a click on the arrow reaches the bar too.
    header.parent_slot.parent.classes("ce-head--fold").on("click", lambda: show(not body.visible))
    body.set_visibility(False)
    frame.classes(add="ce-section--closed")
    return body, refresh


def field_grid(columns: str):
    """A row of fields inside a section body; ``columns`` is one of the ce-g… classes."""
    return ui.element("div").classes(f"ce-grid {columns}")


def text_field(label: str, **kwargs):
    """A plain text field in the forms' one look (outlined, like the dropdown fields)."""
    return ui.input(label, **kwargs).props("outlined dense")


def head_warning(text: str) -> None:
    """A warning pill for the header of a section: what one should know before changing its fields."""
    with ui.element("div").classes("head-warning"):
        ui.icon("warning_amber", size="16px")
        ui.label(text)


def boxed_button(text: str, icon: str, on_click=None):
    return ui.button(text, icon=icon, on_click=on_click) \
        .props("flat no-caps dense").classes("boxed-btn")
