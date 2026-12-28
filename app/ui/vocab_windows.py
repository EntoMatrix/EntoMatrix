"""What the sections of Controlled Vocabularies share (#184): the list with its filter, the
window for adding and editing an entry (one form for both), and the merge window.

See docs/design.md "Controlled Vocabularies".
"""
from __future__ import annotations

from typing import Callable

from nicegui import ui

from app.ui import dialog_keys
from app.ui.form_section import boxed_button, form_section
from app.ui.merge_target_list import build_merge_target_list
from app.ui.ready_button import field_outlines, focus_field

_PAGE = 50          # rows shown at once; the filter searches all of them
_ORANGE = "var(--tp-fill-warning)"


# Only what can be read in the table: a column with ``"search": False`` shows a symbol.
_FILTER = """(rows, terms, cols) => rows.filter(r => cols.some(c => c.search !== false &&
    String(r[c.field] ?? '').toLowerCase().includes(String(terms).toLowerCase())))"""


def vocab_list(title: str, help_text: str, add_label: str, *, columns: list[dict],
               load_rows: Callable[[], list[dict]], actions: str, on_add: Callable,
               more: Callable[[], None] | None = None) -> tuple:
    """Heading with "Add …", filter and table, into the current card. ``actions`` are the
    buttons of a row; ``more()`` puts further buttons before "Add …". Returns (table, refresh)."""
    with ui.row().classes("items-center gap-3 mb-1 w-full no-wrap"):
        ui.label(title).classes("section-label shrink-0")
        ui.space()
        search = ui.input(placeholder="Filter…").props("dense outlined clearable debounce=150") \
            .classes("w-56")
        with search.add_slot("prepend"):
            ui.icon("search", size="18px")
        if more:
            more()
        boxed_button(add_label, "add", on_add).classes("shrink-0")
    ui.label(help_text).classes("text-sm").style("color:var(--tp-base-soft)")
    rows = load_rows()
    table = ui.table(columns=[*columns, {"name": "actions", "label": "", "field": "actions",
                                         "align": "right"}],
                     rows=rows, row_key="id", pagination=_PAGE) \
        .classes("w-full mt-1").props("flat dense wrap-cells hide-pagination")
    table.props[":filter-method"] = _FILTER
    table.props["rows-per-page-options"] = [_PAGE]      # one choice = no menu
    table.bind_filter_from(search, "value", backward=lambda v: v or "")
    table.add_slot("body-cell-actions", f'<q-td :props="props" class="whitespace-nowrap">{actions}</q-td>')

    def show_pages() -> None:
        # The page buttons only where there is more than one page.
        table.props(add="", remove="hide-pagination") if len(table.rows) > _PAGE \
            else table.props("hide-pagination")

    def refresh() -> None:
        """Only on a change: an update would take the user back to the first page."""
        new = load_rows()
        if new != table.rows:
            table.rows = new
            show_pages()
            table.update()

    show_pages()
    ui.timer(2.0, refresh)
    return table, refresh


ROW_EDIT = """<q-btn flat dense round icon="edit" size="xs" aria-label="Edit"
    @click="$parent.$emit('edit', props.row)"><q-tooltip>Edit</q-tooltip></q-btn>"""
ROW_MERGE = f"""<q-btn flat dense round icon="merge_type" size="sm" style="color:var(--tp-warning)" aria-label="Merge"
    @click="$parent.$emit('merge', props.row)"><q-tooltip>Merge with another entry</q-tooltip></q-btn>"""
ROW_DELETE = """<q-btn flat dense round icon="delete" size="xs" color="negative" aria-label="Delete"
    @click="$parent.$emit('delete', props.row)"><q-tooltip>Delete</q-tooltip></q-btn>"""


def build_entry_window(session_factory, noun: str, *, build: Callable[[], dict],
                       save: Callable, after: Callable[[], None], before_save=None,
                       width: str = "w-[520px]") -> Callable:
    """The window for a new and for an existing entry.

    ``build()`` puts the form's sections into it and returns ``{"name": the required field,
    "show": fill(row or None), "values": read}``. ``save(session, id or None, values)`` writes.
    ``before_save(values)`` (async) may refuse. Returns ``open(row=None)``."""
    entry: dict = {"id": None}
    scope = "vw-" + noun.replace(" ", "-").replace("/", "")
    with ui.dialog() as dialog, ui.card().classes(f"{width} max-w-full gap-2 {scope}"):
        heading = ui.label().classes("section-label")
        with ui.element("div").classes("ce-form"):
            form = build()
        with ui.row().classes("w-full justify-end items-center gap-2 mt-1"):
            missing = ui.label("A name is needed").classes("text-sm") \
                .style("color:var(--tp-danger)")
            ui.button("Cancel", on_click=dialog.close).props("flat no-caps")
            button = ui.button("Save", on_click=lambda: commit()) \
                .props("no-caps unelevated").classes("btn-save " + dialog_keys.ENTER)
        outlines = field_outlines("." + scope)          # in the window: goes when it goes
    name = form["name"]
    required = name.props["label"]

    def check() -> None:
        empty = not (name.value or "").strip()
        missing.set_visibility(empty)
        button.classes(**{"add" if empty else "remove": "btn-required"})
        outlines([required] if empty else [], [])

    name.on_value_change(check)

    async def commit() -> None:
        values = form["values"]()
        if not (name.value or "").strip():
            focus_field(required)
            return
        if before_save and not await before_save(values):
            return
        try:
            with session_factory() as s, s.begin():
                save(s, entry["id"], values)
        except Exception as exc:
            ui.notify(f"Not saved: {exc}", type="negative", multi_line=True)
            return
        dialog.close()
        after()
        ui.notify(f"{noun[0].upper()}{noun[1:]} {'saved' if entry['id'] else 'added'}.", type="positive")

    def open_window(row: dict | None = None) -> None:
        entry["id"] = int(row["id"]) if row else None
        heading.set_text(f"{'Edit' if row else 'New'} {noun}")
        form["show"](row)
        # Typed text is not sent back to the browser, so a value the field already has here
        # (the entry added just before) would not appear in the window drawn anew.
        for field in dialog.descendants():
            if isinstance(field, ui.input):
                field.update()
        check()
        dialog.open()
        if not row:
            ui.timer(0.25, lambda: focus_field(required, opening=True), once=True)

    return open_window


