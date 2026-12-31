"""The offline maps for "Detect location": download, keep and read them (docs/vocabularies_geography.md).

One SQLite file per continent, made by github.com/EntoMatrix/entomatrix-maps and attached to its releases. Beside each
file lies its entry of the list ``maps.json`` it was downloaded with; only a file with that entry counts as installed.

A download runs in a thread of its own and its state is kept here, not on a page: every window shows the same one, and
closing the page does not lose it.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import struct
import threading
import zlib
from contextlib import closing
from dataclasses import asdict, dataclass
from pathlib import Path

import httpx

from app import config
from app.services.geocoding import USER_AGENT
from app.services.wcvp import _read_only_uri, _replace_with_retry

FORMAT = 1                  # of the files this code can read
BASE_URL = "https://github.com/EntoMatrix/entomatrix-maps/releases/latest/download"
ATTRIBUTION = ("© OpenStreetMap contributors, Overture Maps Foundation; geoBoundaries, Esri Community Maps and LINZ "
               "(CC BY 4.0). Licence: ODbL 1.0.")
_TIMEOUT_S = 30.0


class MapError(Exception):
    """A map could not be downloaded or read; the message says why."""


class _Cancelled(Exception):
    pass


@dataclass(frozen=True)
class MapFile:
    """One line of ``maps.json``."""
    name: str               # europe.db
    title: str
    bytes: int
    sha256: str = ""        # empty: not asked yet


# Shown before the list is asked for: opening Settings needs no internet. Sizes of 2026-12-31.
KNOWN = tuple(MapFile(*x) for x in (
    ("europe.db", "Europe", 116_891_648), ("russia.db", "Russia", 47_906_816), ("africa.db", "Africa", 27_074_560),
    ("asia.db", "Asia", 61_407_232), ("north-america.db", "North America", 70_901_760),
    ("south-america.db", "South America", 43_433_984), ("oceania.db", "Oceania", 21_250_048)))


@dataclass
class Download:
    """A running download; the page reads it."""
    total: int
    done: int = 0
    cancelled: bool = False


running: dict[str, Download] = {}
failed: dict[str, str] = {}             # name → why its last download failed
latest: dict[str, MapFile] = {}         # the list of GitHub as last read, empty before
_lock = threading.Lock()


def folder() -> Path:
    return config.maps_dir()


def _entry_path(name: str) -> Path:
    return folder() / f"{name}.json"


def installed() -> dict[str, MapFile]:
    """The maps on this computer by file name, in the order of KNOWN."""
    found = {}
    for path in folder().glob("*.db.json"):
        try:
            entry = MapFile(**json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError, TypeError):
            continue                    # not installed then: it is offered for download again
        if (folder() / entry.name).is_file():
            found[entry.name] = entry
    order = [m.name for m in KNOWN]
    return dict(sorted(found.items(), key=lambda x: (order.index(x[0]) if x[0] in order else len(order), x[0])))


# ── download ─────────────────────────────────────────────────────────────────

def available() -> list[MapFile]:
    """The list of the latest release, also kept in ``latest``. Raises ``MapError``."""
    global latest
    try:
        r = httpx.get(f"{BASE_URL}/maps.json", follow_redirects=True, timeout=_TIMEOUT_S, headers=USER_AGENT)
        r.raise_for_status()
        answer = r.json()
        version = int(answer["format"])
        found = [MapFile(m["name"], m["title"], int(m["bytes"]), m["sha256"]) for m in answer["files"]] \
            if version <= FORMAT else []
    except httpx.HTTPStatusError as ex:
        raise MapError(f"GitHub answered with HTTP {ex.response.status_code}.") from None
    except httpx.HTTPError as ex:
        raise MapError(f"No connection to GitHub ({type(ex).__name__}); is the internet available?") from None
    except (ValueError, KeyError, TypeError):
        raise MapError("The list of maps cannot be read.") from None
    if version > FORMAT:
        raise MapError("The maps at GitHub need a newer version of EntoMatrix.")
    if bad := [m.name for m in found if not re.fullmatch(r"[a-z0-9-]+\.db", m.name)]:
        raise MapError(f"The list of maps holds an unexpected file name ({bad[0]}).")
    latest = {m.name: m for m in found}
    return found


def start(name: str, size: int) -> bool:
    """Download this map in the background. False: it is being downloaded already."""
    with _lock:
        if name in running:
            return False
        for left in folder().glob("*.part"):       # the app was closed during a download
            if left.name.split(".db")[0] + ".db" not in running:
                left.unlink(missing_ok=True)
        running[name] = Download(size)
        failed.pop(name, None)
    threading.Thread(target=_run, args=(name,), daemon=True, name=f"map {name}").start()
    return True


def cancel(name: str) -> None:
    if state := running.get(name):
        state.cancelled = True


def _run(name: str) -> None:
    try:
        _download(name, running[name])
    except _Cancelled:
        pass
    except MapError as ex:
        failed[name] = str(ex)
    except httpx.HTTPStatusError as ex:
        failed[name] = f"GitHub answered with HTTP {ex.response.status_code}."
    except httpx.HTTPError as ex:
        failed[name] = f"The connection was interrupted ({type(ex).__name__})."
    except Exception as ex:             # a full disk, a file held open: said on the page, never lost in a thread
        failed[name] = str(ex) or type(ex).__name__
    finally:
        running.pop(name, None)


def _download(name: str, state: Download) -> None:
    """The present map stays until the new one is complete and checked."""
    entry = next((m for m in available() if m.name == name), None)
    if entry is None:
        raise MapError("This map is no longer offered.")
    state.total = entry.bytes
    folder().mkdir(parents=True, exist_ok=True)
    part = folder() / f"{name}.part"
    digest = hashlib.sha256()
    try:
        with httpx.stream("GET", f"{BASE_URL}/{name}", follow_redirects=True, timeout=_TIMEOUT_S,
                          headers=USER_AGENT) as r, part.open("wb") as out:
            r.raise_for_status()
            for chunk in r.iter_bytes(1 << 18):
                if state.cancelled:
                    raise _Cancelled
                out.write(chunk)
                digest.update(chunk)
                state.done += len(chunk)
        if digest.hexdigest() != entry.sha256:
            raise MapError("The file did not arrive as it was published. Try again.")
        with closing(_open(part)) as db:
            _check_format(db)
        if state.cancelled:
            raise _Cancelled
        _replace_with_retry(part, folder() / name)
        new = folder() / f"{name}.json.part"
        new.write_text(json.dumps(asdict(entry), ensure_ascii=False), encoding="utf-8")
        _replace_with_retry(new, _entry_path(name))
    except sqlite3.Error as ex:
        raise MapError(f"The file is not a map ({ex}).") from None
    finally:
        part.unlink(missing_ok=True)


def remove(name: str) -> None:
    """The entry goes first: a file without one does not count."""
    _entry_path(name).unlink(missing_ok=True)
    (folder() / name).unlink(missing_ok=True)
    failed.pop(name, None)


# ── lookup ───────────────────────────────────────────────────────────────────

def _open(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(_read_only_uri(path), uri=True)


def _check_format(db: sqlite3.Connection) -> None:
    row = db.execute("select value from meta where key = 'format'").fetchone()
    if row is None or int(row[0]) > FORMAT:
        raise MapError("It needs a newer version of EntoMatrix.")


def lookup(lat: float, lon: float) -> dict[str, str] | None:
    """The fields for this point as ``geocoding.lookup`` gives them, or None when no downloaded map covers it.

    An island alone does not count: a file can hold an island whose country is in the file next to it.
    Raises ``MapError`` for a map that cannot be read, unless another one covers the point.
    """
    problem = None
    for entry in installed().values():
        try:
            with closing(_open(folder() / entry.name)) as db:
                _check_format(db)
                if (answer := _lookup(db, lat, lon)) and answer["country_code"]:
                    return answer
        except (sqlite3.Error, zlib.error, struct.error, IndexError, ValueError, MapError) as ex:
            problem = problem or (f"The map “{entry.title}” cannot be read ({ex}). Remove it in Settings → General and "
                                  "download it again.")
    if problem:
        raise MapError(problem)
    return None


# From here on a copy of lookup.py in entomatrix-maps at 539bfed. Change it there first.

COUNTRY, STATE, COUNTY, MUNICIPALITY, ISLAND = 1, 2, 4, 8, 16


def _rings(blob: bytes):
    data = zlib.decompress(blob)
    count = struct.unpack_from("<I", data)[0]
    sizes = struct.unpack_from(f"<{count}I", data, 4)
    pos = 4 + 4 * count
    for size in sizes:
        at, points = [0, 0], []
        for _ in range(size):
            for axis in (0, 1):
                value = shift = 0
                while True:
                    byte = data[pos]
                    pos += 1
                    value |= (byte & 127) << shift
                    shift += 7
                    if byte < 128:
                        break
                at[axis] += (value >> 1) ^ -(value & 1)
            points.append((at[0], at[1]))
        yield points


def _contains(blob: bytes, lat: float, lon: float) -> bool:
    x, y, inside = lon * 1e5, lat * 1e5, False
    for ring in _rings(blob):
        x0, y0 = ring[-1]
        for x1, y1 in ring:
            if (y1 > y) != (y0 > y) and x < (x0 - x1) * (y - y1) / (y0 - y1) + x1:
                inside = not inside
            x0, y0 = x1, y1
    return inside


def _lookup(db: sqlite3.Connection, lat: float, lon: float) -> dict[str, str] | None:
    """None = no area of this file is there. A level that is not known is an empty string."""
    found = [r for r in db.execute(
        "select a.roles, a.cc, a.iso, a.name, a.name_en, a.town, a.outline from box b join area a using (id) "
        "where b.west <= ? and b.east >= ? and b.south <= ? and b.north >= ? order by a.size desc", (lon, lon, lat, lat))
        if _contains(r[6], lat, lon)]
    if not found:
        return None

    def first(role):
        return next((r for r in found if r[0] & role), None)

    # The smallest country there: Western Sahara lies in the outline of Morocco.
    country = next((r for r in reversed(found) if r[0] & COUNTRY and r[1]), None)
    if not country and (cc := next((r[1] for r in found if r[1]), "")):     # a coast just outside the country's outline
        country = db.execute(f"select roles, cc, iso, name, name_en from area where cc = ? and roles & {COUNTRY}",
                             (cc,)).fetchone()
    # Only of that country: Western Sahara also lies in regions of Morocco. (Not yet in entomatrix-maps.)
    cc = country[1] if country else ""
    found = [r for r in found if r[1] in (cc, "")]
    state, county, municipality = first(STATE), first(COUNTY), first(MUNICIPALITY)
    # The smallest island there: an islet in the lagoon of an island is the more exact answer.
    island = next((r for r in reversed(found) if r[0] & ISLAND), None)
    return {
        "country": (country[4] or country[3]) if country else "",
        "country_code": country[1] if country else "",
        "state": (state[4] or state[3]) if state else "",
        "state_code": state[2] if state else "",
        "county": county[3] if county else "",
        "municipality": municipality[3] if municipality else (county[5] if county else ""),
        "island": island[3] if island else "",
    }
