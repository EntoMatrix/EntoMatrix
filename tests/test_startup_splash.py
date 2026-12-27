"""Start-up splash ("Entering Entomospace"): one source for the splash file and the overlay.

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
    for name in ("beetle_white.png", "weevil_front.svg", "collection_icon_green_rim.png"):
        assert (REPO / "app" / "static" / name).is_file()
    assert static + "/collection_icon_green_rim.png" in doc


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
    html = boot_screen.overlay_html()
    assert "__OPTIONS__" not in html and "__BADGE__" not in html
    assert '"mode": "overlay"' in html
    assert "#tp-boot=(\\d+)-(\\d+)-([01])$" in html                   # what the splash hands over
    # The splash hands over in exactly that form.
    assert "'#tp-boot=' + start" in boot_screen.splash_document("auto")


def test_first_frame_needs_no_loading():
    """Nothing in the first frame may need loading, or it blinks at the switch."""
    for doc in (boot_screen.overlay_html(), boot_screen.splash_document("dark")):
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


@pytest.mark.skipif(sys.platform == "win32", reason="Linux only; the file name has a : there")
def test_menu_entries_are_written_once(tmp_path, monkeypatch):
    refreshed = []
    monkeypatch.setattr(desktop_entry.Path, "home", lambda: tmp_path)
    monkeypatch.setattr(desktop_entry.sys, "platform", "linux")
    monkeypatch.setattr(desktop_entry, "_refresh_menu_cache", refreshed.append)
    folder = tmp_path / ".local/share/applications"
    assert desktop_entry.ensure_desktop_entry() == str(folder)
    window = f"{app_window_id(splash_path().as_uri())}.desktop"     # KWin: the frame's icon
    assert {f.name for f in folder.iterdir()} == {"collection-database.desktop", window}
    hidden = (folder / window).read_text()
    assert "NoDisplay=true" in hidden and "StartupWMClass" not in hidden and "collection_icon_green_rim.png" in hidden
    assert desktop_entry.ensure_desktop_entry() is None and refreshed == [folder]


def test_launcher_imports_are_light():
    """run.py opens the splash before loading NiceGUI or the service layer."""
    code = ("import sys, app.services.launcher, app.config, app.ui.boot_screen;"
            "heavy = [m for m in ('nicegui', 'sqlalchemy', 'app.services.taxa')"
            " if m in sys.modules]; print(heavy)")
    out = subprocess.run([sys.executable, "-c", code], cwd=REPO, capture_output=True,
                         text=True, check=True)
    assert out.stdout.strip() == "[]"


def test_the_collections_own_genera_rain():
    own = ["Genus" + chr(97 + i) for i in range(boot_screen.MIN_GENERA)]
    assert boot_screen.rain_names(own) == own
    few = boot_screen.rain_names(["Carabus", "Curculio"])
    assert few[:2] == ["Carabus", "Curculio"] and few.count("Curculio") == 1
    assert boot_screen.rain_names([]) == list(boot_screen.BUILT_IN_GENERA)   # first start
    assert '"Genusa"' in boot_screen.splash_document("dark", own)
    assert "<title>EntoMatrix</title>" in boot_screen.splash_document("dark", own)
    assert "Entering Entomospace" in boot_screen.overlay_html(own)


def test_a_name_cannot_end_the_script(monkeypatch):
    assert "</script><b>" not in boot_screen.rain_names(["</script><b>"])
    monkeypatch.setattr(boot_screen, "rain_names", list)         # and if one got through
    doc = boot_screen.overlay_html(["</script><b>"])
    assert "</script><b>" not in doc and "\\u003c/script>" in doc


def test_names_are_kept_for_the_next_start(tmp_path, caplog):
    path = tmp_path / "start_names.json"
    assert boot_screen.read_names(path) == [] and not caplog.records      # first start
    boot_screen.write_names(path, ["Carabus", "Oedemera"])
    assert boot_screen.read_names(path) == ["Carabus", "Oedemera"]
    for damaged in (b"{", b'{"a": 1}', b"[1]", b"\xff"):
        path.write_bytes(damaged)
        caplog.clear()
        assert boot_screen.read_names(path) == [] and caplog.records      # said, not hidden


def test_genera_in_collection(session):
    from app.models import CollectionObject, Taxon, TaxonDetermination
    from app.services.taxa import genera_in_collection
    from tests.helpers import ensure_repo

    def taxon(name, rank, parent=None, accepted=None):
        t = Taxon(name_element=name.split()[-1], scientific_name=name, taxon_rank=rank,
                  parent_name_usage_id=parent and parent.id, nomenclatural_code="ICZN",
                  accepted_name_usage_id=accepted and accepted.id)
        session.add(t); session.flush()
        return t
    before = set(genera_in_collection(session))
    family = taxon("Rainidae", "family")
    used = taxon("Rainus", "genus", family)
    species = taxon("Rainus primus", "species", used)
    old_genus = taxon("Pluvius", "genus", family)
    synonym = taxon("Pluvius secundus", "species", old_genus, species)
    past = taxon("Olimus", "genus", family)
    taxon("Vacuus", "genus", family)                       # no specimen
    co = CollectionObject(catalog_number="RAIN-1", repository_id=ensure_repo(session, "RAIN"))
    co2 = CollectionObject(catalog_number="RAIN-2", repository_id=ensure_repo(session, "RAIN"))
    session.add_all([co, co2]); session.flush()
    session.add_all([
        TaxonDetermination(collection_object_id=co.id, taxon_id=past.id, is_current=0),
        TaxonDetermination(collection_object_id=co.id, taxon_id=species.id, is_current=1),
        TaxonDetermination(collection_object_id=co2.id, taxon_id=synonym.id, is_current=1)])
    session.flush()
    assert set(genera_in_collection(session)) - before == {"Rainus", "Pluvius"}


def test_the_ring_runs_against_the_usual_time(tmp_path, caplog):
    path = tmp_path / "start_times.json"
    assert boot_screen.usual_start_ms(boot_screen.read_times(path)) == boot_screen.FIRST_START_MS
    for ms in (9000, 3000, 3200, 3100, 2900, 3300):       # keeps the last five
        boot_screen.remember_time(path, ms)
    assert boot_screen.read_times(path) == [3000, 3200, 3100, 2900, 3300]
    assert boot_screen.usual_start_ms(boot_screen.read_times(path)) == 3100
    boot_screen.remember_time(path, boot_screen.SPLASH_TIMEOUT_MS)     # a download, not a start
    boot_screen.remember_time(path, 0)
    assert len(boot_screen.read_times(path)) == 5 and 3000 in boot_screen.read_times(path)
    assert '"usualMs": 3100' in boot_screen.splash_document("dark", (), 3100)
    path.write_text('["x"]')
    assert boot_screen.read_times(path) == [] and caplog.records


def test_the_ring_stands_still_at_the_switch():
    """The ring's place is set before the badge is in the page, or it would blink empty."""
    html = boot_screen.overlay_html()
    assert html.index("setProperty('--tp-boot-p'") < html.index('class="tp-boot-badge"')


