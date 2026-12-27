"""Application configuration — persisted to config.json in the data folder (app/paths.py).

Load once at startup via get_config().  Mutate and persist via save_config().
"""
from __future__ import annotations

import json
import os
import logging
from dataclasses import asdict, dataclass, field
from pathlib import Path

from app.paths import data_dir

_DATA_DIR = data_dir()
_CONFIG_PATH = _DATA_DIR / "config.json"


@dataclass
class AppConfig:
    # TaxonWorks connection. All three are stored EXACTLY as typed, empty included:
    # a blank field means "not configured", never "keep the previous value" — a settings
    # field the user cannot clear silently re-saves a stale server, which is how a token
    # for one server ended up pointed at another (see taxonworks.TaxonWorksUnreachable).
    tw_base: str = "https://sfg.taxonworks.org/api/v1"
    tw_token: str = ""
    # The switch in Settings (#182). Off: no request to TaxonWorks and no mention of it in the
    # app; the connection above, stored links and OTU ids stay as they are. Read it through
    # taxonworks_enabled only.
    tw_on: bool = True
    taxonpages_base: str = "https://catalog.curculionoidea.org"

    # Host of the TaxonWorks instance that `taxon.taxonworksOtuID` values belong to (e.g.
    # "sfg.taxonworks.org"). OTU ids are per-instance: the same integer denotes a different
    # entity on another server, so an id is only meaningful while this matches tw_base's host.
    # Empty = unknown provenance, which is treated as untrusted (#149, app/services/tw_sync.py).
    tw_otu_instance: str = ""
    # The TaxonWorks tab's optional taxon scope, remembered across restarts (#149).
    # This is a reference to a DB row in a flat file, which CLAUDE.md otherwise forbids
    # for *defaults* (person_defaults) — the reason there is referential integrity: a
    # deleted or merged person would be silently recreated on the next save. Nothing is
    # ever created from this one; it only narrows a query. The one real hazard is a
    # dangling id after the taxon is deleted or merged away, which would silently scope
    # the export to nothing — so the tab resolves it at build time and clears it, loudly,
    # when it no longer names a taxon. A DB table for one nullable integer of UI state
    # would be person_defaults-level ceremony for something nothing depends on.
    tw_scope_taxon_id: int | None = None

    @property
    def taxonworks_enabled(self) -> bool:
        """True when TaxonWorks is switched on and a connection is set — the one gate for
        every request to it and every mention of it.

        A token is the credential that makes TW reachable at all, so the sync tab (#149)
        is only built when one is present. A property, not a stored field, so it can never
        drift out of sync with the token itself (dataclasses.asdict ignores properties, so
        it is not persisted).
        """
        return bool(self.tw_on and self.tw_token.strip() and self.tw_base.strip())

    # NOTE: the collection identity (collectionCode / institutionCode) is NOT stored here.
    # It is a property of the repositories vocab — the repository flagged is_default
    # (migration 0050, #83) is the user's own collection, and both the catalog-number
    # prefix and a new specimen's repository_id derive from it. A configurable default that
    # references a DB entity belongs in the DB, never as a flat string here (same rule as
    # person defaults; see CLAUDE.md "Why person defaults live in the DB").

    # The checklist as it was left: "flat" | "indented", and down to which rank it is open
    # (taxonomy.SHOW_DOWN_TO).
    checklist_view: str = "flat"
    checklist_rank: str = "species"

    # The view Explore was left in: "taxa" | "specimens" | "events" | "map" | "dashboard".
    explore_view: str = "taxa"
    # "on": Explore shows field observations among the specimens.
    explore_observations: str = "off"

    # Nomenclatural codes shown in the biological-association object search by default.
    # DwC values: "ICN" (plants/fungi), "ICZN" (animals).
    bio_assoc_default_codes: list[str] = field(default_factory=lambda: ["ICN"])
    # Default tile layer shown when the map picker opens.
    # Values: "street" | "satellite" | "satellite_labels"
    map_default_layer: str = "street"

    # Folder where every printed label-queue PDF is archived (for reprint/audit).
    # Relative paths resolve against the project data/ dir; "" → data/printed_labels.
    printed_pdf_dir: str = ""

    # Digitize-tab layout. "normal" → wide multi-card page (Specimen | Identifications
    # paired, Event + Bio full-width below). "single_card" → guided stepper showing one
    # card at a time, advancing card-to-card with the real Save on the last step.
    digitize_layout: str = "single_card"

    # How the launcher opens the UI on startup. "tab" → the OS default browser, a
    # normal tab (works everywhere). "app" → a Chromium-class browser (Edge/Chrome/
    # Chromium) in --app window mode: a chromeless, app-like window that is STILL a
    # real browser, so the beforeunload unsaved-changes guard, inline PDF viewing,
    # and /media tabs all keep working — unlike a pywebview native window, which is
    # deliberately NOT used (see CLAUDE.md §3 "The browser is the UI"). Falls back to
    # a normal tab when no Chromium-class browser is found. Applied at launch only
    # (the window already exists once the app is running), so it takes effect on the
    # next start, not live like digitize_layout.
    launch_mode: str = "tab"

    # The tab the app opens on (app/ui/main_tabs.py).
    start_tab: str = "overview"

    # Look for a newer version at GitHub once a day (app/services/updates.py); the switch is in Overview.
    update_check: bool = True

    # How pictures and files are named when they leave the app (media_export.Naming), as chosen last.
    media_named_after: str = "number"
    media_between: str = "_"
    media_without_number: str = "taxon"

    # Light/dark theme: "auto" (follow the system), "dark" or "light". The browser keeps
    # the live choice (localStorage 'tp-theme', so the page paints in the right theme
    # before it connects); the app copies it here on every load and toggle, because the
    # start-up splash is a local file that cannot read browser storage and is written
    # with this value (app/ui/boot_screen.py).
    theme: str = "auto"

    # Managed media store: every attached file is copied here, content-addressed by
    # SHA-256. Relative paths resolve against the project data/ dir; "" → data/media.
    media_dir: str = ""

    # Tier-2 one-click default for a media file's licence (the push_pin in the media
    # metadata editor inserts this). "" → no default. The rightsHolder default is a
    # person and lives in the DB (person_defaults.default_rights_holder_id), not here.
    default_license: str = ""

    # ── Privacy gate on the TaxonWorks / DwC export (#149) ───────────────────────
    # Concerns the collecting event's `recordedBy` ONLY. `identifiedBy` is never withheld
    # or blanked: a determiner's name is a scientific attribution, not personal data the
    # collection is asked to protect ("A person's name in identifiedBy is never
    # problematic", #149).
    #
    # A withheld name is written as NO VALUE — never a placeholder string. A placeholder
    # is a claim about the record ("collector obscured") that a downstream aggregator
    # cannot distinguish from a real collector name; an empty field is simply absent.
    # This supersedes the former `confidential_person_label`, which is why that setting
    # is gone (it was only ever read by an export that did not exist yet).

    # A `confidential` recordedBy is NEVER exported — the record is withheld entirely,
    # unconditionally, with no setting to loosen it. That is the whole point of the flag:
    # it is set on the rare person who must not be published, so it is not a preference.
    #
    # The ONE setting below governs only the undecided middle — a person who is neither
    # confidential nor `consent_approved` (nobody has asked them yet):
    #   "name_removed"   → export the record with that person's name removed (default —
    #                      #149 Step 3.2 states redaction as the primary behaviour)
    #   "consented_only" → export only data where the recordedBy person has consented
    tw_export_nonconsent: str = "name_removed"

    # Printed-label borders, per label type. "black" → a thin solid cut-guide line
    # around each label; "none" → no border. Independent per type so the user can,
    # e.g., border identifier labels but not data labels. See labels._border_decl.
    label_border_data: str = "black"
    label_border_determination: str = "black"
    label_border_identifier: str = "black"

    # Sheet paper size for the grouped label print sheet. "A4" (210×297 mm, the
    # world default) or "Letter" (216×279 mm, US/Canada/Mexico). The label geometry
    # (18 mm cells, 10 per row) is unchanged — only the page @size differs, so labels
    # tile onto whichever sheet the user's printer holds. See labels.PAPER_SIZES.
    paper_format: str = "A4"

    # Where plant names come from when neither the database nor TaxonWorks knows them (#183):
    # "wcvp" → the offline index below; "col" → the Catalogue of Life, online.
    plant_source: str = "wcvp"

    # Folder holding the offline plant-name backbone: Kew's downloaded Darwin Core Archive,
    # the SQLite index built from it, and a README recording where both came from. Relative
    # paths resolve against data/; "" → data/wcvp. Neither file is the specimen DB — the index
    # is a read-only lookup table, rebuilt from the archive, never edited.
    wcvp_dir: str = ""

    # User-added offline name datasets (EXPERIMENTAL, see services/name_source.py). Each entry
    # is {"slug", "label", "code", "archive", "experimental"} — the archive filename inside
    # data/name_sources/<slug>/, beside the index built from it. Registered here rather than in
    # the DB because these are FILES and settings, not DB entities: nothing references them by
    # FK, so the person-defaults rule ("a default that references a DB entity belongs in the
    # DB") does not apply. Searched AFTER local / TaxonWorks / WCVP.
    name_sources: list[dict] = field(default_factory=list)


