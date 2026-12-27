"""Open the Collection UI in the user's browser — a normal tab or a chromeless
``--app`` window — according to ``config.launch_mode``.

App mode deliberately uses a **real Chromium-class browser** (Chrome/Chromium/Edge/
Brave) in ``--app`` window mode, not a pywebview native window: the window is
chromeless and looks like a desktop app, but it is still a full browser, so the
beforeunload unsaved-changes guard (#41), inline PDF viewing, and ``/media`` tabs
all keep working. See CLAUDE.md §3 "The browser is the UI" for why native windows
are rejected. Every genuinely external link in the app is authored
``target="_blank"``; from the app window it opens in the user's default browser
(``app/ui/outside_links.py``).

Firefox cannot provide app mode — the chromeless window is Chromium's ``--app``
feature, which Firefox has no equivalent for — so when no Chromium-class browser is
installed, app mode degrades to a normal tab (opening the user's default browser,
e.g. Firefox). That degrade is **not silent**: the user is told both by a native
system notification fired here and by an in-app notice on the page (via the
``app_mode_fallback`` module flag, read by the ``@ui.page`` handler).

Nothing here raises: a launcher failure must never take down the server.
"""
from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlsplit

from app.paths import APP_NAME
from app.services import early_server
from app.services import notify as _notify
from app.services import window_front as _window_front

_log = logging.getLogger(__name__)

# Set by open_ui() when app mode was requested but no Chromium-class browser was
# available (or its launch failed), so the running page can add an in-app notice
# on top of the system notification fired here. Read — and cleared — once by the
# @ui.page handler in app/ui/main.py.
app_mode_fallback: str | None = None


def _chromium_browser() -> list[str] | None:
    """argv prefix for a Chromium-class browser that supports ``--app``, or None.

    Preference order Chrome → Chromium → Edge → Brave. On Windows the default
    profile is shared (no ``--user-data-dir``): the window is one of the
    user's ordinary browser.
    """
    if sys.platform.startswith("win"):
        candidates: list[Path] = []
        for var in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
            root = os.environ.get(var)
            if not root:
                continue
            candidates += [
                Path(root) / "Google" / "Chrome" / "Application" / "chrome.exe",
                Path(root) / "Chromium" / "Application" / "chrome.exe",
                Path(root) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
                Path(root) / "BraveSoftware" / "Brave-Browser" / "Application" / "brave.exe",
            ]
        for exe in candidates:
            if exe.is_file():
                return [str(exe)]
        for name in ("chrome", "chromium", "msedge", "brave"):
            found = shutil.which(name)
            if found:
                return [found]
        return None

    if sys.platform == "darwin":
        apps = [
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Chromium.app/Contents/MacOS/Chromium",
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
            "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
        ]
        for exe in apps:
            if Path(exe).is_file():
                return [exe]
        return None

    # Linux / other POSIX
    for name in ("google-chrome", "google-chrome-stable", "chromium",
                 "chromium-browser", "microsoft-edge", "microsoft-edge-stable",
                 "brave-browser"):
        found = shutil.which(name)
        if found:
            return [found]
    return None


def app_window_id(url: str) -> str:
    """The Wayland app_id Chromium gives an ``--app=<url>`` window (default profile).

    Chromium builds it from the address the window is OPENED with — host, ``_``, then the
    path with ``/`` turned into ``_`` — and keeps it when the page later navigates
    elsewhere. Measured on Chromium/KDE Wayland, 2026-10-23:
    ``http://127.0.0.1:8080/`` → ``chrome-127.0.0.1__-Default`` (the port is not part of
    it), and ``file:///tmp/…/splash.html`` → ``chrome-__tmp_…_splash.html-Default``, the
    same after the splash switched to the app. ``--class`` does not override it.
    Chromium/Chrome-specific (Brave/Edge would differ).
    """
    parts = urlsplit(url)
    return f"chrome-{parts.netloc.split(':')[0]}_{parts.path.replace('/', '_')}-Default"


def chromium_available() -> bool:
    """True if a Chromium-class browser for app mode is installed.

    Settings uses this to warn immediately when 'App window' is chosen on a
    machine that has none, so the user learns at the moment they pick it rather
    than only at the next launch.
    """
    return _chromium_browser() is not None


def _sandboxed(exe: str | None) -> bool:
    """True for a snap browser (or Ubuntu's wrapper script for one): it cannot read files
    outside the folders it was given."""
    if not exe:
        return False
    path = Path(exe)
    try:
        if "/snap/" in path.as_posix() or path.resolve().name == "snap":
            return True
        return path.stat().st_size < 10_000 and b"/snap/" in path.read_bytes()
    except OSError:
        return False


