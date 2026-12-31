"""The Settings page (#181): categories, one Save for all of them. Opened by the gear in the
header; it is a tab panel without a tab.

Name sources and offline maps act at once (download, remove) and wait for no Save; their panel stays
alive while another category or tab is shown, so an install keeps running.
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import replace
from typing import Callable

from nicegui import ui

import app.services.person_defaults as pd_svc
import app.services.repositories as repo_svc
import app.services.taxonworks as tw_svc
import app.config as config_file
from app.config import get_config, reload_config, save_config
from app.services import file_manager, first_setup, launcher, locate, table_export
from app.services.persons import (USED_AS_IDENTIFIED_BY, USED_AS_RECORDED_BY,
                                  USED_AS_RIGHTS_HOLDER)
from app.ui import main_tabs, step_keys
from app.ui.confirm_dialog import confirm
from app.ui.data_folder_dialog import open_data_folder_dialog
from app.ui.form_section import boxed_button, field_grid, form_section, head_warning, text_field
from app.ui.launch_choice import build_launch_choice
from app.ui.live_select import set_options_if_changed
from app.ui.media_panel import _license_options
from app.ui.name_sources_settings import build_name_sources, hint
from app.ui.offline_maps_settings import build_offline_maps
from app.ui.person_field import build_person_field
from app.ui.setup_assistant import open_setup_assistant

_log = logging.getLogger(__name__)

SCOPE = "Settings"      # name in the unsaved-changes banner

_CATEGORIES = {"general": ("General", "tune"), "digitize": ("Digitize", "edit_note"),
               "labels": ("Labels", "label"), "names": ("Name sources", "menu_book"),
               "taxonworks": ("TaxonWorks", "cloud_sync")}
_CODES = {"ICN": "🌿 ICN", "ICZN": "ICZN", "ICNP": "ICNP", "ICVCN": "ICVCN"}
# In the order of `table_export.privacy_steps`: its key, the question, where the mark is set.
_PRIVACY_STEPS = (
    ("collection object", "Is the collection object marked confidential?", ""),
    ("collecting event", "Is its collecting event confidential?", "Goes for all its collection objects."),
    ("collector", "Is one of its collectors confidential?", "Marked in Controlled Vocabularies, Persons."),
    ("taxon", "Is its taxon confidential?", "Marked itself, below a marked taxon, or a synonym of one."),
    ("unasked", "Has one of its collectors not agreed to be named?", "All without “Agreed to be named” in Controlled Vocabularies, Persons."),
    ("besides", "Does it name something confidential?", "An earlier identification or an associated organism."),
    ("full", "None of these", ""),
)
_PRIVACY_CHOICES = {        # step: (AppConfig attribute, its value for "Not exported", label)
    "collector": ("export_confidential_collector", "left_out", "Confidential collectors"),
    "unasked": ("tw_export_nonconsent", "consented_only", "Collectors without a recorded consent to be named")}
_PRIVACY_RESULT = {"besides": "Without that name", "full": "Exported in full"}       # the others: not exported
_PRIVACY_CSS = """<style>
.pv-step { display: grid; grid-template-columns: minmax(0, 1fr) 72px minmax(0, 260px); gap: 12px;
           align-items: center; padding: 6px 0; min-height: 40px; }