def build_merge_window(session_factory, noun: str, *, sides: Callable, preview: Callable,
                       merge: Callable, after: Callable[[], None]) -> Callable:
    """The merge window. ``sides(absorb_id)`` → ``({id: label} of all, the same without the
    absorbed one, id to keep that is safe to pre-select or None)``; ``preview`` and ``merge``
    take ``(session, keep_id=, absorb_id=)``; a ValueError of ``preview`` says why the two cannot
    be merged. Returns ``open(row)``."""
    ctx: dict = {"absorb": None, "keep": None, "others": {}, "labels": {}}
    with ui.dialog() as dialog, ui.card().classes("w-[520px] max-w-full gap-2"):
        ui.label(f"Merge {noun}").classes("section-label")
        with ui.element("div").classes("ce-form"):
            _, body = form_section("Deleted", "delete_outline")
            with body:
                absorb_lbl = ui.label().classes("font-semibold text-sm")
            header, body = form_section("Kept, takes over all records", "check_circle_outline")
            with header:
                swap_btn = boxed_button("Swap", "swap_vert", lambda: start(ctx["keep"], ctx["absorb"]))
            with body:
                keep_lbl = ui.label().classes("font-semibold text-sm")
                targets = build_merge_target_list(lambda i: pick(i))
        warning_lbl = ui.label().classes("text-sm text-warning")
        count_lbl = ui.label().classes("text-sm").style("color:var(--tp-base-soft)")
        with ui.row().classes("w-full justify-end gap-2 mt-1"):
            ui.button("Cancel", on_click=dialog.close).props("flat no-caps")
            merge_btn = ui.button("Merge", icon="merge_type", on_click=lambda: commit()) \
                .props("no-caps unelevated") \
                .style(f"background:{_ORANGE} !important; color:var(--tp-on-fill) !important")

    def pick(keep_id: int) -> None:
        ctx["keep"] = keep_id
        targets["show"](ctx["others"], keep_id)
        update()

    def update() -> None:
        keep = ctx["keep"]
        merge_btn.set_enabled(keep is not None)
        swap_btn.set_enabled(keep is not None)
        warning_lbl.set_visibility(False)
        if keep is None:
            keep_lbl.set_text("Choose below")
            count_lbl.set_text("")
            return
        problem = n = None
        note = ""
        try:
            with session_factory() as s:
                found = preview(s, keep_id=keep, absorb_id=ctx["absorb"])
                n, note = found.reference_count, getattr(found, "note", "")
                warning_lbl.set_text(getattr(found, "warning", ""))
                warning_lbl.set_visibility(bool(warning_lbl.text))
        except ValueError as exc:
            problem = str(exc)
        merge_btn.set_enabled(problem is None)
        count_lbl.style(f"color:var({'--tp-danger' if problem else '--tp-base-soft'})")
        # The label of the list, never the bare name: two rows of one name are exactly the
        # case being merged.
        keep_lbl.set_text(ctx["labels"][keep])
        count_lbl.set_text(problem or (note + " " if note else "") + (f"{n} record{'s' * (n != 1)} will change to it. This cannot be undone."
                           if n else "No record uses the deleted entry. This cannot be undone."))

    def start(absorb_id: int, keep_id: int | None = None) -> None:
        labels, others, default = sides(absorb_id)
        keep = keep_id if keep_id in others else default if keep_id is None else None
        ctx.update(absorb=absorb_id, keep=keep, others=others, labels=labels)
        absorb_lbl.set_text(labels.get(absorb_id, "?"))
        targets["show"](others, keep, reset_search=keep_id is None)
        update()

    def commit() -> None:
        try:
            with session_factory() as s, s.begin():
                merge(s, keep_id=ctx["keep"], absorb_id=ctx["absorb"])
        except Exception as exc:
            ui.notify(f"Not merged: {exc}", type="negative", multi_line=True)
            return
        dialog.close()
        after()
        ui.notify("Merged.", type="positive")

    def open_window(row: dict) -> None:
        start(int(row["id"]))
        dialog.open()

    return open_window


def delete_entry(session_factory, delete: Callable, after: Callable[[], None]) -> Callable:
    """Handler of a row's delete button; the service refuses an entry that is in use."""
    def handler(row: dict) -> None:
        try:
            with session_factory() as s, s.begin():
                delete(s, int(row["id"]))
        except Exception as exc:
            ui.notify(f"Not deleted: {exc}", type="warning", multi_line=True)
            return
        after()
        ui.notify("Deleted.", type="positive")
    return handler
