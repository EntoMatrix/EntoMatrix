"""Reveal a file in the operating system's file manager (best effort, never raises)."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path


def reveal(path: Path) -> None:
    """Show `path` selected in the file manager; failures are swallowed.

    Blocking on Linux (up to 5 s for the D-Bus call), so the UI calls it via
    `asyncio.to_thread`. The Windows and macOS branches are untested (Linux-only dev).
    """
    try:
        if sys.platform == "win32":
            # One string with the path quoted: explorer parses its own command line, and
            # the list form's quoting breaks `/select,` on a path with spaces.
            subprocess.Popen(f'explorer /select,"{path}"')
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R", str(path)])
        else:
            _reveal_linux(path)
    except Exception:
        pass


def _reveal_linux(path: Path) -> None:
    # FileManager1.ShowItems selects the file in whichever file manager is running;
    # without that service (or on any failure) just open the containing folder.
    try:
        subprocess.run(
            ["dbus-send", "--session", "--print-reply",
             "--dest=org.freedesktop.FileManager1", "/org/freedesktop/FileManager1",
             "org.freedesktop.FileManager1.ShowItems",
             f"array:string:{path.as_uri()}", "string:"],
            timeout=5, check=True, capture_output=True,
        )
        return
    except Exception:
        pass
    subprocess.Popen(["xdg-open", str(path.parent)])
