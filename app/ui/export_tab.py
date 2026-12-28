"""Import / Export → Export: a table of specimens with the columns the user chose, and with it their pictures
and files if wanted (`export_media`; docs/export.md).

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

from app.services import export_templates as templates, media_export, record_values, table_export as svc
from app.services.table_export import Column
from app.ui import pill_cells, save_to, saved_rail
from app.ui.dwc_help import explain, mark
from app.ui.export_media import MediaCard
from app.ui.live_select import set_options_if_changed
from app.ui.form_section import boxed_button, form_section
from app.ui.saved_rail import Actions, build_saved_rail, read_as

CSS = """<style>
.xp { display: grid; grid-template-columns: max-content minmax(0, 1fr); gap: 6px 24px; align-items: center;
      justify-items: start; }
.xp .q-btn.disabled.bg-primary { color: var(--tp-on-fill) !important; opacity: .8 !important; }
@media (max-width: 800px) { .xp { grid-template-columns: minmax(0, 1fr); } }
</style>"""

# What is no Darwin Core term says itself what it is.
_OWN_TEXT = {
    "collectionName": "The full name of the collection.",
    "lifeStageHistory": "For reared collection objects: the earlier stages with their dates.",
    "administrativeRegion": "The level between province and county, e.g. a Regierungsbezirk.",
    "externalLinks": "The links of the collection object, e.g. to iNaturalist.",
    "tags": "All tags of the collection object and of its collecting event.",
}
KINDS = {"xlsx": "Excel", "csv": "CSV"}
WHAT = "Records are exported into a table. Column headers are Darwin Core terms or custom aliases."


def _n(n: int, one: str) -> str:
    return f"{n:,} {one}{'' if n == 1 else 's'}"


_PRIVACY_HELP = ("What this one export may hold. Everything is for your own use only: what is confidential is then marked "
                 "in the file. The page begins as set in Settings each time it is opened.")
_WHOLE = {False: "Not exported", True: "Exported"}
_PERSON = {svc.LEFT_OUT: "Not exported", svc.NAME_REMOVED: "Exported without name",
           svc.NAMED: "Exported with name"}
_PRIVACY = {        # `table_export.Privacy`: its field, the question, the answers
    "records": ("Confidential collection objects, field occurrences and events", _WHOLE),
    "taxa": ("Confidential taxa", _WHOLE),
    "collectors": ("Confidential collectors", _PERSON),
    "unasked": ("Collectors without a recorded consent to be named", _PERSON),
}


def build_export_tab(session_factory, *, open_explore: Callable[[], None],
                     explore_specimens: Callable[[], list[int] | None],
                     explore_observations: Callable[[], list[int] | None]) -> dict:
    """``explore_specimens()``: what is filtered in Explore now, None while nothing is.
    Returns ``on_shown`` and ``take(source)``: the next time it is shown, that permit, project or loan is
    chosen (a key of `table_export.sources`)."""
    ui.add_head_html(CSS)
    ui.add_head_html(pill_cells.CSS)
    ui.add_head_html(saved_rail.CSS)
    # "template": the id of a saved one or the name of a ready-made one, with what it held.
    st: dict = {"columns": [], "template": None, "kept": None, "example": {}, "counted": None, "attributes": [], "first": (),
                "media_column": (None, Column(svc.MEDIA_FIELD)), "media_on": False, "locked": False, "done": 0, "all_files": 0, "opened": False, "turn": 0, "busy": False,
                "taken": False, "all": False}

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
            explain(ui.label("Export").classes("text-lg font-semibold"), "Export", WHAT)
            with ui.element("div").classes("ce-form"):
                _, body = form_section("Records", "filter_alt")
                with body:
                    with ui.row().classes("items-center gap-x-7 gap-y-2"):
                        which = ui.toggle({"set": "Filtered in Explore", "source": "Permit, project or loan",
                                           "all": "All collection objects"}, value="all") \
                            .props("no-caps dense unelevated padding='4px 12px'")
                        source = ui.select({}, label="Permit, project or loan", with_input=True) \
                            .props("outlined dense").classes("w-80")
                        source.bind_visibility_from(which, "value", value="source")
                        boxed_button("Open Explore", "travel_explore", lambda: (st.update(all=False), open_explore())) \
                            .bind_visibility_from(which, "value", backward=lambda v: v != "source")
                    with ui.row().classes("items-center gap-x-6 gap-y-1"):
                        observations = ui.checkbox("Also the field occurrences").props("dense")
                head, body = form_section("Privacy", "privacy_tip", help=_PRIVACY_HELP)
                with head:
                    privacy_buttons = (
                        boxed_button("Everything", "lock_open", lambda: _set_privacy(svc.EVERYTHING, True)),
                        boxed_button("As in Settings", "restart_alt", lambda: _set_privacy(svc.Privacy.from_settings(), True)))
                private = {}
                with body:
                    locked = ui.label("As in Settings, because the files are named for TaxonWorks.").classes("text-sm")
                with body, ui.element("div").classes("xp"):
                    for name, (text, options) in _PRIVACY.items():
                        ui.label(text).classes("text-sm")
                        private[name] = ui.toggle(options).props(
                            f"no-caps dense unelevated padding='4px 12px' aria-label=\"{text}\"")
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
            media = MediaCard(session_factory, lambda recount: _media_changed(recount))
            with ui.row().classes("items-center gap-3"):
                note = ui.label().classes("text-sm").style("color:var(--tp-warning)")
                again = boxed_button("Count again", "refresh", lambda: _count())
                again.set_visibility(False)
            place = ui.label().classes("text-sm -mt-3").style("color:var(--tp-base-soft)")
            with ui.row().classes("w-full items-center justify-end gap-3"):
                wrong = ui.label().classes("text-sm").style("color:var(--tp-danger)")
                ui.label("Column headers:").classes("text-sm")
                header = ui.toggle(svc.HEADERS, value="alias").props("no-caps dense unelevated padding='6px 10px'")
                kind = ui.toggle(KINDS, value="xlsx").props("no-caps dense unelevated padding='6px 14px'")
                explain(kind, "Excel or CSV", "CSV is for other programs: columns split by commas, decimal points. "
                                              "A German Excel does not split it by itself; choose Excel for that.")
                go = ui.button("Export", icon="save_alt").props("no-caps").classes("btn-save")
        rail = ui.column().classes("ex-fav-rail w-full lg:w-56 shrink-0 gap-1")

    # ── the specimens ─────────────────────────────────────────────────────────
    def _choice(found: list[int] | None) -> dict:
        """What is chosen now, for `table_export.select`. ``found``: the specimens in Explore."""
        # What goes to TaxonWorks: only what Settings allow, whatever stands on the page.
        switches = dict(privacy=svc.Privacy.from_settings() if media.for_taxonworks else
                        svc.Privacy(**{name: toggle.value for name, toggle in private.items()}))
        if which.value == "source":
            if source.value is None:
                return dict(co_ids=[], observation_ids=[], **switches)
            return dict(source=source.value, observation_ids=None if observations.value else (), **switches)
        filtered = which.value == "set"
        ids = found if filtered else None
        if filtered and ids is None:           # never "all", when the filter is gone meanwhile
            ids = []
        seen: list[int] | None = []
        if observations.value:
            seen = (explore_observations() or []) if filtered else None
        return dict(co_ids=ids, observation_ids=seen, **switches)

    def _numbers(selection) -> tuple:
        """What the page says. An export must hold just this."""
        return (len(selection.records), selection.left_out, selection.confidential, selection.nameless,
                selection.no_consent, selection.named_unasked, selection.to_check, selection.not_taken,
                tuple(sorted(selection.still_named.items())))

    def _tell() -> None:
        """How much there is and what is to be known of it, for the table and the files together."""
        if st["counted"] is None:
            return
        total, left_out, confidential, nameless, no_consent, named_unasked, to_check, not_taken, still_named = st["counted"]
        lead, more, warned = media.told("the sheet “Media”" if kind.value == "xlsx" else media_export.LIST_NAME, bool(confidential))
        parts = []
        if left_out:
            parts.append(f"{_n(left_out, 'record')} will not be exported (confidential).")
        if confidential:
            parts.append(f"{confidential:,} confidential in the file. "
                         "A column to mark confidential records was added to the file.")
        if nameless:
            parts.append(f"{_n(nameless, 'record')} will be exported without the collectors’ names.")
        chosen = {c.field: c.title for c in st["columns"]}
        if told := [f"{chosen[term]} ({n:,})" for term, n in still_named if term in chosen]:
            parts.append(f"Such a name may still be in the text of {', '.join(told)}: look there, or leave the column out.")
        if no_consent:
            parts.append(f"{_n(no_consent, 'record')} will not be exported "
                         "(a collector without a recorded consent to be named).")
        if named_unasked:
            parts.append(f"{_n(named_unasked, 'record')} will be exported with the name of a collector "
                         "without a recorded consent to be named.")
        parts += svc.not_included(to_check, not_taken)
        note.set_text(" ".join([f"{_n(total, 'row')}.", *lead, *parts, *more]))
        note.style(f"color:var(--tp-{'warning' if parts or warned else 'base-soft'})")
        place.set_text("Saved into a new folder: the files and the table, with a second sheet “Media” that has one row for "
                       "each file." if kind.value == "xlsx" else
                       "Saved into a new folder: the files, the table, and media.csv, which has one row for each file.")
        place.set_visibility(media.on)

    # ── the media ─────────────────────────────────────────────────────────────
    def _media_changed(recount: bool):
        """In the card: ticked, other files, other names."""
        _media_column()
        rail_refresh()
        if recount:
            _lock()
            return _count()
        _tell()
        _show_examples()
        _check()
        return None

    def _media_column() -> None:
        """The column with the names of the files comes and goes with them; its alias and place are kept."""
        at = next((i for i, c in enumerate(st["columns"]) if c.field == svc.MEDIA_FIELD), None)
        if media.on == st["media_on"]:
            return
        st["media_on"] = media.on
        if media.on and at is None:
            place_, column = st["media_column"]
            st["columns"].insert(len(st["columns"]) if place_ is None else place_, column)
        elif not media.on and at is not None:
            st["media_column"] = (at if at < len(st["columns"]) - 1 else None, st["columns"].pop(at))
        _draw()

    def _lock() -> None:
        """Files for TaxonWorks: privacy is as in Settings. Afterwards it stays so until something else is chosen."""
        if media.for_taxonworks:
            _set_privacy(svc.Privacy.from_settings())
        st["locked"] = media.for_taxonworks
        for x in (*private.values(), *privacy_buttons):
            x.set_enabled(not st["locked"])
        locked.set_visibility(st["locked"])

    async def _count(found: list[int] | None = None, *, asked: bool = False) -> None:
        """In a thread, as it reads every specimen; if asked again meanwhile, only the last counts."""
        found = found if asked else explore_specimens()
        st["counted"], st["turn"] = None, st["turn"] + 1
        turn = st["turn"]
        which.set_options({"set": "Filtered in Explore" + (f" ({len(found):,})" if found is not None else ""),
                           "source": "Permit, project or loan",
                           "all": "All records" if observations.value else "All collection objects"}, value=which.value)
        which._props["options"][0]["disable"] = found is None        # nothing is filtered there
        ui.element.update(which)            # not its own, which writes the options anew
        _lock()
        choice, with_media = _choice(found), media.on
        media.show(None)
        place.set_visibility(False)
        go.disable()
        again.set_visibility(False)
        note.set_text("Counting …")
        note.style("color:var(--tp-base-soft)")

        def read(s):
            selection = svc.select(s, **choice)
            first = svc.media_keys(selection.records[0][0]) if selection.records else ()
            return (_numbers(selection), svc.example(s, selection), first, svc.attributes(s),
                    media_export.gather(s, **choice) if with_media else None)
        try:
            numbers, example, first, attributes, files = await asyncio.to_thread(_with, read)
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
        st.update(counted=numbers, example=example, first=first, columns=there)
        media.show(files)
        _tell()
        if gone:
            _say_gone(gone)
            _draw()
        else:                                  # the table stays: somebody may be typing an alias
            if attributes != offered:
                _draw_pick()
            _show_examples()
            _check()

    def _show_examples() -> None:
        for column, shown in zip(st["columns"], st["examples"]):
            shown.set_text(_example(column))

    def _example(column: Column) -> str:
        if column.field == svc.MEDIA_FIELD:
            return media.names_of(st["first"])
        value = st["example"].get(column.field)
        return "" if value is None else str(value)

    # ── the columns ───────────────────────────────────────────────────────────
    def _use(columns: list[Column], template, head: str | None = None, with_media: templates.Media | None = None):
        """``with_media`` None: the template says nothing of the media, they stay as they are. Returns the count to be
        awaited, where other files are concerned."""
        before = media.state()
        said = media.use(with_media) if with_media is not None else None
        st.update(columns=list(columns), template=template, media_on=media.on, media_column=(None, Column(svc.MEDIA_FIELD)))
        if with_media is None and media.on and columns and not any(c.field == svc.MEDIA_FIELD for c in columns):
            st["columns"].append(Column(svc.MEDIA_FIELD))
        if head:
            header.value = head
        st["kept"] = _now() if template is not None else None
        _draw()
        if said:
            _say(said, type="warning", timeout=8000)
        if media.state() != before:
            return _count()
        return None

    def _now() -> tuple:
        """What a template keeps."""
        return list(st["columns"]), header.value, media.state()

    def _changed() -> bool:
        if st["kept"] is None:
            return False
        if isinstance(st["template"], int):
            return st["kept"] != _now()
        own = [[c for c in columns if c.field != svc.MEDIA_FIELD] for columns in (st["kept"][0], st["columns"])]
        return own[0] != own[1] or st["kept"][1] != header.value       # a ready-made one has no media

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

    def _move(at: int, to: int) -> None:
        if not (0 <= at < len(st["columns"]) and 0 <= to < len(st["columns"])):
            return
        column = st["columns"].pop(at)
        st["columns"].insert(to, column)
        _draw_table()
        rail_refresh()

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
            with pill_cells.row("table"):
                for i, column in enumerate(st["columns"]):
                    with pill_cells.cell(i) as cell:
                        with ui.element("div").classes("xt-f"):
                            _field(column)
                            read_as(ui.button(icon="close", on_click=lambda _, i=i: _leave_out(i)).props(
                                "flat dense round size=xs"), f"Leave out {column.title}")
                        with ui.element("div").classes("xt-a"):
                            alias = read_as(ui.input(
                                value=column.alias, placeholder="Add an alias",
                                on_change=lambda e, i=i: _alias(i, e.value)).props("outlined dense"),
                                f"Alias of {column.title}").classes("w-full")
                            pill_cells.move_by_keys(alias, "table", i, _move, table)
                        st["examples"].append(ui.label(_example(column)).classes("xt-e"))
                    st["cells"].append(cell)
        _check()

    def _check() -> None:
        """Why it cannot be exported, beside the button and at the columns concerned."""
        reason = svc.problem(st["columns"], header.value) or media.problem()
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
        if media.on:
            groups["Associations, links and tags"].append(Column(svc.MEDIA_FIELD))
        found = False
        with pick:
            for name, columns in groups.items():
                hits = [c for c in columns if c.field not in there and term in c.title.casefold()]
                if not hits:
                    continue
                found = True
                with pill_cells.pills(name, hits, _field, lambda c: _add([c])):
                    ui.button("Add all", on_click=lambda _, h=hits: _add(h)).props("flat dense no-caps size=sm")
            if not found:
                ui.label("No field left with this name." if term else "All fields are in the table.") \
                    .classes("text-sm").style("color:var(--tp-base-soft)")

    def _draw() -> None:
        _draw_table()
        _draw_pick()
        rail_refresh()
        _tell()                                # some of it depends on the columns

    # ── the templates ─────────────────────────────────────────────────────────
    def _say(text: str, **kwargs) -> None:
        """From the table, which stays: what was clicked in the list may be drawn anew by now."""
        with table:
            ui.notify(text, **kwargs)

    def _say_gone(gone: list[str]) -> None:
        _say(f"No longer there and left out: {', '.join(gone)}", type="warning", timeout=8000)

    def _use_saved(template_id: int):
        try:
            columns, head, gone, with_media = _with(lambda s: templates.load(s, template_id))
        except ValueError as e:                # vanished under us
            rail_refresh()
            _say(str(e), type="warning")
            return None
        count = _use(columns, template_id, head, with_media)
        if gone:
            _say_gone(gone)
        return count

    def _create(name: str) -> None:
        with session_factory() as s, s.begin():
            st["template"] = templates.create(s, name, *_now()).id
        st["kept"] = _now()

    def _delete(template_id: int) -> None:
        _write(lambda s: templates.delete(s, template_id))
        if st["template"] == template_id:
            st.update(template=None, kept=None)

    def _save_changes() -> None:
        try:
            _write(lambda s: templates.update(s, st["template"], *_now()))
        except ValueError as e:
            ui.notify(str(e), type="warning")
            return
        st["kept"] = _now()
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
            refuse=lambda: "Add at least one field before saving a template." if not st["columns"] else media.unnamed()),
        title="Templates", noun="template", save_label="Save as a new template",
        save_hint="The columns, aliases, order and header, and which media are exported under which names. Not the records, "
                  "and not what is chosen under Privacy.",
        empty="None yet. Choose fields, then “Save as a new template”.",
        default_hint="Chosen when Export opens", mark=_mark, before_save=_changes_button, below=_ready_made)

    # ── the file ──────────────────────────────────────────────────────────────
    @save_to.on_page
    async def _export() -> None:
        columns, head, suffix, choice = list(st["columns"]), header.value, kind.value, _choice(explore_specimens())
        name, said = record_values.file_name(_file_name(), datetime.now(), f".{suffix}"), st["counted"]
        name_files, files = media.planner() if media.on else None, media.found
        st.update(busy=True, done=0)
        _check()
        path = None
        try:
            path = await (save_to.save_file(name) if name_files is None else save_to.save_folder("Folder for the table and the files"))
        finally:
            if path is None:
                st["busy"] = False
                _check()
        if path is None:
            return

        def write():
            """(the numbers now, where it was saved or None, the files copied, those missing in the store)"""
            with session_factory() as s:
                selection = svc.select(s, **choice)
                numbers = _numbers(selection)
                if numbers != said or not selection.records or svc.still_there(s, columns)[1]:
                    return numbers, None, 0, 0
                if name_files is None:
                    save_to.write_file(path, svc.build(s, selection, columns, head, suffix))
                    return numbers, path, 0, 0
                now = media_export.gather(s, **choice)
                if now != files:
                    return numbers, None, 0, 0
                title = name.removesuffix(f".{suffix}")
                p = name_files(now, media_export.table_names(title, suffix))
                missing = media_export.gone(p)
                beside = media_export.tables(s, selection, columns, head, suffix, p, missing, title)
            st["all_files"] = len(p.files)
            folder = media_export.write(p, path, title, beside, missing, progress=lambda n: st.update(done=n))
            return numbers, folder / name, len(p.files) - len(missing), len(missing)

        def copying() -> None:
            if st["done"]:
                note.set_text(f"Copying {st['done']:,} of {_n(st['all_files'], 'file')} …")
        telling = ui.timer(0.3, copying)
        try:
            numbers, saved, copied, missing = await asyncio.to_thread(write)
        except Exception as e:
            ui.notify(f"Not exported: {e}", type="negative", timeout=8000)
            return
        finally:
            telling.cancel()
            st["busy"] = False
            _tell()
            _check()
        if saved is None:
            await _count()
            ui.notify("No record to export." if not numbers[0] else
                      "Something changed meanwhile. Look at the numbers and press Export again.", type="warning")
            return
        if missing:
            ui.notify(f"{_n(missing, 'file')} could not be copied: missing in the media folder. "
                      f"See {'the sheet “Media”' if suffix == 'xlsx' else media_export.LIST_NAME}.", type="negative", timeout=10000)
        await save_to.written(saved, f"{_n(numbers[0], 'row')} saved as {saved.name} in {saved.parent}" if name_files is None else
                              f"{_n(numbers[0], 'row')} and {_n(copied, 'file')} saved in {saved.parent}")

    def _file_name() -> str:
        if which.value == "source" and source.value is not None:
            return source.options[source.value].partition(": ")[2]
        return _template_name()

    def _template_name() -> str:
        if isinstance(st["template"], int):
            return next((t.name for t in _with(templates.list_templates) if t.id == st["template"]), "Export")
        return st["template"] or "Export"

    async def _changed_privacy() -> None:
        await _count()

    # REVIEW 0.2.1: The privacy shown must be the privacy used, for the table and for the files, also after
    # changing the source or coming back to the page.
    def _set_privacy(privacy: svc.Privacy, count: bool = False):
        for name, toggle in private.items():
            toggle.value = getattr(privacy, name)
        return _changed_privacy() if count else None

    def _refresh_sources() -> None:
        set_options_if_changed(source, _with(svc.sources))

    # REVIEW 0.2.1: Other pages open Export with their records. Can the page show one source and export
    # another, for instance after the filter in Explore changed or a permit was deleted?
    def _take(key: str) -> None:
        _refresh_sources()
        st["taken"], which.value = True, "source"
        source.value = key if key in source.options else None

    async def _on_shown() -> None:
        """The specimens as they are now; at the first time the default template, too. Privacy is as in
        Settings again: a file must not hold more than one thinks."""
        _set_privacy(svc.Privacy.from_settings())
        found = explore_specimens()
        _refresh_sources()
        # "All" picked by the user stays until they go to Explore from here to filter.
        if not st["taken"] and not (which.value == "source" and source.value is not None) and not (
                which.value == "all" and st["all"]):
            which.value = "set" if found is not None else "all"
        st["taken"] = False
        if not st["opened"]:
            st["opened"] = True
            default = _with(templates.get_default)
            waiting = _use_saved(default.id) if default is not None else \
                _use(_with(lambda s: svc.ready_made(s, "Short list")), "Short list")
            if waiting is not None:
                waiting.close()                 # it is counted below
        await _count(found, asked=True)

    go.on_click(_export)
    kind.on("update:model-value", lambda _: _tell())
    source.on_value_change(lambda _: None if st["taken"] else _count())
    which.on("update:model-value", lambda _: st.update(all=which.value == "all"))
    for control in (which, observations, *private.values()):
        control.on("update:model-value", lambda _: _count())
    search.on_value_change(lambda _: _draw_pick())
    header.on_value_change(lambda _: (_check(), rail_refresh()))
    pill_cells.on_move("table", _move)
    _lock()
    _draw()
    return {"on_shown": _on_shown, "take": _take}
