"""Error messages are also written to the log.

They fade like every message, and nothing else kept their text.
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
    _notify(message, **options)


def install() -> None:
    """Every module calls ``ui.notify`` through ``ui``, so this reaches all of them."""
    ui.notify = notify
