"""The list on the right with what the user saved under a name: Explore's favorites, the templates
of the export. One look and one behaviour: a click uses an entry, its ⋮ menu has Set as default,
Rename and Delete."""
from __future__ import annotations

import html
from dataclasses import dataclass
from typing import Callable

from nicegui import ui

from app.ui import dialog_keys


def read_as(element: ui.element, text: str) -> ui.element:
    """The name a screen reader says. Not through ``.props(...)``: it parses the text, and a name
    with a backslash would stop the whole page."""
    element._props["aria-label"] = text
    return element


CSS = """<style>
.ex-fav-rail { position: sticky; top: 8px; }
.ex-fav-hd { font-size: .95rem; font-weight: 600; color: var(--tp-heading); padding: 2px 4px; }
.ex-fav { display: flex; align-items: center; gap: 4px; width: 100%; border-radius: 8px;
          padding: 5px 6px 5px 9px; cursor: pointer; font-size: .86rem; line-height: 1.2;
          border: 1px solid transparent; }
.ex-fav:hover { background: var(--tp-hover); border-color: var(--tp-base-border); }
.ex-fav--on { background: var(--tp-tint); }
.ex-fav > div:has(> .ex-fav-name) { flex: 1; min-width: 0; display: flex; }
.ex-fav-name { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.ex-fav-star { color: var(--tp-warning); flex-shrink: 0; font-size: 1rem; }
.ex-fav-empty { font-size: .78rem; color: var(--tp-base-soft); padding: 2px 6px; line-height: 1.4; }
</style>"""


@dataclass
class Actions:
    """What the menu and the clicks do. ``create``, ``rename``: a ValueError is shown and the window
    stays open. Each writes and commits."""
    entries: Callable[[], list]                  # rows with id, name, is_default
    use: Callable[[int], None]
    create: Callable[[str], None]
    rename: Callable[[int, str], None]
    delete: Callable[[int], None]
    set_default: Callable[[int | None], None]
    refuse: Callable[[], str | None] = lambda: None    # why there is nothing to save


def ask_name(heading: str, value: str, save: Callable[[str], None], after: Callable[[], None], *, done: str = "",
             hint: str = "") -> None:
    """The window for a name. ``save``: a ValueError is shown and the window stays open; then ``after()``. It belongs
    to the page: asked for from a menu, it would only be there while the menu is open."""
    with ui.context.client, ui.dialog() as dlg, ui.card().classes("gap-2 min-w-[320px]"):
        ui.label(heading).classes("text-sm font-medium")
        if hint:
            ui.label(hint).classes("text-xs").style("color:var(--tp-base-soft)")
        name = ui.input("Name", value=value).props("outlined dense autofocus").classes("w-full")

        def on_save() -> None:
            try:
                save(name.value)
            except ValueError as e:
                ui.notify(str(e), type="warning")
                return
            if done:
                ui.notify(done, type="positive")
            dlg.close()
            after()
        with ui.row().classes("w-full justify-end gap-2"):
            ui.button("Cancel", on_click=dlg.close).props("flat dense no-caps")
            ui.button("Save", on_click=on_save).props("dense no-caps unelevated").classes(dialog_keys.ENTER)
    dlg.on_value_change(lambda e: dlg.delete() if not e.value else None)
    dlg.open()


def build_saved_rail(rail: ui.element, do: Actions, *, title: str, noun: str, empty: str, save_label: str,
                     save_hint: str = "", default_hint: str, mark: Callable[[int], str | None] = lambda _: None,
                     below: Callable[[], None] | None = None,
                     before_save: Callable[[], None] | None = None) -> Callable[[], None]:
    """Fills ``rail``; returns ``refresh``. ``mark(id)``: None, or the entry is the one in use, with
    this text after its name. ``before_save`` and ``below`` draw their own things there."""

    def save_new() -> None:
        if reason := do.refuse():
            ui.notify(reason, type="warning")
            return
        ask_name(save_label, "", do.create, refresh, done=f"{noun.capitalize()} saved.", hint=save_hint)

    def then_refresh(action: Callable, *args) -> None:
        action(*args)
        refresh()

    def refresh() -> None:
        rail.clear()
        entries = do.entries()
        with rail:
            ui.html(f'<div class="ex-fav-hd">★ {html.escape(title)}</div>')
            if not entries:
                ui.html(f'<div class="ex-fav-empty">{html.escape(empty)}</div>')
            for entry in entries:
                in_use = mark(entry.id)
                row = ui.element("div").classes("ex-fav" + (" ex-fav--on" if in_use is not None else ""))
                with row:
                    if entry.is_default:
                        ui.html('<span class="ex-fav-star material-icons" '
                                f'title="{html.escape(default_hint)}">star</span>')
                    name_html(entry.name, in_use or "")
                    row.on("click", lambda _, i=entry.id: do.use(i))
                    with read_as(ui.button(icon="more_vert").props("flat dense round size=xs"),
                                 f"Menu of {entry.name}").on("click.stop", lambda: None), ui.menu().props("auto-close"):
                        ui.menu_item("Unset default" if entry.is_default else "Set as default",
                                     lambda i=entry.id, d=entry.is_default: then_refresh(
                                         do.set_default, None if d else i))
                        ui.menu_item("Rename", lambda i=entry.id, n=entry.name: ask_name(
                            f"Rename {noun}", n, lambda new: do.rename(i, new), refresh, hint=save_hint))
                        ui.menu_item("Delete", lambda i=entry.id: then_refresh(do.delete, i))
            if before_save:
                before_save()
            ui.button(save_label, icon="star_border", on_click=save_new) \
                .props("flat dense no-caps size=sm").classes("mt-1 self-start")
            if below:
                below()
    return refresh


def name_html(name: str, after: str = "") -> None:
    text = html.escape(name)
    ui.html(f'<span class="ex-fav-name" title="{text}">{text}{html.escape(after)}</span>')
