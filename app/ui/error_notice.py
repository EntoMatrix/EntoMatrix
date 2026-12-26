"""Error messages stay until they are read.

A red message at the bottom edge was gone before it could be read, and nothing kept its text.
Every ``ui.notify(…, type="negative")`` is therefore shown at the top, stays until it is
closed, and is written to the log.
"""
from __future__ import annotations

import logging
import re

from nicegui import ui

_log = logging.getLogger(__name__)
_notify = ui.notify
# An httpx error names the whole URL, and TaxonWorks takes its tokens as URL parameters.
_TOKEN = re.compile(r"(token=)[^&\s'\"]+", re.I)


def notify(message, **options) -> None:
    if options.get("type") == "negative":
        _log.error("Shown to the user: %s", _TOKEN.sub(r"\1…", str(message)))
        options.update(position="top", timeout=0, close_button="Close")
    _notify(message, **options)


def install() -> None:
    """Every module calls ``ui.notify`` through ``ui``, so this reaches all of them."""
    ui.notify = notify
