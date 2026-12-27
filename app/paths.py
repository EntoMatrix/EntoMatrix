"""Where the data folder is. The only place that works it out; imports nothing of the app.

A copy run from the source keeps its data in ``data/`` beside the code, an installed one asks
at the first start. Either can be pointed at another folder (Settings): its path is the one line
of `pointer_path`. There is no fallback: a chosen folder that is gone, e.g. a drive that is not
plugged in, stops the start, because an empty collection in its place would look like lost data.
"""
from __future__ import annotations

import io
import os
import re
import sys
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
APP_NAME = "EntoMatrix"
DB_NAME = "collection.db"


class NoDataFolder(RuntimeError):
    """No data folder is chosen yet, or the chosen one is not there."""


def is_installed() -> bool:
    """Put there by an installer, which leaves this file beside run.py."""
    return (REPO / "installed.txt").is_file()


def version() -> str:
    """Of this app: from the installer's file, else from the source."""
    if is_installed():
        return (REPO / "installed.txt").read_text(encoding="utf-8").strip()
    import tomllib
    return tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]


def program() -> Path:
    """The folder an update replaces: that of the code, on macOS the whole .app."""
    return next((p for p in REPO.parents if p.suffix == ".app"), REPO)


def use_bundled() -> None:
    """Point the libraries to what an installer brought along. Before anything imports them."""
    if not is_installed():
        return
    pango = REPO / "pango"
    os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(REPO / "browsers")
    # The file, not only its folder (FONTCONFIG_PATH): with that alone fontconfig 2.18 says that it
    # cannot find a configuration.
    os.environ["FONTCONFIG_FILE"] = str(pango / "fonts" / "fonts.conf")
    if sys.platform == "win32":
        # Both: the libraries are looked up on PATH, what they need themselves is not.
        os.environ["WEASYPRINT_DLL_DIRECTORIES"] = str(pango)
        if str(pango) not in os.environ["PATH"].split(os.pathsep):
            os.environ["PATH"] = f"{pango}{os.pathsep}{os.environ['PATH']}"
    # macOS reads its variable only when a program starts: packaging/macos/launcher.sh
    if sys.platform == "darwin":
        # Else Playwright notes beside its Chromium that the system has what it needs, again every 30 days
        # (coreBundle.js, DEPENDENCIES_VALIDATED), and the signature of the .app is no longer valid.
        os.environ["PLAYWRIGHT_SKIP_VALIDATE_HOST_REQUIREMENTS"] = "1"


def user_dir() -> Path:
    """The system's folder for what an installed app remembers for this user."""
    if sys.platform == "win32":
        root = os.environ.get("LOCALAPPDATA")
        if not root:
            raise NoDataFolder("Windows does not say where the app may keep its settings "
                               "(LOCALAPPDATA is not set).")
        return Path(root) / APP_NAME
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / APP_NAME
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / APP_NAME


def pointer_path() -> Path:
    return (user_dir() if is_installed() else REPO) / "data_folder.txt"


def chosen() -> Path | None:
    """The folder the user picked, None if they never did."""
    try:
        text = pointer_path().read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return None
    if not text:
        raise NoDataFolder(f"{pointer_path()} is empty; it should name the data folder.")
    return Path(text)


def choose(folder: Path) -> None:
    """Use this folder from the next start on. It must hold a database: that is how a folder
    with the data is told from one that is only there, like the empty mount point of a drive."""
    if not folder.is_absolute() or not (folder / DB_NAME).is_file():
        raise ValueError(f"{folder} holds no {DB_NAME}")
    pointer = pointer_path()
    pointer.parent.mkdir(parents=True, exist_ok=True)
    new = pointer.with_suffix(".new")
    new.write_text(f"{folder}\n", encoding="utf-8")
    os.replace(new, pointer)


def suggested() -> Path:
    """For a first start. Not in Documents, which OneDrive and iCloud often keep in the cloud: a
    database that is synchronised while it is open can be damaged."""
    return Path.home() / APP_NAME


def data_dir() -> Path:
    """The data folder in use. NoDataFolder says why there is none."""
    folder = chosen()
    if folder is None:
        if is_installed():
            raise NoDataFolder("")
        folder = REPO / "data"
        folder.mkdir(exist_ok=True)
    elif not (folder / DB_NAME).is_file():
        raise NoDataFolder(f"The data folder {folder} "
                           + (f"holds no {DB_NAME}." if folder.is_dir() else "is not there.")
                           + " If it is on another drive, connect it and try again.")
    return folder


def new_log(folder: Path) -> Path:
    """Where this start writes: a file of its own, as a start that hangs is followed by others that
    must not wipe out the reason, however often the icon is clicked. Each stays for 30 days."""
    logs = folder / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    try:
        (folder / "log.txt").unlink(missing_ok=True)      # of 0.1.0, which could hold the token
    except OSError:
        pass
    now = datetime.now()
    for old in logs.glob("*.txt"):
        try:
            if now.timestamp() - old.stat().st_mtime > 30 * 86400:
                old.unlink()
        except OSError:                        # Windows: still being written
            pass
    return logs / f"{now:%Y-%m-%d %H%M%S} {os.getpid()}.txt"


class _Log(io.TextIOWrapper):
    """Leaves out what gives access to TaxonWorks: an error of its server names the whole address,
    and a log is sent to whoever is asked for help."""

    def write(self, text: str) -> int:
        super().write(re.sub(r"""(token['"\\]*\s*(?:[=:,]|%3D)\s*['"\\]*)(?:%(?!26)|[^&\s'",)}\\%])+""", r"\1…", text, flags=re.I))
        return len(text)


def open_log(path: Path) -> io.TextIOBase:
    return _Log(open(path, "wb"), encoding="utf-8", line_buffering=True)