def name_sources_dir() -> Path:
    """Root folder holding every user-added name dataset, one sub-folder per slug.

    Not created here: its absence simply means no dataset is installed.
    """
    return _DATA_DIR / "name_sources"


def printed_pdf_dir() -> Path:
    """Resolved archival folder for printed label PDFs (created if missing)."""
    raw = get_config().printed_pdf_dir
    path = Path(raw) if raw else (_DATA_DIR / "printed_labels")
    if not path.is_absolute():
        path = _DATA_DIR / path
    path.mkdir(parents=True, exist_ok=True)
    return path


def permit_reports_dir() -> Path:
    """Where the reports of permits and projects are saved."""
    return _DATA_DIR / "permit_reports"


def exports_dir() -> Path:
    """Where the tables written by Import / Export → Export are saved."""
    return _DATA_DIR / "exports"


def loan_lists_dir() -> Path:
    """Where the lists of loaned specimens are saved."""
    return _DATA_DIR / "loan_lists"


def start_lock_path() -> Path:
    """Held by the running launcher, so a second start waits for it (launcher.wait_for_turn)."""
    return _DATA_DIR / "start.lock"


def splash_path() -> Path:
    """Where the launcher writes the start-up splash page (rewritten on every launch).

    A fixed path on purpose: a Chromium app window takes its taskbar identity from the
    address it opens with, and the app-menu entry names that identity
    (desktop_entry.py), so the file must not move between launches.
    """
    return _DATA_DIR / "splash.html"


