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
    # One string, path quoted: the list form breaks on a path with spaces (explorer
    # parses its own command line).
    assert calls.popen == [f'explorer /select,"{f}"']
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


# ── Earlier export files (final review I2) ─────────────────────────────────────────
from app.services.dwc_export import export_keys, previously_exported  # noqa: E402


def _tsv(*rows, header=("catalogNumber", "institutionCode", "collectionCode", "x")):
    return "\n".join(["\t".join(header)] + ["\t".join(r) for r in rows]) + "\n"


def test_export_keys_reads_namespace_and_number():
    assert export_keys(_tsv(("A1", "JJ", "PC", "y"))) == {("JJ", "PC", "A1"): "A1"}
    assert export_keys("") == {}


def test_previously_exported_matches_on_namespace_too(tmp_path):
    (tmp_path / "taxonworks_export_20261023_0905.tsv").write_text(
        _tsv(("A1", "JJ", "PC", "y"), ("A2", "OTHER", "X", "y")), encoding="utf-8")
    found, errors = previously_exported(
        tmp_path, [("JJ", "PC", "A1"), ("JJ", "PC", "A2")])
    assert errors == ()
    assert found == {("JJ", "PC", "A1"): ("taxonworks_export_20261023_0905.tsv",
                                          datetime(2026, 10, 23, 9, 5))}


def test_previously_exported_keeps_the_newest_file(tmp_path):
    for name in ("taxonworks_export_20261001_0800.tsv",
                 "taxonworks_export_20261023_0905_2.tsv"):
        (tmp_path / name).write_text(_tsv(("A1", "JJ", "PC", "y")), encoding="utf-8")
    found, _ = previously_exported(tmp_path, [("JJ", "PC", "A1")])
    assert found[("JJ", "PC", "A1")] == ("taxonworks_export_20261023_0905_2.tsv",
                                         datetime(2026, 10, 23, 9, 5))


def test_previously_exported_reports_unreadable_files(tmp_path):
    (tmp_path / "taxonworks_export_20261023_0905.tsv").write_text(
        "foo\tbar\n1\t2\n", encoding="utf-8")
    (tmp_path / "taxonworks_export_20261023_0906.tsv").write_bytes(b"\xff\xfe\x00bad")
    found, errors = previously_exported(tmp_path, [("JJ", "PC", "A1")])
    assert found == {}
    assert [n for n, _ in errors] == ["taxonworks_export_20261023_0905.tsv",
                                      "taxonworks_export_20261023_0906.tsv"]
    assert "catalogNumber" in errors[0][1]


def test_previously_exported_ignores_other_files(tmp_path):
    (tmp_path / "notes.txt").write_text("x", encoding="utf-8")
    assert previously_exported(tmp_path, [("JJ", "PC", "A1")]) == ({}, ())
