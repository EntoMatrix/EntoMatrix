"""Import / Export → Export → "Media": whether the pictures and files of the records are exported with the table,
which of them, and how they are called. Counted, told and written by the page (`export_tab`); the service is
`media_export`.

The file name is put together from cells like the columns of the table (`pill_cells`, `file_names`), and
can be saved by itself (#200).
"""
from __future__ import annotations

import html
from collections import Counter
from collections.abc import Callable
from dataclasses import replace

from nicegui import ui

from app.config import get_config
from app.services import file_name_templates as templates, media_export as svc, table_export
from app.services.export_templates import Media
from app.services.file_names import FIELDS, READY_MADE, SOURCES, SPACES, USUAL, WITHOUT_NUMBER, Facts, Names, Piece, \
    problem, values
from app.ui import pill_cells
from app.ui.dwc_help import explain, mark
from app.ui.form_section import form_section
from app.ui.saved_rail import ask_name, read_as

CSS = """<style>
.xm-row { display: grid; grid-template-columns: 128px minmax(0, 1fr); gap: 6px 10px; align-items: center; width: 100%; }
.xm-name { display: flex; flex-direction: column; gap: 14px; width: 100%; }
.xm-which:not(.hidden) + .xm-name { margin-top: 4px; padding-top: 14px; border-top: 1px solid var(--tp-base-border); }
.xm-ex { display: grid; grid-template-columns: minmax(0, max-content) minmax(0, 1fr); gap: 3px 18px; width: 100%;
         padding-top: 10px; border-top: 1px solid var(--tp-base-border); font-size: .86rem; color: var(--tp-base-soft); }
.xm-ex b { font-family: monospace; font-weight: 400; color: var(--tp-heading); overflow-wrap: anywhere; }
@media (max-width: 640px) { .xm-row, .xm-ex { grid-template-columns: minmax(0, 1fr); gap: 4px; } }
</style>"""


_HELP_MEDIA = ("Copies pictures and other files into a new folder, together with the table, and gives them readable names. "
               "Nothing in the database is changed.",
               "The column associatedMedia of the table has the names of the files. What each file is, its caption, "
               "photographer and licence stand in a second sheet “Media”, with CSV in a file media.csv.")
_TAXONWORKS = (
    "For the task “New filename depicting image” in TaxonWorks. It finds the collection object by the file name, "
    "which has to be exactly its catalog number, and only if the object is there already.",
    "Drop the pictures of the folder there, then those of the folders 2, 3 … one after the other: several pictures "
    "of one object have the same name.",
    "Pictures only. Captions, photographers and licences are not taken over. A picture of several objects is shown "
    "with the first one only. TaxonWorks calls the task a prototype: try it with a few first.",
    "What is confidential is decided by Settings, for the table too.")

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
                                          (more, "a second picture of an object, in a folder of its own")) if n]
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
    return out


