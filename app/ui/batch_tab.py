"""Batch tools tab (#78, parent #72).

Build a **collection-scoped** specimen set — by taxon (all specimens of a taxon and its
descendants in the working collection) or by a pasted catalog-number list — then bulk-apply
one operation: set disposition, mark as confidential (the specimens or their collecting
events), or reassign the specimens to another collection (give them away).
``catalog_number`` is never changed.

Everything is scoped to one *working collection*, defaulting to the home collection
(``is_default``); switching to another collection is behind an extra click (progressive
disclosure). Cross-collection specimens can never be listed or modified — the guarantee
lives in ``app/services/batch_ops.py`` (``_load_in_scope`` re-asserts it before any write).
"""
from __future__ import annotations

import logging

from nicegui import ui

import app.services.batch_ops as batch
import app.services.identifiers as id_svc
import app.services.loans as loans_svc
import app.services.permits as permits_svc
import app.services.repositories as repo_svc
from app.services.vocabularies import disposition_vocab
from app.ui.confirm_dialog import confirm
from app.ui.loan_field import DIRECTIONS
from app.ui.permit_field import PermitSelect
from app.ui.taxon_search import build_taxon_search
from app.ui.vocab_field import build_vocab_field

_log = logging.getLogger(__name__)


def build_batch_tab(session_factory, refreshers: dict | None = None) -> None:
    refreshers = refreshers or {}
    st: dict = {"repo_id": None, "repo_code": "", "matched": [],
                "not_found": [], "foreign": []}

    def _load_default() -> None:
        with session_factory() as s:
            d = repo_svc.get_default(s)
        st["repo_id"] = d.id if d else None
        st["repo_code"] = repo_svc.display_label(d) if d else ""

    def _repo_options(exclude: int | None = None) -> dict:
        with session_factory() as s:
            return {r.id: repo_svc.display_label(r)
                    for r in repo_svc.list_repositories(s) if r.id != exclude}

    _load_default()

    with ui.card().classes("w-full max-w-5xl mx-auto shadow-sm"):
        ui.label("Batch tools").classes("text-lg font-semibold")
        ui.label("Build a set of specimens from your collection, then set a disposition, "
                 "mark them as confidential or move them to another collection in one go.") \
            .classes("text-sm").style("color:var(--tp-base-soft)")

        # ── Working collection (progressive disclosure) ──────────────────────
        with ui.row().classes("items-center gap-2 mt-2"):
            wc_label = ui.label().classes("text-sm font-medium")
            change_btn = ui.button("Change", icon="swap_horiz") \
                .props("flat dense no-caps size=sm")
        wc_select = ui.select(
            options=_repo_options(), label="Working collection", with_input=True,
        ).classes("w-full").style("display:none")

        def _sync_wc_label() -> None:
            if st["repo_id"] is None:
                wc_label.set_text("⚠ No default collection set — choose one in Settings, "
                                  "or pick a working collection here.")
                change_btn.set_visibility(True)
                wc_select.style("display:block")
            else:
                wc_label.set_text(f"Working collection: {st['repo_code']} (your collection)")

        def _toggle_change() -> None:
            st["wc_open"] = not st.get("wc_open", False)
            wc_select.style("display:block" if st["wc_open"] else "display:none")
            if st["wc_open"]:
                wc_select.set_options(_repo_options())

        change_btn.on_click(_toggle_change)

        def _on_wc_change(e) -> None:
            if not e.value:
                return
            with session_factory() as s:
                r = s.get(repo_svc.Repository, e.value)
            if r is not None:
                st["repo_id"] = r.id
                st["repo_code"] = repo_svc.display_label(r)
                st["matched"] = []; st["not_found"] = []; st["foreign"] = []
                _sync_wc_label()
                _render_results()
        wc_select.on_value_change(_on_wc_change)

        ui.separator().classes("my-3")

        # ── Build the specimen set ───────────────────────────────────────────
        ui.label("1 · Build the set").classes("text-sm font-semibold")
        mode = ui.toggle({"taxon": "By taxon", "paste": "Paste catalog numbers"},
                         value="taxon").props("no-caps").classes("mt-1")

        with ui.column().classes("w-full mt-2") as taxon_box:
            ui.label("Fetch every specimen of a taxon (and its subordinate taxa) that is "
                     "in the working collection.").classes("text-xs") \
                .style("color:var(--tp-base-soft)")
            with ui.row().classes("w-full items-end gap-2"):
                taxon_state = build_taxon_search(
                    session_factory, sources=("local",),
                    placeholder="Genus or species already in your collection…")
                ui.button("Fetch", icon="search", on_click=lambda: _fetch_by_taxon()) \
                    .props("no-caps color=secondary")

        with ui.column().classes("w-full mt-2") as paste_box:
            paste_in = ui.textarea(
                "Catalog numbers",
                placeholder="Paste catalog numbers — separated by spaces, commas, or new lines. "
                            "Specimens without a catalog number can only be found by taxon.",
            ).props("outlined autogrow").classes("w-full")
            ui.button("Match", icon="playlist_add_check",
                      on_click=lambda: _match_pasted()).props("no-caps color=secondary")

        def _sync_mode() -> None:
            taxon_box.set_visibility(mode.value == "taxon")
            paste_box.set_visibility(mode.value == "paste")
        mode.on_value_change(lambda _: _sync_mode())

        ui.separator().classes("my-3")

        # ── Results + apply ──────────────────────────────────────────────────
        results = ui.column().classes("w-full")
        # Never cleared: a refresher may create a timer, which must outlive the redrawn results.
        refresh_slot = ui.element("div").classes("hidden")

        def _guard_repo() -> bool:
            if st["repo_id"] is None:
                ui.notify("Pick a working collection first.", type="warning")
                return False
            return True

        def _fetch_by_taxon() -> None:
            if not _guard_repo():
                return
            tid = taxon_state.get("taxon_id")
            if not tid:
                ui.notify("Choose a taxon first.", type="warning")
                return
            with session_factory() as s:
                st["matched"] = batch.fetch_by_taxon(
                    s, repository_id=st["repo_id"], taxon_id=tid)
            st["not_found"] = []; st["foreign"] = []
            _render_results()

        def _match_pasted() -> None:
            if not _guard_repo():
                return
            with session_factory() as s:
                numbers = batch.split_catalog_numbers(s, paste_in.value or "")
            if not numbers:
                ui.notify("Paste at least one catalog number.", type="warning")
                return
            with session_factory() as s:
                res = batch.match_catalog_numbers(
                    s, repository_id=st["repo_id"], numbers=numbers)
            st["matched"] = res.matched
            st["not_found"] = res.not_found
            st["foreign"] = res.foreign
            _render_results()

        def _copy_catalogs() -> None:
            text = "\n".join(m.catalog for m in st["matched"] if m.catalog)
            ui.run_javascript(f"navigator.clipboard.writeText({text!r})")
            ui.notify(f"Copied {len(st['matched'])} catalog number(s).", type="positive")

        def _download_csv() -> None:
            import csv, io
            buf = io.StringIO()
            w = csv.writer(buf)
            w.writerow(["catalogNumber", "taxon", "disposition"])
            for m in st["matched"]:
                w.writerow([m.catalog or "", m.taxon_label, m.disposition])
            ui.download(buf.getvalue().encode(), "batch_selection.csv")

        def _render_results() -> None:
            results.clear()
            with results:
                # Problems first — loud, never silently dropped.
                for cat in st["not_found"]:
                    ui.label(f"✗ {cat} — no specimen with this catalog number").classes(
                        "text-xs text-red-600")
                for f in st["foreign"]:
                    ui.label(f"⚠ {f.catalog} — belongs to {f.collection}, "
                             f"not your working collection → excluded").classes(
                        "text-xs text-amber-700")

                rows = st["matched"]
                if not rows:
                    ui.label("No specimens in the set yet.").classes("text-sm") \
                        .style("color:var(--tp-base-faint)")
                    return

                with ui.row().classes("items-center gap-2 mt-1"):
                    ui.label(f"{len(rows)} specimen(s) in the working collection") \
                        .classes("text-sm font-medium")
                    ui.button("Copy catalog numbers", icon="content_copy",
                              on_click=_copy_catalogs).props("flat dense no-caps size=sm")
                    ui.button("CSV", icon="download",
                              on_click=_download_csv).props("flat dense no-caps size=sm")

                ui.table(
                    columns=[
                        {"name": "catalog", "label": "Catalog number", "field": "catalog", "align": "left", "sortable": True},
                        {"name": "taxon", "label": "Current taxon", "field": "taxon", "align": "left"},
                        {"name": "disp", "label": "Disposition", "field": "disp", "align": "left"},
                        {"name": "conf", "label": "Confidential", "field": "conf", "align": "left"},
                    ],
                    rows=[{"id": m.co_id, "catalog": id_svc.catalog_label(m.catalog),
                           "taxon": m.taxon_label,
                           "disp": m.disposition or "—",
                           "conf": m.confidential or "—"} for m in rows],
                    row_key="id",   # not the catalog number — a specimen may have none
                    pagination=10,
                ).classes("w-full").props("flat dense")

                # ── Apply ──
                ui.separator().classes("my-3")
                ui.label("2 · Apply to these specimens").classes("text-sm font-semibold")
                with session_factory() as s:
                    any_permit = bool(permits_svc.list_permits(s))
                    found = [
                        v for v in loans_svc.views(s) if v.status != loans_svc.RETURNED
                        and (v.direction == loans_svc.OUT or v.repository_id == st["repo_id"])]
                    names = loans_svc.option_names(found)
                    open_loans = {v.id: f"{DIRECTIONS[v.direction][0]}: {names[v.id]}" for v in found}
                op = ui.toggle({"disp": "Set disposition", "move": "Reassign collection",
                                "conf": "Confidential",
                                **({"permit": "Add to permit / project"} if any_permit else {}),
                                **({"loan": "Add to loan"} if open_loans else {})},
                               value="disp").props("no-caps").classes("mt-1")

                with ui.row().classes("w-full items-end gap-2 mt-1") as disp_row:
                    disp_field = build_vocab_field(
                        session_factory, disposition_vocab, "Disposition")
                    ui.button("Apply disposition", icon="check",
                              on_click=lambda: _apply_disposition(disp_field)) \
                        .props("no-caps color=secondary")

                with ui.row().classes("w-full items-end gap-2 mt-1") as move_row:
                    target_sel = ui.select(
                        options=_repo_options(exclude=st["repo_id"]),
                        label="Move to collection", with_input=True,
                    ).classes("flex-1")
                    ui.button("Reassign", icon="drive_file_move",
                              on_click=lambda: _apply_move(target_sel)) \
                        .props("no-caps color=negative")

                with ui.row().classes("w-full items-center gap-2 mt-1") as conf_row:
                    conf_on = ui.toggle({"specimens": "Specimens", "events": "Collecting events"},
                                        value="specimens").props("no-caps")
                    ui.button("Mark as confidential", icon="lock",
                              on_click=lambda: _apply_confidential(conf_on.value, True)) \
                        .props("no-caps color=secondary")
                    ui.button("Remove the mark", icon="lock_open",
                              on_click=lambda: _apply_confidential(conf_on.value, False)) \
                        .props("no-caps flat")

                with ui.row().classes("w-full items-end gap-2 mt-1") as permit_row:
                    permit_sel = PermitSelect(session_factory, label="Permit or project") \
                        .classes("flex-1")
                    ui.button("Add", icon="add", on_click=lambda: _apply_permit(permit_sel)) \
                        .props("no-caps color=secondary")

                with ui.row().classes("w-full items-end gap-2 mt-1") as loan_row:
                    loan_sel = ui.select(open_loans, label="Open loan", with_input=True) \
                        .classes("flex-1")
                    ui.button("Add", icon="add", on_click=lambda: _apply_loan(loan_sel)) \
                        .props("no-caps color=secondary")

                def _sync_op() -> None:
                    loan_row.set_visibility(op.value == "loan")
                    permit_row.set_visibility(op.value == "permit")
                    disp_row.set_visibility(op.value == "disp")
                    move_row.set_visibility(op.value == "move")
                    conf_row.set_visibility(op.value == "conf")
                op.on_value_change(lambda _: _sync_op())
                _sync_op()

        def _after_apply() -> None:
            # Every tab, as after a save in Records: TaxonWorks too, whose prepared export
            # may hold a specimen that has just been marked as confidential. One tab that
            # fails must not keep the others from hearing of it, nor be taken for a failed save.
            failed = []
            with refresh_slot:
                for name, fn in list(refreshers.items()):
                    try:
                        fn()
                    except Exception:
                        _log.exception("Refresh of %s after a batch change failed", name)
                        failed.append(name)
            if failed:
                ui.notify(f"The change is saved, but not shown everywhere yet ({', '.join(failed)}). "
                          "Reload the page.", type="warning", timeout=8000)

        def _apply_disposition(disp_field) -> None:
            if not st["matched"]:
                return
            co_ids = [m.co_id for m in st["matched"]]
            try:
                with session_factory() as s:
                    with s.begin():
                        disp_id = disp_field["commit"](s)
                        n = batch.apply_disposition(
                            s, source_repository_id=st["repo_id"],
                            co_ids=co_ids, disposition_id=disp_id)
            except Exception as exc:
                ui.notify(f"Failed: {exc}", type="negative")
                return
            ui.notify(f"Set disposition on {n} specimen(s).", type="positive")
            _after_apply(); _refetch()

        async def _apply_confidential(on: str, value: bool) -> None:
            """Asks first: a removed mark lets a record be exported, and the mark of an event
            also concerns specimens that are not in the set."""
            scope = {"source_repository_id": st["repo_id"],
                     "co_ids": [m.co_id for m in st["matched"]]}
            what = f"{len(scope['co_ids'])} specimen(s)"
            body = ("They are then left out of every export." if value else
                    "They can then be exported, unless something else withholds them, such as "
                    "a confidential collecting event or collector.")
            if on == "events":
                try:
                    with session_factory() as s:
                        reach = batch.event_reach(s, **scope)
                except ValueError as exc:
                    ui.notify(str(exc), type="negative")
                    return
                if not reach.events:
                    ui.notify("None of these specimens has a collecting event.", type="warning")
                    return
                what = f"{reach.events} collecting event(s)"
                body = ("All specimens of these events are then left out of every export."
                        if value else
                        "Their specimens can then be exported, unless something else withholds "
                        "them, such as their own mark or a confidential collector.")
                if reach.others_here or reach.others_elsewhere:
                    body += (f" This also concerns {reach.others_here} more specimen(s) in this "
                             f"collection and {reach.others_elsewhere} in other collections, "
                             "which are not in your set.")
                if reach.without_event:
                    body += (f" {reach.without_event} specimen(s) of the set have no collecting "
                             "event and are not changed.")
            if not await confirm(
                    title=(f"Mark {what} as confidential?" if value
                           else f"Remove the confidential mark from {what}?"),
                    body=body, action_label="Mark as confidential" if value else "Remove the mark",
                    action_color="secondary" if value else "negative"):
                return
            apply = batch.apply_event_confidential if on == "events" else batch.apply_confidential
            try:
                with session_factory() as s, s.begin():
                    apply(s, confidential=value, **scope)
            except ValueError as exc:
                ui.notify(str(exc), type="negative")
                return
            ui.notify(f"Marked {what} as confidential." if value
                      else f"Removed the confidential mark from {what}.", type="positive")
            _after_apply(); _refetch()

        def _apply_permit(permit_sel) -> None:
            if not permit_sel.value:
                ui.notify("Choose a permit or project.", type="warning")
                return
            try:
                with session_factory() as s, s.begin():
                    permits_svc.decide(s, int(permit_sel.value),
                                       [m.co_id for m in st["matched"]], permits_svc.ADDED)
            except ValueError as exc:
                ui.notify(str(exc), type="negative")
                return
            ui.notify(f"Added {len(st['matched'])} specimen(s) to "
                      f"{permit_sel.options[permit_sel.value]}.", type="positive")
            if "digitize_checks" in refreshers:
                refreshers["digitize_checks"]()          # its limits are fuller now

        def _apply_loan(loan_sel) -> None:
            if not loan_sel.value:
                ui.notify("Choose a loan.", type="warning")
                return
            try:
                with session_factory() as s, s.begin():
                    added, problems = loans_svc.add_specimens(
                        s, loan_sel.value, [m.co_id for m in st["matched"]])
            except ValueError as exc:
                ui.notify(str(exc), type="negative")
                return
            for text in problems[:5]:
                ui.notify(text + ".", type="warning", timeout=8000)
            if len(problems) > 5:
                ui.notify(f"{len(problems) - 5} more were not added.", type="warning", timeout=8000)
            if added:
                ui.notify(f"Added {added} specimen(s) to {loan_sel.options[loan_sel.value]}.",
                          type="positive")

        def _apply_move(target_sel) -> None:
            if not st["matched"]:
                return
            if not target_sel.value:
                ui.notify("Choose a target collection.", type="warning")
                return
            co_ids = [m.co_id for m in st["matched"]]
            try:
                with session_factory() as s:
                    with s.begin():
                        n = batch.apply_repository(
                            s, source_repository_id=st["repo_id"], co_ids=co_ids,
                            target_repository_id=int(target_sel.value))
            except Exception as exc:
                ui.notify(f"Failed: {exc}", type="negative")
                return
            ui.notify(f"Moved {n} specimen(s) to the target collection.", type="positive")
            _after_apply()
            # The moved specimens have left the working collection — clear the set.
            st["matched"] = []; st["not_found"] = []; st["foreign"] = []
            _render_results()

        def _refetch() -> None:
            """Re-pull the current set so the table reflects the applied change."""
            if not st["matched"]:
                return
            co_ids = [m.co_id for m in st["matched"]]
            with session_factory() as s:
                st["matched"] = batch.fetch_by_ids(
                    s, repository_id=st["repo_id"], co_ids=co_ids)
            _render_results()

        # initial paint
        _sync_wc_label()
        _sync_mode()
        _render_results()

        # If no default was set at build time, pick it up once configured.
        def _poll_default() -> None:
            if st["repo_id"] is None:
                _load_default()
                if st["repo_id"] is not None:
                    _sync_wc_label()
        ui.timer(2.0, _poll_default)
