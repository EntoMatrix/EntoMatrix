"""The photos and sounds of an iNaturalist observation, to be ticked and saved with ours.

Openly licensed ones are ticked, others only when they are the user's own (the person who is the
default recordedBy). A ticked file is fetched at once, into a temporary folder: saving needs no
internet then, and what is not saved leaves nothing in the media folder.
"""
from __future__ import annotations

import asyncio
import html
import tempfile
from collections.abc import Callable
from pathlib import Path

from nicegui import ui

import app.services.inaturalist as inat
import app.services.media as media_svc
import app.services.person_defaults as pd_svc
from app.models import Person
from app.services import persons

CSS = """<style>
.if-list { display: flex; flex-wrap: wrap; gap: 10px; }
.if-file { position: relative; width: 96px; padding: 0; border: 0; background: none; text-align: left; cursor: pointer;
           font-family: inherit; font-size: .74rem; line-height: 1.3; color: var(--tp-base-soft); overflow-wrap: anywhere; }
.if-pic { width: 96px; height: 72px; border-radius: 5px; border: 2px solid var(--tp-base-border); display: flex;
          align-items: center; justify-content: center; overflow: hidden; background: var(--tp-base-background); }
.if-pic img { width: 100%; height: 100%; object-fit: cover; opacity: .45; }
.if-file .if-box { position: absolute; left: 5px; top: 5px; font-size: 20px; border-radius: 4px; color: var(--tp-base-soft);
                   background: var(--tp-base-foreground); }
.if-file[aria-checked=true] .if-pic { border-color: var(--tp-secondary); }
.if-file[aria-checked=true] .if-pic img { opacity: 1; }
.if-file[aria-checked=true] .if-box { color: var(--tp-secondary); }
.if-file.if-failed .if-pic { border-color: var(--tp-danger); }
.if-file:focus-visible .if-pic { outline: 2px solid var(--tp-secondary); outline-offset: 2px; }
.if-small .if-file, .if-small .if-pic { width: 72px; }
.if-small .if-pic { height: 54px; }
.if-small .if-box { font-size: 16px; left: 3px; top: 3px; }
.if-said { font-size: .86rem; line-height: 1.5; color: var(--tp-base-soft); }
.if-bad { color: var(--tp-danger); }
</style>"""
_AT_ONCE = asyncio.Semaphore(3)


def _count(files: list[dict]) -> str:
    """"2 of 3 photos", "1 of 2 photos and sounds"."""
    kinds = {f["file"].kind for f in files}
    word = "photo" if kinds == {"Image"} else "sound" if kinds == {"Sound"} else "photos and sounds"
    several = "s" if len(files) != 1 and len(kinds) == 1 else ""
    return f"{sum(f['on'] for f in files)} of {len(files)} {word}{several}"


