"""Import / Export → Export: a table of specimens with the columns the user chose, or their pictures
and files (`export_media`; docs/export.md).

The header of the table is the editor: one cell per column with the field's name, its alias and an
example. Fields are added from the list below it. The service is `table_export`.
"""
from __future__ import annotations

import asyncio
import html
from dataclasses import replace
from datetime import datetime
from typing import Callable

from nicegui import ui

from app.services import export_templates as templates, permit_report, table_export as svc
from app.services.table_export import Column
from app.ui import save_to, saved_rail
from app.ui.dwc_help import explain, mark
from app.ui.export_media import build_export_media
from app.ui.form_section import boxed_button, form_section
from app.ui.saved_rail import Actions, build_saved_rail, read_as

CSS = """<style>
.xt { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(190px, 100%), 1fr)); gap: 8px 0; width: 100%; }
.xt-c { position: relative; min-width: 0; margin-right: -1px; cursor: grab; background: var(--tp-base-foreground);
        border: 1px solid var(--tp-control-border); }
.xt-c:hover { background: var(--tp-hover); }
.xt-c.xt-drag { opacity: .35; }
.xt-c.xt-before::before, .xt-c.xt-after::after { content: ""; position: absolute; top: -3px; bottom: -3px; width: 4px;
        border-radius: 2px; background: var(--tp-secondary); z-index: 2; }
.xt-c.xt-before::before { left: -3px; } .xt-c.xt-after::after { right: -3px; }
.xt-f { display: flex; align-items: center; gap: 2px; padding: 3px 2px 3px 8px; font-size: .82rem; font-weight: 600;
        color: var(--tp-heading); border-bottom: 1px solid var(--tp-base-border); }
.xt-f > div:first-child { flex: 1; min-width: 0; overflow-wrap: anywhere; line-height: 1.25; }
.xt-a { padding: 6px; }
.xt-a .q-field__control, .xt-a .q-field__marginal { height: 30px !important; min-height: 30px !important;
        background: transparent !important; }
.xt-a .q-field__control { padding: 0 8px !important; }
.xt-a .q-field__native { padding: 0 !important; font-size: .86rem; cursor: text; }
.xt-plain .xt-a { opacity: .45; }
.xt-twice { box-shadow: inset 0 0 0 2px var(--tp-danger); }
.xt-e { padding: 3px 8px 4px; font-size: .78rem; color: var(--tp-base-soft); border-top: 1px solid var(--tp-base-border);
        white-space: nowrap; overflow: hidden; text-overflow: ellipsis; min-height: 25px; }
.xa-row { display: grid; grid-template-columns: 128px minmax(0, 1fr); gap: 6px 10px; align-items: baseline; width: 100%; }
.xa-g { font-size: .82rem; font-weight: 600; color: var(--tp-heading); }
.xa { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
.xa-f { border: 1px solid var(--tp-control-border); border-radius: 13px; padding: 2px 10px; font-size: .82rem;
        cursor: pointer; color: var(--tp-secondary); background: var(--tp-base-foreground); }
.xa-f:hover { background: var(--tp-hover); }
.xt-own { font-weight: 400; color: var(--tp-base-soft); }
.xt-find .q-field__control, .xt-find .q-field__marginal { height: 28px !important; min-height: 28px !important; }
@media (max-width: 900px) { .xa-row { grid-template-columns: minmax(0, 1fr); } }
</style>
<script>
(function () {                       // dragging a column; in an alias the mouse selects text instead
  let from = null;
  const cell = e => e.target.closest && e.target.closest('.xt-c');
  const clear = () => document.querySelectorAll('.xt-before, .xt-after').forEach(
      c => c.classList.remove('xt-before', 'xt-after'));
  document.addEventListener('mousedown', e => { const c = cell(e); if (c) c.draggable = e.target.tagName !== 'INPUT'; });
  document.addEventListener('dragstart', e => { const c = cell(e); if (!c) return;
    from = +c.dataset.at; c.classList.add('xt-drag'); e.dataTransfer.effectAllowed = 'move';
    e.dataTransfer.setData('text/plain', ''); });
  document.addEventListener('dragend', () => { from = null; clear();
    document.querySelectorAll('.xt-drag').forEach(c => c.classList.remove('xt-drag')); });
  document.addEventListener('dragover', e => { const c = cell(e); if (from === null || !c) return;
    e.preventDefault(); clear(); const r = c.getBoundingClientRect();
    c.classList.add(e.clientX > r.left + r.width / 2 ? 'xt-after' : 'xt-before'); });
  document.addEventListener('drop', e => { const c = cell(e); if (from === null || !c) return;
    e.preventDefault(); let to = +c.dataset.at + (c.classList.contains('xt-after') ? 1 : 0);
    if (from < to) to--;
    if (to !== from) emitEvent('tp_export_move', [from, to]); });
})();
</script>"""

