"""config.json is never emptied or reverted behind the user's back."""
import json

import os

import pytest

import app.config as config

BROKEN = '{"tw_token": "secret", "theme": "dark",}'


@pytest.fixture
def path(tmp_path, monkeypatch):
    p = tmp_path / "config.json"
    monkeypatch.setattr(config, "_CONFIG_PATH", p)
    monkeypatch.setattr(config, "_instance", None)
    monkeypatch.setattr(config, "load_problem", None)
    return p


def test_theme_never_touches_an_unreadable_file(path):
    path.write_text(BROKEN)
    assert config.get_config().tw_token == ""
    assert config.load_problem
    config.save_theme("light")
    assert path.read_text() == BROKEN
    assert config.get_config().theme == "light"


def test_theme_keeps_what_was_changed_on_disk(path):
    path.write_text(json.dumps({"tw_token": "old", "theme": "dark"}))
    config.get_config()
    path.write_text(json.dumps({"tw_token": "by hand", "theme": "dark", "unknown": 1}))
    config.save_theme("light")
    assert json.loads(path.read_text()) == {"tw_token": "by hand", "theme": "light", "unknown": 1}


def test_opening_the_page_creates_no_settings_file(path):
    config.save_theme("auto")
    assert not path.exists()


def test_saving_keeps_a_copy_of_an_unreadable_file(path):
    path.write_text(BROKEN)
    config.save_config(config.get_config())
    assert path.with_name("config.unreadable-1.json").read_text() == BROKEN
    assert config.reload_config().theme == "auto" and config.load_problem is None
    config.save_config(config.get_config())
    assert len(list(path.parent.iterdir())) == 2
"""config.json gone or broken while the app runs: the settings read before stay in use."""
import app.config as config


def test_a_missing_or_broken_file_does_not_reset_the_settings(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    monkeypatch.setattr(config, "_CONFIG_PATH", path)
    monkeypatch.setattr(config, "_instance", None)
    monkeypatch.setattr(config, "load_problem", None)
    path.write_text('{"tw_token": "t"}')
    assert config.reload_config().tw_token == "t"
    path.write_text("{ broken")
    assert config.reload_config().tw_token == "t" and config.load_problem
    path.unlink()
    assert config.reload_config().tw_token == "t"


def test_a_remembered_view_writes_only_itself(tmp_path, monkeypatch):
    import json
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"tw_base": "edited by hand"}), encoding="utf-8")
    monkeypatch.setattr(config, "_CONFIG_PATH", path)
    monkeypatch.setattr(config, "_instance", config.AppConfig(tw_base="as read at the start"))
    config.save_value("checklist_view", "indented")
    assert json.loads(path.read_text("utf-8")) == {"tw_base": "edited by hand", "checklist_view": "indented"}
    path.write_text("{broken", encoding="utf-8")
    assert not config.save_value("checklist_view", "flat")          # said by whoever has to
    assert path.read_text("utf-8") == "{broken" and config.get_config().checklist_view == "flat"


def test_a_full_disk_leaves_the_file_whole(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    path.write_text('{"tw_token": "t"}', encoding="utf-8")
    monkeypatch.setattr(config, "_CONFIG_PATH", path)
    monkeypatch.setattr(config, "_instance", config.AppConfig())

    def full(*_):
        raise OSError("No space left on device")
    monkeypatch.setattr(config.os, "replace", full)
    with pytest.raises(OSError):
        config.save_value("update_check", False)
    assert path.read_text("utf-8") == '{"tw_token": "t"}' and list(tmp_path.iterdir()) == [path]


@pytest.mark.skipif(os.name == "nt", reason="links and modes of POSIX")
def test_a_link_stays_a_link_and_the_token_private(tmp_path, monkeypatch):
    real, link = tmp_path / "synced.json", tmp_path / "config.json"
    real.write_text('{"tw_token": "t"}', encoding="utf-8")
    real.chmod(0o644)
    link.symlink_to(real)
    monkeypatch.setattr(config, "_CONFIG_PATH", link)
    monkeypatch.setattr(config, "_instance", config.AppConfig())
    config.save_value("update_check", False)
    assert link.is_symlink() and '"update_check": false' in real.read_text("utf-8")
    assert real.stat().st_mode & 0o777 == 0o600
    real.write_text('{"tw_token": "t",}', encoding="utf-8")
    config.save_config(config.AppConfig())
    kept = tmp_path / "config.unreadable-1.json"
    assert kept.stat().st_mode & 0o777 == 0o600 and "tw_token" in kept.read_text("utf-8")
