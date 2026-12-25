"""Service layer: the app's logic, callable from the UI and from scripts.

The names below are re-exported for `import app.services as svc; svc.search_taxa(...)`
(digitize_tab, import_assign, mounting_session, event_locality_labels). They load on
first use, not on import: the launcher imports `app.services.launcher` before anything
heavy, to open the start-up splash at once (run.py), and eager re-exports would pull in
SQLAlchemy and the whole model layer first.
"""
import importlib

_EXPORTS = {
    "TaxonOption": "taxa", "format_scientific_name": "taxa", "search_taxa": "taxa",
    "get_or_create_from_tw_data": "taxa", "ensure_higher_taxa": "taxa",
    "EventOption": "events", "format_event_summary": "events",
    "search_collecting_events": "events", "get_event": "events",
    "create_collecting_event": "events",
    "RecentRow": "specimens", "create_collection_object": "specimens",
    "create_determination": "specimens", "save_specimen_entry": "specimens",
    "finalize_specimen": "specimens", "recent_specimens": "specimens",
}

__all__ = list(_EXPORTS)


def __getattr__(name):
    module = _EXPORTS.get(name)
    if module is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(importlib.import_module(f"{__name__}.{module}"), name)
    globals()[name] = value
    return value
