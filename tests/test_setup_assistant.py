"""The setup assistant at the start of an empty collection: name, collection, TaxonWorks."""
import json
import socket
import subprocess
import sys
import time

import pytest
from alembic.command import upgrade
from alembic.config import Config
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models import Repository
from app.services import first_setup, person_defaults, repositories


def test_needed_until_there_is_a_default_collection(session):
    assert first_setup.needed(session)
    first_setup.save(session, person=" Ann Example ", collection="Ann Example collection", code=" AEC ")
    assert not first_setup.needed(session)
    assert repositories.get_default(session).collection_code == "AEC"
    assert person_defaults.get_defaults(session) == ("Ann Example",) * 3


def test_a_second_window_cannot_set_it_up_differently(session):
    first_setup.save(session, person="Ann Example", collection="Ann Example collection", code="AEC")
    with pytest.raises(ValueError, match="another window"):
        first_setup.save(session, person="Ann Example", collection="Another", code="XYZ")
    assert session.query(Repository).count() == 1


def test_a_collection_entered_before_is_taken_over(session):
    repositories.create_repository(session, collection_full_name="Ann Example collection", collection_code="AEC")
    first_setup.save(session, person="Ann Example", collection="Ann Example collection", code="AEC")
    assert session.query(Repository).one().is_default


@pytest.mark.parametrize("empty", ["person", "collection", "code"])
def test_nothing_may_be_left_out(session, empty):
    with pytest.raises(ValueError):
        first_setup.save(session, **{"person": "A", "collection": "B", "code": "C"} | {empty: " "})


_SERVER = """
import sys
from pathlib import Path
from nicegui import ui
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
import app.config as config
config._CONFIG_PATH = Path(sys.argv[3])
from app.ui import dialog_keys, form_section, ready_button, setup_assistant as a, step_keys, theme_tokens
async def check(base, token):
    if token != 'good':
        raise a.tw_svc.TaxonWorksUnreachable('The token was refused.')
a.tw_svc.check_connection = check
engine = create_engine(sys.argv[2])
@event.listens_for(engine, 'commit')
def full(_):
    if Path(sys.argv[3]).with_name('full').exists():
        raise OSError('disk full')
sf = sessionmaker(engine)
@ui.page('/')
def page():
    ui.add_head_html(f'<style>{theme_tokens.CSS}</style>' + dialog_keys.HEAD_HTML + step_keys.HEAD_HTML)
    async def greet():
        due = a.is_due(sf)
        ui.label(f"finished {await a.open_setup_assistant(sf)}" if due else "not due")
    ui.timer(0.1, greet, once=True)
ui.run(host='127.0.0.1', port=int(sys.argv[1]), reload=False, show=False)
"""


@pytest.fixture
def opened(tmp_path):
    sync = pytest.importorskip("playwright.sync_api")
    url = f"sqlite:///{tmp_path / 'test.db'}"
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", url)
    upgrade(cfg, "head")
    engine = create_engine(url)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    log = (tmp_path / "server.log").open("w")
    proc = subprocess.Popen([sys.executable, "-c", _SERVER, str(port), url, str(tmp_path / "config.json")],
                            stdout=log, stderr=subprocess.STDOUT)
    try:
        for _ in range(300):
            with socket.socket() as s:
                if s.connect_ex(("127.0.0.1", port)) == 0:
                    break
            assert proc.poll() is None, (tmp_path / "server.log").read_text()
            time.sleep(0.1)
        with sync.sync_playwright() as p:
            browser = p.chromium.launch(channel="chromium")
            page = browser.new_page()
            page.goto(f"http://127.0.0.1:{port}/")
            yield page, sessionmaker(engine), tmp_path / "config.json"
            browser.close()
    finally:
        proc.terminate()
        proc.wait(timeout=10)
        engine.dispose()


def _two_steps(page) -> None:
    from playwright.sync_api import expect
    expect(page.get_by_label("Your name")).to_be_focused()
    page.wait_for_timeout(700)                                      # dialog_keys: not at once
    page.keyboard.press("Enter")                                    # nothing entered yet
    expect(page.get_by_role("alert")).to_have_text("Please enter your name.")
    page.get_by_label("Your name").fill("Ann Example")
    page.get_by_role("button", name="Next").click()
    page.get_by_label("Name of your collection").fill("Ann Example collection")
    page.get_by_label("Abbreviation").fill("AEC")
    expect(page.get_by_text("AEC-00001")).to_be_visible()
    page.get_by_role("button", name="Next").click()


