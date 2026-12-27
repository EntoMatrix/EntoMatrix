"""The sharp taskbar icon on Windows: when it is set. How it looks was measured on a Windows
machine with Edge and Chrome, 2026-12-27."""
from pathlib import Path

from app.services import window_icon as wi


class FakeWindows:
    def __init__(self, scales):
        self.scales, self.icons, self.loads = scales, {}, []

    def app_windows(self, title):
        return list(self.scales)

    def scale(self, window):
        return self.scales[window]

    def load(self, icon, side):
        self.loads.append(side)
        return 1000 + side

    def send(self, window, message, which, value=0):
        if message == wi._SETICON:
            self.icons[window, which] = value
        return self.icons.get((window, which), 7)            # 7: what the browser gave it


def test_set_once_and_again_after_the_browser():
    windows, loaded = FakeWindows({1: 1.0, 2: 1.5}), {}
    assert wi._set(windows, "EntoMatrix", Path("app.ico"), loaded) == 4
    assert windows.icons == {(1, wi._BIG): 1032, (1, wi._SMALL): 1016, (2, wi._BIG): 1048, (2, wi._SMALL): 1024}
    assert wi._set(windows, "EntoMatrix", Path("app.ico"), loaded) == 0
    windows.icons[2, wi._BIG] = 7
    assert wi._set(windows, "EntoMatrix", Path("app.ico"), loaded) == 1 and len(windows.loads) == 4


def test_nothing_happens_without_the_icon(tmp_path):
    wi.keep_sharp("EntoMatrix", tmp_path / "app.ico")