# REVIEW 0.2.1: The examples must be named exactly as the exported files. Look at templates that name a field
# which no longer exists, and at unsaved changes when another template is chosen.
class MediaCard:
    """The card, in the current context. ``changed(recount)``: something was chosen; ``recount``: other files, or
    another privacy, are concerned. Until then `show` has to be given the files of the records (`media_export.gather`)."""

    def __init__(self, session_factory, changed: Callable[[bool], object]):
        ui.add_head_html(CSS)
        self._sessions, self._changed = session_factory, changed
        self._found: svc.Found | None = None
        self._plan: svc.Plan | None = None
        self._wrong = ""
        self._sources, self._off = {"collection_object"}, set()
        self._names: Names | None = self._usual()       # None: for TaxonWorks
        self._from: int | str | None = None             # the saved or ready-made file name it began with
        self._shown: list = []
        self._build()
        self._draw()

    # ── for the page ──────────────────────────────────────────────────────────
    @property
    def on(self) -> bool:
        return bool(self._tick.value)

    @property
    def for_taxonworks(self) -> bool:
        return self.on and self._names is None

    def state(self) -> Media:
        """What a template keeps."""
        return Media(True, frozenset(self._sources), frozenset(self._off), self._names) if self.on else Media()

    def use(self, media: Media) -> str | None:
        """From a template. Returns what of it cannot be used."""
        said = None
        self._tick.set_value(media.on)
        if media.on:
            self._sources, self._off = set(media.sources), set(media.kinds_off)
            self._names, self._from = media.names, None
            if media.names is None and not get_config().taxonworks_enabled:
                self._names = Names(())
                said = "The files are named for TaxonWorks, which is switched off in Settings. Choose a file name."
        self._unfold()
        self._draw()
        return said

    def show(self, found: svc.Found | None) -> None:
        """The files of the records as they are now; None: not known yet, or not wanted."""
        self._found = found
        if found is not None:
            self._draw_kinds()
        self._show()

    @property
    def found(self) -> svc.Found | None:
        return self._found

    def unnamed(self) -> str | None:
        """Why a template cannot keep the media so."""
        return problem(self._names) if self.on and self._names is not None else None

    def problem(self) -> str | None:
        """Why nothing can be exported so."""
        if not self.on:
            return None
        if self._wrong:
            return self._wrong
        return "No file to export: choose others, or untick “Export media”." \
            if self._plan is not None and not self._plan.files else None

    def plan(self, found: svc.Found, taken) -> svc.Plan:
        """What gets which name, beside the files ``taken``."""
        return self.planner()(found, taken)

    def planner(self) -> Callable[[svc.Found, tuple], svc.Plan]:
        """`plan` with what is chosen now, whatever is chosen meanwhile."""
        names, kinds, sources = self._names, set(svc.KINDS) - self._off, set(self._sources)
        return lambda found, taken: svc.plan(found, names, kinds, sources, taken)

    def names_of(self, keys) -> str:
        """The files of one record (`table_export.media_keys`), as they stand in the table."""
        return "" if self._plan is None else table_export.media_names(self._plan.by_record(), keys) or ""

    def told(self, where: str, table_marked: bool) -> tuple[list[str], list[str], bool]:
        """(how many files, what else is to be said, is any of it a warning). ``where``: what tells of each file.
        ``table_marked``: the page says already that something confidential is in it."""
        p, found = self._plan, self._found
        if not self.on or p is None or found is None:
            return [], [], False
        of = {"collection_object"} if self._names is None else self._sources
        kinds = {"Image"} if self._names is None else set(svc.KINDS) - self._off
        calm, warn = [], []
        if p.by_taxon:
            calm.append(f"{p.by_taxon:,} without a catalog number {'is' if p.by_taxon == 1 else 'are'} "
                        "named after the taxon.")
        if self._names is None and (n := sum(len({i.owner for i in items}) > 1 for _, items in p.files)):
            calm.append(f"{n:,} of several objects: TaxonWorks shows {'it' if n == 1 else 'them'} with the first only, "
                        f"see {where}.")
        for why, n in Counter(why for why, _ in {(why, i.owner) for i, why in p.left}).items():
            calm.append(f"{n:,} {why}, see {where}.")
        withheld, unnamed, unasked = svc.told(found, p, of, kinds)
        if n := withheld:
            warn.append(f"{_n(n, 'file')} will not be exported (confidential).")
        marked = sum(any(i.confidential for i in items) for _, items in p.files)
        if marked and not table_marked:
            warn.append(f"{marked:,} confidential in the folder. A column to mark confidential records was added to {where}.")
        if n := unnamed:
            warn.append(f"{_n(n, 'file')} will be exported without the photographer’s name "
                        "(a collector who is not to be named).")
        if n := svc.named_in_text(p):
            warn.append(f"Such a name may still be in the file name, caption, place, source or photographer of {_n(n, 'file')}, see {where}.")
        if n := unasked:
            warn.append(f"{_n(n, 'file')} will be exported with the name of a photographer "
                        "without a recorded consent to be named.")
        return [f"{_n(len(p.files), 'file')}, {svc.size_text(p.size)}."], calm + warn, bool(warn)

    # ── the card ──────────────────────────────────────────────────────────────
    def _build(self) -> None:
        with ui.element("div").classes("ce-form"):
            head, self._body = form_section("Media", "perm_media")
        bar = head.parent_slot.parent
        self._frame = bar.parent_slot.parent
        explain(bar.default_slot.children[1], "Media", *_HELP_MEDIA)
        with bar:
            self._tick = ui.checkbox("Export media").props("dense").classes("ml-4 text-sm")
        self._tick.move(bar, 2)
        self._tick.on("update:model-value", lambda _: self._ticked())

        def row(label: str) -> ui.element:
            line = ui.element("div").classes("xm-row")
            with line:
                ui.label(label).classes("xa-g")
            return line
        with self._body:
            with ui.element("div").classes("w-full flex flex-col gap-2 xm-which") as self._which:
                with row("Files of"):
                    self._of = ui.row().classes("items-center gap-x-6 gap-y-1").props('role=group aria-label="Files of"')
                with row("Kinds"):
                    self._kinds = ui.row().classes("items-center gap-x-6 gap-y-1").props('role=group aria-label="Kinds of files"')
            with ui.element("div").classes("xm-name"):
                with row("File name"), ui.row().classes("items-center gap-1 w-full no-wrap"):
                    self._pick = ui.select({}).props('outlined dense aria-label="Saved file names"').classes("w-72")
                    self._pick.on("update:model-value", lambda _: self._picked())
                    with read_as(ui.button(icon="more_vert").props("flat dense round size=sm"), "Menu of the file name"):
                        self._menu = ui.menu().props("auto-close")
                    ui.space()
                    self._clear = ui.button("Clear", icon="backspace", on_click=lambda: self._put(Names(()), None)) \
                        .props("flat dense no-caps size=sm")
                    explain(self._clear, "File name", "Put the name together from fields and text. Drag a cell by its name to "
                                                      "move it, or press Alt+← or Alt+→ in its text.",
                            "The examples are from the files you have chosen. “Empty here”: none of them has this, "
                            "and it is left out of their names.")
                self._taxonworks = ui.label("TaxonWorks finds a collection object by the file name, so it is exactly the catalog "
                                            "number. Pictures of collection objects only.").classes("text-sm")
                explain(self._taxonworks, templates.TAXONWORKS, *_TAXONWORKS)
                self._cells = ui.element("div").classes("w-full")
                with ui.element("div").classes("w-full flex flex-col gap-2") as self._offer:
                    for title, pieces in _OFFERED.items():
                        pill_cells.pills(title, pieces, _draw_title, self._add)

                def choose(label: str, offered: dict, field: str) -> tuple[ui.element, ui.toggle]:
                    with row(label) as line:
                        toggle = ui.toggle(offered).props(
                            f"no-caps dense unelevated padding='4px 12px' aria-label=\"{label}\"").classes("justify-self-start")
                    toggle.on("update:model-value", lambda _: self._change(replace(self._names, **{field: toggle.value})))
                    return line, toggle
                with ui.element("div").classes("w-full flex flex-col gap-2") as self._options:
                    self._spaces = choose("Instead of spaces", SPACES, "spaces")[1]
                    self._no_number, self._without = choose("Without a catalog number", WITHOUT_NUMBER, "without_number")
                self._examples = ui.html("").classes("w-full")
        pill_cells.on_move("name", self._move)
        self._unfold()

    def _unfold(self) -> None:
        self._body.set_visibility(self.on)
        self._frame.classes(remove="ce-section--closed") if self.on else self._frame.classes(add="ce-section--closed")

    def _ticked(self):
        self._unfold()
        if not self.on:
            self._found = None
        self._show()
        return self._changed(True)

    def _draw_kinds(self) -> None:
        items = self._found.items

        def tick(title: str, n: int, value: bool, chosen: set, key: str, put: bool) -> None:
            """``put``: is it in ``chosen`` when it is ticked, or when it is not."""
            def on_change(e) -> None:
                chosen.add(key) if e.value == put else chosen.discard(key)
                self._draw_kinds()
                self._show()
                self._changed(False)
            ui.checkbox(f"{title} ({n:,})", value=value, on_change=on_change).props("dense")
        there = Counter(of for of, _ in {(i.of, i.path) for i in items})
        self._of.clear()
        with self._of:
            for of, title in SOURCES.items():
                if there[of]:
                    tick(title, there[of], of in self._sources, self._sources, of, True)
            if not items:
                ui.label("There are no pictures or files.").classes("text-sm") \
                    .style("color:var(--tp-base-soft)")
        there = Counter(kind for kind, _ in {(i.kind, i.path) for i in items if i.of in self._sources})
        self._kinds.clear()
        with self._kinds:
            for kind, title in svc.KINDS.items():
                if there[kind]:
                    tick(title, there[kind], kind not in self._off, self._off, kind, False)

    # ── the file name ─────────────────────────────────────────────────────────
    def _put(self, names: Names | None, chosen):
        """Another file name as a whole, ``chosen`` from the list."""
        other = (names is None) != (self._names is None)
        self._names, self._from = names, chosen
        self._draw()
        return self._changed(other)

    def _change(self, names: Names, *, draw: bool = False) -> None:
        self._names = names
        self._draw() if draw else self._show()
        self._changed(False)

    def _pieces(self, pieces: list[Piece]) -> None:
        self._change(replace(self._names, pieces=tuple(pieces)), draw=True)

    def _add(self, piece: Piece) -> None:
        if self._names is not None:
            self._pieces([*self._names.pieces, piece])

    def _move(self, at: int, to: int) -> None:
        pieces = list(self._names.pieces) if self._names is not None else []
        if 0 <= at < len(pieces) and 0 <= to < len(pieces):
            pieces.insert(to, pieces.pop(at))
            self._pieces(pieces)

    def _leave_out(self, at: int) -> None:
        self._pieces([p for i, p in enumerate(self._names.pieces) if i != at])

    def _type(self, at: int, text: str | None) -> None:
        pieces = list(self._names.pieces)
        pieces[at] = replace(pieces[at], value=text or "")
        self._change(replace(self._names, pieces=tuple(pieces)))

    def _draw(self) -> None:
        names = self._names
        self._cells.clear()
        self._shown = []
        if names is not None:
            self._spaces.value, self._without.value = names.spaces, names.without_number
            with self._cells:
                if not names.pieces:
                    ui.label("Add fields and text below, or choose a saved file name.").classes("text-sm") \
                        .style("color:var(--tp-base-soft)")
                with pill_cells.row("name", wrap=True):
                    for i, p in enumerate(names.pieces):
                        with pill_cells.cell(i):
                            self._draw_cell(i, p)
        self._show()

    def _draw_cell(self, i: int, p: Piece) -> None:
        with ui.element("div").classes("xt-f"):
            _draw_title(p)
            read_as(ui.button(icon="close", on_click=lambda: self._leave_out(i)).props("flat dense round size=xs"),
                    f"Leave out {_title(p)}")
        if p.kind in ("text", "between", "only"):
            with ui.element("div").classes("xt-a"):
                field = read_as(ui.input(value=p.value, placeholder="text", on_change=lambda e: self._type(i, e.value)).props(
                    "outlined dense maxlength=40"), f"Text of {_title(p)}")
                pill_cells.move_by_keys(field, "name", i, self._move, self._cells)
            self._shown.append(None)
        else:
            self._shown.append(ui.label().classes("xt-e"))

    def _show(self) -> None:
        """What each file will be called, and the examples; reads no file."""
        names = self._names
        self._show_saved()
        for x in (self._cells, self._options, self._offer, self._clear, self._which):
            x.set_visibility(names is not None)
        self._taxonworks.set_visibility(names is None)
        if names is not None:
            self._no_number.set_visibility(names.uses("catalogNumber"))
        self._plan, self._wrong = None, (problem(names) if names is not None else None) or ""
        if not self._wrong and self._found is not None:
            try:
                self._plan = self.plan(self._found, ())
            except ValueError as e:                     # a name too long
                self._wrong = str(e)
        p = self._plan
        self._examples.set_content('<div class="xm-ex">' + "".join(
            f"<b>{html.escape(shown)}</b><span>{html.escape(what)}</span>" for shown, what in _examples(p, names))
            + "</div>" if p is not None and p.files else "")
        if p is not None and names is not None:
            self._show_values(p)

    def _show_values(self, p: svc.Plan) -> None:
        """In each cell what it says for the first file that has something there, or that none has."""
        def about(items) -> Facts:
            return svc.facts(items[0], len({i.owner for i in items if i.of == items[0].of}) - 1)

        for at, (piece, shown) in enumerate(zip(self._names.pieces, self._shown)):
            if shown is None:
                continue
            if piece.kind == "increment":
                shown.set_text("1, 2 …")
                continue
            has = _HAS[piece.value or piece.kind]
            first = next((f for f in (about(items) for _, items in p.files) if getattr(f, has)), None)
            # None has it: something may stand in for it, the taxon for a missing number.
            tried = [first] if first else [about(items) for _, items in p.files[:200]]
            text = next((v[at] for f in tried if (v := values(f, self._names)) and v[at]), "")
            shown.set_text(f"e.g. {text}" if text else "empty here" if p.files else "")

    # ── the saved file names ──────────────────────────────────────────────────
    def _read(self, fn):
        with self._sessions() as s:
            return fn(s)

    def _write(self, fn):
        with self._sessions() as s, s.begin():
            return fn(s)

    def _usual(self) -> Names:
        return self._read(templates.usual)

    def _saved(self) -> dict[int | str, tuple[str, Names | None, bool]]:
        """Key → (name, what it is, is it the default)."""
        saved = self._read(lambda s: {t.id: (t.name, templates.load(s, t.id), bool(t.is_default))
                                      for t in templates.list_templates(s)})
        ready = dict(READY_MADE) | ({templates.TAXONWORKS: None} if get_config().taxonworks_enabled else {})
        return saved | {name: (name, names, False) for name, names in ready.items()}

    def _show_saved(self) -> None:
        """The list, with the one in use: the one chosen, else one that says the same (a template has a copy)."""
        saved = self._saved()
        if self._from not in saved:
            self._from = next((key for key, (_, names, _) in saved.items() if names == self._names), None)
        changed = self._from is not None and saved[self._from][1] != self._names
        self._pick.set_options({key: name + (" · changed" if changed and key == self._from else "")
                                for key, (name, *_) in saved.items()}, value=self._from)
        self._menu.clear()
        with self._menu:
            if isinstance(self._from, int):
                name, _, default = saved[self._from]
                key = self._from
                if changed:
                    ui.menu_item("Save the changes", lambda: self._keep(lambda s: templates.update(s, key, self._names)))
            ui.menu_item("Save this file name", self._save_new)
            if isinstance(self._from, int):
                ui.menu_item("Rename", lambda: ask_name("Rename the file name", name, lambda new: self._write(
                    lambda s: templates.rename(s, key, new)), self._show_saved))
                with ui.menu_item("Unset default" if default else "Set as default",
                                  lambda: self._keep(lambda s: templates.set_default(s, None if default else key))):
                    ui.tooltip("Chosen when Export opens, and for “Save a copy” in Records")
                ui.menu_item("Delete", lambda: self._keep(lambda s: templates.delete(s, key)))

    def _picked(self):
        key = self._pick.value
        if (one := self._saved().get(key)) is None:             # deleted in another window
            self._show_saved()
            return None
        return self._put(one[1], key)

    def _keep(self, fn) -> None:
        try:
            self._write(fn)
        except ValueError as e:
            self._say(str(e), "warning")
        self._show_saved()

    def _save_new(self) -> None:
        if reason := "Its names are fixed; there is nothing to save." if self._names is None else problem(self._names):
            self._say(reason, "warning")
            return

        def create(name: str) -> None:
            self._from = self._write(lambda s: templates.create(s, name, self._names).id)
        ask_name("Save this file name", "", create, self._show_saved, done="File name saved.",
                 hint="How the files are named, not which. Also for “Save a copy” in Records.")

    def _say(self, text: str, kind: str) -> None:
        with self._frame:                      # it stays; the menu is drawn anew
            ui.notify(text, type=kind)
