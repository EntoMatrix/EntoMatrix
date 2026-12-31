"""The offline maps: what a download may leave behind, and when Nominatim is asked."""
import asyncio
import hashlib
import json
import sqlite3
import struct
import threading
import time
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app import config
from app.services import geocoding, locate, offline_maps as maps


def _outline(west, south, east, north) -> bytes:
    """One ring as entomatrix-maps packs it: differences in 1e-5 degrees, zigzag, 7 bits per byte."""
    out, last = bytearray(struct.pack("<II", 1, 4)), (0, 0)
    for point in ((west, south), (east, south), (east, north), (west, north)):
        point = tuple(round(v * 1e5) for v in point)
        for now, before in zip(point, last):
            value = (now - before) * 2 if now >= before else (before - now) * 2 - 1
            while value > 127:
                out.append(value & 127 | 128)
                value >>= 7
            out.append(value)
        last = point
    return zlib.compress(bytes(out))


def make_map(path, areas, version=1) -> bytes:
    """``areas``: (roles, cc, iso, name, name_en, (west, south, east, north))."""
    db = sqlite3.connect(path)
    db.execute("create table area (id integer primary key, cc text, roles integer, iso text, name text, name_en text, "
               "town text, size real, outline blob)")
    db.execute("create table meta (key text primary key, value text)")
    db.execute("create virtual table box using rtree (id, west, east, south, north)")
    db.execute("insert into meta values ('format', ?)", (str(version),))
    for i, (roles, cc, iso, name, name_en, (w, s, e, n)) in enumerate(areas, 1):
        db.execute("insert into area values (?,?,?,?,?,?,'',?,?)",
                   (i, cc, roles, iso, name, name_en, (e - w) * (n - s), _outline(w, s, e, n)))
        db.execute("insert into box values (?,?,?,?,?)", (i, w, e, s, n))
    db.commit()
    db.close()
    return path.read_bytes()


GERMANY = [(1, "DE", "", "Deutschland", "Germany", (5, 45, 15, 55)), (2, "DE", "DE-BY", "Bayern", "Bavaria", (9, 47, 14, 50)),
           (8, "DE", "", "Uffing", "", (11, 47.6, 11.3, 47.8)), (16, "", "", "Sylt", "", (20, 54, 21, 55))]