# What is no Darwin Core term says itself what it is.
_OWN_TEXT = {
    "collectionName": "The full name of the collection.",
    "lifeStageHistory": "For reared collection objects: the earlier stages with their dates.",
    "administrativeRegion": "The level between province and county, e.g. a Regierungsbezirk.",
    "externalLinks": "The links of the collection object, e.g. to iNaturalist.",
    "tags": "All tags of the collection object and of its collecting event.",
}
KINDS = {"xlsx": "Excel", "csv": "CSV"}
WHAT = {"table": "Writes records into a table, one row each, with the columns you choose. "
                 "Nothing in the database is changed.",
        "files": "Copies pictures and other files into a folder and gives them readable names. "
                 "Nothing in the database is changed."}


def _n(n: int, one: str, many: str | None = None) -> str:
    return f"{n:,} {one if n == 1 else many or one + 's'}"


def build_export_tab(session_factory, *, open_explore: Callable[[], None],
                     explore_specimens: Callable[[], list[int] | None],
                     explore_observations: Callable[[], list[int] | None]) -> dict:
    """``explore_specimens()``: what is filtered in Explore now, None while nothing is.
    Returns ``on_shown`` and ``take(title, read, report)``: the next time it is shown, offer the records of
    ``read(session)`` = (collection objects, field occurrences), those of a permit or a loan.
    ``report``: (name, function that draws it into the page), a third thing to export beside `WHAT`."""
    ui.add_head_html(CSS)
    ui.add_head_html(saved_rail.CSS)
    # "template": the id of a saved one or the name of a ready-made one, with what it held.
    st: dict = {"columns": [], "template": None, "kept": None, "example": {}, "counted": None, "attributes": [],
                "opened": False, "turn": 0, "busy": False,
                "given": None}         # what `take` brought: title, read, ids, and what Explore had then

    def _with(fn):
        with session_factory() as s:
            return fn(s)

    def _write(fn) -> None:
        with session_factory() as s, s.begin():
            fn(s)

    # ── the page ──────────────────────────────────────────────────────────────
    with ui.element("div").classes("w-full max-w-[88rem] mx-auto flex flex-col lg:flex-row flex-nowrap gap-4 "
                                   "items-start pt-2 pb-16"):
        with ui.card().classes("flex-1 min-w-0 w-full shadow-sm"):
            ui.label("Export").classes("text-lg font-semibold")
            intro = ui.label(WHAT["table"]).classes("text-sm").style("color:var(--tp-base-soft)")
            what = ui.toggle({"table": "Table", "files": "Pictures and files"}, value="table") \
                .props("no-caps dense unelevated padding='6px 14px'")
            with ui.element("div").classes("ce-form") as records_form:
                _, body = form_section("Records", "filter_alt")
                with body:
                    with ui.row().classes("items-center gap-3"):
                        which = ui.toggle({"set": "Filtered in Explore", "all": "All collection objects"}, value="all") \
                            .props("no-caps dense unelevated padding='4px 12px'")
                        boxed_button("Open Explore", "travel_explore", open_explore)
                    with ui.row().classes("items-center gap-x-6 gap-y-1"):
                        records = ui.checkbox("Leave out confidential collection objects, events and collectors", value=True) \
                            .props("dense")
                        hidden_taxa = ui.checkbox("Leave out confidential taxa", value=True).props("dense")
                        observations = ui.checkbox("Also the field occurrences").props("dense")
            with ui.column().classes("w-full gap-4") as as_table:
                with ui.element("div").classes("ce-form"):
                    head, body = form_section("Table", "table_rows")
                    explain(head, "Table", "The header of the file. Drag a column by its name to move it, or press "
                                           "Alt+← or Alt+→ in its alias. The last line is an example.",
                            "* is no Darwin Core term.")
                    with head:
                        ui.button("Clear", icon="backspace", on_click=lambda: _use([], None)) \
                            .props("flat dense no-caps size=sm")
                    with body:
                        table = ui.element("div").classes("w-full")
                    head, body = form_section("Add a field", "add")
                    with head:
                        search = ui.input(placeholder="Find a field").props(
                            'dense borderless clearable aria-label="Find a field"').classes("xt-find").style("width:150px")
                    with body:
                        pick = ui.column().classes("w-full gap-2")
                with ui.row().classes("items-center gap-3"):
                    note = ui.label().classes("text-sm").style("color:var(--tp-warning)")
                    again = boxed_button("Count again", "refresh", lambda: _count())
                    again.set_visibility(False)
                with ui.row().classes("w-full items-center justify-end gap-3"):
                    wrong = ui.label().classes("text-sm").style("color:var(--tp-danger)")
                    ui.label("Header").classes("text-sm")
                    header = ui.toggle(svc.HEADERS, value="alias").props("no-caps dense unelevated padding='6px 10px'")
                    kind = ui.toggle(KINDS, value="xlsx").props("no-caps dense unelevated padding='6px 14px'")
                    explain(kind, "Excel or CSV", "CSV is for other programs: columns split by commas, decimal points. "
                                                  "A German Excel does not split it by itself; choose Excel for that.")
                    go = ui.button("Export", icon="save_alt").props("no-caps").classes("btn-save")
            with ui.column().classes("w-full gap-4") as as_files:
                media = build_export_media(session_factory)
            as_files.set_visibility(False)
            as_report = ui.column().classes("w-full gap-4")
            as_report.set_visibility(False)
        rail = ui.column().classes("ex-fav-rail w-full lg:w-56 shrink-0 gap-1")

    # ── the specimens ─────────────────────────────────────────────────────────
    def _choice(found: list[int] | None) -> dict:
        """What is chosen now, for `table_export.select`. ``found``: the specimens in Explore."""
        if which.value == "given":
            objects, seen = st["given"]["ids"]
            return dict(co_ids=objects, observation_ids=seen if observations.value else [],
                        leave_out_records=records.value, leave_out_taxa=hidden_taxa.value)
        filtered = which.value == "set"
        ids = found if filtered else None
        if filtered and ids is None:           # never "all", when the filter is gone meanwhile
            ids = []
        seen: list[int] | None = []
        if observations.value:
            seen = (explore_observations() or []) if filtered else None
        return dict(co_ids=ids, observation_ids=seen, leave_out_records=records.value,
                    leave_out_taxa=hidden_taxa.value)

    def _numbers(selection) -> tuple:
        """What the page says. An export must hold just this."""
        return (len(selection.records), selection.left_out, selection.confidential, selection.nameless,
                selection.no_consent)

    def _tell(selection) -> None:
        total = len(selection.records)
        parts = [f"{_n(total, 'row')}."]
        if selection.left_out:
            parts.append(f"{selection.left_out:,} confidential left out.")
        if selection.confidential:
            parts.append(f"{selection.confidential:,} confidential in the file, marked in a last column.")
        if selection.nameless:
            parts.append(f"{selection.nameless:,} without the collectors’ names (see Settings).")
        if selection.no_consent:
            parts.append(f"{selection.no_consent:,} left out: a collector has not consented (see Settings).")
        note.set_text(" ".join(parts))
        note.style(f"color:var(--tp-{'warning' if len(parts) > 1 else 'base-soft'})")

    async def _count(found: list[int] | None = None, *, asked: bool = False) -> None:
        """In a thread, as it reads every specimen; if asked again meanwhile, only the last counts."""
        found = found if asked else explore_specimens()
        st["counted"], st["turn"] = None, st["turn"] + 1
        turn = st["turn"]
        given = {"given": f"{st['given']['title']} ({sum(map(len, st['given']['ids'])):,})"} if st["given"] else {}
        which.set_options(given | {"set": "Filtered in Explore" + (f" ({len(found):,})" if found is not None else ""),
                           "all": "All records" if observations.value else "All collection objects"}, value=which.value)
        which._props["options"][len(given)]["disable"] = found is None        # nothing is filtered there
        ui.element.update(which)            # not its own, which writes the options anew
        choice = _choice(found)
        if what.value == "files":
            await media["count"](choice)
            return
        go.disable()
        again.set_visibility(False)
        note.set_text("Counting …")
        note.style("color:var(--tp-base-soft)")

        def read(s):
            selection = svc.select(s, **choice)
            return selection, _numbers(selection), svc.example(s, selection), svc.attributes(s)
        try:
            selection, numbers, example, attributes = await asyncio.to_thread(_with, read)
            if turn != st["turn"]:
                return
            there, gone = _with(lambda s: svc.still_there(s, st["columns"]))     # those of now, not of before
        except Exception as e:                 # said here; otherwise it would count for ever
            if turn == st["turn"]:
                note.set_text(f"The records could not be counted: {e}")
                note.style("color:var(--tp-danger)")
                again.set_visibility(True)
            return
        offered, st["attributes"] = st["attributes"], attributes
        st.update(counted=numbers, example=example, columns=there)
        _tell(selection)
        if gone:
            _say_gone(gone)
            _draw()
        else:                                  # the table stays: somebody may be typing an alias
            if attributes != offered:
                _draw_pick()
            for column, shown in zip(st["columns"], st["examples"]):
                shown.set_text(_example(column))
            _check()

    def _example(column: Column) -> str:
        value = st["example"].get(column.field)
        return "" if value is None else str(value)

    # ── the columns ───────────────────────────────────────────────────────────
    def _use(columns: list[Column], template, head: str | None = None) -> None:
        st.update(columns=list(columns), template=template)
        if head:
            header.value = head
        st["kept"] = (list(columns), header.value) if template is not None else None
        _draw()

    def _changed() -> bool:
        return st["kept"] is not None and st["kept"] != (st["columns"], header.value)

    def _field_html(column: Column) -> str:
        text = html.escape(column.title)
        return mark(column.field, text) if svc.is_darwin_core(column.field) \
            else f'{text} <span class="xt-own" title="Not a Darwin Core term">*</span>'

    def _field(column: Column) -> None:
        shown = ui.html(_field_html(column))
        if not svc.is_darwin_core(column.field):
            explain(shown, column.title, _OWN_TEXT.get(column.field, "One of your own data attributes."),
                    "Not a Darwin Core term.")

    def _add(columns: list[Column]) -> None:
        st["columns"] = st["columns"] + columns
        _draw()

    def _leave_out(at: int) -> None:
        st["columns"].pop(at)
        _draw()

    def _move(at: int, to: int, *, focus: bool = False) -> None:
        if not (0 <= at < len(st["columns"]) and 0 <= to < len(st["columns"])):
            return
        column = st["columns"].pop(at)
        st["columns"].insert(to, column)
        _draw_table()
        rail_refresh()
        if focus:
            with table:                        # the field that was typed in is drawn anew
                ui.run_javascript(f"document.querySelector('.xt-c[data-at=\"{to}\"] input')?.focus()")

    def _alias(at: int, text: str | None) -> None:
        st["columns"][at] = replace(st["columns"][at], alias=text or "")
        _check()
        rail_refresh()

    def _draw_table() -> None:
        table.clear()
        st["cells"], st["examples"] = [], []
        with table:
            if not st["columns"]:
                ui.label("Add the fields you need below, or choose a template.").classes("text-sm") \
                    .style("color:var(--tp-base-soft)")
            with ui.element("div").classes("xt"):
                for i, column in enumerate(st["columns"]):
                    with ui.element("div").classes("xt-c").props(f"draggable=true data-at={i}") as cell:
                        with ui.element("div").classes("xt-f"):
                            _field(column)
                            read_as(ui.button(icon="close", on_click=lambda _, i=i: _leave_out(i)).props(
                                "flat dense round size=xs"), f"Leave out {column.title}")
                        with ui.element("div").classes("xt-a"):
                            alias = read_as(ui.input(
                                value=column.alias, placeholder="Add an alias",
                                on_change=lambda e, i=i: _alias(i, e.value)).props("outlined dense"),
                                f"Alias of {column.title}").classes("w-full")
                            alias.on("keydown.alt.left.prevent", lambda _, i=i: _move(i, i - 1, focus=True))
                            alias.on("keydown.alt.right.prevent", lambda _, i=i: _move(i, i + 1, focus=True))
                        st["examples"].append(ui.label(_example(column)).classes("xt-e"))
                    st["cells"].append(cell)
        _check()

    def _check() -> None:
        """Why it cannot be exported, beside the button and at the columns concerned."""
        reason = svc.problem(st["columns"], header.value)
        wrong.set_text(reason or "")
        go.set_enabled(not reason and st["counted"] is not None and not st["busy"])
        table.classes(add="xt-plain") if header.value == "field" else table.classes(remove="xt-plain")
        names = [svc.heading(c, header.value).strip().casefold() for c in st["columns"]]
        for cell, name in zip(st["cells"], names):
            twice = names.count(name) > 1 or name == svc.CONFIDENTIAL
            cell.classes(add="xt-twice") if twice else cell.classes(remove="xt-twice")

    def _draw_pick() -> None:
        pick.clear()
        there, term = {c.field for c in st["columns"]}, (search.value or "").strip().casefold()
        groups = {name: [Column(f) for f in fields] for name, fields in svc.GROUPS.items()}
        groups["Data attributes"] = st["attributes"]
        found = False
        with pick:
            for name, columns in groups.items():
                hits = [c for c in columns if c.field not in there and term in c.title.casefold()]
                if not hits:
                    continue
                found = True
                with ui.element("div").classes("xa-row"):
                    ui.label(name).classes("xa-g")
                    with ui.element("div").classes("xa"):
                        for c in hits:
                            with ui.element("div").classes("xa-f").props("tabindex=0 role=button") as chip:
                                _field(c)
                            for event in ("click", "keydown.enter", "keydown.space.prevent"):
                                chip.on(event, lambda _, c=c: _add([c]))
                        ui.button("Add all", on_click=lambda _, h=hits: _add(h)).props("flat dense no-caps size=sm")
            if not found:
                ui.label("No field left with this name." if term else "All fields are in the table.") \
                    .classes("text-sm").style("color:var(--tp-base-soft)")

    def _draw() -> None:
        _draw_table()
        _draw_pick()
        rail_refresh()

    # ── the templates ─────────────────────────────────────────────────────────
    def _say(text: str, **kwargs) -> None:
        """From the table, which stays: what was clicked in the list may be drawn anew by now."""
        with table:
            ui.notify(text, **kwargs)

    def _say_gone(gone: list[str]) -> None:
        _say(f"No longer there and left out: {', '.join(gone)}", type="warning", timeout=8000)

    def _use_saved(template_id: int) -> None:
        try:
            columns, head, gone = _with(lambda s: templates.load(s, template_id))
        except ValueError as e:                # vanished under us
            rail_refresh()
            _say(str(e), type="warning")
            return
        _use(columns, template_id, head)
        if gone:
            _say_gone(gone)

    def _create(name: str) -> None:
        with session_factory() as s, s.begin():
            st["template"] = templates.create(s, name, st["columns"], header.value).id
        st["kept"] = (list(st["columns"]), header.value)

    def _delete(template_id: int) -> None:
        _write(lambda s: templates.delete(s, template_id))
        if st["template"] == template_id:
            st.update(template=None, kept=None)

    def _save_changes() -> None:
        try:
            _write(lambda s: templates.update(s, st["template"], st["columns"], header.value))
        except ValueError as e:
            ui.notify(str(e), type="warning")
            return
        st["kept"] = (list(st["columns"]), header.value)
        rail_refresh()
        _say("Template saved.", type="positive")

    def _changes_button() -> None:
        if isinstance(st["template"], int) and _changed():
            ui.button("Save the changes", icon="save", on_click=_save_changes) \
                .props("flat dense no-caps size=sm").classes("mt-1 self-start")

    def _mark(template) -> str | None:
        return None if st["template"] != template else " · changed" if _changed() else ""

    def _ready_made() -> None:
        ui.html('<div class="ex-fav-hd" style="margin-top:10px">Ready-made</div>')
        for name in svc.READY_MADE:
            in_use = _mark(name)
            with ui.element("div").classes("ex-fav" + (" ex-fav--on" if in_use is not None else "")) as row:
                saved_rail.name_html(name, in_use or "")
            row.on("click", lambda _, n=name: _use(_with(lambda s: svc.ready_made(s, n)), n))

    rail_refresh = build_saved_rail(
        rail, Actions(
            entries=lambda: _with(templates.list_templates), use=_use_saved, create=_create,
            rename=lambda i, name: _write(lambda s: templates.rename(s, i, name)), delete=_delete,
            set_default=lambda i: _write(lambda s: templates.set_default(s, i)),
            refuse=lambda: None if st["columns"] else "Add at least one field before saving a template."),
        title="Templates", noun="template", save_label="Save as a new template",
        save_hint="The columns, aliases, order and header, not the records.",
        empty="None yet. Choose fields, then “Save as a new template”.",
        default_hint="Chosen when Export opens", mark=_mark, before_save=_changes_button, below=_ready_made)

    # ── the file ──────────────────────────────────────────────────────────────
    @save_to.on_page
    async def _export() -> None:
        columns, head, suffix, choice = list(st["columns"]), header.value, kind.value, _choice(explore_specimens())
        name, said = _template_name(), st["counted"]
        st["busy"] = True
        _check()
        path = None
        try:
            path = await save_to.save_file(permit_report.file_name(name, datetime.now(), f".{suffix}"))
        finally:
            if path is None:
                st["busy"] = False
                _check()
        if path is None:
            return

        def write():
            with session_factory() as s:
                selection = svc.select(s, **choice)
                numbers = _numbers(selection)
                if numbers != said or not selection.records or svc.still_there(s, columns)[1]:
                    return numbers, False
                data = svc.build(s, selection, columns, head, suffix)
            save_to.write_file(path, data)
            return numbers, True
        try:
            numbers, done = await asyncio.to_thread(write)
        except Exception as e:
            ui.notify(f"Not exported: {e}", type="negative", timeout=8000)
            return
        finally:
            st["busy"] = False
            _check()
        if not done:
            await _count()
            ui.notify("No record to export." if not numbers[0] else
                      "Something changed meanwhile. Look at the numbers and press Export again.", type="warning")
            return
        await save_to.written(path, f"{_n(numbers[0], 'row')} saved as {path.name} in {path.parent}")

    def _template_name() -> str:
        if isinstance(st["template"], int):
            return next((t.name for t in _with(templates.list_templates) if t.id == st["template"]), "Export")
        return st["template"] or "Export"

    def _take(title: str, read, report=None) -> None:
        st["given"] = {"title": title, "read": read, "report": report, "ids": ([], []), "fresh": True, "explore": explore_specimens()}

    async def _read_given() -> None:
        """The records as they are now."""
        given = st["given"]
        if given is None:
            return
        try:
            given["ids"] = await asyncio.to_thread(_with, given["read"])
        except ValueError as e:                # the permit or loan is gone
            st["given"] = None
            ui.notify(str(e), type="warning")

    async def _on_shown() -> None:
        """The specimens as they are now; at the first time the default template, too. The switches on
        privacy are on again: a file must not hold more than one thinks."""
        records.value = hidden_taxa.value = True
        found = explore_specimens()
        fresh = st["given"] is not None and st["given"].pop("fresh", False)
        await _read_given()
        given = st["given"]
        if given and given["explore"] != found:        # filtered in Explore since: that is what is meant now
            given = st["given"] = None
        if fresh and given:
            observations.value = bool(given["ids"][1])
        which.set_options(which.options | {"given": ""} if given else
                          {k: v for k, v in which.options.items() if k != "given"},
                          value="given" if given else "set" if found is not None else "all")
        if not st["opened"]:
            st["opened"] = True
            default = _with(templates.get_default)
            if default is not None:
                _use_saved(default.id)
            else:
                _use(_with(lambda s: svc.ready_made(s, "Short list")), "Short list")
        _offer_report()
        await _count(found, asked=True)

    async def _show_what() -> None:
        _arrange()
        if what.value != "report":
            await _count()

    def _arrange() -> None:
        shown = what.value
        intro.set_text(WHAT.get(shown) or st["given"]["title"])
        for x in (as_table, rail):
            x.set_visibility(shown == "table")
        as_files.set_visibility(shown == "files")
        as_report.set_visibility(shown == "report")
        records_form.set_visibility(shown != "report")      # its records are those of the permit or loan

    def _offer_report() -> None:
        """The report of the permit or loan the page was opened from, drawn anew: numbers may have changed."""
        report = st["given"] and st["given"]["report"]
        as_report.clear()
        what.set_options({"table": "Table", "files": "Pictures and files"} | ({"report": report[0]} if report else {}),
                         value=what.value if report or what.value != "report" else "table")
        if report:
            with as_report:
                report[1]()
        _arrange()

    go.on_click(_export)
    what.on("update:model-value", lambda _: _show_what())
    for control in (which, records, hidden_taxa, observations):
        control.on("update:model-value", lambda _: _count())
    search.on_value_change(lambda _: _draw_pick())
    header.on_value_change(lambda _: (_check(), rail_refresh()))
    ui.on("tp_export_move", lambda e: _move(*e.args))
    _draw()
    return {"on_shown": _on_shown, "take": _take}
