"""The tabs of the app, in their order: the bar itself, and the choice of the first one in Settings."""
from __future__ import annotations

from app.config import get_config
from app.ui import icons

_TABS = {
    "overview": ("Overview", "home"),
    "digitize": ("Specimen Digitization", icons.DIGITIZE),
    "records": ("Records", "edit_note"),
    "explore": ("Explore", "travel_explore"),
    "import": ("Import / Export", "swap_vert"),
    "batch": ("Batch tools", "checklist"),
    "taxonomy": ("Taxonomy", "account_tree"),
    "labels": ("Labels", "label"),
    "permits": ("Permits/Projects/Loans", "gavel"),
    "twsync": ("TaxonWorks", "cloud_sync"),
    "vocab": ("Controlled Vocabularies", "manage_accounts"),
}


def tabs() -> dict[str, tuple[str, str]]:
    """key → (label, icon). TaxonWorks only when a connection is configured (#149): with no token
    every action in the tab would fail at the first request."""
    return {k: v for k, v in _TABS.items() if k != "twsync" or get_config().taxonworks_enabled}


def start_tab() -> str:
    """The tab the app opens on. Overview if the chosen one is not there (any more)."""
    chosen = get_config().start_tab
    return chosen if chosen in tabs() else "overview"
