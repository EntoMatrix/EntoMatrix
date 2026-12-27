"""Where exports go: the dialog of the system, what is refused, and a file that is whole or not there."""
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

import app.config as config
from app import paths
from app.services import save_dialog
from app.ui import save_to


@pytest.fixture
def system(monkeypatch, tmp_path):
    """A system whose dialog answers as told, and what was asked."""
    monkeypatch.delenv(save_dialog.FOLDER_VARIABLE, raising=False)
    world = {"answer": (0, "", ""), "asked": [], "there": {"zenity"}}

    class Dialog:
        def __init__(self, command, **_):
            world["asked"].append(command)
            self.returncode = world["answer"][0]

        def communicate(self):
            return world["answer"][1:]
    monkeypatch.setattr(save_dialog.subprocess, "Popen", Dialog)
    monkeypatch.setattr(save_dialog, "_BY_HAND", -1)
    monkeypatch.setattr(save_dialog.shutil, "which", lambda name: name if name in world["there"] else None)
    monkeypatch.setattr(save_dialog.sys, "platform", "linux")
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "KDE")
    return world


def test_the_dialogs_of_linux(system, tmp_path):
    chosen = tmp_path / "Käfer 1.xlsx"
    system["answer"] = (0, f"{chosen}\n", "Gtk-WARNING: something")
    assert save_dialog.ask_file("a.xlsx", tmp_path) == chosen
    assert system["asked"][-1][0] == "zenity" and f"--filename={tmp_path}/a.xlsx" in system["asked"][-1]
    system["there"] = {"zenity", "kdialog"}
    assert save_dialog.ask_folder("Folder", tmp_path) == chosen
    assert system["asked"][-1] == ["kdialog", "--title", "Folder", "--getexistingdirectory", str(tmp_path)]
    system["answer"] = (1, "", "")
    assert save_dialog.ask_file("a.xlsx", tmp_path) is None


def test_the_other_systems(system, monkeypatch, tmp_path):
    monkeypatch.setattr(save_dialog.sys, "platform", "win32")
    system["answer"] = (3, "", "")
    assert save_dialog.ask_file("a.xlsx", tmp_path) is None
    compile(system["asked"][-1][4], "tk", "exec")
    monkeypatch.setattr(save_dialog.sys, "platform", "darwin")
    system["answer"] = (1, "", "execution error: User canceled. (-128)")
    assert save_dialog.ask_folder("x", tmp_path) is None
    system["answer"] = (1, "", "execution error: not allowed (-1743)")
    with pytest.raises(save_dialog.NoDialog, match="1743"):
        save_dialog.ask_folder("x", tmp_path)


@pytest.mark.parametrize("answer", [(1, "", "cannot open display: "), (0, "", ""), (0, "not a path", ""), (255, "", "x")])
def test_a_dialog_that_fails_is_not_taken_for_cancel(system, tmp_path, answer):
    system["answer"] = answer
    with pytest.raises(save_dialog.NoDialog):
        save_dialog.ask_file("a.xlsx", tmp_path)


def test_without_any_and_with_one_open(system, tmp_path):
    system["there"] = set()
    with pytest.raises(save_dialog.NoDialog, match="zenity"):
        save_dialog.ask_file("a.xlsx", tmp_path)
    with save_dialog._one, pytest.raises(save_dialog.Busy):
        save_dialog.ask_file("a.xlsx", tmp_path)


def test_one_that_ends_at_once_has_failed(system, monkeypatch, tmp_path):
    """Some give the same answer for "cancelled" and "cannot be shown"."""
    monkeypatch.setattr(save_dialog, "_BY_HAND", 0.3)
    system["answer"] = (1, "", "something new")
    with pytest.raises(save_dialog.NoDialog):
        save_dialog.ask_file("a.xlsx", tmp_path)


