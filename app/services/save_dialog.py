"""The "Save as" and "Choose a folder" dialogs of the operating system, opened by the app itself: a web
page may not, and would never learn the path. The app runs on the user's own computer.

Windows: Tk, which shows the system's own dialogs, in a process of its own. macOS: osascript. Linux:
kdialog, or zenity, which asks the desktop's portal and so shows the dialog of KDE or GNOME.
Blocking: call it in a thread. `NoDialog`: there is none; the page then asks itself (app/ui/save_to.py).
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

# Tests and scripts: every file goes into this folder, nothing is asked.
FOLDER_VARIABLE = "ENTOMATRIX_SAVE_TO"
_one = threading.Lock()
_open: subprocess.Popen | None = None
_closing = False
_BY_HAND = 1.0      # seconds: nobody cancels faster, so a dialog that ends before has failed


class NoDialog(Exception):
    """This computer has no such dialog, or it failed."""


class Busy(Exception):
    """A dialog is open already."""


def close() -> None:
    """Close the open dialog as if cancelled: it may hang, or lie where the user does not see it."""
    global _closing
    if running := _open:
        _closing = True
        running.terminate()


def ask_file(name: str, start: Path) -> Path | None:
    """Where to save the file, with ``name`` filled in. The dialog asks before a file is replaced.
    None: cancelled."""
    return _ask("file", "Save as", start, name)


def ask_folder(title: str, start: Path) -> Path | None:
    return _ask("folder", title, start, "")


def _ask(kind: str, title: str, start: Path, name: str) -> Path | None:
    global _open, _closing
    if folder := os.environ.get(FOLDER_VARIABLE):
        Path(folder).mkdir(parents=True, exist_ok=True)
        return Path(folder) / name if name else Path(folder)
    if not _one.acquire(blocking=False):
        raise Busy
    try:
        command, cancelled = _command(kind, title, start, name)
        began = time.monotonic()
        try:
            _open = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                     text=True, encoding="utf-8", errors="replace",
                                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except OSError as exc:
            raise NoDialog(str(exc)) from exc
        out, err = _open.communicate()
        if _closing:
            return None
        code, by_hand = _open.returncode, time.monotonic() - began > _BY_HAND
        if code and by_hand and cancelled(code, err):
            return None
        chosen = out.rstrip("\r\n")
        if code or not Path(chosen).is_absolute():
            raise NoDialog(f"{command[0]}: {code} {err.strip()[-300:]}")
        return Path(chosen)
    finally:
        _open, _closing = None, False
        _one.release()


def _command(kind: str, title: str, start: Path, name: str):
    """(the command, does this failed run mean "cancelled"?)"""
    if sys.platform == "win32":
        return [sys.executable, "-X", "utf8", "-c", _TK, kind, title, str(start), name], lambda code, _: code == 3
    if sys.platform == "darwin":
        return ["osascript", "-e", _APPLE, kind, title, str(start), name], lambda _, err: "-128" in err
    if shutil.which("kdialog") and "KDE" in os.environ.get("XDG_CURRENT_DESKTOP", ""):
        what = ["--getsavefilename", str(start / name)] if name else ["--getexistingdirectory", str(start)]
        return ["kdialog", "--title", title, *what], lambda code, _: code == 1
    if shutil.which("zenity"):
        what = ["--save", "--confirm-overwrite"] if name else ["--directory"]
        return ["zenity", "--file-selection", *what, f"--title={title}", f"--filename={start}/{name}"], \
            lambda code, err: code == 1 and "display" not in err
    raise NoDialog("neither kdialog nor zenity is installed")


# The window it belongs to is invisible and stays on top, and so does the dialog: the browser is in front.
_TK = r"""
import ctypes, sys, tkinter
from pathlib import Path
from tkinter import filedialog
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(1)
except Exception:
    pass
kind, title, start, name = sys.argv[1:]
root = tkinter.Tk()
root.attributes("-alpha", 0)
root.attributes("-topmost", True)
root.geometry(f"1x1+{root.winfo_screenwidth() // 3}+{root.winfo_screenheight() // 4}")
root.update()
root.focus_force()
if kind == "file":
    ending = Path(name).suffix
    chosen = filedialog.asksaveasfilename(parent=root, title=title, initialdir=start, initialfile=name,
        defaultextension=ending, filetypes=[(ending[1:].upper() or "File", "*" + ending)])
else:
    chosen = filedialog.askdirectory(parent=root, title=title, initialdir=start, mustexist=True)
if not chosen:
    sys.exit(3)
sys.stdout.reconfigure(encoding="utf-8")
print(Path(chosen))
"""

_APPLE = """on run {kind, theTitle, start, theName}
    activate
    if kind is "file" then
        return POSIX path of (choose file name with prompt theTitle default name theName default location (POSIX file start))
    end if
    return POSIX path of (choose folder with prompt theTitle default location (POSIX file start))
end run"""
