"""Browser tab or app window: asked at the first start of an installed app, and in Settings."""
from __future__ import annotations

from nicegui import ui

from app.services import launcher

_ABOUT = (("Browser tab", "better if you often look something up on other websites while you work."),
          ("App window", "feels more like a program of its own and leaves more of the screen to the app. Links "
                         "open in your default browser. Needs Chrome, Chromium, Edge or Brave."))


def build_launch_choice(value: str | None = None, *, quiet=lambda: False) -> ui.toggle:
    """``quiet()``: the value is being filled in, not chosen."""
    def warn(e) -> None:
        # Firefox has no app window, so it does not count (launcher).
        if e.value == "app" and not quiet() and not launcher.chromium_available():
            ui.notify("App window needs Chrome, Chromium, Edge or Brave, and none is installed. The "
                      "app will open in a browser tab until you install one.", type="warning",
                      multi_line=True, timeout=10000, close_button="OK")

    for name, text in _ABOUT:
        with ui.element("div").classes("text-sm").style("color:var(--tp-base-soft)"):
            ui.html(f"<b>{name}:</b> {text}")
    return ui.toggle({"tab": "Browser tab", "app": "App window"}, value=value, on_change=warn) \
        .props("no-caps").style("justify-self:start")
