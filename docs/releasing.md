# Releases: the installers for Windows and macOS

Linux has none: the readme says how to run the app with uv.

## Version numbers

[Semantic versioning](https://semver.org), counted from what the user sees: **0.1.1** only repairs, **0.2.0** adds something,
**1.0.0** is the first one that is called finished. (0.2.1 has new things too; the user chose the number.) Below 1.0.0 a new feature may also change how something works.

## Make a release

1. Write what is new into `CHANGELOG.md`, one plain sentence per change, under the new number; users read it. Raise `version` in `pyproject.toml`, run `uv lock`, commit, push to `main`; the tests must be green.
2. `git tag v0.1.0 && git push origin v0.1.0` (the same number; otherwise the build stops).
3. GitHub builds both installers, tries them out (below) and puts them into a **draft** release. Nobody sees it yet.
4. Try the files, on a computer that never had the app if possible. Print a label sheet and compare it with one
   printed on Linux: the same line breaks, the same sizes.
5. The text of the release is its section of `CHANGELOG.md` and the notes on installing (as in the release before). Press *Publish*. With the tick *pre-release* the app tells nobody about it (below).

A pull request that changes `packaging/`, `uv.lock` or `run.py` builds both too; the files are at the bottom of its run.

## How users learn of a new version

`app/services/updates.py` asks GitHub for the newest *published* release (no draft, no pre-release: whoever is to be told
needs the tick *pre-release* off), once a day at most, or on "Check now" in Overview. The daily check can be switched off
there. It sends nothing about the user or the collection. A failed daily check says nothing. The app links to the
release page; it downloads and installs nothing by itself. Versions before 0.2.0 do not look.

## What is in them

`packaging/build_folder.py` fills one folder on each system: a Python of its own (from uv), the packages exactly as in
`uv.lock`, the Chromium that Playwright brings, Pango from conda-forge with the licence texts, `app/`, `alembic/`,
`run.py`, and `installed.txt` with the version. That file is how the app knows (`app/paths.py`).

- **Windows** (`packaging/windows/setup.iss`, Inno Setup): for one user, no administrator rights. An update removes the
  old program first. It does not go ahead while the app is open: `run.py` holds a named mutex, `setup.iss` asks for it.
- **macOS** (`packaging/macos/build.sh`): an `.app` in a `.dmg`, Apple silicon only. Signed only for itself, so macOS
  refuses the first start until *Open Anyway*. Avoiding that needs a paid Apple developer account; the same goes for
  the warning of Windows and a certificate.
- The installed app downloads nothing at its start and writes nothing into its folder. What it would print is in
  `logs/`, one file per start, kept for 30 days, in the user's settings folder (`paths.user_dir()`).
- The data folder is never inside the program, which an update replaces; the app refuses to use one there.

## What is tried at GitHub

`packaging/check.py` with the installed Python, downloads made to fail: a label sheet, the start, the page, a data folder
with a space, an umlaut and a percent sign. `check.ps1` and `check.sh` add: start without a console, no update while the
app is open (Windows), an update keeps the collection and nothing of the old version, uninstalling keeps the collection.

**Not tried there:** the windows and questions a person sees, notifications, a real printer.

## The name

**EntoMatrix** (user, 2026-12-27): `APP_NAME` in `app/paths.py`, `AppName` in `setup.iss`, `name` in `macos/build.sh`. Not
to be changed after the first release: the settings folder of an installed app has this name. The GitHub repository and
`collection-database.desktop` keep the old one, so that links and pinned entries go on working.

## The licence

MIT, © Jakob Jilg (`LICENSE`). `NOTICE.md` says what it does not cover, first of all the weevil by Marc Hoffmann. Both are
in the installers. **Before publishing:** a new picture, font or file of data from someone else gets its line there.
