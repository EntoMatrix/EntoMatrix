"""Import / Export → Export → "Pictures and files": the files of the specimens, copied into a folder
under names one can read. Which specimens is chosen above it (`export_tab`), the service is `media_export`.
"""
from __future__ import annotations

import asyncio
import html
from collections import Counter
from datetime import datetime

from nicegui import ui

from app.config import save_value
from app.services import media_export as svc
from app.ui import save_to
from app.ui.form_section import boxed_button, form_section

CSS = """<style>
.xm-names { display: grid; grid-template-columns: max-content minmax(0, 1fr); gap: 10px 22px; align-items: center;
            justify-items: start; }
.xm-ex { display: grid; grid-template-columns: minmax(0, max-content) minmax(0, 1fr); gap: 3px 18px; width: 100%;
         padding-top: 10px; border-top: 1px solid var(--tp-base-border); font-size: .86rem; color: var(--tp-base-soft); }
.xm-ex b { font-family: monospace; font-weight: 400; color: var(--tp-heading); overflow-wrap: anywhere; }
@media (max-width: 640px) { .xm-names, .xm-ex { grid-template-columns: minmax(0, 1fr); gap: 4px; } }
</style>"""


def _n(n: int, one: str) -> str:
    return f"{n:,} {one}{'' if n == 1 else 's'}"


def _examples(p: svc.Plan, how: svc.Naming) -> list[tuple[str, str]]:
    """(names, what they are), of the user's own files."""
    groups: dict = {}
    for name, item in p.files:
        named_by_taxon = how.after == "taxon" or not (item.number or "").strip()
        groups.setdefault((named_by_taxon, item.taxon if named_by_taxon else item.co_id), []).append(name)
    numbered = [names for (by_taxon, _), names in groups.items() if not by_taxon]
    by_taxon = [names for (by_taxon, _), names in groups.items() if by_taxon]
    out = []
    first = by_taxon if how.after == "taxon" else numbered
    of = "of a species" if how.after == "taxon" else "of a specimen"
    if one := next((n for n in first if len(n) == 1), None):
        out.append((one[0], f"the only file {of}"))
    if several := next((n for n in first if len(n) > 1), None):
        out.append((", ".join(several[:2]) + (" …" if len(several) > 2 else ""),
                    f"several files {of}" + (", the main picture first" if how.after != "taxon" else "")))
    if how.after != "taxon" and by_taxon:
        out.append((by_taxon[0][0], "without a catalog number"))
    return out + [(svc.LIST_NAME, "the list: file, catalog number, name, caption, photographer, licence")]


def build_export_media(session_factory) -> dict:
    """The sections and the button, in the current context. Returns ``count(choice)``, to call when the
    specimens changed (``choice``: the arguments of `media_export.gather`)."""
    ui.add_head_html(CSS)
    how = svc.naming()
    st: dict = {"found": None, "choice": None, "plan": None, "turn": 0, "busy": False, "done": 0, "off": set()}

    with ui.element("div").classes("ce-form"):
        with form_section("Files", "folder_open")[1]:
            kinds = ui.row().classes("items-center gap-x-6 gap-y-1")
        with form_section("File names", "drive_file_rename_outline")[1]:
            with ui.element("div").classes("xm-names"):
                def choose(label: str, options: dict, value: str):
                    text = ui.label(label).classes("text-sm")
                    toggle = ui.toggle(options, value=value).props(
                        f"no-caps dense unelevated padding='4px 12px' aria-label=\"{label}\"")
                    toggle.on_value_change(lambda _: _renamed())
                    return text, toggle
                _, after = choose("Named after", svc.NAMED_AFTER, how.after)
                _, between = choose("Between the parts", svc.BETWEEN, how.between)
                without = choose("Without a catalog number", svc.WITHOUT_NUMBER, how.without_number)
            examples = ui.html("").classes("w-full")
    with ui.row().classes("items-center gap-3"):
        note = ui.label().classes("text-sm")
        again = boxed_button("Count again", "refresh", lambda: count(st["choice"]))
        again.set_visibility(False)
    with ui.row().classes("w-full items-center justify-end gap-3"):
        go = ui.button("Export", icon="save_alt").props("no-caps").classes("btn-save")

    def _how() -> svc.Naming:
        return svc.Naming(after.value, between.value, without[1].value)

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
        there = Counter(i.kind for i in st["found"].items)
        kinds.clear()
        with kinds:
            for kind, title in svc.KINDS.items():
                if there[kind]:
                    ui.checkbox(f"{title} ({there[kind]:,})", value=kind not in st["off"],
                                on_change=lambda e, k=kind: (st["off"].discard(k) if e.value else st["off"].add(k),
                                                             _show())).props("dense")
            if not there:
                ui.label("These specimens have no pictures or files.").classes("text-sm") \
                    .style("color:var(--tp-base-soft)")

    def _show() -> None:
        """Names, examples and numbers; reads nothing."""
        for x in without:
            x.set_visibility(after.value != "taxon")
        found = st["found"]
        if found is None:
            return
        p = st["plan"] = svc.plan(found, _how(), set(svc.KINDS) - st["off"])
        examples.set_content('<div class="xm-ex">' + "".join(
            f"<b>{html.escape(names)}</b><span>{html.escape(what)}</span>" for names, what in _examples(p, _how()))
            + "</div>" if p.files else "")
        parts = [f"{_n(len(p.files), 'file')} of {_n(p.specimens, 'specimen')}, {svc.size_text(p.size)}."]
        calm = True
        if p.by_taxon:
            parts.append(f"{p.by_taxon:,} without a catalog number {'is' if p.by_taxon == 1 else 'are'} "
                         "named after the taxon.")
        if p.nameless:
            n = len({i.co_id for i in p.nameless})
            parts.append(f"{_n(n, 'specimen')} without a catalog number {'is' if n == 1 else 'are'} left out, "
                         f"see {svc.LIST_NAME}.")
        if found.left_out:
            parts.append(f"{found.left_out:,} confidential left out.")
            calm = False
        if inside := len({i.co_id for _, i in p.files if i.confidential}):
            parts.append(f"{inside:,} confidential in the folder, marked in {svc.LIST_NAME}.")
            calm = False
        if found.unnamed:
            parts.append(f"{found.unnamed:,} without the photographer’s name in {svc.LIST_NAME} "
                         "(a collector without consent, see Settings).")
            calm = False
        if found.no_consent:
            parts.append(f"{found.no_consent:,} left out: a collector has not consented (see Settings).")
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
        choice, told, p = st["choice"], st["found"], st["plan"]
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
            return svc.write(p, parent, now=datetime.now(), progress=lambda n: st.update(done=n))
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
