"""Regions by name, for the area of a permit or project (#188).

Two sources that complete each other:

* **OpenStreetMap** through Nominatim: nearly everything with a name, also municipalities,
  islands and nature reserves. Administrative regions at the coast include the sea (Crete:
  17,613 km², the island 8,256 km²; measured 2026-12-26).
* **geoBoundaries** (gbOpen, CC BY or the licence of each country's source): administrative
  regions on land, with the source and year they stand for. It has no search by name, only one
  file per country and level (API: https://www.geoboundaries.org/api.html). So a country is
  loaded once, when asked for, and searched here. Its levels are numbered, never named: ADM1 is
  the 16 states in Germany, but five groups of regions in Italy.

Nothing is asked while the user types: Nominatim's usage policy forbids it, and allows one
request a second (`geocoding.request` keeps the distance, for both uses together).
"""
from __future__ import annotations

import asyncio
import json
import os
import tempfile
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import httpx
import pycountry
import shapely
from shapely.geometry import shape

from app.config import boundaries_dir
from app.services import geocoding
from app.services.permit_area import AreaError, AreaInfo, from_geometry

_SEARCH_URL = "https://nominatim.openstreetmap.org/search"
_API = "https://www.geoboundaries.org/api/current/gbOpen/{}/ALL/"
_LEVELS = ("ADM0", "ADM1", "ADM2", "ADM3")     # below: tens of thousands; OpenStreetMap has them
_TIMEOUT_S = 30.0                               # a large outline takes its time

LookupFailed = geocoding.LookupFailed


@dataclass(frozen=True)
class Region:
    name: str
    kind: str                   # "National park", "Level 1"
    country: str
    country_code: str           # ISO 3166-1 alpha-2, "" when it has none (a sea)
    source: str                 # short, for the list
    area: AreaInfo


def _plain(text: str) -> str:
    """For comparing: no case, no accents."""
    split = unicodedata.normalize("NFKD", text.casefold())
    return "".join(c for c in split if not unicodedata.combining(c))


def _is_latin(text: str) -> bool:
    return all("LATIN" in unicodedata.name(c, "") for c in text if c.isalpha())


def country_name(code: str) -> str:
    found = pycountry.countries.get(alpha_2=code.upper()) if code else None
    return getattr(found, "common_name", found.name) if found else code


# ── OpenStreetMap ────────────────────────────────────────────────────────────


async def search(query: str) -> list[Region]:
    """What OpenStreetMap has under this name and as an area. Raises ``LookupFailed``."""
    async with httpx.AsyncClient(timeout=_TIMEOUT_S, headers=geocoding.USER_AGENT) as client:
        answer = await geocoding.request(client, _SEARCH_URL, {
            "q": query, "format": "geojson", "polygon_geojson": 1, "namedetails": 1,
            "addressdetails": 1, "accept-language": "en", "limit": 8}, timeout_s=_TIMEOUT_S)
    try:
        return await asyncio.to_thread(_read_osm, answer)
    except (KeyError, TypeError, AttributeError):
        raise LookupFailed("it sent an answer in an unexpected form.") from None


def _read_osm(answer: dict) -> list[Region]:
    out: list[Region] = []
    for f in answer["features"]:
        p = f["properties"]
        if "Polygon" not in f["geometry"]["type"]:
            continue
        names = p.get("namedetails") or {}
        name = names.get("name") or p.get("name") or p["display_name"].split(",")[0]
        if not _is_latin(name):
            name = names.get("name:en") or p.get("name") or name
        address = p.get("address") or {}
        kind = p.get("addresstype") if p.get("type") == "administrative" else p.get("type")
        source = f"© OpenStreetMap contributors (ODbL), {date.today().isoformat()}"
        try:
            area = from_geometry(shape(f["geometry"]), name, source)
        except AreaError:
            continue                    # e.g. an area without extent; there is nothing to choose
        region = Region(name, (kind or "area").replace("_", " ").capitalize(),
                        address.get("country", ""), (address.get("country_code") or "").upper(),
                        "OpenStreetMap", area)
        if not any((r.name, r.area.wkt) == (region.name, area.wkt) for r in out):
            out.append(region)
    return out


# ── geoBoundaries ────────────────────────────────────────────────────────────


def _file(code: str) -> Path:
    return boundaries_dir() / f"{code.upper()}.gpkg"


def loaded_countries() -> list[str]:
    return sorted(p.stem for p in boundaries_dir().glob("??.gpkg"))


