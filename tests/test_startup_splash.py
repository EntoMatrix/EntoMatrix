"""Start-up splash ("Entering Weevilspace"): one source for the splash file and the overlay.

The launcher opens the splash as a local file before the server has loaded, so it must
be self-contained (theme written in, images by file path) and must switch to the app by
itself. A Chromium app window keeps the taskbar identity of the address it opened with,
so the app-menu entry has to name the splash's identity, not the server's.
"""
import subprocess
import sys
from pathlib import Path

import pytest

from app.config import splash_path
from app.services import desktop_entry
from app.services.launcher import app_window_id
from app.ui import boot_screen, theme_tokens

REPO = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("theme", ["dark", "light", "auto"])
def test_splash_is_self_contained(theme):
    doc = boot_screen.splash_document(theme)
    assert "__OPTIONS__" not in doc and "__BADGE__" not in doc
    assert theme_tokens.CSS in doc                     # the app's own colours
    assert boot_screen.PROBE_URL in doc and boot_screen.APP_URL in doc
    assert '"mode": "splash"' in doc
    static = (REPO / "app" / "static").resolve().as_uri()
    for name in ("beetle_white.png", "beetle_blue.svg", "beetle_blue_dark.svg",
                 "collection_icon.png"):
        assert (REPO / "app" / "static" / name).is_file()
    assert static + "/beetle_blue.svg" not in doc       # chosen by theme at run time
    assert '"staticBase": "' + static + '"' in doc
    assert static + "/collection_icon.png" in doc


def test_splash_theme_is_written_in():
    assert '<html lang="en" class="dark">' in boot_screen.splash_document("dark")
    light = boot_screen.splash_document("light")
    assert '<html lang="en">' in light and "prefers-color-scheme" not in light
    auto = boot_screen.splash_document("auto")
    assert '<html lang="en">' in auto and "prefers-color-scheme: dark" in auto


def test_splash_refuses_an_unknown_theme():
    with pytest.raises(ValueError):
        boot_screen.splash_document("blue")


def test_write_splash(tmp_path):
    out = boot_screen.write_splash(tmp_path / "sub" / "splash.html", "dark")
    assert out.read_text(encoding="utf-8") == boot_screen.splash_document("dark")


def test_overlay_uses_the_server_and_reads_the_handover():
    html = boot_screen.HTML
    assert "__OPTIONS__" not in html and "__BADGE__" not in html
    assert '"staticBase": "/static"' in html and '"mode": "overlay"' in html
    assert "#tp-boot=(\\d+)$" in html                   # what the splash hands over
    # The splash hands over in exactly that form.
    assert "'#tp-boot=' + start" in boot_screen.splash_document("auto")


def test_switch_happens_on_a_still_picture():
    """Nothing in the first frame may need loading, or it blinks at the switch."""
    for doc in (boot_screen.HTML, boot_screen.splash_document("dark")):
        assert '<div class="tp-boot-badge"><svg' in doc   # inline, not an image
        assert "Roboto" not in doc                        # no web font
        assert "url(" not in doc.split("<script>")[0].split("<style>", 1)[-1]


def test_probe_is_a_static_file_the_server_serves():
    assert boot_screen.PROBE_URL.startswith(boot_screen.APP_URL + "static/")
    name = boot_screen.PROBE_URL.rsplit("/", 1)[1]
    assert (REPO / "app" / "static" / name).is_file()


def test_tokens_live_in_one_place():
    main_src = (REPO / "app" / "ui" / "main.py").read_text(encoding="utf-8")
    assert "--tp-primary:" not in main_src
    assert "_theme_tokens.CSS" in main_src


def test_app_window_id_matches_measured_values():
    # Measured on Chromium / KDE Wayland with a KWin script, 2026-10-23.
    assert app_window_id("http://127.0.0.1:8080/") == "chrome-127.0.0.1__-Default"
    assert app_window_id("http://127.0.0.1:8091/") == "chrome-127.0.0.1__-Default"
    assert (app_window_id("file:///tmp/claude-1000/x_y/apptest/splash.html")
            == "chrome-__tmp_claude-1000_x_y_apptest_splash.html-Default")


def test_desktop_entry_names_the_splash_window():
    entry = desktop_entry._render(REPO)
    expected = app_window_id(splash_path().as_uri())
    assert f"StartupWMClass={expected}\n" in entry
    assert expected.endswith("_data_splash.html-Default")


def test_launcher_imports_are_light():
    """run.py opens the splash before loading NiceGUI or the service layer."""
    code = ("import sys, app.services.launcher, app.config, app.ui.boot_screen;"
            "heavy = [m for m in ('nicegui', 'sqlalchemy', 'app.services.taxa')"
            " if m in sys.modules]; print(heavy)")
    out = subprocess.run([sys.executable, "-c", code], cwd=REPO, capture_output=True,
                         text=True, check=True)
    assert out.stdout.strip() == "[]"
