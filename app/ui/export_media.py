"""Import / Export → Export → "Pictures and files": the files of the specimens, copied into a folder
under names one can read. Which specimens is chosen above it (`export_tab`), the service is `media_export`.

The file name is put together from cells like the columns of the table (`pill_cells`, `file_names`), and
can be saved as a template (#200).
"""
from __future__ import annotations

import asyncio
import html
from collections import Counter
from dataclasses import replace
from datetime import datetime

from nicegui import ui

from app.config import get_config
from app.services import file_name_templates as templates, media_export as svc, table_export
from app.services.file_names import FIELDS, READY_MADE, SOURCES, SPACES, USUAL, WITHOUT_NUMBER, Facts, Names, Piece, \
    problem, values
from app.ui import pill_cells, save_to, saved_rail
from app.ui.dwc_help import explain, mark
from app.ui.form_section import boxed_button, form_section
from app.ui.saved_rail import Actions, build_saved_rail, read_as

CSS = """<style>
.xm-opt { display: grid; grid-template-columns: max-content minmax(0, 1fr); gap: 8px 22px; align-items: center;
          justify-items: start; }
.xm-ex { display: grid; grid-template-columns: minmax(0, max-content) minmax(0, 1fr); gap: 3px 18px; width: 100%;
         padding-top: 10px; border-top: 1px solid var(--tp-base-border); font-size: .86rem; color: var(--tp-base-soft); }
.xm-ex b { font-family: monospace; font-weight: 400; color: var(--tp-heading); overflow-wrap: anywhere; }
@media (max-width: 640px) { .xm-opt, .xm-ex { grid-template-columns: minmax(0, 1fr); gap: 4px; } }
</style>"""


_LIST = "the list: file, what it belongs to, caption, photographer, licence"
_TAXONWORKS = (
    "For the task “New filename depicting image” in TaxonWorks. It finds the collection object by the file name, "
    "which has to be exactly its catalog number, and only if the object is there already.",
    "Drop the pictures of the folder there, then those of the folders 2, 3 … one after the other: several pictures "
    "of one object have the same name.",
    "Pictures only. Captions, photographers and licences are not taken over. A picture of several objects is shown "
    "with the first one only. TaxonWorks calls the task a prototype: try it with a few first.",
    "What is confidential is decided by Settings, not by the choice above.")

# The cells of a file name: (what is offered, what the "?" says)
_OWN_FIELDS = {
    "collectionName": "The full name of the collection.",
    "relationship": "For a file of an associated organism: the relationship, e.g. feeds on.",
    "associatedOrganism": "For a file of an associated organism: its name.",
}
_TITLES = {"text": "separator", "between": "separator if needed", "others": "and … more", "increment": "increment"}
_ONLY = {"collection_object": "if collection object", "association": "if associated organism",
         "collecting_event": "if collecting event", "field_occurrence": "if field occurrence"}
# where a cell gets its text from (`file_names.Facts`)
_HAS = {"catalogNumber": "number", "scientificName": "taxon", "eventDate": "date", "locality": "locality",
        "collectionName": "collection", "relationship": "relationship", "associatedOrganism": "organism", "others": "others"}
_HELP = {
    "text": "Any text. It is always there.",
    "between": "Any text. Left out where nothing stands before or after it, or another separator does.",
    "others": "“and 2 more”, where one file belongs to several records.",
    "increment": "1, 2 … where file names would be the same. The main picture comes first.",
    "only": "Any text. It is there only for files of this kind.",
}
_OFFERED = {
    "Fields": [Piece("field", f) for f in FIELDS],
    "Text": [Piece("text", "_"), Piece("between", "_"), *(Piece("only", "", of) for of in SOURCES)],
    "Numbers": [Piece("increment"), Piece("others")],
}


def _n(n: int, one: str) -> str:
    return f"{n:,} {one}{'' if n == 1 else 's'}"


def _title(p: Piece) -> str:
    return p.value if p.kind == "field" else _ONLY[p.of] if p.kind == "only" else _TITLES[p.kind]


def _draw_title(p: Piece) -> None:
    text = html.escape(_title(p))
    if p.kind == "field" and p.value not in _OWN_FIELDS:
        shown = ui.html(mark(p.value, text))
        if p.value == "scientificName":
            explain(shown, "scientificName", "The name as identified now, with its doubt (cf.), without author and subgenus.")
        return
    own = p.kind == "field"
    explain(ui.html(text + (' <span class="xt-own" title="Not a Darwin Core term">*</span>' if own else "")), _title(p),
            _OWN_FIELDS[p.value] if own else _HELP[p.kind])


