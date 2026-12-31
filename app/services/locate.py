"""Which source answers "Detect location": the offline maps, and Nominatim where they do not reach (user, 2026-12-31).

Nominatim is asked only if no downloaded map covers the point. A gap in a covered place stays empty, so that one record
never mixes the names of two sources, and a map that cannot be read is an error, not a reason to ask elsewhere.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass

from app.config import get_config
from app.services import geocoding, offline_maps

# Shown in Settings and behind the "?" of the button (user, 2026-12-31).
CAUTION = ("Reverse geocoding is convenient but not necessarily correct. Use it only as a helper, and verify that "
           "everything is correct before saving a record.")
MAPS, NOMINATIM = "maps", "nominatim"       # AppConfig.location_source


class LookupFailed(Exception):
    """No answer; the message says which source failed and why."""


@dataclass(frozen=True)
class Located:
    fields: dict[str, str] | None           # None: no area contains the point (open sea)
    note: str = ""                          # what the user should know about the source


async def lookup(lat: float, lon: float) -> Located:
    uncovered = ""
    if get_config().location_source == MAPS and offline_maps.installed():
        try:
            if fields := await asyncio.to_thread(offline_maps.lookup, lat, lon):
                return Located(fields)
        except offline_maps.MapError as ex:
            raise LookupFailed(str(ex)) from None
        uncovered = "no downloaded map covers this point"
    try:
        fields = await geocoding.lookup(lat, lon)
    except geocoding.LookupFailed as ex:
        raise LookupFailed((f"{uncovered.capitalize()}. " if uncovered else "")
                           + f"OpenStreetMap's Nominatim service: {ex}") from None
    note = f"Looked up with Nominatim: {uncovered}." if uncovered else ""
    if fields and fields["country"] and not geocoding.knows_levels(fields["country_code"]):
        note = f"County and municipality are not set up for {fields['country']}." + (f" {note}" if note else "")
    return Located(fields, note)