def test_without_taxonworks(opened):
    from playwright.sync_api import expect
    page, sf, config = opened
    _two_steps(page)
    expect(page.get_by_label("Project token")).to_be_hidden()
    page.get_by_role("button", name="Finish").click()
    expect(page.get_by_text("finished True")).to_be_visible()
    assert json.loads(config.read_text())["tw_on"] is False
    with sf() as s:
        assert repositories.get_default(s).collection_full_name == "Ann Example collection"
    page.reload()
    expect(page.get_by_text("not due")).to_be_visible()


def test_with_taxonworks_nothing_is_stored_before_the_connection_works(opened):
    from playwright.sync_api import expect
    page, sf, config = opened
    _two_steps(page)
    page.get_by_text("Connect to my TaxonWorks project").click()
    page.get_by_role("button", name="Finish").click()
    expect(page.get_by_role("alert")).to_contain_text("Please enter the token")
    page.get_by_label("Project token").fill("bad")
    page.get_by_role("button", name="Finish").click()
    expect(page.get_by_role("alert")).to_have_text("The token was refused.")
    expect(page.get_by_role("button", name="Save without a connection")).to_be_visible()
    with sf() as s:
        assert first_setup.needed(s) and not config.exists()
    page.get_by_label("Project token").fill("good")
    expect(page.get_by_role("button", name="Save without a connection")).to_be_hidden()
    page.get_by_role("button", name="Finish").click()
    expect(page.get_by_text("finished True")).to_be_visible()
    stored = json.loads(config.read_text())
    assert (stored["tw_on"], stored["tw_token"]) == (True, "good")


def test_settings_that_cannot_be_written_leave_nothing_set_up(opened):
    from playwright.sync_api import expect
    page, sf, config = opened
    _two_steps(page)
    config.mkdir()
    page.get_by_role("button", name="Finish").click()
    expect(page.get_by_role("alert")).to_contain_text("Not saved")
    with sf() as s:
        assert first_setup.needed(s)
    config.rmdir()
    page.get_by_role("button", name="Finish").click()
    expect(page.get_by_text("finished True")).to_be_visible()


def test_refused_because_of_another_window_the_settings_file_stays(opened):
    from playwright.sync_api import expect
    page, sf, config = opened
    _two_steps(page)
    with sf() as s, s.begin():
        first_setup.save(s, person="Ann Example", collection="Another", code="XYZ")
    page.get_by_role("button", name="Finish").click()
    expect(page.get_by_role("alert")).to_contain_text("another window")
    assert not config.exists()


def test_refused_by_the_database_at_the_end_the_settings_are_as_before(opened):
    from playwright.sync_api import expect
    page, sf, config = opened
    _two_steps(page)
    config.with_name("full").touch()
    page.get_by_role("button", name="Finish").click()
    expect(page.get_by_role("alert")).to_contain_text("disk full")
    assert json.loads(config.read_text())["tw_on"] is True
    with sf() as s:
        assert first_setup.needed(s)


def test_a_name_too_long_for_the_label_is_said(opened):
    from playwright.sync_api import expect
    page, *_ = opened
    page.get_by_label("Your name").fill("Ann Example")
    page.get_by_role("button", name="Next").click()
    page.get_by_label("Name of your collection").fill("Private collection of Ann Example, " * 5)
    page.get_by_label("Abbreviation").fill("AEC")
    page.get_by_role("button", name="Next").click()
    expect(page.get_by_text("Too long for identifier labels")).to_be_visible()
    page.get_by_role("button", name="Cancel").click()
    expect(page.get_by_label("Abbreviation")).to_be_visible()


def test_later_asks_again_only_after_a_new_start(opened):
    from playwright.sync_api import expect
    page, sf, _ = opened
    page.get_by_role("button", name="Later").click()
    expect(page.get_by_text("finished False")).to_be_visible()
    page.reload()
    expect(page.get_by_text("not due")).to_be_visible()
    with sf() as s:
        assert first_setup.needed(s)


def test_a_settings_file_that_cannot_be_written_stays_as_it_was(tmp_path, monkeypatch):
    from pathlib import Path

    import app.config as config
    path = tmp_path / "config.json"
    path.write_text('{"tw_token": "kept"}')
    monkeypatch.setattr(config, "_CONFIG_PATH", path)
    monkeypatch.setattr(config, "_instance", None)
    cfg = config.reload_config()

    def full(self, *args, **kwargs):
        self.touch()
        raise OSError("disk full")
    monkeypatch.setattr(Path, "write_text", full)
    with pytest.raises(OSError):
        config.save_config(cfg)
    assert path.read_text() == '{"tw_token": "kept"}' and [p.name for p in tmp_path.iterdir()] == ["config.json"]