def test_the_rain_works_in_a_worker():
    """Its source is sent to a worker, so it may use nothing of the page around it."""
    js = (REPO / "app" / "static" / "boot_rain.js").read_text(encoding="utf-8")
    rain = js[js.index("function tpRain("):]
    assert "window" not in rain and "Math.random" not in rain
    assert rain.count("document") == 2                    # only behind the typeof check
    assert "typeof document === 'undefined'" in rain


def test_every_built_in_genus_can_be_written():
    # A name with a letter that has no outline (here a Cyrillic a) is left out.
    assert boot_screen.rain_names(["K\u0430rabus"]) == list(boot_screen.BUILT_IN_GENERA)
    assert {"0", "1"} <= boot_screen._LETTERS.keys()


def test_the_page_is_held_with_a_file_the_server_has():
    assert "/static/boot_hold.js?" in boot_screen.overlay_html()
    assert "/static/boot_hold.js?" not in boot_screen.splash_document("dark")
    assert (REPO / "app" / "static" / "boot_hold.js").is_file()


def test_the_splash_changes_to_the_small_start_page():
    """The app is then put under the rain, without another change of page."""
    splash = boot_screen.splash_document("dark")
    assert '"startUrl": "http://127.0.0.1:8080/start"' in splash
    start = boot_screen.start_document(["Carabus"])
    assert '"mode": "start"' in start and f'"appPath": "{boot_screen.APP_PATH}"' in start
    # Its styles travel with the screen: the app's page replaces everything else.
    assert start.index('<div id="tp-boot"') < start.index(theme_tokens.CSS)
    main_src = (REPO / "app" / "ui" / "main.py").read_text(encoding="utf-8")
    assert "def index(raining: bool = False)" in main_src and "if not raining:" in main_src


def test_the_app_loads_in_a_background_window():
    """No frames are drawn there, and the start page must not wait for one."""
    playwright = pytest.importorskip("playwright.sync_api")
    with playwright.sync_playwright() as p:
        browser = p.chromium.launch(channel="chromium")
        page = browser.new_page()
        page.add_init_script("Object.defineProperty(document, 'hidden', {get: () => true});"
                             "window.requestAnimationFrame = () => 0;")
        page.route("**/*", lambda r: r.fulfill(content_type="text/html", body=(
            boot_screen.start_document([]) if r.request.url.endswith("/start") else
            "<!doctype html><body><div id=app><div class=nicegui-content>THE APP</div></div>")))
        page.goto("http://start.test/start")
        page.get_by_text("THE APP", exact=True).wait_for(state="attached", timeout=5000)
        browser.close()
