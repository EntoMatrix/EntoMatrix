"""Convenience launcher: python run.py [--no-browser] [--auto-shutdown]

--no-browser suppresses auto-opening the UI (for headless/debug runs, e.g.
start.sh or a Playwright-driven test on a spare port). Without it the app opens
per config.launch_mode: a normal browser tab, or a chromeless app window.

--auto-shutdown makes the server quit when the last browser window closes (with a
desktop notification). The no-terminal front-door launchers (Collection.vbs / the
generated .desktop entry) pass it so closing the window quits the app like a native
desktop app — no invisible server left running. A plain `python run.py` / start.sh
run omits it, so a developer's reloads and tab-closes never kill the server.
"""
import argparse
import logging
import sys
from pathlib import Path

from app import paths as _paths

_paths.use_bundled()

# An installed app has no console: what would be printed goes to a file. The one of the start before
# is kept: whoever looks for the reason of a start that failed has started the app again by then.
if sys.stdout is None or _paths.is_installed():
    try:
        _paths.user_dir().mkdir(parents=True, exist_ok=True)
        _log_file = _paths.user_dir() / "log.txt"
        try:
            _log_file.replace(_log_file.with_name(_paths.PREVIOUS_LOG))
        except OSError:         # there is none yet, or another start has it open
            pass
        sys.stdout = sys.stderr = open(_log_file, "w", encoding="utf-8", buffering=1)
    except (OSError, _paths.NoDataFolder):
        import os
        sys.stdout = sys.stderr = open(os.devnull, "w")

# Log lines carry '—'/'…'/'→' (see the service modules). A default Windows console
# is cp850/cp1252, which cannot encode them, so every such record would trip a
# "--- Logging error ---" traceback in the StreamHandler. Force UTF-8 so the visible
# launcher (Start-Collection.bat) shows clean logs; a no-op where stdout is UTF-8 or
# absent (pythonw front door).
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    except (AttributeError, ValueError):
        pass

logging.basicConfig(level=logging.INFO)
# httpx logs every request URL at INFO, and TaxonWorks takes its project token as a URL
# parameter: at INFO the token would be written to the log / system journal.
for _name in ("httpx", "httpcore"):
    logging.getLogger(_name).setLevel(logging.WARNING)

_args = argparse.ArgumentParser(description="EntoMatrix launcher")
_args.add_argument("--no-browser", action="store_true",
                   help="do not auto-open the UI in a browser")
_args.add_argument("--auto-shutdown", action="store_true",
                   help="quit the server when the last browser window closes")
_cli = _args.parse_args()

# WeasyPrint is used only as a text-width ruler in labels._fits_one_line (the PDF
# itself is rendered by the Chromium backend). Its stylesheet carries
# `text-rendering: geometricPrecision` for Chromium, which WeasyPrint doesn't know
# and warns about on every measurement — harmless noise, so quiet it to errors.
logging.getLogger("weasyprint").setLevel(logging.ERROR)

# An installer must not replace an app that is running: setup.iss asks for this name.
if sys.platform == "win32":
    import ctypes
    _mutex = ctypes.windll.kernel32.CreateMutexW(None, False, "EntoMatrixIsRunning")
    from app.services import window_icon as _window_icon
    _window_icon.keep_sharp(_paths.APP_NAME, _paths.REPO / "app.ico")       # the installer puts it there

# No data folder: ask for one instead of starting with an empty collection.
try:
    _paths.data_dir()
except _paths.NoDataFolder as _exc:
    from app.services.early_server import app_is_serving as _serving
    if _serving(8080):          # it was gone only after that one had started
        import app.services.launcher as _launcher
        _launcher.open_ui("http://127.0.0.1:8080/")
        raise SystemExit(0)
    logging.getLogger(__name__).warning("Data folder: %s", _exc or "none chosen yet")
    _early = None
    if not _cli.no_browser:     # before NiceGUI is read: after an installation that takes its time
        import app.services.early_server as _early_server
        import app.services.launcher as _launcher
        import app.ui.boot_screen as _boot_screen
        _early = _early_server.start(8080, _boot_screen.START_PATH, _boot_screen.start_document())
        if _early is not None:
            _launcher.open_start_page(_early, _boot_screen.START_URL)
    from app.ui.data_folder_dialog import run_first
    run_first(str(_exc), auto_shutdown=_cli.auto_shutdown, open_window=not _cli.no_browser and _early is None,
              before_serving=lambda: _early and _early_server.stop(_early))
    raise SystemExit(0)

