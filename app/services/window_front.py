"""Windows: the browser window with the app comes to the front.

A page opened in a browser that is minimised or behind other windows can stay there unseen, and
the start seems to do nothing (seen at the first installation and on a test machine, 2026-12-27).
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
_RESTORE = 9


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
                ("IsIconic", w.BOOL, [w.HWND]), ("ShowWindow", w.BOOL, [w.HWND, ctypes.c_int]),
                ("GetForegroundWindow", w.HWND, []), ("SetForegroundWindow", w.BOOL, [w.HWND])):
            function = getattr(self.user, call)
            function.restype, function.argtypes = result, arguments

    def _text(self, call, window) -> str:
        text = self.ctypes.create_unicode_buffer(256)
        call(window, text, 256)
        return text.value

    def find(self, name: str) -> list[int]:
        """The windows of the app, the uppermost first."""
        found = []

        def each(window, _) -> bool:
            if self.user.IsWindowVisible(window) and is_ours(
                    self._text(self.user.GetWindowTextW, window), self._text(self.user.GetClassNameW, window), name):
                found.append(window)
            return True
        self.user.EnumWindows(self.Each(each), 0)
        return found

    def show(self, window: int) -> None:
        if self.user.IsIconic(window):
            self.user.ShowWindow(window, _RESTORE)
        if self.user.GetForegroundWindow() != window:
            self.user.SetForegroundWindow(window)           # refused by Windows: the taskbar button blinks


def look(windows, name: str, seconds: float) -> bool:
    """Wait for the app's window and show it. False: none came."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if found := windows.find(name):
            windows.show(found[0])
            return True
        time.sleep(0.2)
    return False


def bring(name: str, *, nothing_came: Callable[[], None], seconds: float = 25) -> None:
    """After the browser was told to open the app. Not a daemon: a second start, which only opens
    a window, must not end before. Does nothing elsewhere."""
    if sys.platform != "win32":
        return

    def run() -> None:
        try:
            if not look(_Windows(), name, seconds):
                nothing_came()
        except Exception:
            _log.warning("The window could not be brought to the front", exc_info=True)
    threading.Thread(target=run, name="window-front").start()