def test_one_that_hangs_can_be_closed(monkeypatch, tmp_path):
    monkeypatch.delenv(save_dialog.FOLDER_VARIABLE, raising=False)
    monkeypatch.setattr(save_dialog, "_command", lambda *_: (
        [sys.executable, "-c", "import time; time.sleep(60)"], lambda *_: False))
    with ThreadPoolExecutor() as pool:
        asked = pool.submit(save_dialog.ask_file, "a.xlsx", tmp_path)
        while save_dialog._open is None:
            time.sleep(0.01)
        with pytest.raises(save_dialog.Busy):
            save_dialog.ask_file("a.xlsx", tmp_path)
        save_dialog.close()
        assert asked.result(timeout=10) is None
    assert not save_dialog._one.locked() and not save_dialog._closing


@pytest.fixture
def page(monkeypatch, tmp_path):
    """`save_to` with the user's answers, without a page."""
    data, out = tmp_path / "data", tmp_path / "out"
    data.mkdir(), out.mkdir()
    monkeypatch.setattr(paths, "data_dir", lambda: data)
    monkeypatch.setattr(config, "_CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.setattr(config, "_instance", config.AppConfig())
    world = {"answers": [], "said": [], "asked": [], "data": data, "out": out}

    async def ask(name, title=""):
        world["asked"].append(name or title)
        return world["answers"].pop(0)
    monkeypatch.setattr(save_to, "_ask", ask)
    monkeypatch.setattr(save_to.ui, "notify", lambda text, **_: world["said"].append(text))
    return world


def _run(coroutine):
    import asyncio
    return asyncio.run(coroutine)


def test_the_folder_is_remembered_and_the_ending_kept(page, tmp_path):
    out = page["out"]
    page["answers"] = [out / "Mine"]
    assert _run(save_to.save_file("a.xlsx")) == out / "Mine.xlsx"
    assert save_to.last_folder() == out
    assert json.loads((tmp_path / "config.json").read_text("utf-8"))["export_folder"] == str(out)
    page["answers"] = [out / "v1.2.XLSX"]
    assert _run(save_to.save_file("a.xlsx")) == out / "v1.2.XLSX"
    page["answers"] = [None]
    assert _run(save_to.save_file("a.xlsx")) is None


def test_a_name_the_dialog_did_not_ask_about_replaces_nothing(page):
    out = page["out"]
    (out / "Mine.xlsx").write_bytes(b"old")
    page["answers"] = [out / "Mine", out / "Other.xlsx"]
    assert _run(save_to.save_file("a.xlsx")) == out / "Other.xlsx"
    assert "Mine.xlsx is there already" in page["said"][0] and page["asked"] == ["a.xlsx", "Mine.xlsx"]


def test_not_into_the_data_folder_nor_the_program(page, monkeypatch, tmp_path):
    inside = page["data"] / "exports"
    inside.mkdir()
    (page["out"] / "link").symlink_to(inside) if sys.platform != "win32" else None
    page["answers"] = [page["data"], inside, page["out"]]
    assert _run(save_to.save_folder("Folder")) == page["out"]
    assert len(page["said"]) == 2 and all("own data" in s for s in page["said"])
    if sys.platform != "win32":
        assert save_to.not_there(page["out"] / "link")
    monkeypatch.setattr(paths, "is_installed", lambda: True)
    monkeypatch.setattr(paths, "program", lambda: page["out"])
    assert "update empties" in save_to.not_there(page["out"])


def test_what_fails_leaves_the_old_file(tmp_path, monkeypatch):
    path = tmp_path / "a.csv"
    save_to.write_file(path, b"one")
    save_to.write_file(path, b"two")
    assert path.read_bytes() == b"two"
    real = Path.write_bytes

    def full(self, data):
        real(self, data[:1])
        raise OSError("No space left on device")
    monkeypatch.setattr(Path, "write_bytes", full)
    with pytest.raises(OSError):
        save_to.write_file(path, b"three")
    assert path.read_bytes() == b"two" and list(tmp_path.iterdir()) == [path]
