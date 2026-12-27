"""Batch tools tab (#78, parent #72).

Takes the specimens found in Explore, the only place where a set is built (#192, #195), and
bulk-applies one operation: add an updated identification (#189), set disposition, mark as confidential (the specimens or their
collecting events), add to a permit / project or a loan, or reassign the specimens to another
collection (give them away). ``catalog_number`` is never changed.

Everything is scoped to one *working collection*: the home collection (``is_default``) for
every new set. Specimens of the set in other collections are left out, and that is said, with
a button to work on that collection instead. Cross-collection specimens can never be listed or
modified — the guarantee lives in ``app/services/batch_ops.py`` (``_load_in_scope`` re-asserts
it before any write).
"""
from __future__ import annotations

from typing import Callable

from nicegui import ui

import app.services.batch_ops as batch
import app.services.identifiers as id_svc
import app.services.loans as loans_svc
import app.services.permits as permits_svc
import app.services.repositories as repo_svc
from app.services.vocabularies import disposition_vocab
from app.ui import save_to
from app.ui.confirm_dialog import confirm
from app.ui.dwc_help import explain
from app.ui.form_section import boxed_button
from app.ui.loan_field import DIRECTIONS
from app.ui.new_identification import ADD, add_button_help, open_new_identification
from app.ui.permit_field import PermitSelect
from app.ui.refresh_all import build_refresh_all
from app.ui.vocab_field import build_vocab_field

USE = "Use the filtered set from Explore"


def _n(n: int) -> str:
    return f"{n} collection object{'s' * (n != 1)}"


