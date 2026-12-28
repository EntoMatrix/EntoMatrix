"""Import / Export → Export → "Pictures and files": the files of the specimens, copied into a folder
under names one can read. Which specimens is chosen above it (`export_tab`), the service is `media_export`.
"""
from __future__ import annotations

import asyncio
import html
from collections import Counter
from dataclasses import replace
from datetime import datetime

from nicegui import ui

from app.config import get_config, save_value
from app.services import media_export as svc
from app.ui import save_to
from app.ui.dwc_help import explain
from app.ui.form_section import boxed_button, form_section

CSS = """<style>
.xm-names { display: grid; grid-template-columns: max-content minmax(0, 1fr); gap: 10px 22px; align-items: center;
            justify-items: start; }
.xm-ex { display: grid; grid-template-columns: minmax(0, max-content) minmax(0, 1fr); gap: 3px 18px; width: 100%;
         padding-top: 10px; border-top: 1px solid var(--tp-base-border); font-size: .86rem; color: var(--tp-base-soft); }
.xm-ex b { font-family: monospace; font-weight: 400; color: var(--tp-heading); overflow-wrap: anywhere; }
@media (max-width: 640px) { .xm-names, .xm-ex { grid-template-columns: minmax(0, 1fr); gap: 4px; } }
</style>"""


_LIST = "the list: file, what it belongs to, caption, photographer, licence"
_TAXONWORKS = (
    "For the task “New filename depicting image” in TaxonWorks. It finds the collection object by the file name, "
    "which has to be exactly its catalog number, and only if the object is there already.",
    "Drop the pictures of the folder there, then those of the folders 2, 3 … one after the other: several pictures "
    "of one object have the same name.",
    "Pictures only. Captions, photographers and licences are not taken over. A picture of several objects is shown "
    "with the first one only. TaxonWorks calls the task a prototype: try it with a few first.")


def _n(n: int, one: str) -> str:
    return f"{n:,} {one}{'' if n == 1 else 's'}"


def _examples(p: svc.Plan, how: svc.Naming) -> list[tuple[str, str]]:
    """(names, what they are), of the user's own files: one of each sort that is there."""
    if how.after == "taxonworks":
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
                "without" if how.after != "taxon" and not (i.number or "").strip() else "own")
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


def build_export_media(session_factory) -> dict:
    """The sections and the button, in the current context. Returns ``count(choice)``, to call when the
    specimens changed (``choice``: the arguments of `media_export.gather`)."""
    ui.add_head_html(CSS)
    how, names = svc.naming(), dict(svc.NAMED_AFTER)
    if not get_config().taxonworks_enabled:
        del names["taxonworks"]
        if how.after == "taxonworks":
            how = replace(how, after="number")
    st: dict = {"found": None, "choice": None, "plan": None, "turn": 0, "busy": False, "done": 0, "off": set(),
                "of": {"collection_object"}}

    with ui.element("div").classes("ce-form"):
        with ui.element("div").classes("w-full") as which, form_section("Files", "folder_open")[1]:
            sources = ui.row().classes("items-center gap-x-6 gap-y-1").props('role=group aria-label="Files of"')
            kinds = ui.row().classes("items-center gap-x-6 gap-y-1").props('role=group aria-label="Kinds of files"')
        with form_section("File names", "drive_file_rename_outline")[1]:
            with ui.element("div").classes("xm-names"):
                def choose(label: str, options: dict, value: str):
                    text = ui.label(label).classes("text-sm")
                    toggle = ui.toggle(options, value=value).props(
                        f"no-caps dense unelevated padding='4px 12px' aria-label=\"{label}\"")
                    toggle.on_value_change(lambda _: _renamed())
                    return text, toggle
                _, after = choose("Named after", names, how.after)
                if "taxonworks" in names:
                    explain(after, "For TaxonWorks", *_TAXONWORKS)
                between = choose("Between the parts", svc.BETWEEN, how.between)
                without = choose("Without a catalog number", svc.WITHOUT_NUMBER, how.without_number)
            examples = ui.html("").classes("w-full")
    with ui.row().classes("items-center gap-3"):
        note = ui.label().classes("text-sm")
        again = boxed_button("Count again", "refresh", lambda: count(st["choice"]))
        again.set_visibility(False)
    with ui.row().classes("w-full items-center justify-end gap-3"):
        go = ui.button("Export", icon="save_alt").props("no-caps").classes("btn-save")

    def _how() -> svc.Naming:
        return svc.Naming(after.value, between[1].value, without[1].value)

    def _renamed() -> None:
        now = _how()
        try:
            for name, value in (("media_named_after", now.after), ("media_between", now.between),
                                ("media_without_number", now.without_number)):
                save_value(name, value)
        except OSError as e:
            ui.notify(f"The choice could not be kept for the next time: {e}", type="warning")
        _show()

    def _say(text: str, colour: str = "base-soft") -> None:
        note.set_text(text)
        note.style(f"color:var(--tp-{colour})")

    def _draw_kinds() -> None:
        items = st["found"].items
        there = Counter(of for of, _ in {(i.of, i.path) for i in items})
        sources.clear()
        with sources:
            for of, title in svc.SOURCES.items():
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
        for_tw = after.value == "taxonworks"        # then all of it is fixed
        for x in without:
            x.set_visibility(after.value in ("number", "both"))
        for x in (*between, which):
            x.set_visibility(not for_tw)
        found = st["found"]
        if found is None:
            return
        p = st["plan"] = svc.plan(found, _how(), set(svc.KINDS) - st["off"], st["of"])
        of = {"collection_object"} if for_tw else st["of"]
        examples.set_content('<div class="xm-ex">' + "".join(
            f"<b>{html.escape(names)}</b><span>{html.escape(what)}</span>" for names, what in _examples(p, _how()))
            + "</div>" if p.files else "")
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
            parts.append(f"{n:,} confidential left out.")
            calm = False
        if inside := len({i.owner for _, items in p.files for i in items if i.confidential}):
            parts.append(f"{inside:,} confidential in the folder, marked in {svc.LIST_NAME}.")
            calm = False
        if n := svc.count(found.unnamed, of):
            parts.append(f"{n:,} without the photographer’s name in {svc.LIST_NAME} "
                         "(a collector who is not to be named).")
            calm = False
        if n := svc.count(found.no_consent, of):
            parts.append(f"{n:,} left out: a collector has not agreed to be named.")
            calm = False
        if n := svc.count(found.named_unasked, of):
            parts.append(f"{n:,} with the name of a photographer who has not agreed.")
            calm = False
        if missing := svc.not_included(found.to_check, found.not_taken, " with files"):
            parts += missing
            calm = False
        _say(" ".join(parts), "base-soft" if calm else "warning")
        go.set_enabled(bool(p.files) and not st["busy"])

    def _read(choice: dict) -> svc.Found:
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
        choice, told, p, named = st["choice"], st["found"], st["plan"], after.value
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

    go.on_click(_export)
    _show()
    return {"count": count}
