"""Look at a folder that may become the data folder, and copy the data into it.

Nothing is ever moved or deleted: the folder in use so far stays as it is.
"""
from __future__ import annotations

import filecmp
import json
import os
import shutil
import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from app.paths import DB_NAME, REPO, is_installed, program

COLLECTION, EMPTY, OTHER, REFUSED = "collection", "empty", "other", "refused"

# Of the running app, or made anew at each start. The database is copied by itself, last.
_NOT_COPIED = {DB_NAME, f"{DB_NAME}-wal", f"{DB_NAME}-shm", "start.lock", "splash.html"}
_FOLDERS = {"media_dir", "printed_pdf_dir", "wcvp_dir"}         # settings that name one
_SYSTEM_FILES = {".DS_Store", "desktop.ini", "Thumbs.db", ".directory"}


@dataclass(frozen=True)
class Folder:
    kind: str           # COLLECTION, EMPTY (or not there yet), OTHER (other files), REFUSED
    text: str


def _specimens(n: int) -> str:
    return f"{n:,} collection object{'s' * (n != 1)}"


def look_at(folder: Path) -> Folder:
    """What a folder holds, in words for the user."""
    if not folder.is_absolute():
        return Folder(REFUSED, "Please enter the whole path of the folder.")
    if is_installed() and program() in (folder.resolve(), *folder.resolve().parents):
        return Folder(REFUSED, "This is the folder of the program. An update empties it.")
    try:
        if not folder.exists():
            above = next((p for p in folder.parents if p.exists()), None)
            if above is None:
                return Folder(REFUSED, f"There is no drive {folder.anchor}")
            if not above.is_dir() or not os.access(above, os.W_OK):
                return Folder(REFUSED, f"No folder can be made in {above}.")
            return Folder(EMPTY, "This folder will be made.")
        if not folder.is_dir():
            return Folder(REFUSED, "This is a file, not a folder.")
        names = {p.name for p in folder.iterdir()} - _SYSTEM_FILES
        if not os.access(folder, os.W_OK):
            return Folder(REFUSED, "The app may not write in this folder.")
    except OSError as exc:
        return Folder(REFUSED, f"This folder cannot be read: {exc.strerror or exc}")
    if DB_NAME in names:
        return _look_at_database(folder / DB_NAME)
    if names:
        return Folder(OTHER, "This folder holds other files. Choose an empty one, or make a new one in it.")
    return Folder(EMPTY, "This folder is empty.")


def _look_at_database(path: Path) -> Folder:
    if path.stat().st_size == 0:
        return Folder(COLLECTION, "A collection that was never opened.")
    # immutable: looking must not leave files behind. Not while it holds unsaved pages.
    wal = path.with_name(f"{DB_NAME}-wal")
    how = "mode=ro" if wal.exists() and wal.stat().st_size else "immutable=1"
    try:
        with closing(sqlite3.connect(f"{path.as_uri()}?{how}", uri=True)) as con:
            version = con.execute("SELECT version_num FROM alembic_version").fetchone()
            n = con.execute("SELECT count(*) FROM collection_object").fetchone()[0]
    except sqlite3.Error as exc:
        return Folder(REFUSED, f"Its {DB_NAME} cannot be read as a collection: {exc}")
    known = {p.name.split("_")[0] for p in (REPO / "alembic" / "versions").glob("*.py")}
    if version is None or version[0] not in known:
        return Folder(REFUSED, "This collection was last opened with a newer version of the app. "
                               "Update this one first.")
    return Folder(COLLECTION, f"A collection with {_specimens(n)}.")


def start_empty(folder: Path, settings: dict | None = None) -> None:
    """Prepare a folder for a new collection: the empty database gets its tables at the start."""
    if look_at(folder).kind != EMPTY:
        raise ValueError(look_at(folder).text)
    folder.mkdir(parents=True, exist_ok=True)
    if settings:
        (folder / "config.json").write_text(json.dumps(settings, indent=2), encoding="utf-8")
    (folder / DB_NAME).touch(exist_ok=False)