def build_batch_tab(session_factory, refreshers: dict | None = None, *,
                    open_explore: Callable[[], None],
                    explore_specimens: Callable[[], list[int] | None]) -> dict:
    """``explore_specimens()``: what is filtered in Explore now, None while nothing is.
    Returns ``set_specimens(co_ids)``, which replaces the set, and ``on_shown``."""
    refreshers = refreshers or {}
    # "ids": the set as it was sent; "matched": those of it in the working collection.
    st: dict = {"ids": [], "repo_id": None, "repo_name": "", "matched": [], "others": []}

    def _load(repo_id: int | None) -> None:
        """Read the set anew, for the working collection ``repo_id`` (None: the home one)."""
        with session_factory() as s:
            repo = s.get(repo_svc.Repository, repo_id) if repo_id else repo_svc.get_default(s)
            st["repo_id"] = repo.id if repo else None
            st["repo_name"] = repo_svc.display_label(repo) if repo else ""
            found = batch.by_collection(s, st["ids"])
            st["gone"] = len(st["ids"]) - sum(found.values())
            st["others"] = [(r.id, repo_svc.display_label(r), found[r.id])
                            for r in repo_svc.list_repositories(s)
                            if r.id in found and r.id != st["repo_id"]]
            st["matched"] = batch.fetch_by_ids(
                s, repository_id=st["repo_id"], co_ids=st["ids"]) if repo else []
            # What there is to add them to.
            st["permits"] = [(p.id, p.title, p.kind, p.date_from, p.date_to) for p in permits_svc.list_permits(s)]
            st["targets"] = {r.id: repo_svc.display_label(r)
                             for r in repo_svc.list_repositories(s) if r.id != st["repo_id"]}
            found_loans = [
                v for v in loans_svc.views(s) if v.status != loans_svc.RETURNED
                and (v.direction == loans_svc.OUT or v.repository_id == st["repo_id"])]
            names = loans_svc.option_names(found_loans)
            st["loans"] = {v.id: f"{DIRECTIONS[v.direction][0]}: {names[v.id]}" for v in found_loans}

    def set_specimens(co_ids: list[int]) -> None:
        st["ids"] = list(dict.fromkeys(co_ids))
        _load(None)
        _render_results()

    with ui.card().classes("w-full max-w-5xl mx-auto shadow-sm"):
        ui.label("Batch tools").classes("text-lg font-semibold")
        ui.label("Change many collection objects in one go: give them an updated identification, set a disposition, "
                 "mark them as confidential, move them to another collection, or add them to a permit, project or loan.") \
            .classes("text-sm").style("color:var(--tp-base-soft)")
        with ui.row().classes("w-full items-center gap-3 mt-1"):
            use_btn = boxed_button(USE, "filter_alt", lambda: _use_explore())
            explain(use_btn, USE, "Takes the collection objects that match your search in Explore now. There you can search "
                    "for taxa, places, people, a list of catalog numbers or an area on the map.",
                    "A set that is here already is replaced. Later changes in Explore do not change the set. "
                    "Field occurrences are never part of it.")
            boxed_button("Open Explore", "travel_explore", lambda: open_explore())
            found_lbl = ui.label().classes("text-sm").style("color:var(--tp-base-soft)")
        ui.separator().classes("my-3")

        # ── Results + apply ──────────────────────────────────────────────────
        results = ui.column().classes("w-full")
        _after_apply = build_refresh_all(refreshers)

        def _sync_explore() -> None:
            ids = explore_specimens()
            use_btn.set_enabled(bool(ids))
            found_lbl.set_text("Nothing is filtered in Explore yet." if ids is None
                               else f"{_n(len(ids))} found there" if ids else "No collection object matches the filter there.")

        def _use_explore() -> None:
            ids = explore_specimens()
            _sync_explore()
            if ids:
                set_specimens(ids)

        def _copy_catalogs() -> None:
            text = "\n".join(m.catalog for m in st["matched"] if m.catalog)
            ui.run_javascript(f"navigator.clipboard.writeText({text!r})")
            ui.notify(f"Copied {len(st['matched'])} catalog number(s).", type="positive")

        async def _save_csv() -> None:
            import csv, io
            buf = io.StringIO()
            w = csv.writer(buf)
            w.writerow(["catalogNumber", "taxon", "disposition"])
            for m in st["matched"]:
                w.writerow([m.catalog or "", m.taxon_label, m.disposition])
            await save_to.save_bytes("batch_selection.csv", buf.getvalue().encode("utf-8"))

        def _render_results() -> None:
            results.clear()
            with results:
                rows = st["matched"]
                if not st["ids"]:
                    ui.label("No collection objects in the set.").classes("text-sm") \
                        .style("color:var(--tp-base-soft)")
                    return
                with ui.row().classes("items-center gap-3"):
                    ui.label(f"The set: {_n(len(st['ids']))}").classes("text-sm font-medium")
                    drop = boxed_button("Drop this set", "close", lambda: set_specimens([]))
                    explain(drop, "Drop this set", "Empties this page. The collection objects themselves are not changed.")
                # What is left out first — loud, never silently dropped.
                if st["gone"]:
                    ui.label(f"⚠ {_n(st['gone'])} of the set no longer exist{'s' * (st['gone'] == 1)}.") \
                        .classes("text-sm text-warning")
                if st["repo_id"] is None:
                    ui.label("⚠ No default collection is set. Choose one in Settings, or work on one "
                             "of these.").classes("text-sm text-warning")
                for repo_id, name, n in st["others"]:
                    with ui.row().classes("items-center gap-2"):
                        ui.label(f"⚠ {_n(n)} in {name}: left out. Only one collection is changed at a time.") \
                            .classes("text-sm text-warning")
                        ui.button("Work on these instead", icon="swap_horiz",
                                  on_click=lambda _, r=repo_id: (_load(r), _render_results())) \
                            .props("flat dense no-caps size=sm")
                if not rows:
                    if st["repo_id"] is not None:
                        ui.label(f"No collection object of the set is in {st['repo_name']}.").classes("text-sm")
                    return

                with ui.row().classes("items-center gap-2 mt-1"):
                    ui.label(f"{_n(len(rows))} in {st['repo_name']}") \
                        .classes("text-sm font-medium")
                    ui.button("Copy catalog numbers", icon="content_copy",
                              on_click=_copy_catalogs).props("flat dense no-caps size=sm")
                    ui.button("CSV", icon="save_alt",
                              on_click=_save_csv).props("flat dense no-caps size=sm")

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
                ui.label("Apply to these collection objects").classes("text-sm font-semibold")
                any_permit, open_loans = bool(st["permits"]), st["loans"]
                op = ui.toggle({"ident": "Identification", "disp": "Set disposition", "move": "Reassign collection",
                                "conf": "Confidential",
                                **({"permit": "Add to permit / project"} if any_permit else {}),
                                **({"loan": "Add to loan"} if open_loans else {})},
                               value="disp").props("no-caps").classes("mt-1")

                with ui.row().classes("w-full items-center gap-2 mt-1") as ident_row:
                    identify = ui.button(ADD, icon="playlist_add_check", on_click=lambda: open_new_identification(
                        session_factory, [m.co_id for m in st["matched"]],
                        on_saved=lambda: (_after_apply(), _refetch()))).props("no-caps color=secondary")
                    add_button_help(identify)

                with ui.row().classes("w-full items-end gap-2 mt-1") as disp_row:
                    disp_field = build_vocab_field(
                        session_factory, disposition_vocab, "Disposition")
                    ui.button("Apply disposition", icon="check",
                              on_click=lambda: _apply_disposition(disp_field)) \
                        .props("no-caps color=secondary")

                with ui.row().classes("w-full items-end gap-2 mt-1") as move_row:
                    target_sel = ui.select(
                        options=st["targets"],
                        label="Move to collection", with_input=True,
                    ).classes("flex-1")
                    ui.button("Reassign", icon="drive_file_move",
                              on_click=lambda: _apply_move(target_sel)) \
                        .props("no-caps color=negative")

                with ui.row().classes("w-full items-center gap-2 mt-1") as conf_row:
                    conf_on = ui.toggle({"specimens": "Collection objects", "events": "Collecting events"},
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
                    ident_row.set_visibility(op.value == "ident")
                    disp_row.set_visibility(op.value == "disp")
                    move_row.set_visibility(op.value == "move")
                    conf_row.set_visibility(op.value == "conf")
                op.on_value_change(lambda _: _sync_op())
                _sync_op()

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
            ui.notify(f"Set disposition on {n} collection object(s).", type="positive")
            _after_apply(); _refetch()

        async def _apply_confidential(on: str, value: bool) -> None:
            """Asks first: a removed mark lets a record be exported, and the mark of an event
            also concerns specimens that are not in the set."""
            scope = {"source_repository_id": st["repo_id"],
                     "co_ids": [m.co_id for m in st["matched"]]}
            what = f"{len(scope['co_ids'])} collection object(s)"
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
                    ui.notify("None of these collection objects has a collecting event.", type="warning")
                    return
                what = f"{reach.events} collecting event(s)"
                body = ("All collection objects of these events are then left out of every export."
                        if value else
                        "Their collection objects can then be exported, unless something else withholds "
                        "them, such as their own mark or a confidential collector.")
                if reach.others_here or reach.others_elsewhere:
                    body += (f" This also concerns {reach.others_here} more collection object(s) in this "
                             f"collection and {reach.others_elsewhere} in other collections, "
                             "which are not in your set.")
                if reach.without_event:
                    body += (f" {reach.without_event} collection object(s) of the set have no collecting "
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
            ui.notify(f"Added {len(st['matched'])} collection object(s) to "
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
                ui.notify(f"Added {added} collection object(s) to {loan_sel.options[loan_sel.value]}.",
                          type="positive")

        async def _apply_move(target_sel) -> None:
            if not st["matched"]:
                return
            if not target_sel.value:
                ui.notify("Choose a target collection.", type="warning")
                return
            where = target_sel.options[target_sel.value]
            if not await confirm(
                    title=f"Move {_n(len(st['matched']))} to {where}?",
                    body=f"They then no longer belong to {st['repo_name']}. Their catalog numbers stay as they are.",
                    action_label="Reassign", action_color="negative"):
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
            ui.notify(f"Moved {n} collection object(s) to the target collection.", type="positive")
            _after_apply()
            # They have left the working collection; what was left out is still to do.
            st["ids"] = [i for i in st["ids"] if i not in co_ids]
            _refetch()

        def _refetch() -> None:
            """Re-read the set so the table reflects the applied change."""
            _load(st["repo_id"])
            _render_results()

        def on_shown() -> None:
            """Specimens, loans and permits may have been changed on other pages. Drawn anew
            only then, or a choice made here would be lost."""
            _sync_explore()
            if not st["ids"]:
                return
            before = {k: v for k, v in st.items() if k != "ids"}
            _load(st["repo_id"])
            if before != {k: v for k, v in st.items() if k != "ids"}:
                _render_results()

        _sync_explore()
        _render_results()
    return {"set_specimens": set_specimens, "on_shown": on_shown}