.pv-step + .pv-step { border-top: 1px solid var(--tp-base-muted); }
.pv-n { text-align: right; font-variant-numeric: tabular-nums; }
@media (max-width: 640px) { .pv-step { grid-template-columns: minmax(0, 1fr) 56px; } }
</style>"""
_BORDERS = {"black": "Black", "none": "None"}
_BORDER_FIELDS = {"label_border_data": "Data", "label_border_determination": "Determination",
                  "label_border_identifier": "Identifier"}


def build_settings_page(session_factory, *, refreshers: dict, on_saved: Callable[[set], None],
                        on_close: Callable[[], None]) -> dict:
    """Into the current container. ``on_saved`` gets the names of the changed settings.

    Returns ``open()`` (call when the page is shown) and ``has_content()``."""
    config_fields: dict[str, object] = {}       # AppConfig attribute → its widget
    code_boxes: dict[str, object] = {}
    privacy_counts: dict[str, ui.label] = {}
    ui.add_head_html(_PRIVACY_CSS)
    people: dict[str, dict] = {}                # pd_svc.set_defaults argument → person field
    seen: dict = {}                             # the values as loaded or last saved
    loading = [False]

    def toggle(attribute: str, options: dict, **kwargs):
        config_fields[attribute] = ui.toggle(options, **kwargs).props("no-caps") \
            .style("justify-self:start")
        return config_fields[attribute]

    def text(attribute: str, label: str, placeholder: str, **kwargs):
        config_fields[attribute] = text_field(label, placeholder=placeholder, **kwargs)
        return config_fields[attribute]

    # ── heading, categories ──────────────────────────────────────────────────
    with ui.row().classes("w-full items-center gap-2 mb-2"):
        ui.label("Settings").classes("section-label")
        ui.space()
        ui.button("Close", icon="close", on_click=on_close).props("flat dense no-caps")
    with ui.row().classes("w-full items-center gap-2 mb-2 flex-nowrap"):
        prev_btn = ui.button("Prev", icon="chevron_left").props("flat dense no-caps")
        with ui.tabs().props("dense inline-label outside-arrows mobile-arrows") \
                .classes("flex-1 min-w-0 no-tab-help") as categories:
            for key, (title, icon) in _CATEGORIES.items():
                ui.tab(key, label=title, icon=icon)
        next_btn = ui.button("Next", icon="chevron_right").props("flat dense no-caps icon-right")

    def cycle(step: int) -> None:
        keys = list(_CATEGORIES)
        categories.set_value(keys[(keys.index(categories.value) + step) % len(keys)])

    prev_btn.on_click(lambda: cycle(-1))
    next_btn.on_click(lambda: cycle(+1))
    step_keys.mark("settings", categories, prev_btn, next_btn)

    # ── the default collection: a flag in the database, not in config.json (#83) ─
    def collection_options() -> dict[int, str]:
        with session_factory() as s:        # the own collection needs a code
            return {r.id: repo_svc.display_label(r)
                    for r in repo_svc.list_repositories(s) if r.collection_code}

    def default_collection_id() -> int | None:
        with session_factory() as s:
            repo = repo_svc.get_default(s)
            return repo.id if repo else None

    def general() -> None:
        nonlocal collection_sel
        header, body = form_section("Default collection", "museum")

        async def assistant() -> None:
            if has_content():               # it writes some of the same settings
                ui.notify("Save or discard your changes here first.", type="warning")
                return
            if not await open_setup_assistant(session_factory):
                return
            load()
            if await confirm(title="Load the page again?", action_label="Reload now", action_color="secondary",
                             body="Your answers are saved. The page has to be loaded again for them. Entries you "
                                  "have not saved and a table loaded in Import & Assign are lost then."):
                ui.navigate.reload()

        with header:
            setup_btn = boxed_button("Setup assistant", "auto_fix_high", assistant)

        def offer() -> None:
            with session_factory() as s:
                setup_btn.set_visibility(first_setup.needed(s))

        offer()
        ui.timer(2.0, offer)
        with body:
            hint("Your own collection: new collection objects belong to it, and its code begins their "
                 "catalog numbers. Its name and codes are edited in Controlled Vocabularies.")
            collection_sel = ui.select(collection_options(), label="Default collection",
                                       with_input=True).props("outlined dense")
            ui.timer(2.0, lambda: set_options_if_changed(collection_sel, collection_options()))
        _, body = form_section("Default names", "person")
        with body:
            hint("Inserted with one click in the matching field.")
            with field_grid("ce-g3"):
                for argument, label, used_in in (
                        ("identified_by_id", "Default identifiedBy", USED_AS_IDENTIFIED_BY),
                        ("recorded_by_id", "Default recordedBy", USED_AS_RECORDED_BY),
                        ("rights_holder_id", "Default media rightsHolder", USED_AS_RIGHTS_HOLDER)):
                    people[argument] = build_person_field(session_factory, label, used_in=used_in,
                                                          classes="w-full")
        _, body = form_section("Media licence", "copyright")
        with body:
            hint("Inserted with one click in a media file's licence field.")
            # _license_options: a file edited by hand can hold a licence outside the list, and
            # ui.select raises on a value it does not know (#64).
            config_fields["default_license"] = ui.select(
                _license_options((get_config().default_license or "").strip()),
                label="Default licence").props("outlined dense")
        with ui.element("div").classes("ce-grid ce-g32"):
            _, body = form_section("Opening the app", "open_in_browser")
            with body:
                config_fields["launch_mode"] = build_launch_choice()
                config_fields["start_tab"] = ui.select({}, label="Page shown first").props("outlined dense")
                hint("Both count from the next start on.")
            _, body = form_section("Map", "map")
            with body:
                hint("The layer a map opens with.")
                config_fields["map_default_layer"] = ui.select(
                    {"street": "Street map", "satellite": "Satellite",
                     "satellite_labels": "Satellite + labels"},
                    label="Default map layer").props("outlined dense")
        header, body = form_section("Detect location (reverse geocoding)", "auto_fix_high")
        with body:
            hint("Fills country, state, county, municipality and island from the coordinates. The offline maps need no "
                 "internet once downloaded. Nominatim, an online service, is asked where none of your maps reaches.")
            with ui.element("div").classes("om-choice"):
                toggle("location_source", {"maps": "Offline maps, otherwise Nominatim", "nominatim": "Nominatim only"})
                head_warning(locate.CAUTION)
            build_offline_maps(header)
        _, body = form_section("Privacy: what is not exported", "privacy_tip")
        with body:
            # The two steps about persons are a choice (AppConfig); the other marks could not be
            # switched off here without meaning nothing (docs/export.md "Privacy").
            hint("Checked from top to bottom; a collection object is counted at the step that decides about it. "
                 + ("This holds for TaxonWorks, which also gets nothing without a catalog number or with an uncertain "
                    "identification. " if get_config().taxonworks_enabled else "")
                 + "A table, or pictures and files, begin with it; on the Export page it can be changed for each export.")
            with ui.element("div").classes("pv-steps"):
                for step, question, note in _PRIVACY_STEPS:
                    with ui.element("div").classes("pv-step").props(f'data-step="{step}"'):
                        with ui.element("div"):
                            ui.label(question).classes("text-sm")
                            if note:
                                hint(note)
                        privacy_counts[step] = ui.label("…").classes("text-sm pv-n")
                        if step in _PRIVACY_CHOICES:
                            attribute, leave_out, what = _PRIVACY_CHOICES[step]
                            config_fields[attribute] = ui.select(
                                {leave_out: "Not exported", "name_removed": "Without the collector’s name"}) \
                                .props(f'outlined dense aria-label="{what}"')
                        else:
                            ui.label(_PRIVACY_RESULT.get(step, "Not exported")).classes("text-sm")
        header, body = form_section("Data folder", "folder_open")
        database = config_file._DATA_DIR / "collection.db"
        with header:
            boxed_button("Open", "folder_open",
                         lambda: asyncio.to_thread(file_manager.reveal, database))
            boxed_button("Change", "drive_file_move", lambda: open_data_folder_dialog(
                database.parent, unsaved=lambda: ui.run_javascript("!!window._tpDirty")))
        with body:
            hint(f"Everything you enter is on this computer, in {database.parent}")
            hint("collection.db is the database, “snapshots” holds its last ten backups. To look into the "
                 "database with another program, open it read-only; to copy it, close the app first. "
                 "Do not pass on config.json: it can hold an access token.")

    def digitize() -> None:
        _, body = form_section("Layout", "view_agenda")
        with body:
            hint("One card at a time (← and → move between them), or all cards on one page.")
            toggle("digitize_layout", {"single_card": "Single card", "normal": "Multi-card"})
        _, body = form_section("Names offered for biological associations", "device_hub")
        with body:
            hint("The nomenclatural codes searched for the associated organism. "
                 "“Show animals too” in the form overrides it.")
            with ui.row().classes("gap-4"):
                for code, label in _CODES.items():
                    code_boxes[code] = ui.checkbox(label)

    def labels() -> None:
        _, body = form_section("Paper", "description")
        with body:
            hint("The page the labels are printed on. The labels themselves stay the same.")
            toggle("paper_format", {"A4": "A4", "Letter": "US Letter"})
        _, body = form_section("Borders", "border_style")
        with body:
            hint("A thin black line to cut along, for each kind of label.")
            with ui.row().classes("gap-6"):
                for attribute, label in _BORDER_FIELDS.items():
                    with ui.column().classes("gap-1"):
                        ui.label(label).classes("text-xs").style("color:var(--tp-base-soft)")
                        toggle(attribute, _BORDERS)

    def taxonworks() -> None:
        _, body = form_section("TaxonWorks", "power_settings_new")
        with body:
            hint("Off: the app asks TaxonWorks nothing and does not mention it. The connection "
                 "and stored links are kept.")
            config_fields["tw_on"] = ui.switch("Use TaxonWorks")
        with ui.element("div").classes("ce-form").bind_visibility_from(
                config_fields["tw_on"], "value"):
            connection()

    def connection() -> None:
        header, body = form_section("Connection", "cloud_sync")
        with body:
            text("tw_base", "API base URL", "https://sfg.taxonworks.org/api/v1")
            text("tw_token", "Project token", "", password=True, password_toggle_button=True)
            text("taxonpages_base", "TaxonPages base URL", "https://catalog.curculionoidea.org")

        async def test() -> None:
            """The values as typed: a bad URL or token shows here, not as an empty search."""
            button.props("loading")
            try:
                ui.notify(await tw_svc.check_connection(
                    base=config_fields["tw_base"].value.strip(),
                    token=config_fields["tw_token"].value.strip()), type="positive")
            except tw_svc.TaxonWorksUnreachable as exc:
                ui.notify(str(exc), type="negative", multi_line=True, timeout=8000)
            finally:
                button.props(remove="loading")

        with header:
            button = boxed_button("Test connection", "wifi_tethering", test)

    def names() -> None:
        _, body = form_section("Source of plant names", "local_florist")
        with body:
            hint("Where plants your database does not know yet are looked up. The World Checklist "
                 "works offline once it is installed (below). The Catalogue of Life needs the "
                 "internet and also has fungi and algae.")
            toggle("plant_source", {"wcvp": "World Checklist (WCVP)", "col": "Catalogue of Life"})
        build_name_sources(session_factory, refreshers=refreshers)

    collection_sel = None
    panels = {"general": general, "digitize": digitize, "labels": labels,
              "names": names,
              "taxonworks": taxonworks}
    with ui.tab_panels(categories, value="general").classes("w-full bg-transparent") \
            .props("keep-alive"):
        for key, build in panels.items():
            with ui.tab_panel(key).classes("p-0"), ui.element("div").classes("ce-form"):
                build()

    # ── values ───────────────────────────────────────────────────────────────
    def values() -> dict:
        """What the page holds now. Texts exactly as typed, empty included: empty means
        "not configured", never "keep the old one"."""
        out = {a: w.value.strip() if isinstance(w.value, str) else w.value
               for a, w in config_fields.items()}
        out["bio_assoc_default_codes"] = [c for c, box in code_boxes.items() if box.value]
        out["collection"] = collection_sel.value
        out |= {a: (field["get_value"]() or "").strip() for a, field in people.items()}
        return out

    def load() -> None:
        loading[0] = True
        try:
            fill(get_config())
        finally:
            loading[0] = False

    def fill(cfg) -> None:
        licence = (cfg.default_license or "").strip()
        config_fields["default_license"].set_options(_license_options(licence))
        config_fields["start_tab"].set_options({k: label for k, (label, _) in main_tabs.tabs().items()})
        unknown.clear()
        for attribute, widget in config_fields.items():
            value = licence if attribute == "default_license" else \
                main_tabs.start_tab() if attribute == "start_tab" else getattr(cfg, attribute)
            options = getattr(widget, "options", None)
            if options is not None and value not in options:
                unknown[attribute] = value          # shown empty, and said when the page opens
                value = None
            widget.value = value
        for code, box in code_boxes.items():
            box.value = code in cfg.bio_assoc_default_codes
        collection_sel.set_options(collection_options(), value=default_collection_id())
        with session_factory() as s:
            for field, name in zip(people.values(), pd_svc.get_defaults(s)):
                field["set_value"](name)
        seen.clear()
        seen.update(values())

    unknown: dict[str, object] = {}

    def has_content() -> bool:
        return values() != seen

    async def save() -> None:
        now = values()
        changed = {k for k, v in now.items() if v != seen.get(k)}
        if not now["bio_assoc_default_codes"]:
            categories.set_value("digitize")
            ui.notify("Select at least one nomenclatural code.", type="warning")
            return
        if now["collection"] is None and seen["collection"] is not None:
            categories.set_value("general")
            ui.notify("Choose a default collection: nothing can be saved without one.",
                      type="warning")
            return
        if "collection" in changed:
            with session_factory() as s:
                begins = repo_svc.prefix_as_default(s, now["collection"])
            if begins and not await confirm(
                    title="Its numbers get a prefix", action_label="Make it the default collection", action_color="secondary",
                    enter=True,
                    body=f"The default collection needs a catalog number prefix, and this one has none. Its new numbers will begin "
                         f"with “{begins}”; those that are there stay as they are. You can change the prefix in Controlled "
                         "Vocabularies → Collections / Institutions."):
                return
        # Only what was changed here, in both places: the rest may be newer than this page
        # (a person renamed, a second window, the file edited by hand).
        in_database = changed & {"collection", *people}
        in_file = changed - in_database
        try:
            with session_factory() as s, s.begin():
                if "collection" in changed:
                    repo_svc.set_default(s, now["collection"])
                if changed & set(people):
                    pd_svc.change_defaults(s, **{a: f["commit"](s) for a, f in people.items()
                                                 if a in changed})
        except Exception as exc:
            ui.notify(f"Not saved: {exc}", type="negative")
            return
        seen.update({k: now[k] for k in in_database})
        try:
            if in_file:
                save_config(replace(reload_config(), **{a: now[a] for a in in_file}))
        except Exception as exc:
            done = "The default collection and names were saved, the other settings not" \
                if in_database else "Not saved"
            ui.notify(f"{done}: {exc}", type="negative", multi_line=True, timeout=8000)
            return
        load()
        on_saved(changed)
        ui.notify("Settings saved.", type="positive")
        ui.timer(0, count_privacy, once=True)

    with ui.row().classes("w-full items-center justify-end gap-2 mt-4") as bar:
        ui.label("Not saved yet").classes("text-sm").style("color:var(--tp-warning)")
        ui.button("Discard changes", icon="undo", on_click=load).props("flat no-caps")
        ui.button("Save", icon="save", on_click=save).props("no-caps color=secondary")
    ui.timer(0.5, lambda: bar.set_visibility(has_content()))
    bar.set_visibility(False)
    load()

    turn = [0]

    async def count_privacy() -> None:
        turn[0] += 1
        mine = turn[0]

        def count() -> dict[str, int]:
            with session_factory() as s:
                return table_export.privacy_steps(s)
        try:
            counts = await asyncio.to_thread(count)
        except Exception:
            _log.exception("The privacy overview could not be counted")
            counts = {}
        if mine != turn[0]:                         # a later count is on its way
            return
        for step, label in privacy_counts.items():
            if not label.is_deleted:
                label.set_text(f"{counts[step]:,}" if step in counts else "?")

    def open_page() -> None:
        ui.timer(0, count_privacy, once=True)       # only now: it reads the whole collection
        if not has_content():       # what is not saved yet stays
            reload_config()         # edited by hand, or in a second window
            load()
        if config_file.load_problem:
            ui.notify(f"config.json cannot be read ({config_file.load_problem}). The settings "
                      "read before are still in use.", type="negative", multi_line=True,
                      timeout=0, close_button="OK")
        for attribute, value in unknown.items():
            ui.notify(f"config.json holds an unknown value for {attribute}: “{value}”. "
                      "Choose one and save.", type="warning", multi_line=True, timeout=0,
                      close_button="OK")

    return {"open": open_page, "has_content": has_content}