def start_names_path() -> Path:
    """The genera that rain on the start screen, kept by the app for the next start."""
    return _DATA_DIR / "start_names.json"


def start_times_path() -> Path:
    """How long the last starts took, for the ring on the start screen."""
    return _DATA_DIR / "start_times.json"


def update_check_path() -> Path:
    """What the last look for a newer version found (app/services/updates.py)."""
    return _DATA_DIR / "update_check.json"


def taxonworks_export_dir() -> Path:
    """Fixed folder for TaxonWorks export files (created if missing; not configurable)."""
    path = _DATA_DIR / "taxonworks_exports"
    path.mkdir(parents=True, exist_ok=True)
    return path


def boundaries_dir() -> Path:
    """Countries whose boundaries were fetched from geoBoundaries (services/regions.py). Only a
    copy: a permit keeps its own area, so the folder may be deleted."""
    path = _DATA_DIR / "boundaries"
    path.mkdir(parents=True, exist_ok=True)
    return path


def media_dir() -> Path:
    """Resolved managed media store (created if missing). Files live content-addressed
    under here as <xx>/<sha256>.<ext>."""
    raw = get_config().media_dir
    path = Path(raw) if raw else (_DATA_DIR / "media")
    if not path.is_absolute():
        path = _DATA_DIR / path
    path.mkdir(parents=True, exist_ok=True)
    return path


def geo_dir() -> Path:
    """Resolved folder for the QGIS geo mirror (created if missing): the GeoPackage the
    map is written to (collection.gpkg) + a starter QGIS project (collection.qgz)."""
    path = _DATA_DIR / "geo"
    path.mkdir(parents=True, exist_ok=True)
    return path


def wcvp_dir() -> Path:
    """Resolved folder holding the WCVP archive, the index built from it, and its README.

    WCVP is a *name source* like any other (services/name_source.py), so it lives beside the
    user-added ones under `data/name_sources/wcvp` — one place to look for every offline
    checklist, one place to back up. `migrate_legacy_dirs()` moves an older `data/wcvp` there.

    Not created here: its absence means "no plant backbone installed", which the caller
    reports and the Settings card offers to fix.
    """
    raw = get_config().wcvp_dir
    path = Path(raw) if raw else (name_sources_dir() / "wcvp")
    if not path.is_absolute():
        path = _DATA_DIR / path
    return path


def _legacy_wcvp_dir() -> Path:
    """Where WCVP lived before it became a name source (data/wcvp)."""
    return _DATA_DIR / "wcvp"


