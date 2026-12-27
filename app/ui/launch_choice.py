"""Browser tab or app window: asked at the first start of an installed app, and in Settings."""
from __future__ import annotations

from nicegui import ui

from app.services import launcher

_ABOUT = (("Browser tab", "better if you often look something up on other websites while you work."),
          ("App window", "feels more like a program of its own and leaves more of the screen to the app. Links "
                         "open in your default browser."))


def build_launch_choice(value: str | None = None) -> ui.toggle:
    for name, text in _ABOUT:
        with ui.element("div").classes("text-sm").style("color:var(--tp-base-soft)"):
            ui.html(f"<b>{name}:</b> {text}")
    if not launcher.chromium_available():       # Firefox and Safari have no app window
        ui.label("The app window needs one of these browsers on this computer: Chrome, Edge, Chromium or Brave. "
                 "None was found, so the app opens in a browser tab until you install one.") \
            .classes("text-sm").style("color:var(--tp-warning)")
    return ui.toggle({"tab": "Browser tab", "app": "App window"}, value=value) \
        .props("no-caps").style("justify-self:start")
