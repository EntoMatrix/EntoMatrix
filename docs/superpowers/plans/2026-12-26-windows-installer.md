# Windows Installer and Releases Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Someone on Windows installs the app from one setup file on the GitHub release page, without conda or a command line.

**Architecture:** One code base for all systems. `uv.lock` holds exact package versions for all of them. A Windows machine at GitHub puts a private Python, the locked packages, Chromium and Pango into one folder and packs it with Inno Setup. The installed app keeps its data in the user's own folder; a copy run from the source keeps `data/` where it is.

**Tech Stack:** uv, Inno Setup, GitHub Actions, GitHub Releases

**Spec:** the decisions below (agreed in conversation, 2026-12-26)

## Changed on 2026-12-27

- macOS gets an installer too (`.dmg`, `packaging/macos/`). One script fills the folder for both systems.
- The user chooses the data folder, at the first start and in Settings (`docs/app_structure.md`, "Where the data
  folder is"). So there is no fixed folder in LOCALAPPDATA, as Task 2 below had it.
- Tasks 1 to 4 are written; how it works is in `docs/releasing.md`. Open: the first green run at GitHub, the
  comparison of a printed sheet, `v0.1.0`, name and licence.

## Global Constraints

- Everything is inside the installer: no download on first start, no use of a Python that is already there.
- Labels are printed with the bundled Chromium only, never with Edge or another installed browser.
- Installing, updating and uninstalling never write to, move or delete a data folder.
- An app run from the source goes on using `data/` beside the code. No existing database is moved.
- Python 3.12. Playwright is pinned exactly, because its version decides the Chromium version.
- Linux: readme instructions only (`uv run run.py`), no script and no package.
- Installed per user, without administrator rights.
- Do not start Task 2 before #190 is merged: both change `app/config.py`.

## Open: needed from the owner

- **Name** (Task 3 uses it in the setup file, the folders and the Start menu). Favoured: EntoMatrix.
- **Licence** for the app (before the first public release).

## Review Focus

- A user name with a space or an umlaut (`C:\Users\Jörg Müller`): start, restart button and labels work (Tasks 2, 3).
- Update while the app is open: setup asks to close it, never leaves a half-replaced app (Task 3).
- Update over an older version: no file of the old version stays behind, and the database is the same (Task 3).
- Uninstall: the data folder stays, and the last page says where it is (Task 3).
- No internet at the first start: the app starts and prints a label sheet (Task 3).

---

### Task 1: Exact package versions

**Files:** Create `pyproject.toml`, `uv.lock` · Modify `readme.md`, `.gitignore` (`.venv/`), `.github/workflows/tests.yml`

**Interfaces:** Produces `uv sync --frozen` (all) and `uv sync --frozen --no-dev` (installer).

- [x] Lock the versions of the environment in use today, then check: `uv lock --check` passes.
- [x] Install into a new environment and run the whole suite there: all pass.
- [ ] Move `tests.yml` from conda to `uv sync --frozen`. Pango: `apt` on Linux, `brew` on macOS, on Windows from conda-forge as now.
- [ ] Get the Windows and macOS jobs green (14 failures and 7 errors on Windows, 2026-12-26). Real faults are fixed in the app; a test is changed only if the test is wrong.
- [ ] Readme: uv for Linux and macOS, with the name of the Pango package per distribution.
- [ ] Remove `environment.yml` only after the owner has switched to uv. Until then, a change in one is made in both.

### Task 2: Data folder of an installed app

**Files:** Create `app/paths.py` · Modify `app/config.py:12`, `app/database.py:5`, `alembic/env.py:24-27`, `app/ui/main.py` (the text "data/config.json"), `app/ui/tw_sync_tab.py` (the text "data/taxonworks_exports/") · Test `tests/test_paths.py`

**Interfaces:** Produces `paths.data_dir() -> Path` (created if missing) and `paths.is_installed() -> bool`. Nothing else works out the data folder.

- [ ] Tests:

```python
def test_source_copy_keeps_data_beside_the_code():
    assert paths.data_dir() == REPO / "data"

def test_installed_app_uses_the_users_folder(installed):      # marker file, LOCALAPPDATA = "Jörg Müller"
    assert paths.data_dir() == installed.local_app_data / APP_NAME / "data"

def test_installed_without_localappdata_is_refused(installed, monkeypatch):
    monkeypatch.delenv("LOCALAPPDATA")
    with pytest.raises(RuntimeError, match="LOCALAPPDATA"):
        paths.data_dir()

def test_migrations_and_app_use_the_same_database(installed): ...  # alembic's URL == database._DEFAULT_DB_URL
```

- [ ] `is_installed()`: the file `installed.txt` stands beside `run.py`. Only the installer build writes it. No fallback from one folder to the other.
- [ ] Settings shows the folder in use (it already opens it); messages name the real path.
- [ ] Whole suite, then commit.

### Task 3: The installer

**Files:** Create `packaging/windows/build.ps1`, `packaging/windows/setup.iss`, `packaging/windows/check.ps1`, `app/static/app.ico` · Modify `run.py`, `app/services/pdf_backend.py` (`ensure_chromium`), `app/ui/main.py` (restart button)

**Interfaces:** Consumes Tasks 1 and 2. Produces `build.ps1 -Version 0.1.0` → `dist/<Name>-0.1.0-Windows-Setup.exe`.

- [ ] `build.ps1` fills one folder: Python from `uv python install 3.12`; packages from `uv export --frozen --no-dev`; Chromium from `playwright install --no-shell chromium` with `PLAYWRIGHT_BROWSERS_PATH` inside the folder; Pango and the DLLs it needs from conda-forge, with their licence texts; `app/`, `alembic/`, `alembic.ini`, `run.py`; `installed.txt`.
- [ ] `run.py`, if installed: set `PLAYWRIGHT_BROWSERS_PATH`, `WEASYPRINT_DLL_DIRECTORIES` and `PATH` (with the Pango folder; WeasyPrint finds the libraries only there) before anything is imported. `ensure_chromium` then downloads nothing; a missing browser is a loud error.
- [ ] Restart button on Windows: `subprocess.Popen` and exit instead of `os.execv`, which splits a path at its spaces there. Test with a path that has one.
- [ ] `setup.iss`: per user into `{localappdata}\Programs\<Name>`, Start menu entry `pythonw.exe run.py --auto-shutdown` with the icon, asks to close a running app, empties the program folder before an update, names the data folder on uninstall.
- [ ] `check.ps1`, run at GitHub: install silently, start without internet, page answers on port 8080, print one label sheet, update over it, database unchanged, uninstall, data folder still there.

### Task 4: Releases

**Files:** Create `.github/workflows/release.yml`, `docs/releasing.md` · Modify `readme.md` (Windows: link to `releases/latest`)

- [ ] On a tag `v*`: tests on the three systems, then `build.ps1`, then `check.ps1`, then a **draft** release with the setup file. Nothing is published without a person pressing Publish.
- [ ] The tag and the version in `pyproject.toml` must agree, or the build stops.
- [ ] Compare a label sheet printed on Windows with the same one on Linux: same line breaks, same sizes.
- [ ] `docs/releasing.md`: raise the version, tag, try the draft, publish; how to update packages.
- [ ] First release `v0.1.0`, marked as a pre-release, tried by one or two people on Windows.