def migrate_legacy_dirs() -> str | None:
    """Move an existing `data/wcvp` into `data/name_sources/wcvp`. Idempotent.

    Called once at startup (run.py), before anything reads the index. A rename within the same
    data folder — never a re-download: the archive is ~88 MB and the index ~270 MB, and a
    "missing" index would otherwise send the user to fetch both again. Only moves when the
    destination does not exist, so a half-migrated state can never overwrite a good install.
    Returns a message for the log, or None when there was nothing to do.
    """
    if get_config().wcvp_dir:
        return None                       # the user configured an explicit path; leave it alone
    legacy, target = _legacy_wcvp_dir(), name_sources_dir() / "wcvp"
    if not legacy.is_dir() or target.exists():
        return None
    target.parent.mkdir(parents=True, exist_ok=True)
    legacy.rename(target)
    return f"moved {legacy} → {target}"


def wcvp_db_path() -> Path:
    """Resolved path of the offline WCVP index, inside wcvp_dir()."""
    return wcvp_dir() / "wcvp.sqlite"


def wcvp_archive_path() -> Path:
    """Resolved path of the downloaded archive the index was built from."""
    return wcvp_dir() / "wcvp_dwca.zip"


_instance: AppConfig | None = None

# Why config.json could not be read, for the notice in the app; None = it was read.
load_problem: str | None = None


def get_config() -> AppConfig:
    global _instance
    if _instance is None:
        _instance = _load()
    return _instance


def reload_config() -> AppConfig:
    """Re-read config.json from disk, replacing the cached instance.

    `get_config()` caches for the whole process lifetime, and `save_config()` writes back
    *every* field of that cached object — so a value changed on disk while the app runs
    (a hand edit, or a second window) would both display stale in the settings dialog and
    be silently reverted by the next Save. The dialog therefore reloads before it seeds its
    fields, so what it shows — and what it writes back — is what the file actually holds.
    """
    global _instance
    loaded = _load()
    # Unreadable or gone: keep what was read before, or the next Save would write defaults.
    if _instance is None or (load_problem is None and _CONFIG_PATH.exists()):
        _instance = loaded
    return _instance


def _read_file() -> dict | None:
    """The settings on disk, None when there is no file. ValueError when it is unreadable."""
    if not _CONFIG_PATH.exists():
        return None
    data = json.loads(_CONFIG_PATH.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("it does not hold a settings object")
    return data


def _keep_unreadable() -> None:
    """Copy a config.json that cannot be read aside before it is overwritten: it may hold
    the TaxonWorks token and folders, one typing mistake away from being fine."""
    try:
        _read_file()
    except ValueError:
        n = 1
        while (kept := _CONFIG_PATH.with_name(f"config.unreadable-{n}.json")).exists():
            n += 1
        _write_private(kept, _CONFIG_PATH.read_bytes())
        logging.getLogger(__name__).warning("Unreadable config.json kept as %s", kept)


def save_value(name: str, value) -> bool:
    """Write one value, leaving every other one in the file as it is: for what the app remembers
    by itself, which must not write back cached values or defaults. An unreadable file is not
    touched: False then, which matters where the user has chosen the value. OSError when it cannot be
    written."""
    setattr(get_config(), name, value)
    default = getattr(AppConfig(), name)
    try:
        data = _read_file()
    except ValueError:
        return False
    if data is None:
        if value != default:
            save_config(get_config())
    elif data.get(name, default) != value:
        data[name] = value
        _write_file(data)
    return True


def _write_private(path: Path, data: bytes) -> None:
    """A new file that nobody else on the computer can read: it can hold the token."""
    with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600), "wb") as f:
        f.write(data)


def _write_file(data: dict) -> None:
    # encoding is explicit so config.json round-trips identically on every platform
    # (the Windows default is cp1252, which would choke on any non-ASCII value).
    # Beside it first, then swapped: a full disk must not leave half a file.
    path = _CONFIG_PATH.resolve()       # a link stays one
    new = path.with_name(path.name + ".new")
    new.unlink(missing_ok=True)
    try:
        _write_private(new, json.dumps(data, indent=2).encode("utf-8"))
        os.replace(new, path)
    finally:
        new.unlink(missing_ok=True)


def save_theme(theme: str) -> None:
    save_value("theme", theme)


def save_config(cfg: AppConfig) -> None:
    global _instance, load_problem
    _keep_unreadable()
    _write_file(asdict(cfg))
    load_problem = None         # only now: a failed write changes nothing
    _instance = cfg


def _load() -> AppConfig:
    global load_problem
    load_problem = None
    try:
        data = _read_file() or {}
    except (OSError, ValueError) as exc:
        load_problem = str(exc)
        logging.getLogger(__name__).error(
            "Settings file %s cannot be read, using defaults: %s", _CONFIG_PATH, exc)
        data = {}
    return AppConfig(**{k: v for k, v in data.items() if k in AppConfig.__dataclass_fields__})