def _examples(p: svc.Plan, names: Names | None) -> list[tuple[str, str]]:
    """(names, what they are), of the user's own files: one of each sort that is there."""
    if names is None:
        first = next((n for n, _ in p.files if "/" not in n), None)
        more = next((n for n, _ in p.files if "/" in n), None)
        return [(n, what) for n, what in ((first, "exactly the catalog number"),
                                          (more, "a second picture of an object, in a folder of its own"),
                                          (svc.LIST_NAME, _LIST)) if n]
    groups: dict = {}
    for name, items in p.files:
        i = items[0]
        shared = sum(x.of == i.of for x in items) > 1
        sort = (i.of if i.of != "collection_object" else "shared" if shared else
                "without" if names.uses("catalogNumber") and not (i.number or "").strip() else "own")
        groups.setdefault(sort, {}).setdefault(i.owner, []).append(name)
    own = list(groups.get("own", {}).values())
    out = []
    if one := next((n for n in own if len(n) == 1), None):
        out.append((one[0], "the only file of an object"))
    if several := next((n for n in own if len(n) > 1), None):
        out.append((", ".join(several[:2]) + (" …" if len(several) > 2 else ""),
                    "several files of an object, the main picture first"))
    for sort, what in (("shared", "one file of several objects"), ("without", "without a catalog number"),
                       ("association", "an associated organism"), ("collecting_event", "a collecting event"),
                       ("field_occurrence", "a field occurrence")):
        if sort in groups:
            out.append((next(iter(groups[sort].values()))[0], what))
    return out + [(svc.LIST_NAME, _LIST)]


