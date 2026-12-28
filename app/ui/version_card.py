"""The card "Version" of Overview: which one this is, whether there is a newer one, and the button to look."""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime

from nicegui import ui

from app import config, paths
from app.services import file_manager, updates
from app.ui.form_section import boxed_button

_log = logging.getLogger(__name__)
_SOFT = "color:var(--tp-base-soft)"


def when_checked(stamp: str, now: datetime | None = None) -> str:
    at, now = datetime.fromisoformat(stamp), now or datetime.now()
    days = (now.date() - at.date()).days
    return f"last checked today, {at:%H:%M}" if days <= 0 else \
        "last checked yesterday" if days == 1 else f"last checked {days} days ago"


def build_version_card() -> dict:
    """Into the current container. Returns ``{"check_if_due"}``, which the page calls now and then."""
    own, folder = paths.version(), config._DATA_DIR
    state = {"busy": False}

    with ui.card().classes("w-full shadow-sm gap-3").props("data-card=version"):
        with ui.row().classes("items-center w-full gap-3"):
            ui.icon("new_releases", size="22px").style("color:var(--tp-secondary)")
            ui.label("Version").classes("section-label")
            ui.space()
            when = ui.label().classes("text-sm").style(_SOFT)
            button = boxed_button("Check now", "refresh", lambda: check())
        with ui.row().classes("items-center w-full gap-x-4 gap-y-2"):
            ui.label(f"EntoMatrix {own}").classes("text-lg font-medium")
            said = ui.row().classes("items-center gap-x-3 gap-y-2")
            ui.space()
            daily = ui.checkbox("Check once a day", value=config.get_config().update_check,
                                on_change=lambda e: switch(e.value)).props("dense").classes("text-sm")
            daily.tooltip("Asks GitHub for the newest version. Nothing about you or your collection is sent.")
        # A row of its own: nothing above moves when there is a newer version.
        update = ui.row().classes("items-center w-full gap-x-3 gap-y-2")

    def render() -> None:
        found = updates.last()
        when.set_text(when_checked(found.checked_at) if found else "not checked yet")
        said.clear()
        update.clear()
        update.set_visibility(False)
        if found is None:
            return
        newer = updates.compare(found, own)
        with said:
            if newer > 0:
                ui.icon("arrow_circle_up", size="22px").style("color:var(--tp-warning)")
                ui.label(f"EntoMatrix {found.version} is available"
                         + (f" (published {found.published})" if found.published else "")).classes("text-sm")
            elif newer == 0:
                ui.icon("check_circle", size="22px").style("color:var(--tp-success)")
                ui.label("This is the newest version").classes("text-sm")
            else:
                # Not published, or a pre-release: GitHub's answer leaves those out.
                ui.label(f"Newer than the newest regular release, {found.version}" if found.version
                         else "There is no regular release yet").classes("text-sm").style(_SOFT)
        if newer > 0:
            update.set_visibility(True)
            with update:
                with ui.row().classes("items-start no-wrap gap-2 w-full"):
                    ui.icon("warning", size="22px").style("color:var(--tp-warning)")
                    with ui.column().classes("gap-0 min-w-0"):
                        ui.label("Back up the data folder before installing updates").classes("text-sm font-medium")
                        # The database is not complete in its file as long as it is open.
                        ui.label("Close the app first, then copy the whole folder to another place."
                                 + (" After that, run the installer." if paths.is_installed() else "")) \
                            .classes("text-sm").style(_SOFT)
                        ui.label(str(folder)).classes("text-sm break-all").style(_SOFT)
                        # Not `media_dir()`, which creates it: the disk may not be there.
                        if not (media := (folder / (config.get_config().media_dir or "media")).resolve()) \
                                .is_relative_to(folder.resolve()):
                            ui.label(f"Copy the pictures and files, too: {media}").classes("text-sm break-all").style(_SOFT)
                boxed_button("Open data folder", "folder_open",
                             lambda: asyncio.to_thread(file_manager.reveal, folder / paths.DB_NAME))
                boxed_button("Repository", "code").props(f"href={updates.PROJECT} target=_blank rel=noopener")
                ui.button("What is new and download", icon="open_in_new").props(
                    f'no-caps unelevated href="{found.url}" target=_blank rel=noopener').classes("btn-save")
                if not paths.is_installed():
                    ui.label("This copy runs from its source code: update it there, not with the installer.") \
                        .classes("text-sm").style(_SOFT)

    async def check(by_itself: bool = False) -> None:
        if state["busy"]:
            return
        state["busy"] = True
        button.disable()
        try:
            await updates.check()
        except updates.CheckFailed as exc:
            _log.info("Look for a newer version: %s", exc)
            if not by_itself:
                ui.notify(str(exc), type="negative")
        finally:
            state["busy"] = False
            button.enable()
        render()

    def switch(on: bool) -> None:
        try:
            saved, why = config.save_value("update_check", on), "the file with the settings cannot be read"
        except OSError as exc:
            saved, why = False, str(exc)
        if not saved:
            ui.notify(f"This counts only until the app is closed; it could not be saved: {why}", type="negative")

    async def check_if_due() -> None:
        if updates.is_due():
            await check(by_itself=True)
        else:
            render()            # another window may have looked

    render()
    return {"check_if_due": check_if_due}
