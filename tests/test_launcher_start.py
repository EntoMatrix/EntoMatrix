"""Starting the app twice, and which browsers get the splash file."""
import subprocess
import sys
import time
import webbrowser
from pathlib import Path

import pytest

from app.services import launcher

REPO = Path(__file__).resolve().parents[1]
_HOLD = ("import sys, time; from pathlib import Path; from app.services import launcher;"
         "print(launcher.wait_for_turn(Path(sys.argv[1]), lambda: False), flush=True);"
         "time.sleep(float(sys.argv[2]))")


def _hold(lock, seconds):
    proc = subprocess.Popen([sys.executable, "-c", _HOLD, str(lock), str(seconds)], cwd=REPO,
                            stdout=subprocess.PIPE, text=True)
    assert proc.stdout.readline().strip() == "True"
    return proc


def test_second_start_waits_until_the_first_serves(tmp_path):
    first = _hold(tmp_path / "start.lock", 30)
    try:
        t0 = time.monotonic()
        assert launcher.wait_for_turn(tmp_path / "start.lock",
                                      lambda: time.monotonic() - t0 > 1) is False
    finally:
        first.kill()
        first.wait()


def test_second_start_takes_over_when_the_first_ends(tmp_path):
    first = _hold(tmp_path / "start.lock", 1)
    assert launcher.wait_for_turn(tmp_path / "start.lock", lambda: False) is True
    first.wait()


def test_splash_only_in_a_real_browser(tmp_path, monkeypatch):
    exe = tmp_path / "firefox"
    exe.write_bytes(b"x" * 20_000)
    monkeypatch.setattr(launcher.shutil, "which", lambda name: str(exe))
    monkeypatch.setattr(launcher.webbrowser, "get", lambda: webbrowser.Mozilla("firefox"))
    assert launcher.opens_local_files("tab")
    exe.write_text("#!/bin/sh\nexec /snap/bin/firefox")           # Ubuntu's wrapper
    assert not launcher.opens_local_files("tab")
    monkeypatch.setattr(launcher.webbrowser, "get",
                        lambda: webbrowser.BackgroundBrowser("xdg-open"))
    assert not launcher.opens_local_files("tab")                  # by file type: maybe an editor


@pytest.mark.parametrize("exe, ok", [("/usr/bin/chromium-x", True), ("/snap/bin/chromium", False)])
def test_splash_in_an_app_window(monkeypatch, exe, ok):
    monkeypatch.setattr(launcher, "_chromium_browser", lambda: [exe])
    monkeypatch.setattr(launcher.Path, "stat", lambda self, **k: type("S", (), {"st_size": 10**6}))
    assert launcher.opens_local_files("app") is ok