async def load_country(code: str, on_progress: Callable[[str], None] = lambda _t: None) -> None:
    """Fetch a country's boundaries once. Whole or not at all: a level that fails would look
    later as if the country had no such region. Raises ``LookupFailed``."""
    country = pycountry.countries.get(alpha_2=code.upper())
    if country is None:
        raise LookupFailed(f"“{code}” is not a country code.")
    done = 0

    async def level(client: httpx.AsyncClient, meta: dict) -> tuple[dict, bytes]:
        nonlocal done
        parts = []
        async with client.stream("GET", meta["gjDownloadURL"]) as r:
            r.raise_for_status()
            async for part in r.aiter_bytes():
                parts.append(part)
                done += len(part)
                on_progress(f"{done / 1e6:.0f} MB")
        return meta, b"".join(parts)

    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT_S, headers=geocoding.USER_AGENT,
                                     follow_redirects=True) as client:
            r = await client.get(_API.format(country.alpha_3))
            if r.status_code == 404:
                raise LookupFailed(f"geoBoundaries has no boundaries of {country_name(code)}.")
            r.raise_for_status()
            metas = [m for m in r.json() if m["boundaryType"] in _LEVELS]
            if not metas:
                raise LookupFailed(f"geoBoundaries has no boundaries of {country_name(code)}.")
            got = await asyncio.gather(*(level(client, m) for m in metas))
    except httpx.TimeoutException:
        raise LookupFailed("geoBoundaries did not answer in time.") from None
    except httpx.TransportError as ex:
        raise LookupFailed(f"no connection to geoBoundaries ({type(ex).__name__}); "
                           "is the internet available?") from None
    except httpx.HTTPStatusError as ex:
        raise LookupFailed(f"geoBoundaries answered HTTP {ex.response.status_code}.") from None
    except (ValueError, KeyError, TypeError):
        raise LookupFailed("geoBoundaries sent an answer in an unexpected form.") from None
    on_progress("reading")
    try:
        await asyncio.to_thread(_store, code, got)
    except (ValueError, KeyError, TypeError, AttributeError):
        raise LookupFailed("geoBoundaries sent an answer in an unexpected form.") from None


def _store(code: str, got: list[tuple[dict, bytes]]) -> None:
    import geopandas

    rows, shapes = [], []
    for meta, raw in got:
        source = (f"geoBoundaries {meta['boundaryYearRepresented']} "
                  f"({meta['boundarySource']}; {meta['boundaryLicense']})")
        for f in json.loads(raw)["features"]:
            name = (f["properties"].get("shapeName") or "").strip()
            if not name or f["geometry"] is None:
                continue                # nothing it could be found by
            rows.append({"name": name, "level": int(meta["boundaryType"][3:]),
                         "year": str(meta["boundaryYearRepresented"]), "source": source})
            shapes.append(shape(f["geometry"]))
    if not rows:
        raise ValueError("no region")
    # Written aside and moved: a half-written file must never be searched.
    with tempfile.TemporaryDirectory(dir=boundaries_dir()) as tmp:
        path = Path(tmp) / "new.gpkg"
        geopandas.GeoDataFrame(rows, geometry=shapes, crs="EPSG:4326").to_file(path, driver="GPKG")
        os.replace(path, _file(code))


def search_loaded(query: str, limit: int = 8) -> list[Region]:
    """Regions of the loaded countries with this in their name: the same name first, then those
    that begin with it."""
    import geopandas
    import pyogrio

    wanted = _plain(query.strip())
    if not wanted:
        return []
    hits = []
    for code in loaded_countries():
        table = pyogrio.read_dataframe(_file(code), read_geometry=False, fid_as_index=True)
        for fid, row in table.iterrows():
            name = _plain(row["name"])
            if wanted in name:
                hits.append(((name != wanted, not name.startswith(wanted), row["level"], name),
                             code, fid, row))
    hits.sort(key=lambda h: h[0])
    out = []
    for _, code, fid, row in hits[:limit]:
        geom = geopandas.read_file(_file(code), fids=[fid]).geometry.iloc[0]
        kind = f"Level {row['level']}" if row["level"] else "Country"
        out.append(Region(row["name"], kind, country_name(code), code,
                          f"geoBoundaries {row['year']}",
                          from_geometry(geom, row["name"], row["source"])))
    return out


# ── drawing ──────────────────────────────────────────────────────────────────


def drawn_polygon(corners: list[tuple[float, float]]) -> shapely.Polygon:
    """Corners (longitude, latitude) clicked on the map. One that crosses itself is refused:
    which side of the crossing was meant cannot be told."""
    if len({(round(x, 7), round(y, 7)) for x, y in corners}) < 3:
        raise AreaError("An area needs at least three corners.")
    # The map goes on round the world: beyond 180° it counts on.
    turns = round(sum(x for x, _ in corners) / len(corners) / 360) * 360
    if any(abs(x - turns) > 180 for x, _ in corners):
        raise AreaError("The area crosses the 180° meridian. Draw one polygon on each side.")
    polygon = shapely.Polygon([(x - turns, y) for x, y in corners])
    if not polygon.is_valid:
        raise AreaError("The line crosses itself. Draw it again.")
    return polygon


def change(area: AreaInfo | None, polygon: shapely.Polygon, *, cut: bool) -> AreaInfo:
    """The area with ``polygon`` added or cut out. The rest of its border stays exactly as it was."""
    if area is None:
        if cut:
            raise AreaError("There is nothing yet to cut from.")
        return from_geometry(polygon, "Drawn on the map", "drawn on the map")
    old = shapely.from_wkt(area.wkt)
    new = old.difference(polygon) if cut else old.union(polygon)
    if new.is_empty:
        raise AreaError("Nothing would be left of the area.")
    if new.equals(old):
        raise AreaError("That changes nothing: it lies outside the area." if cut
                        else "That changes nothing: it lies inside the area.")
    source = area.source
    if not source.endswith("on the map"):
        source = f"{source}; changed on the map" if source else "changed on the map"
    return from_geometry(new, area.name, source)
