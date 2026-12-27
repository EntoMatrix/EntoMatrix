"""Shared "this event looks incomplete — save anyway?" confirmation (#173).

One dialog for every specimen-creation path (Digitize standard/visiting, Mounting
Session, Import & Assign) so the wording and the fields it checks can never drift
between them. Soft by design: none of coordinates / country / stateProvince /
municipality / date / recordedBy is schema-required, so this only confirms — it never blocks a save.
"""
from __future__ import annotations

from app.services.validation import missing_event_fields
from app.ui.confirm_dialog import confirm


async def confirm_incomplete_event(fields: dict, *, recorded_by: bool,
                                   unidentified: list[int] = (),
                                   identification: list[str] = ()) -> bool:
    """Return True if the save should proceed.

    True immediately (no dialog) when nothing is missing. Otherwise shows a Cancel /
    Save anyway dialog listing what's missing and awaits the user's choice.
    ``identification``: what the identification lacks (person, date).
    """
    missing = missing_event_fields(fields, recorded_by=recorded_by)
    if unidentified:                     # Mounting: rows without an identification
        one = len(unidentified) == 1
        return await confirm(
            title=(f"Row {unidentified[0]} has" if one else
                   f"Rows {', '.join(map(str, unidentified))} have") + " no identification",
            body=("It gets" if one else "They get") + " no identification label and cannot be "
                 "exported until identified in Records."
                 + (f" The event is also missing {', '.join(missing)}." if missing else "")
                 + " Save anyway?",
            action_label="Save anyway",
            action_color="warning",
        )
    if identification:
        return await confirm(
            title="Identification is missing " + ", ".join(identification),
            body="Later nobody can tell who identified the collection object, or when."
                 + (f" The event is also missing {', '.join(missing)}." if missing else "")
                 + " Save anyway?",
            action_label="Save anyway",
            action_color="warning",
        )
    if not missing:
        return True

    return await confirm(
        title="Event is missing " + ", ".join(missing),
        body="These fields help geocoding, printed labels, and the export. "
             "Save anyway?",
        action_label="Save anyway",
        action_color="warning",
    )