def build_inat_files(session_factory, observation: inat.Observation, *, small: bool = False,
                     on_change: Callable[[], None] = lambda: None) -> dict:
    """The previews, in the current context. Returns ``blockers()``, ``commit(session, fo_id)`` and
    ``close()`` (give up what was fetched)."""
    with session_factory() as s:
        me = pd_svc.get_defaults(s)[1]
        # The photographer as People write the name, so that what is set for the person holds for the photo too.
        known = {name: found[0] for name in {f.photographer for f in observation.files}
                 if len(found := persons.spellings(s, name)) == 1}
    files = [{"file": f, "on": f.open or bool(me and known.get(f.photographer, f.photographer) == me), "path": None, "task": None, "problem": ""}
             for f in observation.files]
    if not files:
        return {"blockers": list, "commit": lambda session, fo_id: None, "close": lambda: None}
    ui.add_head_html(CSS)
    store = tempfile.TemporaryDirectory(prefix="entomatrix-", ignore_cleanup_errors=True)
    closed = [False]

    async def fetch(f: dict) -> None:
        try:
            async with _AT_ONCE:
                if closed[0] or not f["on"]:
                    return
                data = await inat.download(f["file"])
                if closed[0]:
                    return
                path = Path(store.name) / str(files.index(f))
                await asyncio.to_thread(path.write_bytes, data)
                f["path"] = path
        except (inat.LookupFailed, OSError) as exc:
            f["problem"] = str(exc)             # stays ticked: Save asks what to do about it
        finally:
            f["task"] = None
            if not closed[0] and not said.is_deleted:
                show()

    def want(f: dict) -> None:
        if f["on"] and f["path"] is None and f["task"] is None:
            f["problem"] = ""
            f["task"] = asyncio.create_task(fetch(f))

    def toggle(f: dict) -> None:
        f["on"] = not f["on"]
        want(f)
        show()

    def show() -> None:
        for f in files:
            f["button"].props(f'aria-checked={"true" if f["on"] else "false"}')
            f["box"].set_name("check_box" if f["on"] else "check_box_outline_blank")
        text = f"<b>{_count(files)}</b> {'is' if sum(f['on'] for f in files) == 1 else 'are'} attached when you save"
        waiting = sum(f["task"] is not None and f["on"] for f in files)
        if waiting:
            text += f" · fetching {waiting} …"
        for f in files:
            bad = bool(f["on"] and f["problem"])
            f["button"].classes(add="if-failed") if bad else f["button"].classes(remove="if-failed")
        problems = list(dict.fromkeys(f["problem"] for f in files if f["on"] and f["problem"]))
        said.set_content(text + "".join(f'<br><span class="if-bad">{html.escape(p)}. Untick it, or tick it anew to '
                                        'try again.</span>' for p in problems))
        on_change()

    said = ui.html("").classes("if-said")
    with ui.element("div").classes("if-list" + (" if-small" if small else "")):
        for f in files:
            file = f["file"]
            what = "photo" if file.kind == "Image" else "sound"
            f["button"] = ui.element("button").classes("if-file").props("type=button role=checkbox") \
                .on("click", lambda _, f=f: toggle(f))
            f["button"]._props["aria-label"] = f"Attach the {what} of {file.photographer}, {file.licence}"
            with f["button"]:
                with ui.element("div").classes("if-pic"):
                    if file.preview:
                        ui.html(f'<img src="{html.escape(file.preview)}" alt="" loading="lazy" referrerpolicy="no-referrer">') \
                            .style("display:contents")
                    else:
                        ui.icon("graphic_eq", size="28px")
                f["box"] = ui.icon("check_box").classes("if-box")
                ui.html(f"{html.escape(file.photographer)}<br>{html.escape(file.licence)}")
    if any(not f["file"].open for f in files):
        ui.label("All rights reserved: tick it only if it is yours or you may use it.").classes("if-said")
    for f in files:
        want(f)
    show()

    def blockers() -> list[dict]:
        missing = [f for f in files if f["on"] and f["path"] is None]
        if not missing:
            return []
        failed = any(f["problem"] for f in missing)
        return [{"what": "photos", "field": None, "text":
                 "A photo from iNaturalist could not be fetched: untick it, or tick it anew to try again" if failed
                 else "The photos from iNaturalist are still being fetched"}]

    def commit(session, fo_id: int) -> None:
        for f in files:
            if not f["on"]:
                continue
            file = f["file"]
            found = persons.spellings(session, file.photographer)
            by = found[0] if len(found) == 1 else file.photographer
            people = session.query(Person).filter_by(full_name=by).all()
            media_svc.attach_stored(
                session, target_kind="field_occurrence", target_id=fo_id,
                meta=media_svc.store_bytes(f["path"].read_bytes(), file.name), category=file.kind,
                license=file.licence, creator=by, source=file.page,
                rights_holder_id=people[0].id if len(people) == 1 else None)

    def close() -> None:
        closed[0] = True
        store.cleanup()

    return {"blockers": blockers, "commit": commit, "close": close}
