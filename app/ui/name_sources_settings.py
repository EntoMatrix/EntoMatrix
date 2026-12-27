"""Settings → Name sources: the offline WCVP index and the user-added name datasets.

Everything here acts at once (download, index, remove); nothing waits for the page's Save.
"""
from __future__ import annotations

from nicegui import run, ui

import app.services.datasets as ds_svc
import app.services.name_source as ns_svc
import app.services.wcvp as wcvp_svc
from app.ui import dialog_keys
from app.ui.form_section import boxed_button, form_section


def hint(text: str) -> None:
    ui.label(text).classes("text-xs").style("color:var(--tp-base-soft)")


def build_name_sources(session_factory, *, refreshers: dict) -> None:
    """Both sections, into the current container."""
    _build_wcvp()
    _build_datasets(session_factory, refreshers)


def _build_wcvp() -> None:
    # The installed release is read from the index's own meta table — no network.
    # The update check is on demand only: this app must launch offline (db_safety
    # runs before the UI serves), so nothing here may touch the network at startup.
    _, body = form_section("World Checklist of Vascular Plants (WCVP)", "download_for_offline")
    with body:
        hint("Offline checklist used to import plant names for biological associations. "
             "Names are not part of your database; they are imported on demand.")


        # The same row shape as a Name-datasets row: an installed icon, the facts
        # (version · names · licence), and a ⋮ menu holding the actions. WCVP *is* a name
        # source (it lives in data/name_sources/wcvp), so it should not look like a
        # different kind of thing — and its actions, Remove above all, should not stand on
        # the page as permanent buttons.
        with ui.row().classes("w-full items-center gap-2"):
            _wcvp_icon = ui.icon("check_circle").classes("text-positive")
            ui.label("WCVP").classes("text-xs font-medium")
            _wcvp_status = ui.label().classes("text-xs")
            ui.space()
            with ui.button(icon="more_vert").props("flat dense round size=sm"):
                with ui.menu() as _wcvp_menu:
                    # The label changes with install state (download → re-download), and a
                    # MenuItem is not a TextElement — its label is baked in at construction.
                    # So carry a ui.label inside it and update that.
                    _wcvp_install_item = ui.menu_item(
                        # The lambda must RETURN the coroutine so NiceGUI awaits it. The
                        # old form — lambda: (menu.close(), _wcvp_install()) — returned a
                        # TUPLE, so the coroutine was created and never awaited and the item
                        # silently did nothing. (menu_item auto-closes; close() is not
                        # needed. A bare reference would NameError: these handlers are
                        # defined below.)
                        on_click=lambda: _wcvp_install(),
                    )
                    with _wcvp_install_item:
                        _wcvp_install_lbl = ui.label("Download and install")
                    _wcvp_check_item = ui.menu_item(
                        "Check for a new release",
                        on_click=lambda: _wcvp_check_update(),
                    )
                    _wcvp_check_item.tooltip("Downloads ~32 KB, not the whole archive")
                    ui.separator()
                    _wcvp_remove_item = ui.menu_item(
                        "Remove",
                        on_click=lambda: _wcvp_remove(),
                    ).classes("text-negative")

        # Progress / update-check line. It is empty most of the time, and an empty
        # label still reserves its line — which was most of this card's dead space.
        # Bind its visibility to its own text so it occupies nothing until it has
        # something to say.
        _wcvp_remote = ui.label().classes("text-xs mt-1 break-all")
        _wcvp_remote.bind_visibility_from(_wcvp_remote, "text", backward=bool)
        # A dialog must be created in a LIVE slot, never inside a menu-item handler: a menu
        # item's slot is the q-menu, which has already closed by then, so the dialog lands
        # in a dead container and the click silently does nothing at all.
        _wcvp_dialogs = ui.element("div")

        def _wcvp_remove() -> None:
            with _wcvp_dialogs:
                dlg = ui.dialog()
            with dlg, ui.card():
                ui.label("Remove the WCVP index?").classes("font-medium mb-2")
                ui.label(
                    "The downloaded archive and the index built from it are deleted "
                    "(~360 MB). Plant names already imported stay in the database — they "
                    "are local taxon rows now. It can be downloaded again at any time."
                ).classes("text-xs mb-3").style("color:var(--tp-base-soft)")
                with ui.row().classes("gap-2 justify-end w-full"):
                    ui.button("Cancel", on_click=dlg.close).props("flat")

                    def _go():
                        wcvp_svc.uninstall()
                        dlg.close()
                        _wcvp_remote.set_text("")
                        _wcvp_refresh_installed()
                        ui.notify("WCVP index removed.", type="positive")

                    ui.button("Remove", icon="delete", on_click=_go) \
                        .props("color=negative")
            dlg.on_value_change(lambda e: dlg.delete() if not e.value else None)
            dlg.open()

        def _wcvp_refresh_installed() -> str | None:
            """Installed release label, or None. Reads the index file, never the network."""
            try:
                db = wcvp_svc.open_index()
            except wcvp_svc.IndexMissing:
                _wcvp_icon.props("name=error_outline")
                _wcvp_icon.classes(replace="text-warning")
                _wcvp_status.set_text("Not installed — plant search is unavailable.")
                _wcvp_status.style("color:var(--tp-base-soft)")
                _wcvp_install_lbl.set_text("Download and install")
                _wcvp_remove_item.set_visibility(False)
                return None
            meta = wcvp_svc.index_meta(db)
            db.close()
            _wcvp_icon.props("name=check_circle")
            _wcvp_icon.classes(replace="text-positive")
            _wcvp_status.set_text(
                f"{meta.get('label', 'WCVP')} · {int(meta.get('rows', 0)):,} names · "
                f"{meta.get('license', '')}"
            )
            _wcvp_status.style("color:var(--tp-base-soft)")
            _wcvp_install_lbl.set_text("Re-download and rebuild")
            _wcvp_remove_item.set_visibility(True)
            return meta.get("version")

        async def _wcvp_install() -> None:
            """Fetch Kew's archive and build the index into this collection's data folder.

            The index lives beside the collection it serves, so each data folder needs its
            own — and the user must never have to move a file or run a script to get one.
            build_index() writes to a temp file and atomically replaces the target, so a
            failed download or a corrupt archive leaves an existing index untouched.
            """
            _wcvp_install_item.disable()
            _wcvp_check_item.disable()

            # Progress is written from a worker thread; the UI reads it on a timer. Never
            # touch UI elements from the thread itself.
            state = {"phase": "download", "done": 0, "total": None}

            def _progress(phase: str, done: int, total: int | None) -> None:
                state["phase"], state["done"], state["total"] = phase, done, total

            def _tick() -> None:
                if state["phase"] == "download":
                    # Name the URL, and report the size the SERVER gives us. The archive
                    # is whatever Kew is serving today; a size baked into this source
                    # would be a guess that goes stale at the next release.
                    done, total = state["done"], state["total"]
                    if total:
                        got = f"{100 * done / total:.0f}% of {total / 1e6:.0f} MB"
                    else:
                        got = f"{done / 1e6:.0f} MB"
                    _wcvp_remote.set_text(
                        f"Downloading from {wcvp_svc.WCVP_DWCA_URL} — {got}")
                else:
                    _wcvp_remote.set_text("Building the index… (about 15 seconds)")
                _wcvp_remote.style("color:var(--tp-base-soft)")

            timer = ui.timer(0.3, _tick)
            try:
                report = await run.io_bound(
                    lambda: wcvp_svc.install(progress=_progress)
                )
            except Exception as exc:
                _wcvp_remote.set_text(f"Install failed: {exc}")
                _wcvp_remote.style("color:var(--tp-danger)")
                return
            finally:
                timer.deactivate()
                timer.delete()          # per the dialog timer-leak rule
                _wcvp_install_item.enable()
                _wcvp_check_item.enable()

            _wcvp_refresh_installed()
            # No restart needed: the taxon widgets open the index per search rather than
            # caching a handle (#104), so the next plant search picks this up.
            _wcvp_remote.set_text(
                f"Installed {report.meta.label} — {report.rows:,} names. "
                "Plant search is ready."
            )
            _wcvp_remote.style("color:var(--tp-base-content)")
            ui.notify(
                f"WCVP installed ({report.rows:,} names). Plant search is ready.",
                type="positive", timeout=0, close_button="Got it",
            )

        async def _wcvp_check_update() -> None:
            # Re-read the index first: it may have been rebuilt since this page loaded,
            # and reporting "a newer release is available" for one already installed
            # would be worse than not checking at all.
            installed = _wcvp_refresh_installed()
            _wcvp_remote.set_text("Checking…")
            _wcvp_remote.style("color:var(--tp-base-soft)")
            try:
                # ~32 KB: eml.xml is the archive's first zip entry and Kew honours Range.
                meta = await run.io_bound(wcvp_svc.latest_release)
            except Exception as exc:  # network or a changed archive layout — say which
                _wcvp_remote.set_text(f"Could not check: {exc}")
                _wcvp_remote.style("color:var(--tp-danger)")
                return
            if installed is None:
                _wcvp_remote.set_text(f"Kew is serving {meta.label}.")
            elif meta.version == installed:
                _wcvp_remote.set_text(f"Up to date — Kew is serving {meta.label}.")
            else:
                _wcvp_remote.set_text(
                    f"A newer release is available: {meta.label} — "
                    "press “Re-download and rebuild”."
                )
            _wcvp_remote.style("color:var(--tp-base-soft)")

        _wcvp_refresh_installed()


