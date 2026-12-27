"""Where does an export go? The user is asked each time, by the system's own dialog; nothing that is
exported lands in the data folder by itself (user, 2026-12-27). `save_file` and `save_folder` ask, the
caller writes, `written` says where and shows it.
"""
from __future__ import annotations

import asyncio
import functools
import logging
import os
from pathlib import Path

from nicegui import ui

from app import paths
from app.config import get_config, save_value
from app.services import file_manager, save_dialog
from app.ui import dialog_keys

_log = logging.getLogger(__name__)


def last_folder() -> Path:
    """The one used last; at first, or if it is gone, "Documents"."""
    kept = get_config().export_folder
    return next((Path(p) for p in (kept, Path.home() / "Documents") if p and os.path.isdir(p)),     # no error for a dead drive
                Path.home())


def not_there(folder: Path) -> str:
    """Why nothing is saved into this folder, "" if it can be."""
    folder = folder.resolve()
    if folder.is_relative_to(paths.data_dir().resolve()):
        return "This is the folder of the app's own data. Choose another one."
    if paths.is_installed() and folder.is_relative_to(paths.program().resolve()):
        return "This is the folder of the program, which an update empties. Choose another one."
    return ""


def on_page(handler):
    """For the handler of a button that asks: what it says afterwards comes from the page, which stays. The
    part with the button may have been drawn anew by then, and from there a message is an error."""
    @functools.wraps(handler)
    async def run(*args, **kwargs):
        with ui.context.client:
            return await handler(*args, **kwargs)
    return run


async def save_file(name: str) -> Path | None:
    """The path for a file that is to be called ``name``. None: cancelled."""
    ending, suggested = Path(name).suffix, name
    while (path := await _ask(suggested)) is not None:
        typed = path.suffix.casefold() == ending.casefold()
        if not typed:                       # its ending was deleted; the dialog did not ask about that name
            path = path.with_name(path.name + ending)
        if _refused(path.parent):
            continue
        if not typed and path.exists():
            ui.notify(f"{path.name} is there already. Choose another name.", type="warning")
            suggested = path.name
            continue
        _keep(path.parent)
        return path
    return None


async def save_folder(title: str) -> Path | None:
    """The folder to put several files into. None: cancelled."""
    while (folder := await _ask("", title)) is not None:
        if not _refused(folder):
            _keep(folder)
            return folder
    return None


def write_file(path: Path, data: bytes) -> None:
    """Whole or not at all; the user has agreed to replace a file of that name."""
    new = path.with_name(f".{path.name}.{os.getpid()}.new")
    try:
        new.write_bytes(data)
        os.replace(new, path)
    finally:
        new.unlink(missing_ok=True)


async def written(path: Path, text: str = "") -> None:
    """Say it, and show the file in the file manager."""
    ui.notify(text or f"Saved as {path.name} in {path.parent}", type="positive", timeout=8000)
    if not os.environ.get(save_dialog.FOLDER_VARIABLE):
        await asyncio.to_thread(file_manager.reveal, path)


@on_page
async def save_bytes(name: str, data: bytes) -> Path | None:
    """All in one, for a small file that is ready."""
    path = await save_file(name)
    if path is None:
        return None
    try:
        await asyncio.to_thread(write_file, path, data)
    except OSError as exc:
        ui.notify(f"Not saved: {exc}", type="negative", timeout=8000)
        return None
    await written(path)
    return path


def _refused(folder: Path) -> bool:
    if why := not_there(folder):
        ui.notify(why, type="warning", timeout=8000)
    return bool(why)


def _keep(folder: Path) -> None:
    try:
        save_value("export_folder", str(folder))
    except OSError as exc:                  # only the suggestion for the next time
        _log.warning("The folder is not remembered: %s", exc)


async def _ask(name: str, title: str = "") -> Path | None:
    """The system's dialog; behind it a window of the page, for when it is hidden or hangs."""
    start, here = last_folder(), []
    if os.environ.get(save_dialog.FOLDER_VARIABLE):
        waiting = None
    else:
        with ui.context.client, ui.dialog(value=True).props("persistent") as waiting, ui.card().classes("gap-3"):
            ui.label("Choose in the window of your system where to save.")
            with ui.row().classes("w-full justify-end gap-2"):
                ui.button("Cancel", on_click=save_dialog.close).props("flat no-caps")
                ui.button("Choose here instead", on_click=lambda: (here.append(True), save_dialog.close())) \
                    .props("flat no-caps")
    try:
        chosen = await asyncio.to_thread(*((save_dialog.ask_file, name, start) if name else
                                           (save_dialog.ask_folder, title, start)))
    except save_dialog.Busy:                # from another window of the app; that one is closed
        save_dialog.close()
        chosen, here = None, [True]
    except save_dialog.NoDialog as exc:
        _log.info("No dialog of the system: %s", exc)
        chosen, here = None, [True]
    finally:
        if waiting is not None:
            waiting.delete()
    if here:
        return await _ask_here(name, title, start)
    if chosen is None:
        ui.notify("Nothing was saved.")     # also if a dialog failed in a way that looks like "cancelled"
    return chosen


async def _ask_here(name: str, title: str, start: Path) -> Path | None:
    """The same question in the page."""
    from app.ui.data_folder_dialog import build_folder_picker
    with ui.context.client, ui.dialog() as dlg, ui.card().classes("w-full max-w-2xl gap-3"):
        ui.label(title or "Save as").classes("section-label")
        called = ui.input("File name", value=name).classes("w-full").props("outlined dense") if name else None
        folder = build_folder_picker(start)

        def use() -> None:
            chosen, file = folder(), (called.value or "").strip() if called else ""
            if not chosen.is_absolute() or not os.path.isdir(chosen):
                ui.notify("This folder is not there.", type="warning")
            elif called and (not file or any(c in file for c in '/\\:*?"<>|') or file in (".", "..")):
                ui.notify("This is no name for a file.", type="warning")
            elif called and (chosen / file).exists():
                ui.notify(f"{file} is there already. Choose another name.", type="warning")
            else:
                dlg.submit(chosen / file if file else chosen)
        with ui.row().classes("w-full justify-end gap-2"):
            ui.button("Cancel", on_click=lambda: dlg.submit(None)).props("flat no-caps")
            ui.button("Save", on_click=use).props("no-caps").classes(f"btn-save {dialog_keys.ENTER}")
    chosen = await dlg
    dlg.delete()
    return chosen
