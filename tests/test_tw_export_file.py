"""Writing the TaxonWorks export file and revealing it in the file manager."""
from datetime import datetime
from pathlib import Path

import pytest

from app import config
from app.services import file_manager
from app.services.dwc_export import write_export_file


def test_writes_exact_bytes(tmp_path):
    tsv = "catalogNumber\tx\r\nA1\ty\n"
    p = write_export_file(tsv, folder=tmp_path, now=datetime(2026, 10, 23, 9, 5))
    assert p.name == "taxonworks_export_20261023_0905.tsv"
    assert p.read_bytes() == tsv.encode("utf-8")


def test_same_minute_gets_suffix_never_overwrites(tmp_path):
    now = datetime(2026, 10, 23, 9, 5)
    a = write_export_file("a\n", folder=tmp_path, now=now)
    b = write_export_file("b\n", folder=tmp_path, now=now)
    c = write_export_file("c\n", folder=tmp_path, now=now)
    assert b.name == "taxonworks_export_20261023_0905_2.tsv"
    assert c.name == "taxonworks_export_20261023_0905_3.tsv"
    assert a.read_text() == "a\n"


def test_refuses_empty(tmp_path):
    with pytest.raises(ValueError):
        write_export_file("", folder=tmp_path, now=datetime(2026, 1, 1))
    assert list(tmp_path.iterdir()) == []


def test_export_dir_is_fixed_and_created(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "_DATA_DIR", tmp_path)
    d = config.taxonworks_export_dir()
    assert d == tmp_path / "taxonworks_exports"
    assert d.is_dir()


class _Calls:
    def __init__(self, run_exc=None, popen_exc=None, returncode=0):
        self.run, self.popen = [], []
        self.run_exc, self.popen_exc, self.returncode = run_exc, popen_exc, returncode

    def install(self, monkeypatch):
        def run(argv, **kw):
            self.run.append((argv, kw))
            if self.run_exc:
                raise self.run_exc
            if kw.get("check") and self.returncode:
                import subprocess
                raise subprocess.CalledProcessError(self.returncode, argv)

        def popen(argv, **kw):
            self.popen.append(argv)
            if self.popen_exc:
                raise self.popen_exc

        monkeypatch.setattr(file_manager.subprocess, "run", run)
        monkeypatch.setattr(file_manager.subprocess, "Popen", popen)


def test_reveal_linux_uses_dbus_show_items(monkeypatch, tmp_path):
    monkeypatch.setattr(file_manager.sys, "platform", "linux")
    calls = _Calls()
    calls.install(monkeypatch)
    f = tmp_path / "x.tsv"
    file_manager.reveal(f)
    argv, kw = calls.run[0]
    assert argv[0] == "dbus-send"
    assert "org.freedesktop.FileManager1.ShowItems" in argv
    assert f"array:string:{f.as_uri()}" in argv
    assert kw["timeout"] == 5
    assert calls.popen == []


@pytest.mark.parametrize("kwargs", [
    {"run_exc": FileNotFoundError()},
    {"returncode": 1},
])
def test_reveal_linux_falls_back_to_xdg_open(monkeypatch, tmp_path, kwargs):
    monkeypatch.setattr(file_manager.sys, "platform", "linux")
    calls = _Calls(**kwargs)
    calls.install(monkeypatch)
    f = tmp_path / "x.tsv"
    file_manager.reveal(f)
    assert calls.popen == [["xdg-open", str(tmp_path)]]


def test_reveal_windows_and_mac_argv(monkeypatch, tmp_path):
    f = tmp_path / "x.tsv"
    monkeypatch.setattr(file_manager.sys, "platform", "win32")
    calls = _Calls()
    calls.install(monkeypatch)
    file_manager.reveal(f)
    assert calls.popen == [["explorer", f"/select,{f}"]]
    monkeypatch.setattr(file_manager.sys, "platform", "darwin")
    calls = _Calls()
    calls.install(monkeypatch)
    file_manager.reveal(f)
    assert calls.popen == [["open", "-R", str(f)]]


@pytest.mark.parametrize("platform", ["linux", "win32", "darwin"])
def test_reveal_never_raises(monkeypatch, tmp_path, platform):
    monkeypatch.setattr(file_manager.sys, "platform", platform)
    _Calls(run_exc=OSError("x"), popen_exc=OSError("y")).install(monkeypatch)
    assert file_manager.reveal(tmp_path / "x.tsv") is None
