"""Coordinates → administrative fields, from Nominatim (OpenStreetMap), centre point only.

Two requests per lookup, because the language policy is per tier: country and stateProvince
in English, everything below in the local name.

* ``jsonv2`` in English: country, its code, and the ISO 3166-2 tags with their level.
* ``geocodejson`` in the local language: ``admin`` = the name at every admin level.

``zoom=14`` matters. At street zooms Nominatim answers with the nearest road or house, which
can lie across a boundary; at this zoom it looks up the area containing the point (checked
against a municipality's own polygon, docs/vocabularies_geography.md).

Usage policy (operations.osmfoundation.org/policies/nominatim): at most one request per
second, user-triggered only, never bulk. ``_get`` enforces the spacing.
"""
from __future__ import annotations

import asyncio
import re
import time

import httpx

_URL = "https://nominatim.openstreetmap.org/reverse"
_UA = {"User-Agent": "EntomologicalCollection/1.0"}
_ZOOM = 14
_TIMEOUT_S = 8.0
_MIN_GAP_S = 1.05
_RETRY_AFTER_S = 2.0
_RETRY_STATUS = (500, 502, 503, 504)      # not 429/403: asking again makes a block worse

# The state is the first-order subdivision by its ISO 3166-2 tag, NOT a fixed admin_level:
# DE-BY sits at L4, GR-M at L5, PT-11 at L6. Below it there is no ISO tag, so the levels are a
# heuristic (docs, "Open (do not guess)"), left empty rather than guessed when absent.
_REGION_LEVEL = 5          # Regierungsbezirk / prefecture tier — only if not the state
_COUNTY_LEVEL = 6
_MUNI_LEVELS = (7, 8)      # prefer L7 (GR Δήμος, PT município) over L8 (its sub-unit)
# Where L7 is a GROUPING of municipalities and L8 the municipality itself. Only countries
# measured (2026-12-24): DE "Bernbeuren (VGem)"/Bernbeuren, IT "Unione Montana dei Comuni del
# Mugello"/Barberino di Mugello, ES La Jacetania/Jaca, FR arrondissement/commune.
_MUNI_LEVELS_L8_FIRST = frozenset({"DE", "IT", "ES", "FR"})

FIELDS = ("country", "country_code", "state", "state_code", "region", "county",
          "municipality", "island")


class LookupFailed(Exception):
    """The service gave no usable answer; the message says why, for the user."""


def _state(address: dict) -> tuple[str, str, int | None]:
    """(English name, ISO code, level) of the first-order subdivision.

    Nominatim writes each ``ISO3166-2-lvlN`` right after the entry it belongs to, and that
    entry's key varies (``state``, but ``county`` for PT-11), so the name is the entry before
    it. Lower tiers can carry a code too (IT-FI at L6 under IT-52 at L4): the lowest level wins.
    """
    found, previous = [], ""
    for key, value in address.items():
        m = re.fullmatch(r"ISO3166-2-lvl(\d+)", key)
        if m:
            found.append((int(m.group(1)), previous, value))
        else:
            previous = value
    if not found:
        return "", "", None
    level, name, code = min(found)
    return name, code.upper(), level


def resolve_fields(address_en: dict, admin_local: dict) -> dict[str, str]:
    """Map the two Nominatim answers onto the collecting-event fields ("" = not given)."""
    code = address_en.get("country_code", "").upper()
    state, state_code, state_level = _state(address_en)

    def at(level: int) -> str:
        # the state itself is never also a sub-tier
        return "" if level == state_level else admin_local.get(f"level{level}", "")

    levels = _MUNI_LEVELS[::-1] if code in _MUNI_LEVELS_L8_FIRST else _MUNI_LEVELS
    return {
        "country": address_en.get("country", ""),
        "country_code": code,
        "state": state,
        "state_code": state_code,
        "region": at(_REGION_LEVEL),
        "county": at(_COUNTY_LEVEL),
        "municipality": next((n for n in map(at, levels) if n), ""),
        "island": address_en.get("island", "") or address_en.get("islet", ""),
    }


_last_request = 0.0
_lock = asyncio.Lock()


async def _get(client: httpx.AsyncClient, **params) -> dict:
    global _last_request
    reason = ""
    for attempt in range(2):
        async with _lock:
            await asyncio.sleep(max(0.0, _last_request + _MIN_GAP_S - time.monotonic()))
            _last_request = time.monotonic()
        try:
            r = await client.get(_URL, params={**params, "zoom": _ZOOM, "addressdetails": 1})
        except httpx.TimeoutException:
            reason = f"it did not answer within {_TIMEOUT_S:.0f} s"
        except httpx.TransportError as ex:
            reason = f"no connection ({type(ex).__name__}); is the internet available?"
        else:
            if r.status_code == 200:
                try:
                    return r.json()
                except ValueError:
                    raise LookupFailed("it sent an unreadable answer.") from None
            if r.status_code in (403, 429):
                raise LookupFailed(f"it is refusing requests from this computer for now "
                                   f"(HTTP {r.status_code}); try again later.")
            reason = f"HTTP {r.status_code}"
            if r.status_code not in _RETRY_STATUS:
                break
        if attempt == 0:
            await asyncio.sleep(_RETRY_AFTER_S)
    raise LookupFailed(reason)


async def lookup(lat: float, lon: float) -> dict[str, str] | None:
    """The fields for this point, or None when no area contains it (open sea).

    Raises ``LookupFailed``. All or nothing: half an answer is never returned.
    """
    async with httpx.AsyncClient(timeout=_TIMEOUT_S, headers=_UA) as client:
        english = await _get(client, lat=lat, lon=lon, format="jsonv2",
                             **{"accept-language": "en"})
        if english.get("error") == "Unable to geocode":
            return None
        local = await _get(client, lat=lat, lon=lon, format="geocodejson")
    try:
        admin = local["features"][0]["properties"]["geocoding"].get("admin", {})
        return resolve_fields(english["address"], admin)
    except (KeyError, IndexError, TypeError):
        raise LookupFailed("it sent an answer in an unexpected form.") from None
