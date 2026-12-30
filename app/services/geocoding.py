"""Coordinates → administrative fields, from Nominatim (OpenStreetMap), centre point only.

Three requests per lookup, because the language policy is per tier (country and stateProvince
in English, everything below in the local name) and no single format has both names by level
and ISO tags:

* ``jsonv2`` in the local language: the ISO 3166-2 tags with their level, and the island.
* ``geocodejson`` in English: country, and the state's name at the level its tag gives.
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
USER_AGENT = {"User-Agent": "EntomologicalCollection/1.0"}
_ZOOM = 14
_TIMEOUT_S = 8.0
_MIN_GAP_S = 1.05
_RETRY_AFTER_S = 2.0
_RETRY_STATUS = (500, 502, 503, 504)      # not 429/403: asking again makes a block worse

# The state is the first-order subdivision by its ISO 3166-2 tag, NOT a fixed admin_level:
# DE-BY sits at L4, GR-M at L5, PT-11 at L6. Below it there is no ISO tag, and what a level means
# differs by country: (county levels, municipality levels), the first one present counts. From the
# table at wiki.openstreetmap.org/wiki/Tag:boundary=administrative, each checked against real points
# (2026-12-29, docs/vocabularies_geography.md). A country is added only like that; one that is
# missing here gets neither field, never a guess. An empty tuple: there is no such level.
_LEVELS: dict[str, tuple[tuple[int, ...], tuple[int, ...]]] = {
    "AD": ((), (7,)),
    "AF": ((5,), ()),
    "AG": ((), ()),
    "AL": ((), (7,)),
    "AM": ((), (5,)),
    "AR": ((5,), (7,)),
    "AT": ((6,), (8,)),
    "BA": ((5,), (7, 6)),      # općina; a grad is L6
    "BB": ((), ()),
    "BD": ((5,), ()),
    "BE": ((6,), (8,)),        # L7 = arrondissement
    "BF": ((5,), (6,)),
    "BG": ((), (5,)),
    "BI": ((), (6,)),
    "BJ": ((), (6,)),
    "BN": ((6,), ()),           # mukim
    "BO": ((6,), (8,)),
    "BR": ((), (8,)),
    "BS": ((), (8,)),
    "BY": ((6,), (8,)),
    "BZ": ((), (7, 8)),
    "CA": ((6,), (8,)),         # a single-tier city (Toronto) is L6: _is_town
    "CH": ((6,), (8,)),
    "CI": ((5,), (8,)),
    "CL": ((6,), (8,)),
    "CM": ((6,), (8,)),
    "CN": ((6,), ()),           # L5 = prefecture
    "CO": ((), (6,)),
    "CR": ((6,), ()),           # cantón
    "CU": ((), (6,)),
    "CV": ((), (6,)),
    "CY": ((), (6,)),           # a municipality or a cluster of communities
    "CZ": ((5,), (8,)),
    "DE": ((6,), (8,)),        # L7 = Verwaltungsgemeinschaft
    "DK": ((), (7,)),
    "DM": ((), ()),
    "DO": ((), (6,)),
    "DZ": ((6,), (8,)),
    "EC": ((6,), ()),           # cantón
    "EE": ((), (7,)),
    "ES": ((6,), (8,)),        # L7 = comarca
    "ET": ((5,), ()),           # zone
    "FI": ((), (8,)),          # L7 = seutukunta
    "FJ": ((6,), ()),
    "FM": ((), (8,)),
    "FO": ((6,), (7,)),
    "FR": ((6,), (8,)),        # L7 = arrondissement
    "GA": ((6,), ()),
    "GB": ((6,), (8, 7)),      # L7 = districts of Northern Ireland
    "GD": ((), ()),
    "GE": ((), (6,)),
    "GG": ((), (8,)),
    "GH": ((6,), ()),
    "GM": ((5,), ()),
    "GN": ((6,), (8,)),
    "GQ": ((6,), ()),
    "GR": ((6,), (7,)),
    "GT": ((), (6,)),
    "GW": ((4,), ()),           # the state is L3
    "HN": ((), (6,)),
    "HR": ((), (7,)),
    "HT": ((5,), (8,)),
    "HU": ((), (8,)),          # L7 = járás
    "ID": ((5,), ()),
    "IE": ((6,), ()),          # L8 = municipal districts, parts of a county council
    "IL": ((5,), (8,)),
    "IN": ((5,), (8,)),
    "IQ": ((6,), ()),
    "IR": ((5,), ()),
    "IS": ((), (6,)),
    "IT": ((6,), (8,)),        # L7 = unione di comuni
    "JE": ((), (8,)),
    "JM": ((), ()),             # L5 = counties, above the parishes, which are the state
    "JO": ((5,), ()),           # liwa
    "JP": ((6,), (7,)),
    "KE": ((6,), ()),
    "KG": ((6,), ()),
    "KH": ((6,), ()),
    "KI": ((), (8,)),
    "KM": ((), (8,)),
    "KN": ((6,), ()),
    "KP": ((6,), ()),
    "KR": ((6,), ()),           # si, gun and gu
    "KZ": ((6,), ()),
    "LA": ((6,), ()),
    "LB": ((5,), ()),           # L7 = municipalities, but quarters in Beirut
    "LC": ((), ()),
    "LI": ((), (8,)),
    "LK": ((5,), ()),
    "LR": ((6,), ()),
    "LS": ((), ()),
    "LT": ((), (5,)),
    "LU": ((), (8,)),
    "LV": ((), (5,)),
    "LY": ((), ()),
    "MA": ((5,), (8,)),
    "MC": ((), (8,)),
    "MD": ((), (8,)),
    "ME": ((), (6,)),
    "MG": ((6,), (8,)),
    "MH": ((), (8,)),
    "MK": ((), (7,)),
    "ML": ((6,), ()),
    "MM": ((6,), ()),
    "MN": ((6,), ()),
    "MR": ((6,), ()),
    "MT": ((), (8,)),
    "MU": ((), ()),
    "MW": ((4,), ()),           # the state is L3
    "MX": ((), (6,)),
    "MY": ((6,), ()),
    "MZ": ((5,), ()),
    "NA": ((6,), (8,)),
    "NE": ((6,), ()),
    "NG": ((6,), ()),
    "NI": ((), (6,)),
    "NL": ((), (8,)),
    "NO": ((), (7,)),
    "NP": ((6,), (7,)),
    "NR": ((), ()),
    "NZ": ((), (6,)),
    "OM": ((6,), ()),
    "PA": ((), (6,)),
    "PE": ((6,), (8,)),
    "PG": ((5,), ()),
    "PH": ((4,), (6,)),         # the state is L3
    "PK": ((6,), ()),           # L5 = division
    "PL": ((6,), (7,)),
    "PT": ((), (7,)),          # L8 = freguesia
    "RO": ((), (8,)),          # L7 = metropolitan zone
    "RS": ((), (7, 8)),
    "SE": ((), (7,)),
    "SI": ((), (8,)),
    "SK": ((6,), (8, 5)),      # L5 = Bratislava and Košice
    "TR": ((6,), ()),
    "UA": ((6,), (7,)),
    "US": ((6,), (8,)),
    "XK": ((5,), (6,)),
}

FIELDS = ("country", "country_code", "state", "state_code", "county", "municipality",
          "island")


class LookupFailed(Exception):
    """The service gave no usable answer; the message says why, for the user."""


def _state(address: dict) -> tuple[str, int | None]:
    """(ISO code, level) of the first-order subdivision.

    Lower tiers can carry a code too (IT-FI at L6 under IT-52 at L4): the lowest level wins.
    The name must be looked up by that level, never taken from the entry before the tag:
    Nominatim drops a second entry with the same label but keeps its tag, so central Tokyo
    reads ``city: Minato, ISO3166-2-lvl4: JP-13`` (measured 2026-12-24).
    """
    found = [(int(m.group(1)), value) for key, value in address.items()
             if (m := re.fullmatch(r"ISO3166-2-lvl(\d+)", key))]
    if not found:
        return "", None
    level, code = min(found)
    return code.upper(), level


def knows_levels(country_code: str) -> bool:
    """Whether county and municipality can be told apart in this country."""
    return country_code in _LEVELS


def _is_town(name: str, address: dict, other_labels: tuple[str, ...]) -> bool:
    """Whether Nominatim labels the area of this name a town, not one of *other_labels*.

    A town that is its own county (Reading, Augsburg) or state (Vienna) is one area, at that
    level only. The name alone is not enough: ``city: Antalya, province: Antalya`` is a province
    and the town after which it is named.
    """
    return bool(name) and name in (address.get("city"), address.get("town")) \
        and name not in (address.get(label) for label in other_labels)


def resolve_fields(address: dict, english: dict, admin_local: dict) -> dict[str, str]:
    """Map the Nominatim answers onto the collecting-event fields ("" = not given).

    *address*: ``jsonv2``, local language. *english*: the ``geocodejson`` properties in
    English. *admin_local*: ``geocodejson``'s names by level, local language.
    There is no administrative region: Nominatim leaves out the Regierungsbezirk, and L5 is
    something else in every country.
    """
    code = address.get("country_code", "").upper()
    state_code, state_level = _state(address)
    state = english.get("admin", {}).get(f"level{state_level}", "")
    county_levels, municipality_levels = _LEVELS.get(code, ((), ()))

    def first(levels: tuple[int, ...]) -> str:
        return next((n for n in (admin_local.get(f"level{v}") for v in levels) if n), "")

    # The state is never also the county, but it can be the municipality (Slovenia, Latvia).
    county = first(tuple(v for v in county_levels if v != state_level))
    state_local = admin_local.get(f"level{state_level}", "")
    if code in _LEVELS and _is_town(state_local, address, ("state", "province", "region")):
        municipality = state_local         # first: the levels below hold its quarters (Yerevan)
    else:
        municipality = first(municipality_levels)
        # Only where there are municipalities at all: elsewhere districts and quarters of a town
        # are labelled as towns, too (Lilongwe District, Bao'an in Shenzhen).
        if not municipality and municipality_levels and _is_town(county, address, ("county",)):
            municipality = county
    return {
        "country": english.get("country", ""),
        "country_code": code,
        "state": state,
        "state_code": state_code if state else "",      # never a code without its name
        "county": county,
        "municipality": municipality,
        "island": address.get("island", "") or address.get("islet", ""),
    }


_last_request = 0.0
_lock = asyncio.Lock()


async def _get(client: httpx.AsyncClient, **params) -> dict:
    return await request(client, _URL, {**params, "zoom": _ZOOM, "addressdetails": 1})


async def request(client: httpx.AsyncClient, url: str, params: dict,
                  timeout_s: float = _TIMEOUT_S) -> dict:
    """One request to Nominatim, at the distance its policy asks for. ``timeout_s`` is the
    client's, for the message. Raises ``LookupFailed``."""
    global _last_request
    reason = ""
    for attempt in range(2):
        async with _lock:
            await asyncio.sleep(max(0.0, _last_request + _MIN_GAP_S - time.monotonic()))
            _last_request = time.monotonic()
        try:
            r = await client.get(url, params=params)
        except httpx.TimeoutException:
            reason = f"it did not answer within {timeout_s:.0f} s"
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
    async with httpx.AsyncClient(timeout=_TIMEOUT_S, headers=USER_AGENT) as client:
        tagged = await _get(client, lat=lat, lon=lon, format="jsonv2")
        if tagged.get("error") == "Unable to geocode":
            return None
        english = await _get(client, lat=lat, lon=lon, format="geocodejson",
                             **{"accept-language": "en"})
        local = await _get(client, lat=lat, lon=lon, format="geocodejson")
    try:
        english, local = (a["features"][0]["properties"]["geocoding"] for a in (english, local))
        return resolve_fields(tagged["address"], english, local.get("admin", {}))
    except (KeyError, IndexError, TypeError):
        raise LookupFailed("it sent an answer in an unexpected form.") from None
