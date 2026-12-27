"""Which folder the data is in, and copying it to another one."""
import os
import json
import shutil
import socket
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import pytest
from alembic.command import upgrade
from alembic.config import Config

from app import paths
from app.services import data_folder as svc

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def database(tmp_path_factory):
    path = tmp_path_factory.mktemp("db") / "collection.db"
    cfg = Config(str(REPO / "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{path}")
    upgrade(cfg, "head")
    return path


@pytest.fixture
def copy_of_the_app(tmp_path, monkeypatch):
    """The folder of the code, without a data folder yet."""
    monkeypatch.setattr(paths, "REPO", tmp_path / "code")
    (tmp_path / "code").mkdir()
    return tmp_path / "code"


@pytest.fixture
def data(tmp_path, database):
    src = tmp_path / "Jörg Müller 100%" / "data"
    (src / "media" / "ab").mkdir(parents=True)
    (src / "media" / "ab" / "abc.jpg").write_bytes(b"picture" * 1000)
    (src / "snapshots").mkdir()
    (src / "start.lock").touch()
    shutil.copy(database, src / "collection.db")
    (src / "config.json").write_text(json.dumps(
        {"media_dir": str(src / "media"), "printed_pdf_dir": str(tmp_path / "elsewhere"), "theme": "dark",
         "wcvp_dir": "../plants"}))
    return src


def test_a_copy_of_the_source_keeps_its_data_beside_the_code(copy_of_the_app):
    assert paths.data_dir() == copy_of_the_app / "data" and paths.data_dir().is_dir()


def test_an_installed_app_asks_and_remembers_for_the_user(copy_of_the_app, tmp_path, monkeypatch, data):
    (copy_of_the_app / "installed.txt").touch()
    home = tmp_path / "Jörg Müller"
    monkeypatch.setattr(paths, "user_dir", lambda: home / "settings")
    with pytest.raises(paths.NoDataFolder):
        paths.data_dir()
    paths.choose(data)
    assert paths.data_dir() == data and not (copy_of_the_app / "data").exists()
    assert [p.name for p in home.rglob("*.txt")] == ["data_folder.txt"]


def test_the_users_folder_on_each_system(monkeypatch, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(sys, "platform", "win32")
    assert paths.user_dir() == tmp_path / paths.APP_NAME
    monkeypatch.delenv("LOCALAPPDATA")
    with pytest.raises(paths.NoDataFolder, match="LOCALAPPDATA"):
        paths.user_dir()
    monkeypatch.setattr(sys, "platform", "darwin")
    assert paths.user_dir().parent.name == "Application Support"


def test_a_folder_that_is_gone_is_never_replaced_by_an_empty_one(copy_of_the_app, data):
    paths.choose(data)
    data.rename(data.with_name("unplugged"))
    with pytest.raises(paths.NoDataFolder, match="is not there"):
        paths.data_dir()
    data.mkdir()                                    # the mount point of a drive that is not mounted
    with pytest.raises(paths.NoDataFolder, match="holds no collection.db"):
        paths.data_dir()
    assert list(data.iterdir()) == []
    with pytest.raises(ValueError):
        paths.choose(data)


def test_what_a_folder_holds(tmp_path, data, database):
    assert svc.look_at(tmp_path / "new" / "er") == svc.Folder(svc.EMPTY, "This folder will be made.")
    (tmp_path / "empty").mkdir()
    (tmp_path / "empty" / ".DS_Store").touch()
    assert svc.look_at(tmp_path / "empty").kind == svc.EMPTY
    assert svc.look_at(data.parent).kind == svc.OTHER
    assert svc.look_at(Path("data")).kind == svc.look_at(data / "config.json").kind == svc.REFUSED
    before = sorted(p.name for p in data.iterdir())
    assert svc.look_at(data) == svc.Folder(svc.COLLECTION, "A collection with 0 collection objects.")
    assert sorted(p.name for p in data.iterdir()) == before         # looking leaves nothing behind
    with sqlite3.connect(data / "collection.db") as db:
        db.execute("UPDATE alembic_version SET version_num = '9999'")
    db.close()
    assert "newer version" in svc.look_at(data).text
    (data / "collection.db").write_bytes(b"no database at all" * 100)
    assert svc.look_at(data).kind == svc.REFUSED


def test_never_inside_the_program(copy_of_the_app, tmp_path, monkeypatch):
    assert svc.look_at(copy_of_the_app / "data").kind == svc.EMPTY          # from the source: as ever
    (copy_of_the_app / "installed.txt").touch()
    assert svc.look_at(copy_of_the_app / "data").kind == svc.REFUSED
    app = tmp_path / "EntoMatrix.app"
    (app / "Contents" / "Resources").mkdir(parents=True)
    (app / "Contents" / "Resources" / "installed.txt").touch()
    monkeypatch.setattr(paths, "REPO", app / "Contents" / "Resources")
    assert svc.look_at(app / "data").kind == svc.REFUSED and svc.look_at(tmp_path / "data").kind == svc.EMPTY


def test_copy_everything_while_the_app_is_open(tmp_path, data):
    app = sqlite3.connect(data / "collection.db")
    app.execute("PRAGMA journal_mode = WAL")
    app.execute("INSERT INTO person (full_name, created_at, updated_at) VALUES ('Jane Doe', 'x', 'x')")
    app.commit()                                    # is in the -wal file only
    dst, parts = tmp_path / "Sammlung" / "data", []
    svc.copy_data(data, dst, parts.append)
    assert parts == sorted(parts) and parts[-1] == 1
    assert (dst / "media" / "ab" / "abc.jpg").read_bytes() == b"picture" * 1000
    assert sorted(p.name for p in dst.iterdir()) == ["collection.db", "config.json", "media"]
    with sqlite3.connect(dst / "collection.db") as new:
        assert new.execute("SELECT count(*) FROM person WHERE full_name = 'Jane Doe'").fetchone() == (1,)
    new.close()
    settings = json.loads((dst / "config.json").read_text())
    assert settings == {"media_dir": "media", "printed_pdf_dir": str(tmp_path / "elsewhere"), "theme": "dark",
                        "wcvp_dir": str(data.parent / "plants")}
    assert json.loads((data / "config.json").read_text())["media_dir"] == str(data / "media")   # untouched
    app.close()


def test_a_picture_removed_during_the_copy_does_not_stop_it(tmp_path, data):
    for i in range(5):
        (data / "media" / f"{i}.jpg").write_bytes(b"x" * 100)
    svc.copy_data(data, tmp_path / "new", lambda part: (data / "media" / "4.jpg").unlink(missing_ok=True))
    assert (tmp_path / "new" / "collection.db").exists() and (tmp_path / "new" / "media" / "3.jpg").exists()


def test_a_drive_that_is_not_there(monkeypatch):
    monkeypatch.setattr(Path, "exists", lambda self: False)
    assert svc.look_at(Path("/Volumes/x").absolute()).kind == svc.REFUSED


def test_a_failed_copy_leaves_nothing(tmp_path, data, monkeypatch):
    (data / "collection.db").write_bytes(b"broken" * 1000)
    with pytest.raises(Exception):
        svc.copy_data(data, tmp_path / "Sammlung" / "data")
    assert not (tmp_path / "Sammlung").exists() and (data / "media" / "ab" / "abc.jpg").exists()


def test_copies_that_are_refused(tmp_path, data, monkeypatch):
    for target, why in ((data, "inside"), (data / "in", "inside"), (tmp_path, "other files")):
        with pytest.raises(ValueError, match=why):
            svc.copy_data(data, target)
    monkeypatch.setattr(svc.shutil, "disk_usage", lambda p: type("U", (), {"free": 10})())
    with pytest.raises(ValueError, match="not enough space"):
        svc.copy_data(data, tmp_path / "new")
    assert not (tmp_path / "new").exists()


def test_the_app_and_its_migrations_open_the_same_database(tmp_path, data):
    """In a copy of the code that is pointed at a folder with an umlaut, a space and a percent sign."""
    code = tmp_path / "code"
    code.mkdir()
    for name in ("app", "alembic"):
        shutil.copytree(REPO / name, code / name, ignore=shutil.ignore_patterns("__pycache__", "static"))
    shutil.copy(REPO / "alembic.ini", code)
    (code / "data_folder.txt").write_text(f"{data}\n", encoding="utf-8")
    (data / "collection.db").write_bytes(b"")
    subprocess.run([sys.executable, "-c", """
from app import config, database
from app.services import db_bootstrap
db_bootstrap.upgrade_to_head()
from sqlalchemy import text
with database.get_engine().connect() as c:
    assert c.execute(text('SELECT count(*) FROM collection_object')).scalar() == 0
print(config._CONFIG_PATH)
"""], cwd=code, check=True, capture_output=True)
    assert not (code / "data").exists() and (data / "collection.db").stat().st_size > 0


_SERVER = """
import sys
from pathlib import Path
from app import paths
tmp = Path(sys.argv[2])
early = None
if len(sys.argv) > 4:
    import time
    from app.services import early_server
    from app.ui import boot_screen
    early = early_server.start(int(sys.argv[1]), boot_screen.START_PATH, boot_screen.start_document())
    early_server.expect(early)
paths.pointer_path = lambda: tmp / 'data_folder.txt'
paths.suggested = lambda: tmp / 'My collection'
from app.ui import data_folder_dialog as d, theme_tokens
from nicegui import ui
d.restart = lambda: (tmp / 'restarted').touch()
if len(sys.argv) > 3 and sys.argv[3]:
    @ui.page('/settings')
    def page(dirty: int = 0):
        ui.add_head_html(f'<style>{theme_tokens.CSS}</style>')
        async def unsaved(): return dirty
        ui.button('Change', on_click=lambda: d.open_data_folder_dialog(Path(sys.argv[3]), unsaved=unsaved))
d.run_first('', auto_shutdown=False, port=int(sys.argv[1]), open_window=False,
            before_serving=lambda: early and (time.sleep(2), early_server.stop(early)))
"""


@pytest.fixture
def open_page(tmp_path):
    sync = pytest.importorskip("playwright.sync_api")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    running = []

    def go(path="", *args):
        log = (tmp_path / "server.log").open("w")
        running.append(subprocess.Popen([sys.executable, "-c", _SERVER, str(port), str(tmp_path), *args],
                                        cwd=REPO, stdout=log, stderr=subprocess.STDOUT))
        for _ in range(300):
            with socket.socket() as s:
                if s.connect_ex(("127.0.0.1", port)) == 0:
                    break
            assert running[0].poll() is None, (tmp_path / "server.log").read_text()
            time.sleep(0.1)
        page.goto(f"http://127.0.0.1:{port}/{path}")
        return page
    go.running = running
    try:
        with sync.sync_playwright() as p:
            browser = p.chromium.launch(channel="chromium")
            page = browser.new_page(viewport={"width": 1100, "height": 900})
            yield go
            browser.close()
    finally:
        for proc in running:
            proc.terminate()
            proc.wait(timeout=10)


def _wait_for(path: Path) -> None:
    deadline = time.monotonic() + 15
    while not path.exists():
        assert time.monotonic() < deadline, f"{path.name} did not come"
        time.sleep(0.1)


def test_first_start_shows_something_before_the_app_can(tmp_path, open_page):
    """The browser is there at once with the start screen (run.py), the question comes under it.
    After an installation this took so long that nothing seemed to happen (user, 0.1.0)."""
    from playwright.sync_api import expect
    page = open_page("start", "", "early")
    expect(page.locator("#tp-boot")).to_be_visible()
    expect(page.get_by_role("button", name="Start a new collection here")).to_be_enabled(timeout=20000)
    expect(page.locator("#tp-boot")).to_have_count(0, timeout=20000)
    page.screenshot(path=str(tmp_path / "question.png"))
    page.get_by_role("button", name="Start a new collection here").click()
    _wait_for(tmp_path / "restarted")
    expect(page.get_by_text("EntoMatrix is starting …")).to_be_visible()


def test_a_browser_that_came_late_gets_the_question_too(open_page):
    from playwright.sync_api import expect
    page = open_page("start")                                   # the small server of run.py is gone
    expect(page.get_by_role("button", name="Start a new collection here")).to_be_enabled(timeout=20000)


def test_first_start(tmp_path, open_page):
    from playwright.sync_api import expect
    page = open_page()
    expect(page.get_by_text("Where should your collection be kept?")).to_be_visible()
    expect(page.get_by_text("This folder will be made.")).to_be_visible()
    page.get_by_role("button", name="App window").click()
    page.get_by_role("button", name="Start a new collection here").click()
    _wait_for(tmp_path / "restarted")
    assert json.loads((tmp_path / "My collection" / "config.json").read_text()) == {"launch_mode": "app"}
    expect(page.get_by_text("it opens in a window of its own")).to_be_visible()
    assert (tmp_path / "data_folder.txt").read_text(encoding="utf-8").strip() == str(tmp_path / "My collection")
    assert (tmp_path / "My collection" / "collection.db").stat().st_size == 0
    expect(page.get_by_text("EntoMatrix is starting …")).to_be_visible()
    open_page.running[0].kill()                                      # the app goes away, as at the real restart
    page.wait_for_function("document.getElementById('popup').ariaHidden === 'false'")
    page.wait_for_timeout(3000)                                      # NiceGUI's notice comes after two seconds
    expect(page.locator("#popup")).to_be_hidden()


def test_hidden_folders_are_not_offered(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from app.ui import data_folder_dialog as d
    for name in ("Berry", "AppData", ".cache"):
        (tmp_path / name).mkdir()
    assert [p.name for p in d._folders(tmp_path)] == ["AppData", "Berry"]
    # One drive that does not answer must not empty the list, nor stop the page.
    real = d.os.stat
    def stat(path, *args, **kwargs):
        if str(path).endswith("AppData"):
            raise TimeoutError(110, "Connection timed out")
        return real(path, *args, **kwargs)
    if sys.platform != "win32":                # there isdir asks Windows itself, not os.stat
        with monkeypatch.context() as m:
            m.setattr(d.os, "stat", stat)
            assert [p.name for p in d._folders(tmp_path)] == ["Berry"]
    # Windows: AppData is hidden; Berry has an icon of its own, so "system", and Explorer shows it.
    monkeypatch.setattr(d.os, "lstat", lambda p: SimpleNamespace(st_file_attributes=0x12 if p.name == "AppData" else 0x14))
    assert [p.name for p in d._folders(tmp_path)] == ["Berry"]
    monkeypatch.setattr(d.os, "lstat", lambda p: SimpleNamespace(st_flags=0x8000))                 # macOS
    assert d._is_hidden(Path("/Users/ann/Library")) and not d._is_hidden(Path("/Volumes"))


def test_a_failed_copy_says_so_and_the_window_can_be_used(tmp_path, data, open_page):
    from playwright.sync_api import expect
    page = open_page("settings", str(data))
    (data / "collection.db").write_bytes(b"broken" * 1000)
    page.get_by_role("button", name="Change").click()
    window = page.get_by_role("dialog")
    window.get_by_label("Folder").fill(str(tmp_path / "Sammlung"))
    window.get_by_role("button", name="Copy my data here").click()
    expect(window.get_by_text("Nothing was changed.")).to_be_visible()
    window.get_by_role("button", name="Cancel").click()
    expect(window).to_have_count(0)
    assert not (tmp_path / "Sammlung").exists() and not (tmp_path / "restarted").exists()


def test_change_in_settings(tmp_path, data, open_page):
    from playwright.sync_api import expect
    page = open_page("settings?dirty=1", str(data))
    page.get_by_role("button", name="Change").click()
    expect(page.get_by_text("Save or clear what you have entered first")).to_be_visible()
    page.goto(page.url.split("?")[0])
    page.get_by_role("button", name="Change").click()
    window = page.get_by_role("dialog")
    expect(window.get_by_text("This folder holds other files")).to_be_visible()
    expect(window.get_by_role("button", name="Copy my data here")).to_be_disabled()
    window.get_by_text("data", exact=True).click()                  # a click into the folder in use
    expect(window.get_by_text("A collection with 0 collection objects.")).to_be_visible()
    expect(window.get_by_role("button", name="Use this collection")).to_be_disabled()
    window.get_by_label("Folder").fill(str(tmp_path / "Sammlung" / "data"))
    expect(window.get_by_text("stays as it is")).to_be_visible()
    window.get_by_role("button", name="Copy my data here").click()
    _wait_for(tmp_path / "restarted")
    assert (tmp_path / "data_folder.txt").read_text(encoding="utf-8").strip() == str(tmp_path / "Sammlung" / "data")
    assert (tmp_path / "Sammlung" / "data" / "media" / "ab" / "abc.jpg").exists() and (data / "collection.db").exists()


@pytest.mark.parametrize("system, chosen, card", [("dark", None, "rgb(38, 38, 38)"), ("light", "dark", "rgb(38, 38, 38)"),
                                                  ("dark", "light", "rgb(255, 255, 255)")])
def test_first_page_has_one_theme(open_page, system, chosen, card):
    page = open_page()
    page.emulate_media(color_scheme=system)
    if chosen:
        page.evaluate("c => localStorage.setItem('tp-theme', c)", chosen)
    page.reload()
    page.locator(".q-card").wait_for()
    page.wait_for_function("""([card, dark]) => getComputedStyle(document.querySelector('.q-card')).backgroundColor === card
        && document.body.classList.contains('body--dark') === dark""", arg=[card, card == "rgb(38, 38, 38)"])
    if not chosen:                      # the system changes while the page is open
        page.emulate_media(color_scheme="light")
        page.wait_for_function("""!document.body.classList.contains('body--dark')
            && !document.documentElement.classList.contains('dark')""")


def test_every_start_has_a_log_of_its_own(tmp_path):
    (tmp_path / "log.txt").write_text("from 0.1.0")
    hung = paths.new_log(tmp_path)
    assert not (tmp_path / "log.txt").exists()
    hung.write_text("the reason")
    for i in range(20):                                # clicked again and again
        (hung.parent / f"2026-01-01 1200{i:02} 7.txt").write_text("")
    old = hung.parent / "2025-01-01 120000 7.txt"
    old.write_text("")
    os.utime(old, (time.time() - 31 * 86400,) * 2)
    paths.new_log(tmp_path)
    assert hung.read_text() == "the reason" and not old.exists() and len(list(hung.parent.iterdir())) == 21


def test_the_log_holds_no_token(tmp_path):
    import logging
    log = paths.open_log(tmp_path / "x.txt")
    handler = logging.StreamHandler(log)
    try:
        raise ValueError("503 for url 'https://x.org/api/v1/otus?id=1&project_token=SeCrEt&per=5' — é")
    except ValueError:
        handler.emit(logging.LogRecord("a", logging.ERROR, "", 0, "failed", (), sys.exc_info()))
    print("""Token token=abc123 {'project_token': 'abc123'} "tw_token": "abc123" AppConfig(tw_token='abc123')
        ('project_token', 'abc123') {\\"tw_token\\": \\"abc123\\"} project_token%3Dabc123%26per""", file=log)
    print("x?project_token=abc%2Bdef%2Fghi%3D&per=5", file=log)
    text = (tmp_path / "x.txt").read_text(encoding="utf-8")            # there at once, not only at the end
    assert "SeCrEt" not in text and "abc123" not in text and "ghi" not in text
    assert "project_token=…&per=5' — é" in text