def build_export_media(session_factory, rail: ui.element) -> dict:
    """The sections and the button, in the current context; the templates of file names go into ``rail``. Returns
    ``count(choice)``, to call when the specimens changed (``choice``: the arguments of `media_export.gather`)."""
    ui.add_head_html(CSS)
    # "names" None: for TaxonWorks. "template": the id of a saved one or the name of a ready-made one, with what it held.
    st: dict = {"found": None, "choice": None, "plan": None, "turn": 0, "busy": False, "done": 0, "off": set(),
                "of": {"collection_object"}, "names": USUAL, "template": next(iter(READY_MADE)), "kept": USUAL,
                "examples": []}

    def _with(fn):
        with session_factory() as s:
            return fn(s)

    def _write(fn):
        with session_factory() as s, s.begin():
            return fn(s)
    if (default := _with(lambda s: (d.id, templates.load(s, d.id)) if (d := templates.get_default(s)) else None)):
        st.update(template=default[0], names=default[1], kept=default[1])

    with ui.element("div").classes("ce-form"):
        with ui.element("div").classes("w-full") as which, form_section("Files", "folder_open")[1]:
            sources = ui.row().classes("items-center gap-x-6 gap-y-1").props('role=group aria-label="Files of"')
            kinds = ui.row().classes("items-center gap-x-6 gap-y-1").props('role=group aria-label="Kinds of files"')
        head, body = form_section("File name", "drive_file_rename_outline")
        with head:
            clear = ui.button("Clear", icon="backspace", on_click=lambda: _use(Names((), "_"), None)) \
                .props("flat dense no-caps size=sm")
            explain(clear, "File name", "Put the name together from fields and text. Drag a cell by its name to move it, or "
                                        "press Alt+← or Alt+→ in its text.",
                    "The examples are from the files you have chosen. “Empty here”: none of them has this, "
                    "and it is left out of their names.")
        with body:
            for_taxonworks = ui.label("TaxonWorks finds a collection object by the file name, so it is exactly the catalog "
                                      "number.").classes("text-sm")
            explain(for_taxonworks, templates.TAXONWORKS, *_TAXONWORKS)
            cells = ui.element("div").classes("w-full")
            with ui.element("div").classes("xm-opt") as options:
                def choose(label: str, offered: dict, field: str):
                    text = ui.label(label).classes("text-sm")
                    toggle = ui.toggle(offered).props(
                        f"no-caps dense unelevated padding='4px 12px' aria-label=\"{label}\"")
                    toggle.on("update:model-value", lambda _: _change(replace(st["names"], **{field: toggle.value})))
                    return text, toggle
                spaces = choose("Instead of spaces", SPACES, "spaces")
                without = choose("Without a catalog number", WITHOUT_NUMBER, "without_number")
            examples = ui.html("").classes("w-full")
        with ui.element("div").classes("w-full") as offer, form_section("Add to the file name", "add")[1]:
            for title, pieces in _OFFERED.items():
                pill_cells.pills(title, pieces, _draw_title, lambda p: _add(p))
    with ui.row().classes("items-center gap-3"):
        note = ui.label().classes("text-sm")
        again = boxed_button("Count again", "refresh", lambda: count(st["choice"]))
        again.set_visibility(False)
    with ui.row().classes("w-full items-center justify-end gap-3"):
        wrong = ui.label().classes("text-sm").style("color:var(--tp-danger)")
        go = ui.button("Export", icon="save_alt").props("no-caps").classes("btn-save")

    # ── the file name ─────────────────────────────────────────────────────────
    def _use(names: Names | None, template):
        """Returns the count to be awaited, where other files are concerned."""
        other = (names is None) != (st["names"] is None)
        st.update(names=names, template=template, kept=names if template is not None else None)
        _draw()
        return count(st["choice"]) if other and st["choice"] is not None else None

    def _change(names: Names, *, draw: bool = False) -> None:
        st["names"] = names
        if draw:
            _draw()
        else:
            _show()
            rail_refresh()

    def _put(pieces: list[Piece]) -> None:
        _change(replace(st["names"], pieces=tuple(pieces)), draw=True)

    def _add(piece: Piece) -> None:
        if st["names"] is not None:
            _put([*st["names"].pieces, piece])

    def _move(at: int, to: int) -> None:
        pieces = list(st["names"].pieces)
        if 0 <= at < len(pieces) and 0 <= to < len(pieces):
            pieces.insert(to, pieces.pop(at))
            _put(pieces)

    def _leave_out(at: int) -> None:
        _put([p for i, p in enumerate(st["names"].pieces) if i != at])

    def _type(at: int, text: str | None) -> None:
        pieces = list(st["names"].pieces)
        pieces[at] = replace(pieces[at], value=text or "")
        _change(replace(st["names"], pieces=tuple(pieces)))

    def _draw() -> None:
        names = st["names"]
        cells.clear()
        st["examples"] = []
        if names is not None:
            spaces[1].value, without[1].value = names.spaces, names.without_number
            with cells:
                if not names.pieces:
                    ui.label("Add fields and text below, or choose a template.").classes("text-sm") \
                        .style("color:var(--tp-base-soft)")
                with pill_cells.row("name", wrap=True):
                    for i, p in enumerate(names.pieces):
                        with pill_cells.cell(i):
                            with ui.element("div").classes("xt-f"):
                                _draw_title(p)
                                read_as(ui.button(icon="close", on_click=lambda _, i=i: _leave_out(i)).props(
                                    "flat dense round size=xs"), f"Leave out {_title(p)}")
                            if p.kind in ("text", "between", "only"):
                                with ui.element("div").classes("xt-a"):
                                    field = read_as(ui.input(
                                        value=p.value, placeholder="text", on_change=lambda e, i=i: _type(i, e.value)).props(
                                            "outlined dense maxlength=40"), f"Text of {_title(p)}")
                                    pill_cells.move_by_keys(field, "name", i, _move, cells)
                                st["examples"].append(None)
                            else:
                                st["examples"].append(ui.label().classes("xt-e"))
        _show()
        rail_refresh()

    def _show_examples(p: svc.Plan) -> None:
        """In each cell what it says for the first file that has something there, or that none has."""
        def about(items) -> Facts:
            return svc.facts(items[0], len({i.owner for i in items if i.of == items[0].of}) - 1)

        for at, (piece, shown) in enumerate(zip(st["names"].pieces, st["examples"])):
            if shown is None:
                continue
            if piece.kind == "increment":
                shown.set_text("1, 2 …")
                continue
            has = _HAS[piece.value or piece.kind]
            first = next((f for f in (about(items) for _, items in p.files) if getattr(f, has)), None)
            # None has it: something may stand in for it, the taxon for a missing number.
            tried = [first] if first else [about(items) for _, items in p.files[:200]]
            text = next((v[at] for f in tried if (v := values(f, st["names"])) and v[at]), "")
            shown.set_text(f"e.g. {text}" if text else "empty here" if p.files else "")

    def _say(text: str, colour: str = "base-soft") -> None:
        note.set_text(text)
        note.style(f"color:var(--tp-{colour})")

    def _draw_kinds() -> None:
        items = st["found"].items
        there = Counter(of for of, _ in {(i.of, i.path) for i in items})
        sources.clear()
        with sources:
            for of, title in SOURCES.items():
                if there[of]:
                    ui.checkbox(f"{title} ({there[of]:,})", value=of in st["of"],
                                on_change=lambda e, k=of: (st["of"].add(k) if e.value else st["of"].discard(k),
                                                           _draw_kinds(), _show())).props("dense")
        there = Counter(kind for kind, _ in {(i.kind, i.path) for i in items if i.of in st["of"]})
        kinds.clear()
        with kinds:
            for kind, title in svc.KINDS.items():
                if there[kind]:
                    ui.checkbox(f"{title} ({there[kind]:,})", value=kind not in st["off"],
                                on_change=lambda e, k=kind: (st["off"].discard(k) if e.value else st["off"].add(k),
                                                             _show())).props("dense")
            if not items:
                ui.label("There are no pictures or files.").classes("text-sm") \
                    .style("color:var(--tp-base-soft)")

    def _show() -> None:
        """Names, examples and numbers; reads nothing."""
        names = st["names"]
        for_tw = names is None                      # then all of it is fixed
        for x in without:
            x.set_visibility(not for_tw and names.uses("catalogNumber"))
        for x in (cells, options, offer, clear, which):
            x.set_visibility(not for_tw)
        for_taxonworks.set_visibility(for_tw)
        reason = None if for_tw else problem(names)
        wrong.set_text(reason or "")
        if reason:
            st["plan"] = None
            examples.set_content("")
            _say("")
            go.disable()
            return
        found = st["found"]
        if found is None:
            return
        try:
            p = st["plan"] = svc.plan(found, names, set(svc.KINDS) - st["off"], st["of"])
        except ValueError as e:                     # a name too long
            st["plan"] = None
            wrong.set_text(str(e))
            go.disable()
            return
        of = {"collection_object"} if for_tw else st["of"]
        examples.set_content('<div class="xm-ex">' + "".join(
            f"<b>{html.escape(shown)}</b><span>{html.escape(what)}</span>" for shown, what in _examples(p, names))
            + "</div>" if p.files else "")
        if not for_tw:
            _show_examples(p)
        parts = [f"{_n(len(p.files), 'file')}, {svc.size_text(p.size)}."]
        calm = True
        if p.by_taxon:
            parts.append(f"{p.by_taxon:,} without a catalog number {'is' if p.by_taxon == 1 else 'are'} "
                         "named after the taxon.")
        if for_tw and (n := sum(len({i.owner for i in items}) > 1 for _, items in p.files)):
            parts.append(f"{n:,} of several objects: TaxonWorks shows {'it' if n == 1 else 'them'} with the first only, "
                         f"see {svc.LIST_NAME}.")
        for why, n in Counter(why for why, _ in {(why, i.owner) for i, why in p.left}).items():
            parts.append(f"{n:,} {why}, see {svc.LIST_NAME}.")
        if n := svc.count(found.left_out, of):
            parts.append(f"{_n(n, 'record')} will not be exported (confidential).")
            calm = False
        if inside := len({i.owner for _, items in p.files for i in items if i.confidential}):
            parts.append(f"{inside:,} confidential in the folder. "
                         f"A column to mark confidential records was added to {svc.LIST_NAME}.")
            calm = False
        if n := svc.count(found.unnamed, of):
            parts.append(f"{n:,} without the photographer’s name in {svc.LIST_NAME} "
                         "(a collector who is not to be named).")
            calm = False
        if n := svc.count(found.no_consent, of):
            parts.append(f"{_n(n, 'record')} will not be exported "
                         "(a collector without a recorded consent to be named).")
            calm = False
        if n := svc.count(found.named_unasked, of):
            parts.append(f"{_n(n, 'file')} will be exported with the name of a photographer "
                         "without a recorded consent to be named.")
            calm = False
        if missing := svc.not_included(found.to_check, found.not_taken, " with files"):
            parts += missing
            calm = False
        _say(" ".join(parts), "base-soft" if calm else "warning")
        go.set_enabled(bool(p.files) and not st["busy"])

    def _read(choice: dict) -> svc.Found:
        """For TaxonWorks privacy is what Settings say, whatever this export may hold otherwise."""
        if st["names"] is None:
            choice = choice | {"privacy": table_export.Privacy.from_settings()}
        with session_factory() as s:
            return svc.gather(s, **choice)

    async def count(choice: dict) -> None:
        """In a thread; if asked again meanwhile, only the last counts."""
        st.update(choice=choice, found=None, plan=None, turn=st["turn"] + 1)
        turn = st["turn"]
        go.disable()
        again.set_visibility(False)
        _say("Counting …")
        try:
            found = await asyncio.to_thread(_read, choice)
        except Exception as e:
            if turn == st["turn"]:
                _say(f"The files could not be counted: {e}", "danger")
                again.set_visibility(True)
            return
        if turn == st["turn"]:
            st["found"] = found
            _draw_kinds()
            _show()

    @save_to.on_page
    async def _export() -> None:
        choice, told, p, named = st["choice"], st["found"], st["plan"], "" if st["names"] else "taxonworks"
        st.update(busy=True, done=0)
        go.disable()
        parent = None
        try:
            parent = await save_to.save_folder("Folder for the pictures and files")
        finally:
            if parent is None:
                st["busy"] = False
                _show()
        if parent is None:
            return

        def write():
            now = _read(choice)
            if now != told:
                return None
            return svc.write(p, parent, now=datetime.now(), after=named, progress=lambda n: st.update(done=n))
        telling = ui.timer(0.3, lambda: _say(f"Copying {st['done']:,} of {_n(len(p.files), 'file')} …"))
        try:
            done = await asyncio.to_thread(write)
        except Exception as e:
            ui.notify(f"Not exported: {e}", type="negative", timeout=8000)
            return
        finally:
            telling.cancel()
            st["busy"] = False
            if st["found"] is not None:
                _show()
        if done is None:
            await count(st["choice"])           # the switches as they are now
            ui.notify("Something changed meanwhile. Look at the numbers and press Export again.", type="warning")
            return
        folder, missing = done
        if missing:
            ui.notify(f"{_n(missing, 'file')} could not be copied: missing in the media folder. "
                      f"See {svc.LIST_NAME}.", type="negative", timeout=10000)
        await save_to.written(folder / svc.LIST_NAME, f"{_n(len(p.files) - missing, 'file')} saved in {folder}")

    # ── the templates ─────────────────────────────────────────────────────────
    def _changed() -> bool:
        return st["kept"] is not None and st["kept"] != st["names"]

    def _use_saved(template_id: int):
        try:
            names = _with(lambda s: templates.load(s, template_id))
        except ValueError as e:                # vanished under us
            rail_refresh()
            _tell(str(e), "warning")
            return None
        return _use(names, template_id)

    def _tell(text: str, kind: str) -> None:
        with cells:                            # it stays; what was clicked in the list may be drawn anew by now
            ui.notify(text, type=kind)

    def _create(name: str) -> None:
        st["template"], st["kept"] = _write(lambda s: templates.create(s, name, st["names"]).id), st["names"]

    def _delete(template_id: int) -> None:
        _write(lambda s: templates.delete(s, template_id))
        if st["template"] == template_id:
            st.update(template=None, kept=None)

    def _save_changes() -> None:
        try:
            _write(lambda s: templates.update(s, st["template"], st["names"]))
        except ValueError as e:
            ui.notify(str(e), type="warning")
            return
        st["kept"] = st["names"]
        rail_refresh()
        _tell("Template saved.", "positive")

    def _changes_button() -> None:
        if isinstance(st["template"], int) and _changed():
            ui.button("Save the changes", icon="save", on_click=_save_changes) \
                .props("flat dense no-caps size=sm").classes("mt-1 self-start")

    def _mark(template) -> str | None:
        return None if st["template"] != template else " · changed" if _changed() else ""

    def _ready_made() -> None:
        ui.html('<div class="ex-fav-hd" style="margin-top:10px">Ready-made</div>')
        offered = dict(READY_MADE) | ({templates.TAXONWORKS: None} if get_config().taxonworks_enabled else {})
        for name, names in offered.items():
            in_use = _mark(name)
            with ui.element("div").classes("ex-fav" + (" ex-fav--on" if in_use is not None else "")) as row:
                saved_rail.name_html(name, in_use or "")
            row.on("click", lambda _, n=name, x=names: _use(x, n))

    rail_refresh = build_saved_rail(
        rail, Actions(
            entries=lambda: _with(templates.list_templates), use=_use_saved, create=_create,
            rename=lambda i, name: _write(lambda s: templates.rename(s, i, name)), delete=_delete,
            set_default=lambda i: _write(lambda s: templates.set_default(s, i)),
            refuse=lambda: "Its names are fixed; there is nothing to save." if st["names"] is None
            else problem(st["names"])),
        title="Templates", noun="template", save_label="Save as a new template",
        save_hint="How the files are named, not the records.",
        empty="None yet. Put a file name together, then “Save as a new template”.",
        default_hint="Chosen when Export opens, and for “Save a copy” in Records", mark=_mark,
        before_save=_changes_button, below=_ready_made)

    go.on_click(_export)
    pill_cells.on_move("name", _move)
    _draw()
    return {"count": count}
