"""Windows: the app window's icon in the taskbar, sharp.

A browser gives the window of ``--app`` its tab icon, a few pixels wide, and the taskbar blows it
up. So the window gets the icon in the size of its screen, again whenever the browser sets its own.
"""
from __future__ import annotations

import logging
import sys
import threading
import time
from pathlib import Path

_log = logging.getLogger(__name__)
_GETICON, _SETICON, _SMALL, _BIG = 0x7F, 0x80, 0, 1
_IMAGE_ICON, _FROM_FILE = 1, 0x10
_ABORT_IF_HUNG = 0x2


class _Windows:
    """The few calls needed, with their types: a handle is cut in half without them."""

    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes as w
        self.ctypes, self.user = ctypes, ctypes.WinDLL("user32", use_last_error=True)
        user = self.user
        self.Each = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
        for name, result, arguments in (
                ("EnumWindows", w.BOOL, [self.Each, w.LPARAM]), ("IsWindowVisible", w.BOOL, [w.HWND]),
                ("GetClassNameW", ctypes.c_int, [w.HWND, w.LPWSTR, ctypes.c_int]),
                ("GetWindowTextW", ctypes.c_int, [w.HWND, w.LPWSTR, ctypes.c_int]),
                ("GetDpiForWindow", w.UINT, [w.HWND]),
                ("SetThreadDpiAwarenessContext", ctypes.c_void_p, [ctypes.c_void_p]),
                ("LoadImageW", w.HANDLE, [w.HINSTANCE, w.LPCWSTR, w.UINT, ctypes.c_int, ctypes.c_int, w.UINT]),
                ("SendMessageTimeoutW", ctypes.c_ssize_t, [w.HWND, w.UINT, w.WPARAM, w.LPARAM, w.UINT, w.UINT,
                                                           ctypes.POINTER(ctypes.c_size_t)])):
            call = getattr(user, name)
            call.restype, call.argtypes = result, arguments
        user.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))      # else every screen seems to have 96 dpi

    def _text(self, call, window) -> str:
        text = self.ctypes.create_unicode_buffer(256)
        call(window, text, 256)
        return text.value

    def app_windows(self, title: str) -> list[int]:
        """Those of a Chromium browser whose title is just ``title``: a browser with tabs adds its own name."""
        found = []

        def each(window, _) -> bool:
            if self.user.IsWindowVisible(window) and self._text(self.user.GetWindowTextW, window) == title \
                    and self._text(self.user.GetClassNameW, window).startswith("Chrome_WidgetWin"):
                found.append(window)
            return True
        self.user.EnumWindows(self.Each(each), 0)
        return found

    def send(self, window: int, message: int, which: int, value: int = 0) -> int:
        out = self.ctypes.c_size_t()
        self.user.SendMessageTimeoutW(window, message, which, value, _ABORT_IF_HUNG, 1000, self.ctypes.byref(out))
        return out.value

    def load(self, icon: Path, side: int) -> int:
        return self.user.LoadImageW(None, str(icon), _IMAGE_ICON, side, side, _FROM_FILE) or 0

    def scale(self, window: int) -> float:
        return (self.user.GetDpiForWindow(window) or 96) / 96


def _set(windows: _Windows, title: str, icon: Path, loaded: dict[int, int]) -> int:
    """Give every app window our icon that does not have it; the number of those changed."""
    changed = 0
    for window in windows.app_windows(title):
        for which, pixels in ((_BIG, 32), (_SMALL, 16)):
            side = round(pixels * windows.scale(window))
            if side not in loaded:
                loaded[side] = windows.load(icon, side)
            if loaded[side] and windows.send(window, _GETICON, which) != loaded[side]:
                windows.send(window, _SETICON, which, loaded[side])
                changed += 1
    return changed


def keep_sharp(title: str, icon: Path) -> None:
    """Look after the icon while the app runs. Does nothing elsewhere, or without the file."""
    if sys.platform != "win32" or not icon.is_file():
        return

    def watch() -> None:
        try:
            windows, loaded = _Windows(), {}
            while True:
                _set(windows, title, icon, loaded)
                time.sleep(1)
        except Exception:                      # only looks: never a reason to stop the app
            _log.warning("The window keeps the browser's icon", exc_info=True)
    threading.Thread(target=watch, daemon=True, name="window-icon").start()