def _files(src: Path) -> list[Path]:
    """Every file to copy, relative. A linked folder is refused: where would its files belong?"""
    out = []

    def cannot_read(exc: OSError) -> None:
        raise exc
    for here, dirs, names in os.walk(src, onerror=cannot_read):
        for d in dirs:
            if (Path(here) / d).is_symlink():
                raise ValueError(f"{Path(here) / d} is a link to another folder. Replace it by the "
                                 "folder itself, or enter that folder in the settings.")
        out += [p for n in names if (p := (Path(here) / n).relative_to(src)).as_posix() not in _NOT_COPIED
                and not (p.parts[0] == "maps" and p.suffix == ".part")]         # an offline map being downloaded
    # A map's entry before the map: a download replaces them the other way round, so an entry in the copy
    # is never newer than its map (an old map would count as the new one).
    return sorted(out, key=lambda p: not (p.parts[0] == "maps" and p.suffix == ".json"))


def copy_data(src: Path, dst: Path, progress: Callable[[float], None] = lambda part: None) -> None:
    """Copy the whole data folder while the app is open, and compare every file. The database
    comes last and whole; without it a folder is no data folder, so a copy that was interrupted is
    never taken for one. If anything fails, what was copied is removed again."""
    src, dst = src.resolve(), dst.resolve()
    if dst == src or src in dst.parents:
        raise ValueError("The new folder must not be inside the one in use.")
    if (seen := look_at(dst)).kind != EMPTY:
        raise ValueError(seen.text)
    files = _files(src)
    sizes = {f: (src / f).stat().st_size for f in files if (src / f).exists()}
    files = list(sizes)
    db_size = (src / DB_NAME).stat().st_size
    total = sum(sizes.values()) + db_size
    above = next(p for p in (dst, *dst.parents) if p.exists())
    if (free := shutil.disk_usage(above).free) < total * 1.05 + 20_000_000:
        raise ValueError(f"There is not enough space: {total / 1e6:,.0f} MB are needed, "
                         f"{free / 1e6:,.0f} MB are free.")

    made: list[Path] = []           # files and folders of ours, to be removed after a failure
    done = 0

    def make_folder(folder: Path) -> None:
        missing = [p for p in (folder, *folder.parents) if not p.exists()]
        folder.mkdir(parents=True, exist_ok=True)
        made.extend(reversed(missing))

    def copy(name: Path) -> None:
        make_folder((dst / name).parent)
        made.append(dst / name)
        for _ in range(3):          # the app may have written the file in between
            try:
                shutil.copy2(src / name, dst / name)
                if filecmp.cmp(src / name, dst / name, shallow=False):
                    return
            except FileNotFoundError:
                if (src / name).exists():
                    raise
                (dst / name).unlink(missing_ok=True)
                return              # a picture removed in the app meanwhile
        raise OSError(f"{name} could not be copied unchanged.")

    try:
        make_folder(dst)
        for f in files:
            copy(f)
            done += sizes[f]
            progress(done / total)
        part = dst / f"{DB_NAME}.part"
        made.append(part)
        with closing(sqlite3.connect((src / DB_NAME).as_uri() + "?mode=ro", uri=True)) as old:
            while True:
                before = old.execute("PRAGMA data_version").fetchone()
                part.unlink(missing_ok=True)
                with closing(sqlite3.connect(part)) as new:
                    old.backup(new)
                    if (state := new.execute("PRAGMA integrity_check").fetchall()) != [("ok",)]:
                        raise OSError(f"The copy of the database is damaged: {state[0][0]}")
                    new.execute("PRAGMA journal_mode = DELETE")
                # What was attached meanwhile: its file was written before its database row.
                for f in _files(src):
                    if f not in sizes:
                        copy(f)
                        sizes[f] = 0
                if old.execute("PRAGMA data_version").fetchone() == before:
                    break
        _settings(src, dst)
        for leftover in (f"{part.name}-journal", f"{part.name}-wal", f"{part.name}-shm"):
            (dst / leftover).unlink(missing_ok=True)
        os.replace(part, dst / DB_NAME)
        progress(1.0)
    except BaseException:
        for path in reversed(made):
            try:
                path.rmdir() if path.is_dir() else path.unlink(missing_ok=True)
            except OSError:
                pass                # somebody else put something in it
        raise


def _settings(src: Path, dst: Path) -> None:
    """A folder in config.json that lies in the old data folder lies in the new one now; any
    other stays where it is, also if it was written relative to the old one."""
    path = dst / "config.json"
    if not path.exists():
        return
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return                      # copied as it is; the app says that it cannot be read
    if not isinstance(data, dict):
        return
    for key in _FOLDERS & data.keys():
        if isinstance(value := data[key], str) and value:
            folder = (src / value).resolve()
            data[key] = folder.relative_to(src).as_posix() if src in folder.parents else str(folder)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
