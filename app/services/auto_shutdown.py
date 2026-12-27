"""Shut the server down when the last browser window closes (end-user mode).

The hidden front-door launcher (``run.py --auto-shutdown``) has no terminal and no
tray, so the only 'stop the app' gesture left is closing the window — and a local
single-user app that keeps a server running invisibly after its window is gone is a
trap. So we make closing the last window quit the server, the way a native desktop
app does: in app mode the chromeless window *is* the app.

Gated behind ``--auto-shutdown`` (only the front-door launchers pass it) so a
developer running ``run.py`` keeps a server that survives reloads and tab-closes.

**Only a window that says so is closed** (the ``pagehide`` beacon in session_resume.py, sent as
the browser really leaves the page). Silence never quits, however long: an open "leave page?"
dialog, a frozen tab and a sleeping computer look exactly like a crash from here. Until
2026-12-27 a window silent for ten minutes was given up. On Windows the clock of asyncio goes on
during sleep (GetTickCount64), so on waking the ten minutes were over at once and the app was gone
before the page could reconnect.

Not the browser's process instead: the window belongs to the user's ordinary browser, so the
program we start only hands the address over and ends at once. A browser profile of its own would
give a process to watch, but it stays alive with every label PDF opened from the app.

What this leaves open is a browser that crashed: the server stays, the next start opens a window
on it, and when that one is closed the crashed one, silent for ``_LOST_SECONDS`` more, no longer
holds the server.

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

from nicegui import Client, background_tasks

from app.services import notify as _notify
from app.services import session_resume as _session_resume

_log = logging.getLogger(__name__)

_GRACE_SECONDS = 8.0        # survive a reload before deciding the window is gone
_STARTUP_SECONDS = 60.0     # if no window connects by now, the browser never opened
_LOST_SECONDS = 600.0       # after a close: how long another, silent window still holds the server


_last_request: float | None = None


def page_requested() -> None:
    """A window asked for the start page or the app; it is not connected yet."""
    global _last_request
    # perf_counter: on Windows monotonic() stands still for 15 ms, and what came later looks the same.
    _last_request = time.perf_counter()


def register(app, *, grace: float = _GRACE_SECONDS,
             startup_grace: float = _STARTUP_SECONDS, lost: float = _LOST_SECONDS) -> None:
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

    def _any_connected() -> bool:
        return any((c := Client.instances.get(i)) is not None and c.has_socket_connection for i in clients)

    async def _quit_if_none_left() -> None:
        nonlocal quitting
        await asyncio.sleep(grace)
        waited = 0.0                    # counted in steps, not by the clock: sleep does not count
        while not _any_connected():
            clients.intersection_update(Client.instances)
            if not (clients and waited < lost) and not _opening():
                break
            step = min(1.0, lost / 4)
            await asyncio.sleep(step)
            waited += step
        else:                           # one is open; it will say when it closes
            return
        if quitting:
            return
        quitting = True
        _log.info("Last window closed — shutting down the server.")
        _notify.notify("EntoMatrix", "The app has been shut down.")
        app.shutdown()

    @_session_resume.on_window_closed
    def _on_closed(client_id: str) -> None:
        clients.discard(client_id)
        background_tasks.create(_quit_if_none_left(), name="quit after last window closed")

    async def _startup_guard() -> None:
        await asyncio.sleep(startup_grace)
        while last_connect is None and (left := _opening()):
            await asyncio.sleep(left)
        if last_connect is None and not clients:
            _log.warning("No window connected within %ss — shutting down.", startup_grace)
            _notify.notify("EntoMatrix",
                           "Could not open a window — the app has been shut down.")
            app.shutdown()

    app.on_startup(_startup_guard)
