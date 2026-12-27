"""Choose the data folder: in Settings, and at a start without one (`run_first`, called by run.py
before anything reads a database)."""
from __future__ import annotations

import asyncio
import logging
import os
import stat
from pathlib import Path
from typing import Callable

from nicegui import run, ui

from app import paths
from app.services import data_folder as svc
from app.services.restart import restart
from app.ui import dialog_keys
from app.ui.launch_choice import build_launch_choice

_log = logging.getLogger(__name__)
_SOFT = "color:var(--tp-base-soft)"
_STOPS = {svc.OTHER, svc.REFUSED}


# The app goes away for a moment and the page waits for it: NiceGUI's "Connection lost" would sound
# like a mistake. It may say so again if the app is not back by then.
_AWAY_JS = """if (!document.getElementById('tp-away')) document.head.insertAdjacentHTML('beforeend',
    '<style id="tp-away">#popup#popup { display:none }</style>');
    setTimeout(() => document.getElementById('tp-away')?.remove(), 90000);"""


def _is_hidden(path: Path) -> bool:
    """What Windows Explorer and the Finder do not show either: AppData, Cookies, Library …"""
    if path.name.startswith("."):
        return True
    if path == Path("/Volumes"):               # hidden on macOS, but the only way to the other drives
        return False
    try:
        seen = os.lstat(path)
    except OSError:
        return True
    # Not "system": a folder with an icon of its own has that alone, and Explorer shows it.
    return bool(getattr(seen, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_HIDDEN
                or getattr(seen, "st_flags", 0) & stat.UF_HIDDEN)


def _folders(folder: Path) -> list[Path]:
    try:
        return sorted((p for p in folder.iterdir() if os.path.isdir(p) and not _is_hidden(p)),     # isdir: no error for a dead drive
                      key=lambda p: p.name.casefold())
    except OSError:
        return []


def build_folder_picker(start: Path, *, on_change: Callable[[Path, svc.Folder], None] | None = None) \
        -> Callable[[], Path]:
    """A path to type or paste, with the folders in it to click through. ``on_change`` gets what is said
    about a folder for the data; without it nothing is said."""
    def shown() -> Path:
        """The folder whose content is listed: the nearest one that is there."""
        here = Path(field.value.strip() or "/")
        if not here.is_absolute():
            return Path.home()
        return next((p for p in (here, *here.parents) if os.path.isdir(p)), Path.home())

    def look() -> None:
        here = Path((field.value or "").strip())
        if on_change:
            seen = svc.look_at(here)
            state.set_text(seen.text)
            state.style(replace="color:var(--tp-warning)" if seen.kind in _STOPS else _SOFT)
        listed.clear()
        base = shown()
        with listed:
            if base.parent != base:
                _entry("..", "arrow_upward", base.parent)
            for p in _folders(base):
                _entry(p.name, "folder", p)
        if on_change:
            on_change(here, seen)

    def _entry(name: str, icon: str, target: Path) -> None:
        with ui.item(on_click=lambda: field.set_value(str(target))).props("dense"):
            with ui.item_section().props("avatar").classes("min-w-0 pr-2"):
                ui.icon(icon, size="xs").style(_SOFT)
            with ui.item_section():
                ui.item_label(name)

    field = ui.input("Folder", value=str(start), on_change=look).classes("w-full") \
        .props("outlined dense debounce=300 spellcheck=false")
    state = ui.label().classes("text-sm")
    listed = ui.list().classes("w-full overflow-auto").style(
        "max-height:38vh; border:1px solid var(--tp-base-border); border-radius:6px")
    look()
    return lambda: Path(field.value.strip())


async def open_data_folder_dialog(current: Path, *, unsaved: Callable[[], object]) -> None:
    """Settings: copy the data to another folder, or use a collection that lies there."""
    if await unsaved():
        ui.notify("Save or clear what you have entered first: the app is started anew.", type="warning")
        return
    with ui.dialog().props("persistent") as dlg, ui.card().classes("w-full max-w-2xl gap-3"):
        ui.label("Data folder").classes("text-lg font-medium")
        ui.label(f"In use: {current}").classes("text-sm").style(_SOFT)
        note = ui.label().classes("text-sm")
        bar = ui.linear_progress(0, show_value=False).props("instant-feedback")
        bar.set_visibility(False)
        done = {"part": 0.0}
        timer = ui.timer(0.2, lambda: bar.set_value(done["part"]), active=False)

        def changed(folder: Path, seen: svc.Folder) -> None:
            picked["kind"] = seen.kind
            go.set_enabled(seen.kind in (svc.EMPTY, svc.COLLECTION) and folder != current)
            go.set_text("Use this collection" if seen.kind == svc.COLLECTION else "Copy my data here")
            note.set_text({
                svc.EMPTY: "Everything is copied there and compared, then the app starts anew with the "
                           f"copy. {current} stays as it is; delete it yourself once you are content.",
                svc.COLLECTION: "The app starts anew with the collection in that folder. "
                                f"Your data in {current} stays there and is not copied."}.get(seen.kind, ""))

        async def use() -> None:
            folder = get_folder()
            for x in (go, cancel, box):
                x.set_visibility(False)
            try:
                if picked["kind"] == svc.EMPTY:
                    note.set_text("Copying … please do not use the app in another window meanwhile.")
                    bar.set_visibility(True)
                    timer.activate()
                    ui.run_javascript("window.tpSetScope && window.tpSetScope('Copying the data folder', true)")
                    await run.io_bound(svc.copy_data, current, folder, lambda p: done.update(part=p))
                paths.choose(folder)
                # Not a timer of the page: it may be gone, and going on with the old folder would
                # put what is entered from now on where nobody looks for it.
                asyncio.get_running_loop().call_later(0.7, restart)
            except Exception as exc:
                _log.warning("Data folder not changed", exc_info=True)
                if note.is_deleted:
                    return
                ui.run_javascript("window.tpSetScope && window.tpSetScope('Copying the data folder', false)")
                timer.deactivate()
                bar.set_visibility(False)
                note.set_text(f"Nothing was changed. {exc}")
                for x in (go, cancel, box):
                    x.set_visibility(True)
                return
            if not note.is_deleted:
                ui.run_javascript("window.tpSetScope && window.tpSetScope('Copying the data folder', false)")
                ui.run_javascript(_AWAY_JS)
                note.set_text("The app is starting anew …")

        picked: dict = {}
        with ui.row().classes("w-full justify-end gap-2").style("order:9"):
            cancel = ui.button("Cancel", on_click=dlg.close).props("flat no-caps")
            go = ui.button("Copy my data here", on_click=use).props("no-caps").classes(dialog_keys.ENTER)
        box = ui.column().classes("w-full gap-2")
        with box:
            get_folder = build_folder_picker(current.parent, on_change=changed)
    dlg.on_value_change(lambda e: dlg.delete() if not e.value else None)
    dlg.open()


def run_first(problem: str, *, auto_shutdown: bool, port: int = 8080, open_window: bool = True,
              before_serving: Callable[[], object] = lambda: None) -> None:
    """Ask for the folder before the app starts: at the first start of an installed app, or when
    the chosen folder is gone. Serves one page and does not come back: a choice starts the app.
    ``before_serving``: frees the port."""
    from nicegui import app as ng_app

    from fastapi.responses import HTMLResponse

    from app.services import auto_shutdown as quitter, launcher
    from app.ui import boot_screen, theme_tokens

    @ng_app.get(boot_screen.START_PATH, include_in_schema=False)
    def start_page() -> HTMLResponse:
        """For a browser that asks only when the small server of run.py is gone."""
        quitter.page_requested()
        return HTMLResponse(boot_screen.start_document(), headers={"Cache-Control": "no-store"})

    @ui.page("/")
    def page() -> None:
        quitter.page_requested()
        dark = ui.dark_mode(None)

        async def same_theme() -> None:     # Quasar's own colours, as main.py _init_theme
            chosen = await ui.run_javascript("localStorage.getItem('tp-theme')")
            if chosen:                      # else both follow the system
                dark.set_value(chosen == "dark")

        ui.timer(0, same_theme, once=True)
        ui.add_head_html(f"{theme_tokens.CHOOSE_JS}<style>{theme_tokens.CSS}body{{background:var(--tp-base-background)}}</style>")

        def start() -> None:
            card.clear()
            with card:
                with ui.row().classes("items-center gap-3 no-wrap"):
                    ui.spinner(size="md")
                    ui.label(f"{paths.APP_NAME} is starting …").classes("text-xl font-medium")
                ui.label("This page goes on by itself. The first start takes a little longer.") \
                    .classes("text-sm").style(_SOFT)
                if picked.get("kind") == svc.EMPTY and opening.value == "app":
                    ui.label("From the next start on, it opens in a window of its own.").classes("text-sm").style(_SOFT)
                ui.run_javascript(_AWAY_JS)
                ui.timer(0.5, restart, once=True)

        with ui.card().classes("w-full max-w-2xl mx-auto mt-8 gap-3") as card:
            ui.label("Where should your collection be kept?" if not problem
                     else "The data folder was not found").classes("text-xl font-medium")
            ui.label(problem or "The database, pictures and settings go into this folder. It is yours: updating "
                                "or removing the app never touches it. Better not a folder that is "
                                "synchronised with the cloud, or a network drive.").classes("text-sm")
            if problem:
                ui.button("Try again", icon="refresh", on_click=start).props("no-caps")
                ui.label("Or choose another folder:").classes("text-sm mt-2")

            def changed(_folder: Path, seen: svc.Folder) -> None:
                picked["kind"] = seen.kind
                asked.set_visibility(seen.kind == svc.EMPTY)        # a collection brings its settings
                go.set_enabled(seen.kind in (svc.EMPTY, svc.COLLECTION))
                go.set_text("Open this collection" if seen.kind == svc.COLLECTION
                            else "Start a new collection here")

            def use() -> None:
                folder = get_folder()
                try:
                    if picked["kind"] == svc.EMPTY:
                        svc.start_empty(folder, {"launch_mode": opening.value})
                    paths.choose(folder)
                except Exception as exc:
                    _log.warning("Data folder not set", exc_info=True)
                    ui.notify(str(exc), type="negative")
                    return
                start()

            picked: dict = {}
            with ui.column().classes("w-full gap-2 mt-2").style("order:8") as asked:
                ui.label("How should the app open?").classes("text-base font-medium")
                opening = build_launch_choice("tab")
                ui.label("You can change this later in Settings.").classes("text-sm").style(_SOFT)
            with ui.row().classes("w-full justify-end").style("order:9"):
                go = ui.button("Start", on_click=use).props("no-caps")
            get_folder = build_folder_picker(paths.suggested(), on_change=changed)

    if auto_shutdown:
        quitter.register(ng_app)
    if open_window:
        import threading
        ng_app.on_startup(lambda: threading.Timer(
            1.0, lambda: launcher.open_ui(f"http://127.0.0.1:{port}/")).start())
    before_serving()
    ui.run(host="127.0.0.1", port=port, title=paths.APP_NAME, reload=False, show=False)