@pytest.fixture
def github(tmp_path, monkeypatch):
    """A local stand-in for the release: {path: bytes}; the data folder is a temporary one."""
    files = {}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = files.get(self.path[1:])
            self.send_response(200 if body is not None else 404)
            self.end_headers()
            for i in range(0, len(body or b""), 4096):
                self.wfile.write(body[i:i + 4096])
                time.sleep(files.get("delay", 0))

        def log_message(self, *_):
            pass
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(maps, "BASE_URL", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setattr(config, "_DATA_DIR", tmp_path / "data")
    (tmp_path / "data").mkdir()

    def publish(name="europe.db", areas=GERMANY, version=1, sha256=None):
        file = tmp_path / "made.db"
        file.unlink(missing_ok=True)
        files[name] = make_map(file, areas, version)
        files["maps.json"] = json.dumps({"format": version, "files": [
            {"name": name, "title": "Europe", "bytes": len(files[name]),
             "sha256": sha256 or hashlib.sha256(files[name]).hexdigest()}]}).encode()
    publish()
    yield files, publish
    server.shutdown()
    maps.running.clear()
    maps.failed.clear()
    maps.latest = {}


def _get(name="europe.db"):
    assert maps.start(name, 1)
    deadline = time.monotonic() + 20
    while name in maps.running:
        assert time.monotonic() < deadline
        time.sleep(0.01)


def _left():
    return sorted(p.name for p in maps.folder().glob("*"))


def test_download_lookup_remove(github):
    assert maps.installed() == {} and maps.lookup(47.7, 11.1) is None
    maps.folder().mkdir()
    (maps.folder() / "asia.db.part").write_bytes(b"left when the app was closed")
    _get()
    assert maps.failed == {} and _left() == ["europe.db", "europe.db.json"]
    assert maps.installed()["europe.db"] == maps.available()[0]
    assert maps.lookup(47.7, 11.1) == {
        "country": "Germany", "country_code": "DE", "state": "Bavaria", "state_code": "DE-BY", "county": "",
        "municipality": "Uffing", "island": ""}
    assert maps.lookup(0, 0) is None
    assert maps.lookup(54.5, 20.5) is None              # an island alone: its country is in another file
    maps.remove("europe.db")
    assert maps.installed() == {} and _left() == []


def test_a_failed_update_leaves_the_map_that_is_there(github):
    files, publish = github
    _get()
    before = maps.installed()
    publish(areas=GERMANY[:1], sha256="0" * 64)
    _get()
    assert "did not arrive as it was published" in maps.failed["europe.db"]
    publish(version=2)
    _get()
    assert "newer version of EntoMatrix" in maps.failed["europe.db"]
    files["europe.db"] = b"no map"
    files["maps.json"] = json.dumps({"format": 1, "files": [{"name": "europe.db", "title": "Europe", "bytes": 6,
                                     "sha256": hashlib.sha256(b"no map").hexdigest()}]}).encode()
    _get()
    assert "not a map" in maps.failed["europe.db"]
    del files["europe.db"]
    _get()
    assert "404" in maps.failed["europe.db"]
    assert maps.installed() == before and _left() == ["europe.db", "europe.db.json"]
    assert maps.lookup(47.7, 11.1)["municipality"] == "Uffing"


def test_a_state_of_the_country_around_it_has_no_code(github):
    """Western Sahara in the outline of Morocco: the event could not be saved."""
    github[1](areas=[(1, "MA", "", "المغرب", "Morocco", (-17, 20, 0, 36)), (2, "MA", "MA-11", "x", "Laâyoune", (-15, 26, -10, 28)),
                     (1, "EH", "", "x", "Western Sahara", (-17, 21, -9, 27.6)), (16, "", "", "Dune", "", (-14, 27, -13, 27.5))])
    _get()
    found = maps.lookup(27.15, -13.2)
    assert (found["country_code"], found["state"], found["state_code"], found["island"]) == ("EH", "Laâyoune", "", "Dune")
    assert maps.lookup(27.8, -13.2)["state_code"] == "MA-11"


def test_a_damaged_map_does_not_stop_the_others(github):
    _get()
    entry = json.loads((maps.folder() / "europe.db.json").read_text())
    for name in ("africa.db", "asia.db"):           # read before and after Europe or not: both ways round
        (maps.folder() / name).write_bytes(b"x" * 5000)
        (maps.folder() / f"{name}.json").write_text(json.dumps(entry | {"name": name, "title": name}))
    (maps.folder() / "russia.db").write_bytes((maps.folder() / "europe.db").read_bytes())
    (maps.folder() / "russia.db.json").write_text(json.dumps(entry | {"name": "russia.db"}))
    maps.remove("europe.db")
    assert maps.lookup(47.7, 11.1)["municipality"] == "Uffing"
    with pytest.raises(maps.MapError, match="africa.db"):
        maps.lookup(0, 0)


def test_a_download_does_not_stop_a_copy_of_the_data_folder(github):
    from app.services import data_folder
    _get()
    (maps.folder() / "asia.db.part").write_bytes(b"x")
    # The entry first: when an update ends in between, the copy has an old entry, never an old map with a new one.
    assert [p.as_posix() for p in data_folder._files(config._DATA_DIR)] == ["maps/europe.db.json", "maps/europe.db"]


def test_an_update_is_seen_and_replaces(github):
    _get()
    github[1](areas=GERMANY[:2])
    assert maps.available()[0].sha256 != maps.installed()["europe.db"].sha256
    _get()
    assert maps.latest == maps.installed()          # the download asked for the list, too
    assert maps.lookup(47.7, 11.1)["municipality"] == ""


def test_cancel_and_no_second_download_of_the_same(github):
    github[0]["delay"] = 0.1
    assert maps.start("europe.db", 1) and not maps.start("europe.db", 1)
    maps.cancel("europe.db")
    deadline = time.monotonic() + 20
    while maps.running and time.monotonic() < deadline:
        time.sleep(0.01)
    assert (maps.installed(), maps.failed, _left()) == ({}, {}, [])


def test_a_file_name_cannot_leave_the_folder(github):
    github[0]["maps.json"] = json.dumps({"format": 1, "files": [
        {"name": "../collection.db", "title": "x", "bytes": 1, "sha256": "x"}]}).encode()
    with pytest.raises(maps.MapError, match="unexpected file name"):
        maps.available()


# ── which source answers ─────────────────────────────────────────────────────

TURKEY = {"country": "Turkey", "country_code": "TR", "state": "Antalya", "state_code": "TR-07", "county": "",
          "municipality": "", "island": ""}


def _locate(monkeypatch, lat, lon, source="maps", answer=TURKEY):
    asked = []

    async def nominatim(*point):
        asked.append(point)
        if isinstance(answer, Exception):
            raise answer
        return answer
    monkeypatch.setattr(geocoding, "lookup", nominatim)
    monkeypatch.setattr(locate, "get_config", lambda: config.AppConfig(location_source=source))
    return asyncio.run(locate.lookup(lat, lon)), len(asked)


def test_nominatim_is_asked_only_where_no_map_reaches(github, monkeypatch):
    assert _locate(monkeypatch, 47.7, 11.1) == (locate.Located(TURKEY), 1)          # none downloaded: as before
    _get()
    found, asked = _locate(monkeypatch, 47.7, 11.1)
    assert (found.fields["municipality"], found.note, asked) == ("Uffing", "", 0)
    found, asked = _locate(monkeypatch, 52.0, 6.0)                                 # covered, with gaps: they stay
    assert (found.fields["state"], asked) == ("", 0)
    found, asked = _locate(monkeypatch, 36.9, 30.7)
    assert found.note == "Looked up with Nominatim: no downloaded map covers this point." and asked == 1
    assert _locate(monkeypatch, 47.7, 11.1, source="nominatim") == (locate.Located(TURKEY), 1)
    egypt = TURKEY | {"country": "Egypt", "country_code": "EG"}
    assert "not set up for Egypt. Looked up with" in _locate(monkeypatch, 25.0, 32.0, answer=egypt)[0].note
    with pytest.raises(locate.LookupFailed, match="No downloaded map covers this point. OpenStreetMap.*no connection"):
        _locate(monkeypatch, 36.9, 30.7, answer=geocoding.LookupFailed("no connection"))


def test_a_damaged_map_is_said_and_nominatim_not_asked(github, monkeypatch):
    _get()
    (maps.folder() / "europe.db").write_bytes(b"x" * 5000)
    with pytest.raises(locate.LookupFailed, match="“Europe” cannot be read"):
        _locate(monkeypatch, 47.7, 11.1)