def opens_local_files(mode: str) -> bool:
    """True if `open_ui` will show a local .html file (the splash) in a browser.

    Without a browser Python knows by name, `webbrowser` hands a file to the program its
    type is associated with (Windows, xdg-open), which may be a text editor. The http
    address of the app never has that problem."""
    if mode == "app" and (browser := _chromium_browser()) is not None:
        return not _sandboxed(browser[0])
    try:
        ctrl = webbrowser.get()
    except webbrowser.Error:
        return False
    return isinstance(ctrl, webbrowser.UnixBrowser) and not _sandboxed(shutil.which(ctrl.name))


_start_lock = None          # the open lock file; the system releases it when we exit


def _claim(path: Path) -> bool:
    """Take the start lock without waiting. False: another launcher holds it."""
    global _start_lock
    try:
        handle = open(path, "a+b")
    except OSError as exc:
        _log.warning("No start lock (%s), starting without it.", exc)
        return True
    try:
        if sys.platform == "win32":
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return False
    _start_lock = handle
    return True


def wait_for_turn(lock_path: Path, serving: Callable[[], bool]) -> bool:
    """True: this process starts the server. False: another one already serves the app.

    The app can be started a second time while the first start still migrates or downloads
    and has not opened its port. Then wait until it serves, or ends (it failed, or was just
    shutting down) and leaves the start to us."""
    while not serving():
        if _claim(lock_path):
            return True
        time.sleep(0.3)
    return False


def _address(url: str) -> str:
    """What to type to get to the app, whatever page of it was opened."""
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}/"


def open_start_page(server, url: str, mode: str = "tab") -> None:
    """Open the page of `early_server` while the app goes on loading: some browsers keep the caller
    waiting. Without a browser the app does not wait for one either."""
    early_server.expect(server)

    def run() -> None:
        if not open_ui(url, mode):
            server.splash_coming = None
    threading.Thread(target=run, daemon=True, name="open-start-page").start()


def open_ui(url: str, mode: str = "tab") -> bool:
    """Open *url* in the browser per *mode* (``"tab"`` | ``"app"``). Never raises. False: nothing
    was opened."""
    global app_mode_fallback
    if mode == "app":
        browser = _chromium_browser()
        if browser is not None:
            try:
                # --start-maximized fills the screen instead of opening a slim
                # default window (verified in --app mode on Linux/KDE). Windows ignores it
                # where the browser runs already (seen 2026-12-27): window_front does it there.
                # start_new_session detaches the browser from our process group, so
                # it survives run.py exiting immediately after (the attach path) and
                # is not taken down when the server is later restarted/stopped.
                # NB: --class does NOT set the Wayland app_id of an --app window —
                # Chromium derives that from the URL host (measured:
                # "chrome-127.0.0.1__-Default", identical across ports, --class
                # ignored). The taskbar-icon match is handled compositor-side via
                # that app_id in desktop_entry's StartupWMClass, not here.
                show = _window_front.watch(APP_NAME, nothing_came=lambda: None, maximised=True)
                subprocess.Popen(
                    browser + [f"--app={url}", "--start-maximized"],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    start_new_session=True)
                show()
                _log.info("Opened app window via %s", Path(browser[0]).name)
                return True
            except Exception as exc:  # launch failed → degrade to a normal tab, loudly
                _log.warning("App-window launch failed (%s) — opening a browser tab.", exc)
                _notify.notify(
                    "EntoMatrix",
                    "The app window failed to open — showing the app in a browser tab instead.")
                app_mode_fallback = (
                    "The app window failed to open, so the app opened in a browser tab instead.")
        else:
            # App mode selected but no Chromium-class browser is installed. Do NOT
            # degrade silently (CLAUDE.md: loud failure > silent surprise) — tell the
            # user via a system notification (reaches them even from the no-terminal
            # launcher) and stash an in-app notice, then open a normal tab.
            _log.info("No Chromium-class browser found for app mode — opening a browser tab.")
            _notify.notify(
                "EntoMatrix",
                "App window needs Chrome, Chromium, Edge or Brave — none is installed. "
                "Opened in a browser tab instead.")
            app_mode_fallback = (
                "App-window mode needs a Chromium-based browser (Chrome, Chromium, Edge "
                "or Brave); none is installed, so the app opened in a browser tab. Install "
                "one, or switch to Browser-tab mode in Settings to silence this notice.")
    show = _window_front.watch(APP_NAME, nothing_came=lambda: _notify.notify(
        APP_NAME, f"{APP_NAME} is running. If you do not see it, open {_address(url)} in your browser."))
    try:
        opened = webbrowser.open(url)
        show()
        if not opened:
            _log.warning("No browser found. Open %s manually.", _address(url))
        return opened
    except Exception as exc:  # headless / no browser at all — just tell the user
        _log.warning("Could not open a browser (%s). Open %s manually.", exc, _address(url))
        return False
