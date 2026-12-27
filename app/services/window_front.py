"""Windows: the browser window with the app comes to the front.

A page opened in a browser that is minimised or behind other windows can stay there unseen, and
the start seems to do nothing (seen at the first installation and on a test machine, 2026-12-27).

The app window is also maximised here: ``--start-maximized`` only counts for the first window of a
browser that was not running yet, and Chromium remembers a size for each app window.
"""
from __future__ import annotations

import logging
import re
import sys
import threading
import time
from collections.abc import Callable

_log = logging.getLogger(__name__)
_BROWSERS = ("Chrome_WidgetWin", "MozillaWindowClass")      # Chrome, Edge, Brave, Opera …; Firefox
_MAXIMISE, _RESTORE = 3, 9


def is_ours(title: str, window_class: str, name: str) -> bool:
    """A browser window that shows the app: "EntoMatrix - Microsoft Edge", but not a page about it."""
    return window_class.startswith(_BROWSERS) and bool(re.match(rf"{re.escape(name)}(?![\w/.:])(?! \d)", title))


class _Windows:
    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes as w
        self.ctypes, self.user = ctypes, ctypes.WinDLL("user32", use_last_error=True)
        self.Each = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
        for call, result, arguments in (
                ("EnumWindows", w.BOOL, [self.Each, w.LPARAM]), ("IsWindowVisible", w.BOOL, [w.HWND]),
                ("GetClassNameW", ctypes.c_int, [w.HWND, w.LPWSTR, ctypes.c_int]),
                ("GetWindowTextW", ctypes.c_int, [w.HWND, w.LPWSTR, ctypes.c_int]),
                ("IsIconic", w.BOOL, [w.HWND]), ("IsZoomed", w.BOOL, [w.HWND]), ("ShowWindow", w.BOOL, [w.HWND, ctypes.c_int]),
                ("GetForegroundWindow", w.HWND, []), ("SetForegroundWindow", w.BOOL, [w.HWND])):
            function = getattr(self.user, call)
            function.restype, function.argtypes = result, arguments

    def _text(self, call, window) -> str:
        text = self.ctypes.create_unicode_buffer(256)
        call(window, text, 256)
        return text.value

    def find(self, name: str) -> list[tuple[int, str]]:
        """(window, title) of those of the app, the uppermost first."""
        found = []

        def each(window, _) -> bool:
            title = self._text(self.user.GetWindowTextW, window)
            if self.user.IsWindowVisible(window) and is_ours(
                    title, self._text(self.user.GetClassNameW, window), name):
                found.append((window, title))
            return True
        self.user.EnumWindows(self.Each(each), 0)
        return found

    def show(self, window: int, maximised: bool) -> None:
        if maximised and not self.user.IsZoomed(window):
            self.user.ShowWindow(window, _MAXIMISE)
        elif self.user.IsIconic(window):
            self.user.ShowWindow(window, _RESTORE)
        if self.user.GetForegroundWindow() != window:
            self.user.SetForegroundWindow(window)           # refused by Windows: the taskbar button blinks


def look(windows, name: str, seconds: float, before=frozenset(), new_within: float = 8,
         maximised: bool = False) -> bool:
    """Wait for the app's window and show it. False: none came. ``before``: what `find` gave before
    the browser was asked. Such a window may show something else of that name, e.g. a search for
    it, so it only counts when nothing new came after `new_within` seconds: the title of a window
    can stay the same when the app opens beside another tab of it."""
    begin = time.monotonic()
    while (waited := time.monotonic() - begin) < seconds:
        found = windows.find(name)
        if found := [w for w in found if w not in before] or (found if waited >= new_within else []):
            windows.show(found[0][0], maximised)
            return True
        time.sleep(0.2)
    return False


def watch(name: str, *, nothing_came: Callable[[], None], seconds: float = 25,
          maximised: bool = False) -> Callable[[], None]:
    """To call before the browser is told to open the app; the function it returns, afterwards.
    Its thread is no daemon: a second start, which only opens a window, must not end before.
    Does nothing elsewhere."""
    if sys.platform != "win32":
        return lambda: None
    try:
        windows = _Windows()
        before = frozenset(windows.find(name))
    except Exception:
        _log.warning("The window will not be brought to the front", exc_info=True)
        return lambda: None

    def run() -> None:
        try:
            if not look(windows, name, seconds, before, maximised=maximised):
                nothing_came()
        except Exception:
            _log.warning("The window could not be brought to the front", exc_info=True)
    return lambda: threading.Thread(target=run, name="window-front").start()