import app.ui.boot_screen as _boot_screen

_APP_URL = _boot_screen.APP_URL

def _already_serving() -> bool:
    from app.services.early_server import app_is_serving
    return app_is_serving(8080)

# Open the window FIRST, before anything slow loads (NiceGUI alone takes ~0.5 s to
# import, the service layer and start-up checks more): the "Entering EntoMatrix"
# splash is a local file, so it shows at once and switches to the app by itself once
# the server answers (app/ui/boot_screen.py). Only light modules are imported here.
# Every launcher-opened window starts on the splash, even when the server is already
# up, so a Chromium app window always carries the same taskbar identity, the one the
# app-menu entry names (desktop_entry.py). If the splash cannot be written, fall back
# to opening the app's address once the server listens (below), loudly. The same where a
# local file might open in a text editor instead of the browser (launcher.opens_local_files).
_splash_opened = False
if not _cli.no_browser:
    import app.services.launcher as _launcher
    from app import config as _early_config

    _launch_cfg = _early_config.get_config()
    try:
        _splash = None
        if _launcher.opens_local_files(_launch_cfg.launch_mode):
            _splash = _boot_screen.write_splash(
                _early_config.splash_path(), _launch_cfg.theme,
                _boot_screen.read_names(_early_config.start_names_path()),
                _boot_screen.usual_start_ms(
                    _boot_screen.read_times(_early_config.start_times_path())))
    except (OSError, ValueError) as _exc:
        logging.getLogger(__name__).warning(
            "Could not write the start-up splash (%s); opening the app once the "
            "server is up instead.", _exc)
    else:
        if _splash is not None:
            _launcher.open_ui(_splash.as_uri(), _launch_cfg.launch_mode)
            _splash_opened = True

# If a server is already running on our port — the launcher was clicked while the
# app is already open, or a previous instance is still up — do NOT try to bind a
# second one (that fails with "address already in use", and Terminal=false hides the
# error, so the launch appears to do nothing). The splash just opened switches to the
# running server at once; exit. Makes launching idempotent. Skipped under
# --no-browser so a debug/headless run still surfaces a bind clash. Checked before
# any DB work, so we never touch the file another instance owns. An instance that is still
# starting (migrations, the first-launch download) has no port yet: wait_for_turn waits for it.
if not _cli.no_browser and not _launcher.wait_for_turn(
        _early_config.start_lock_path(), _already_serving):
    logging.getLogger(__name__).info("Server already running — opened a window.")
    if not _splash_opened:
        _launcher.open_ui(_APP_URL, _launch_cfg.launch_mode)
    raise SystemExit(0)

# This process starts the app. Until it can serve, a tiny server shows the start screen on its
# port, so the splash changes to it at once and the app can be put under the running rain.
# Where no splash file can be opened (Windows, macOS), a browser tab starts on that page.
_early = None
if _splash_opened or (not _cli.no_browser and _launch_cfg.launch_mode == "tab"):
    import app.services.early_server as _early_server
    _early = _early_server.start(8080, _boot_screen.START_PATH, _boot_screen.start_document(
        _boot_screen.read_names(_early_config.start_names_path())))
    if _early is not None and not _splash_opened:
        _launcher.open_start_page(_early, _boot_screen.START_URL, _launch_cfg.launch_mode)
        _splash_opened = True

# Alias NiceGUI's `app`: a later `import app.ui.main` binds the name `app` to our
# own top-level package, which would shadow this and break `app.on_startup` below.
from nicegui import ui, app as ng_app

