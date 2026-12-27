"""Shut the server down when the last browser window closes (end-user mode).

The hidden front-door launcher (``run.py --auto-shutdown``) has no terminal and no
tray, so the only 'stop the app' gesture left is closing the window — and a local
single-user app that keeps a server running invisibly after its window is gone is a
trap. So we make closing the last window quit the server, the way a native desktop
app does: in app mode the chromeless window *is* the app.

Gated behind ``--auto-shutdown`` (only the front-door launchers pass it) so a
developer running ``start.sh`` keeps a server that survives reloads and tab-closes.

A window counts as closed when its page says so (the ``pagehide`` beacon in
session_resume.py). A connection that merely goes silent does not: an open "leave page?"
dialog or a frozen tab looks exactly like that, and quitting then would take the user's
unsaved form with it. A silent window is given up only once NiceGUI drops its session,
after ``session_resume.RECONNECT_SECONDS`` (this also covers a crashed browser).

Two guards, both needed:
- **A grace window** after the last window is gone, so a page *reload* or navigation
  (closed, immediately followed by a new page) does not quit. A page that was asked for but
  is not connected yet is a window that is opening: it gets the time the start gets, however
  slow the computer is (seen 2026-12-27: closed, opened again, and shut down under the new one).
- **A startup guard**: if no window ever connects (the browser failed to open),
  quit rather than linger forever as the very invisible server this feature exists
  to prevent. A page that was asked for (``page_requested``) is a window that did open and
  is still loading, so the time counts from the last request.

Opening a label PDF or a ``/media`` image is a plain file response, not a NiceGUI
client, so it never counts as a window and never keeps the server alive.
"""
from __future__ import annotations

import asyncio
import logging
import time

from nicegui import background_tasks

from app.services import notify as _notify
from app.services import session_resume as _session_resume

_log = logging.getLogger(__name__)

_GRACE_SECONDS = 8.0        # survive a reload before deciding the window is gone
_STARTUP_SECONDS = 60.0     # if no window connects by now, the browser never opened


_last_request: float | None = None


def page_requested() -> None:
    """A window asked for the start page or the app; it is not connected yet."""
    global _last_request
    # perf_counter: on Windows monotonic() stands still for 15 ms, and what came later looks the same.
    _last_request = time.perf_counter()


def register(app, *, grace: float = _GRACE_SECONDS,
             startup_grace: float = _STARTUP_SECONDS) -> None:
    """Wire close-to-quit onto the NiceGUI *app*. Call before ui.run()."""
    clients: set[str] = set()
    last_connect: float | None = None
    quitting = False

    @app.on_connect
    def _on_connect(client) -> None:
        nonlocal last_connect
        last_connect = time.perf_counter()
        clients.add(client.id)

    def _opening() -> float:
        """How long to wait still for a page that was asked for and has not connected."""
        if _last_request is None or (last_connect is not None and last_connect >= _last_request):
            return 0
        return max(0, _last_request + startup_grace - time.perf_counter())

    async def _quit_if_none_left(reason: str) -> None:
        nonlocal quitting
        if clients:
            return
        await asyncio.sleep(grace)
        while not clients and (left := _opening()):
            await asyncio.sleep(min(left, 1))
        if clients or quitting:         # a window came back within the grace window
            return
        quitting = True
        _log.info("%s — shutting down the server.", reason)
        _notify.notify("Collection Database", "The app has been shut down.")
        app.shutdown()

    def _on_closed(client_id: str) -> None:
        clients.discard(client_id)
        background_tasks.create(_quit_if_none_left("Last window closed"),
                                name="quit after last window closed")

    _session_resume.on_window_closed(_on_closed)

    @app.on_disconnect
    async def _on_disconnect(client) -> None:
        # Fires only when the page did not come back within its reconnect timeout.
        clients.discard(client.id)
        await _quit_if_none_left("Last window lost and did not reconnect")

    async def _startup_guard() -> None:
        await asyncio.sleep(startup_grace)
        while last_connect is None and (left := _opening()):
            await asyncio.sleep(left)
        if last_connect is None and not clients:
            _log.warning("No window connected within %ss — shutting down.", startup_grace)
            _notify.notify("Collection Database",
                           "Could not open a window — the app has been shut down.")
            app.shutdown()

    app.on_startup(_startup_guard)
