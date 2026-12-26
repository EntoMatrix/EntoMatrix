"""Tell every tab that data has changed, after a save outside Digitize and Records."""
from __future__ import annotations

import logging
from typing import Callable

from nicegui import ui

_log = logging.getLogger(__name__)


def build_refresh_all(refreshers: dict) -> Callable[[], None]:
    """Call this while the tab is built, never inside a window or a part that is redrawn:
    a refresher may create a timer, which must outlive both.

    Every tab, TaxonWorks too, whose prepared export may hold what has just changed. One tab
    that fails must not keep the others from hearing of it, nor be taken for a failed save."""
    slot = ui.element("div").classes("hidden")

    def refresh_all() -> None:
        failed = []
        with slot:
            for name, fn in list(refreshers.items()):
                try:
                    fn()
                except Exception:
                    _log.exception("Refresh of %s after a change failed", name)
                    failed.append(name)
            if failed:
                ui.notify(f"The change is saved, but not shown everywhere yet ({', '.join(failed)}). "
                          "Reload the page.", type="warning", timeout=8000)

    return refresh_all
