"""The name at the top left: the user's own collection."""
from __future__ import annotations

from nicegui import ui

import app.services.repositories as repo_svc


def build_header_title(session_factory) -> None:
    def name() -> str:
        with session_factory() as s:
            own = repo_svc.get_default(s)
            return own.collection_full_name if own else "Collection"      # none chosen yet

    title = ui.label(name()).classes("ellipsis").style(
        "font-size:1.1rem; font-weight:300; letter-spacing:.12em; flex:0 1 auto; min-width:0")
    # The default can be changed, and the collection renamed, while the page is open.
    ui.timer(2.0, lambda: title.set_text(name()))