ng_app.add_static_files('/static', Path(__file__).parent / 'app' / 'static')

# ── Data-safety checks: checkpoint WAL, snapshot, verify integrity ──────────
# Run before the UI serves any page so a damaged file is caught up front and a
# fresh launch snapshot exists. The result is cached in db_safety.LAST_RESULT;
# the page handler reads it to show a blocking banner on integrity failure.
from app.database import get_engine
import app.services.db_safety as db_safety
import app.services.db_bootstrap as db_bootstrap

# Snapshot + integrity-check the pre-migration state first, then bring the schema
# up to head. On a fresh GitHub checkout there is no DB yet (data/ is gitignored),
# so this is what builds the schema; on an existing install it applies only the
# migrations added since last launch. Idempotent when already current.
db_safety.run_startup_safety(get_engine())
db_bootstrap.upgrade_to_head()

# WCVP is a name source like any other, so it lives under data/name_sources/wcvp. Move an
# older data/wcvp there once, before anything reads the index — a rename, never a re-download
# (the archive is ~88 MB, the index ~270 MB).
from app import config as _config

_moved = _config.migrate_legacy_dirs()
if _moved:
    logging.getLogger(__name__).info("Name sources: %s", _moved)

# Self-register a Linux application-menu entry with correct absolute paths (no-op
# off Linux, idempotent, never raises). So the app appears in the menu / launcher
# after the first start, pointing at the no-terminal front door (run.py --auto-shutdown).
import app.services.desktop_entry as _desktop_entry

_desktop_written = _desktop_entry.ensure_desktop_entry()
if _desktop_written:
    logging.getLogger(__name__).info("Desktop entry: wrote %s", _desktop_written)

# The Chromium label-PDF backend needs Playwright's browser binary, which the pip
# package does not ship. Fetch it once on first launch (idempotent no-op after).
import app.services.pdf_backend as _pdf_backend

_pdf_backend.ensure_chromium()

import app.ui.main  # registers the @ui.page('/') route  # noqa: F401

# Fallback when the splash could not be written: open the app's address once the
# server accepts connections. on_startup alone is too early: uvicorn runs the startup
# hooks BEFORE it binds the port (uvicorn/server.py: startup() then create_server()),
# so an already-running browser got "connection refused". Like NiceGUI's own show=
# (nicegui/helpers.py schedule_browser), wait in a thread until the port is open. We
# open windows here (not in the shell launchers) because the tab-vs-app choice lives
# in config.json, which only Python reads — one cross-platform owner. --no-browser
# opts a debug/headless run out. show=False so NiceGUI doesn't also open a second tab.
if not _cli.no_browser and not _splash_opened:
    import threading
    import time

    def _open_when_listening() -> None:
        deadline = time.monotonic() + 60
        while not _already_serving():
            if time.monotonic() > deadline:
                logging.getLogger(__name__).warning(
                    "Server did not start listening on %s within 60 s; "
                    "not opening a browser window.", _APP_URL)
                return
            time.sleep(0.1)
        _launcher.open_ui(_APP_URL, _launch_cfg.launch_mode)

    ng_app.on_startup(lambda: threading.Thread(
        target=_open_when_listening, daemon=True).start())

# Keep a page's form while its window is only silent, and learn when it is really closed.
import app.services.session_resume as _session_resume

_session_resume.install(ng_app)

# Close-to-quit (end-user front door only): when the last window closes, the server
# shuts down with a desktop notification, so nothing lingers invisibly.
if _cli.auto_shutdown:
    import app.services.auto_shutdown as _auto_shutdown

    _auto_shutdown.register(ng_app)

if _early is not None:
    _early_server.stop(_early)      # the port is the app's from here on
ui.run(
    host="127.0.0.1",   # localhost only — not exposed on the network
    title=_paths.APP_NAME,
    port=8080,
    reload=False,
    show=False,
    favicon=Path(__file__).parent / "app" / "static" / "collection_icon_green_rim.png",
)
