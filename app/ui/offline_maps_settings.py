"""Settings → General → Detect location: the offline maps, one row for each continent.

Downloading and removing act at once and wait for no Save. The state is read from ``offline_maps``, so every window
shows the same; nothing asks the internet before a click.
"""
from __future__ import annotations

from nicegui import run, ui

from app.services import offline_maps as maps
from app.ui.confirm_dialog import confirm
from app.ui.form_section import boxed_button
from app.ui.name_sources_settings import hint

CSS = """<style>
.om-choice { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 16px; margin: 6px 0; }
.om-choice .q-btn-toggle { flex: none; }
.om-choice .head-warning { flex: 1 1 300px; }
.om-row { display: grid; grid-template-columns: 22px minmax(0, 1fr) minmax(0, 1.4fr) 130px 32px; gap: 10px;
          align-items: center; min-height: 40px; }
.om-row + .om-row { border-top: 1px solid var(--tp-base-muted); }
.om-row > .q-btn { justify-self: end; }
@media (max-width: 640px) { .om-row { grid-template-columns: 22px minmax(0, 1fr) minmax(0, 1fr) 112px 32px; } }
</style>"""


def _mb(size: int) -> str:
    return f"{size / 1e6:.0f} MB"


def build_offline_maps(header) -> None:
    """Into the current container; "Check for updates" goes into the section's ``header``."""
    ui.add_head_html(CSS)
    shown: list = [None]                        # what the rows were drawn from
    progress: dict[str, ui.label] = {}

    with header:
        check = boxed_button("Check for updates", "refresh", lambda: _check())
    rows = ui.element("div").classes("w-full")
    said = ui.label().classes("text-xs")
    said.bind_visibility_from(said, "text", backward=bool)
    hint(maps.ATTRIBUTION)
    dialogs = ui.element("div")                 # a menu's own place is gone when its item is clicked

    def _state() -> tuple:
        return maps.installed(), set(maps.running), dict(maps.failed), maps.latest

    def _tick() -> None:
        if (now := _state()) != shown[0]:
            shown[0] = now
            _draw(*now)
        for name, label in progress.items():
            if state := maps.running.get(name):
                label.set_text("Stopping…" if state.cancelled else
                               f"{min(100, 100 * state.done // max(1, state.total))} % of {_mb(state.total)}")

    def _draw(here: dict, running: set, failed: dict, latest: dict) -> None:
        rows.clear()
        progress.clear()
        with rows:
            for entry in ({m.name: m for m in maps.KNOWN} | here | latest).values():
                _row(entry, here.get(entry.name), entry.name in running, failed.get(entry.name))

    def _row(entry: maps.MapFile, mine: maps.MapFile | None, busy: bool, problem: str | None) -> None:
        newer = bool(mine and entry.sha256 != mine.sha256)
        with ui.element("div").classes("om-row").props(f'data-map="{entry.name}"'):
            ui.icon("check_circle" if mine else "", size="20px").style("color:var(--tp-success)")
            ui.label(entry.title).classes("text-sm")
            status = ui.label(problem or (("Newer version, " if newer else "Installed, " if mine else "")
                                          + _mb(entry.bytes))).classes("text-xs")
            status.style(f"color:var(--tp-{'danger' if problem else 'warning' if newer and not busy else 'base-soft'})")
            if busy:
                progress[entry.name] = status
                boxed_button("Cancel", "close", lambda: maps.cancel(entry.name))
            elif newer or not mine:
                boxed_button("Update" if newer else "Download", "download", lambda: _start(entry))
            else:
                ui.element("div")
            if mine and not busy:
                with ui.button(icon="more_vert").props(f'flat dense round size=sm aria-label="More for {entry.title}"'):
                    with ui.menu():
                        ui.menu_item("Remove", on_click=lambda: _remove(entry)).classes("text-negative")

    def _start(entry: maps.MapFile) -> None:
        maps.start(entry.name, entry.bytes)
        said.set_text("")
        _tick()

    async def _remove(entry: maps.MapFile) -> None:
        with dialogs:
            sure = await confirm(title=f"Remove the map “{entry.title}”?", action_label="Remove",
                                 body="Detect location then asks Nominatim there. Your records stay as they are, and "
                                      "you can download the map again.")
        if not sure:
            return
        try:
            maps.remove(entry.name)
        except OSError as ex:
            ui.notify(f"Not removed: {ex}", type="negative")
        _tick()

    async def _check() -> None:
        check.disable()
        said.set_text("Checking…")
        said.style("color:var(--tp-base-soft)")
        try:
            await run.io_bound(maps.available)
        except maps.MapError as ex:
            said.set_text(f"Could not check: {ex}")
            said.style("color:var(--tp-danger)")
            return
        finally:
            check.enable()
        here, latest = maps.installed(), maps.latest
        n = sum(m.sha256 != latest[k].sha256 for k, m in here.items() if k in latest)
        said.set_text(f"{n} of your maps {'has' if n == 1 else 'have'} a newer version." if n else
                      "Your maps are up to date." if here else "No map is downloaded yet.")
        _tick()

    _tick()
    ui.timer(1.0, _tick)
