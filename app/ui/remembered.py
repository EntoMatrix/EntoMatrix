"""A choice of the page that is still there after a restart: one value in `config.json`."""
from __future__ import annotations

from nicegui import ui

from app.config import get_config, save_value


def remembered(name: str, allowed) -> str:
    """The value kept as ``name``; the first one allowed when what is kept is none of them."""
    value = getattr(get_config(), name)
    return value if value in allowed else next(iter(allowed))


def remember(name: str, value: str) -> None:
    try:
        save_value(name, value)
    except OSError as exc:
        ui.notify(f"The view could not be remembered: {exc}", type="negative")