def _build_datasets(session_factory, refreshers: dict) -> None:
    # A user-added Darwin Core Archive, searched LAST (after local / TW / WCVP). The
    # archive states its own nomenclaturalCode and columns (meta.xml), so nothing here
    # is configured by hand — the file is copied into data/name_sources/<slug>/ and
    # indexed. See services/name_source.py + services/datasets.py.
    #
    # UI shape is deliberate. Adding a dataset happens ONCE; importing every name is a
    # rare, heavy, one-way write. So the add flow lives in a dialog behind a small
    # button (a full-width drop zone shouted the least-used control on the page), and
    # "Import all" sits in a per-row ⋮ menu rather than beside the row as a blue button
    # — where it read as the confirm action for the install that had just finished.
    header, body = form_section("More checklists", "library_add")
    with body:
        hint("Add offline checklists (Darwin Core Archives) to import names from, e.g. a beetle "
             "catalogue. Names are imported on demand, as with WCVP, and searched last. "
             "Experimental: the importer expects an archive built like that of WCVP and may "
             "fail on others.")
        _ds_list = ui.column().classes("w-full gap-1")
        # Dialogs opened from a row's ⋮ menu MUST be created in this host, not inside the
        # click handler. NiceGUI attaches a new element to the slot its creator belongs to,
        # and a menu item's slot is the q-menu — which has just closed by then. A dialog
        # built there lands in a dead container and never renders: the click silently did
        # nothing at all (no error, no dialog). Anchoring them here keeps the slot alive.
        _ds_dialogs = ui.element("div")

        def _ds_refresh() -> None:
            _ds_list.clear()
            datasets = ds_svc.list_datasets()
            if not datasets:
                with _ds_list:
                    ui.label("No datasets added.").classes("text-xs").style(
                        "color:var(--tp-base-faint)")
                return
            for ds in datasets:
                with _ds_list:
                    with ui.row().classes("w-full items-center gap-2"):
                        if not ds.installed:
                            # Registered but not built: offer Rebuild, never Import all —
                            # importing from an index that does not exist can only fail.
                            ui.icon("error_outline").classes("text-negative")
                            ui.label(f"{ds.label} — index missing").classes("text-xs")
                        else:
                            db = ds.open()
                            try:
                                _, total = ns_svc.count(db, ds.spec)
                            finally:
                                db.close()
                            ui.icon("check_circle").classes("text-positive")
                            ui.label(f"{ds.label}").classes("text-xs font-medium")
                            ui.label(f"{ds.code} · {total:,} names").classes(
                                "text-xs").style("color:var(--tp-base-soft)")
                        ui.space()
                        with ui.button(icon="more_vert").props("flat dense round size=sm"):
                            with ui.menu() as menu:
                                if ds.installed:
                                    ui.menu_item(
                                        "Import all names…",
                                        on_click=lambda d=ds: _ds_import_all(d),
                                    )
                                ui.menu_item(
                                    "Rebuild index",
                                    # async → must be awaited; return the coroutine.
                                    on_click=lambda d=ds: _ds_rebuild(d),
                                )
                                ui.separator()
                                ui.menu_item(
                                    "Remove dataset…",
                                    on_click=lambda d=ds: _ds_remove(d),
                                ).classes("text-negative")

        # ── Add dataset (dialog) ──────────────────────────────────────
        def _ds_add_dialog() -> None:
            with _ds_dialogs:
                dlg = ui.dialog()
            with dlg, ui.card().classes("min-w-[460px] gap-2"):
                ui.label("Add a name dataset").classes("section-label")
                hint = ui.label(
                    "Choose a Darwin Core Archive (.zip). It is copied into this "
                    "collection's data folder and indexed. The archive declares its own "
                    "nomenclatural code and columns, so there is nothing to configure."
                ).classes("text-xs").style("color:var(--tp-base-soft)")

                up_area = ui.column().classes("w-full")
                busy = ui.row().classes("w-full items-center gap-2")
                busy.set_visibility(False)
                with busy:
                    ui.spinner(size="sm")
                    busy_lbl = ui.label("Copying the archive…").classes("text-xs")

                done = ui.column().classes("w-full gap-1")
                done.set_visibility(False)

                state = {"rows": 0}

                def _tick():
                    # The total is unknown until the archive is read, so this counts up.
                    # An index build that shows NOTHING reads as a hang (WCVP is 1.45 M
                    # rows) — which is exactly what it looked like before.
                    if state["rows"]:
                        busy_lbl.set_text(f"Indexing… {state['rows']:,} names read")

                timer = ui.timer(0.2, _tick, active=False)

                async def _on_upload(e) -> None:
                    name, content = e.name, e.content.read()
                    up_area.set_visibility(False)
                    hint.set_visibility(False)
                    busy.set_visibility(True)
                    busy_lbl.set_text("Copying the archive…")
                    timer.activate()
                    try:
                        ds, report = await run.io_bound(
                            ds_svc.install, content, name,
                            progress=lambda n: state.__setitem__("rows", n),
                        )
                    except Exception as exc:      # noqa: BLE001 — the message IS the product
                        timer.deactivate()
                        busy.set_visibility(False)
                        with done:
                            ui.label(f"Could not add {name}").classes(
                                "text-sm font-medium").style("color:var(--tp-danger)")
                            ui.label(str(exc)).classes("text-xs")
                        done.set_visibility(True)
                        return
                    finally:
                        timer.deactivate()

                    busy.set_visibility(False)
                    with done:
                        with ui.row().classes("items-center gap-2"):
                            ui.icon("check_circle").classes("text-positive")
                            ui.label(f"{ds.label} installed").classes(
                                "text-sm font-medium")
                        ui.label(
                            f"{report.rows:,} names · {ds.code} · "
                            f"{report.replaced:,} synonyms"
                        ).classes("text-xs").style("color:var(--tp-base-soft)")
                        ui.label(
                            "These names now appear in the taxon search, after all other "
                            "sources. Picking one imports it (and its "
                            "parent ranks) — you do not need to import anything up front."
                        ).classes("text-xs").style("color:var(--tp-base-soft)")
                    done.set_visibility(True)
                    _ds_refresh()

                with up_area:
                    ui.upload(on_upload=_on_upload, auto_upload=True, max_files=1) \
                        .props('accept=".zip" flat dense').classes("w-full")

                with ui.row().classes("w-full justify-end mt-1"):
                    ui.button("Close", on_click=dlg.close).props("flat").classes(dialog_keys.ENTER)

            # Per the dialog timer-leak rule: the timer dies with the dialog.
            dlg.on_value_change(lambda e: dlg.delete() if not e.value else None)
            dlg.open()

        async def _ds_rebuild(ds) -> None:
            n = ui.notification(f"Rebuilding {ds.label}…", spinner=True, timeout=None)
            # progress fires on the io_bound worker thread, so it may only write
            # state; a ui.timer reads it and updates the notification (never the
            # thread itself — same rule as the WCVP install above). n.message is an
            # attribute: assign it, never call it (calling the str raised
            # "'str' object is not callable").
            state = {"rows": 0}
            timer = ui.timer(0.2, lambda: setattr(
                n, "message", f"Indexing… {state['rows']:,} names read"))
            try:
                report = await run.io_bound(
                    ds_svc.rebuild, ds,
                    progress=lambda k: state.__setitem__("rows", k),
                )
            except Exception as exc:      # noqa: BLE001
                n.dismiss()
                ui.notify(f"Rebuild failed: {exc}", type="negative",
                          timeout=0, close_button="Got it")
                return
            finally:
                timer.deactivate()
                timer.delete()          # per the dialog timer-leak rule
            n.dismiss()
            ui.notify(f"Rebuilt {ds.label} — {report.rows:,} names.", type="positive")
            _ds_refresh()

        def _ds_remove(ds) -> None:
            with _ds_dialogs:
                dlg = ui.dialog()
            with dlg, ui.card():
                ui.label(f"Remove “{ds.label}”?").classes("font-medium mb-2")
                ui.label(
                    "The archive and its index are deleted. Names already imported from "
                    "it stay in the database — they are local taxon rows now."
                ).classes("text-xs mb-3").style("color:var(--tp-base-soft)")
                with ui.row().classes("gap-2 justify-end w-full"):
                    ui.button("Cancel", on_click=dlg.close).props("flat")

                    def _go():
                        ds_svc.remove(ds)
                        dlg.close()
                        _ds_refresh()
                        ui.notify(f"{ds.label} removed.", type="positive")

                    ui.button("Remove", icon="delete", on_click=_go) \
                        .props("color=negative")
            dlg.on_value_change(lambda e: dlg.delete() if not e.value else None)
            dlg.open()

        def _ds_import_all(ds) -> None:
            """Import EVERY name in the dataset. Warned first — it is a bulk write."""
            try:
                db = ds.open()
                try:
                    importable, total = ns_svc.count(db, ds.spec)
                finally:
                    db.close()
            except Exception as exc:      # noqa: BLE001
                ui.notify(f"Cannot read {ds.label}: {exc}", type="negative")
                return

            with _ds_dialogs:
                dlg = ui.dialog()
            with dlg, ui.card().classes("min-w-[440px]"):
                ui.label(f"Import all names from “{ds.label}”?").classes(
                    "font-medium mb-2")
                ui.label(
                    f"This creates a local taxon row for each of the {importable:,} "
                    f"importable names (of {total:,}), plus their parent ranks. It is a "
                    f"large, one-way write to your database: there is no undo, and the "
                    f"Taxonomy tree will contain the whole checklist whether or not you "
                    f"hold collection objects of those taxa."
                ).classes("text-xs mb-2").style("color:var(--tp-danger)")
                ui.label(
                    "You do not need this to record collection objects: picking a name in the "
                    "taxon search imports it (and its parents) on demand. Import all is "
                    "for working offline from a complete checklist."
                ).classes("text-xs mb-3").style("color:var(--tp-base-soft)")
                prog = ui.linear_progress(value=0, show_value=False).classes("w-full")
                prog.set_visibility(False)
                prog_lbl = ui.label("").classes("text-xs")
                with ui.row().classes("gap-2 justify-end w-full mt-2") as btn_row:
                    ui.button("Cancel", on_click=dlg.close).props("flat")

                    async def _go():
                        btn_row.set_visibility(False)
                        prog.set_visibility(True)
                        state = {"done": 0, "total": importable or 1}

                        def _progress(done, total):
                            state["done"], state["total"] = done, total

                        timer = ui.timer(0.2, lambda: (
                            prog.set_value(state["done"] / max(state["total"], 1)),
                            prog_lbl.set_text(
                                f"{state['done']:,} / {state['total']:,} names…"),
                        ))

                        def _work():
                            with session_factory() as session:
                                with session.begin():
                                    return ds_svc.import_all(
                                        session, ds, progress=_progress)

                        try:
                            report = await run.io_bound(_work)
                        except Exception as exc:   # noqa: BLE001
                            ui.notify(f"Import failed: {exc}", type="negative",
                                      timeout=0, close_button="Got it")
                            dlg.close()
                            return
                        finally:
                            timer.deactivate()
                            timer.delete()     # per the dialog timer-leak rule

                        dlg.close()
                        msg = (f"{ds.label}: imported {report.imported:,} names "
                               f"({report.created:,} new taxon rows)")
                        if report.refused or report.failed:
                            msg += (f" · {report.refused:,} refused, "
                                    f"{report.failed:,} failed")
                        ui.notify(msg, type="positive", timeout=0,
                                  close_button="Got it")
                        if report.reconstructed_species:
                            # A well-formed archive reconstructs NOTHING. If this fires, the
                            # archive is missing species rows its own subspecies depend on —
                            # say so plainly instead of quietly papering over it.
                            ui.notify(
                                f"{report.reconstructed_species:,} names had no species "
                                "parent in the archive, so it was reconstructed from the "
                                "trinomial (authorship left blank). The archive should "
                                "supply those species rows.",
                                type="warning", timeout=0, close_button="Got it",
                            )
                        for r in report.refusals[:5]:
                            ui.notify(r, type="warning", timeout=8000)
                        # The Taxonomy tab's refreshers live in its own scope; the
                        # registry is how any tab reaches them (see _refreshers).
                        fn = refreshers.get("taxonomy_tree")
                        if fn:
                            fn()

                    ui.button("Import all", icon="download", on_click=_go) \
                        .props("color=negative")
            dlg.on_value_change(lambda e: dlg.delete() if not e.value else None)
            dlg.open()

        _ds_refresh()

    with header:
        ui.label("EXPERIMENTAL").classes("text-xs px-1 rounded").style(
            "background:color-mix(in srgb, var(--tp-warning) 14%, var(--tp-base-foreground)); color:var(--tp-warning); font-weight:700;")
        boxed_button("Add dataset…", "add", _ds_add_dialog)
