"""Batch tools tab (#78, parent #72).

A set of collection objects is put together from what is filtered in Explore, from a permit, project or loan, and
from the search field; single ones are excluded again in the one list that shows them all (user, 2026-12-28). "Show in
Explore" sends the list there, for the map and the charts. Then one operation is applied to all of them: add an updated
identification (#189), set disposition, mark as confidential (the specimens or their collecting events), add to a
permit / project or a loan, or reassign them to another collection (give them away). ``catalog_number`` is never changed.

Only specimens of one *working collection* are changed: the home collection (``is_default``) for every new set. Those
in other collections are listed as not changed, with a button to work on that collection instead. The guarantee
lives in ``app/services/batch_ops.py`` (``_load_in_scope`` asserts it before any write).
"""
from __future__ import annotations

import asyncio
import json
from typing import Callable

from nicegui import ui

import app.services.batch_ops as batch
import app.services.identifiers as id_svc
import app.services.loans as loans_svc
import app.services.permits as permits_svc
import app.services.repositories as repo_svc
from app.services import table_export
from app.services.vocabularies import disposition_vocab
from app.ui.confirm_dialog import confirm
from app.ui.dwc_help import explain
from app.ui.explore import TEMPORARY
from app.ui.form_section import boxed_button, form_section
from app.ui.live_select import set_options_if_changed
from app.ui.loan_field import DIRECTIONS
from app.ui.new_identification import ADD, add_button_help, open_new_identification
from app.ui.permit_field import PermitSelect
from app.ui.record_search import add_assets, add_from_explore, build_record_search
from app.ui.refresh_all import build_refresh_all
from app.ui.vocab_field import build_vocab_field

EXPLORE_CHIP = {"kind": "co_ids", "tag": TEMPORARY, "label": "record list from Batch tools"}
CSS = """<style>
.bt-list { max-height: 60vh; }
.bt-list thead th { position: sticky; top: 0; z-index: 1; background: var(--tp-section); }
.bt-list td { white-space: normal !important; }
.bt-list td:first-child { width: 112px; }
.bt-list .bt-out td:not(:first-child) { opacity: .45; }
</style>"""
# A row switches at once, without the list being sent anew: it can be long. Virtual scrolling puts further
# components between a row and the table, so the table is looked for.
_ROW = r"""<q-tr :props="props" :class="props.row.out || props.row.elsewhere ? 'bt-out' : ''">
  <q-td key="use" :props="props"><q-btn flat dense no-caps size="sm" class="boxed-btn" :class="props.row.out ? 'pm-ex' : 'pm-in'"
    :icon="props.row.out ? 'remove_circle' : 'add_circle'" :label="props.row.out ? 'Excluded' : 'Included'"
    :aria-label="(props.row.out ? 'Excluded' : 'Included') + ': ' + props.row.catalog + ', click to switch'"
    @click="() => { props.row.out = !props.row.out; let up = $parent; while (up && !up.$attrs.onSwitch) up = up.$parent;
      up.$emit('switch', [props.row.id, props.row.out]); }" /></q-td>
  <q-td v-for="col in props.cols.slice(1)" :key="col.name" :props="props">{{ col.value }}</q-td>
</q-tr>"""


def _n(n: int) -> str:
    return f"{n:,} collection object{'s' * (n != 1)}"


def build_batch_tab(session_factory, refreshers: dict | None = None, *,
                    show_in_explore: Callable[[list[dict]], None],
                    explore_records: Callable[[], tuple[list[int], list[int]] | None]) -> dict:
    """``explore_records()``: (collection objects, field occurrences) filtered in Explore now, None while nothing is;
    ``show_in_explore(chips)`` opens it with a temporary filter. Returns ``add(co_ids)`` and ``on_shown``."""
    refreshers = refreshers or {}
    # "ids": the set in the order it was put together; "out": those of it that are excluded; "rows": as read last.
    st: dict = {"ids": [], "out": set(), "repo_id": None, "repo_name": "", "rows": [], "others": [], "gone": 0}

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
            st["rows"] = batch.fetch_by_ids(s, co_ids=st["ids"])
            st["dispositions"] = {d.name.lower() for d in disposition_vocab.list(s)}
            # What there is to add them to.
            st["permits"] = [(p.id, p.title, p.kind, p.date_from, p.date_to) for p in permits_svc.list_permits(s)]
            st["targets"] = {r.id: repo_svc.display_label(r)
                             for r in repo_svc.list_repositories(s) if r.id != st["repo_id"]}
            found_loans = [
                v for v in loans_svc.views(s) if v.status != loans_svc.RETURNED
                and (v.direction == loans_svc.OUT or v.repository_id == st["repo_id"])]
            names = loans_svc.option_names(found_loans)
            st["loans"] = {v.id: f"{DIRECTIONS[v.direction][0]}: {names[v.id]}" for v in found_loans}

    # REVIEW 0.2.1: Everything on this page changes many records at once. Is what gets changed always exactly
    # what the list shows as included, also after records were deleted, moved to another collection or changed
    # in a second window?
    def _chosen() -> list[int]:
        """What an operation changes: in the set, not excluded, in the working collection."""
        return [m.co_id for m in st["rows"] if m.repository_id == st["repo_id"] and m.co_id not in st["out"]]

    def add(co_ids: list[int], *, by_hand: bool = False) -> None:
        """``by_hand``: picked one by one, so it counts again if it was excluded before."""
        there = set(st["ids"])
        new = [i for i in dict.fromkeys(co_ids) if i not in there]
        back = [i for i in co_ids if i in st["out"]]
        if by_hand:
            st["out"] -= set(back)
        first = not st["ids"]
        st["ids"] += new
        _load(None if first else st["repo_id"])
        _render_results()
        known = len(set(co_ids)) - len(new) - (len(back) if by_hand else 0)
        said = [f"{_n(len(new))} added"] if new or not (by_hand and back) else [f"{_n(len(back))} included again"]
        if known:
            said.append(f"{known:,} {'was' if known == 1 else 'were'} in the set already")
        if back and not by_hand:
            said.append(f"{len(back):,} of them stay{'s' * (len(back) == 1)} excluded")
        ui.notify(", ".join(said) + ".", type="positive" if new or (by_hand and back) else "info")

    async def _empty() -> None:
        if not await confirm(title=f"Empty the set of {_n(len(st['ids']))}?", action_label="Empty",
                             body="The collection objects themselves are not changed, but you would have to put the set "
                                  "together and exclude single ones again."):
            return
        st.update(ids=[], out=set(), find=None)
        _load(None)
        _render_results()

    ui.add_head_html(CSS)
    add_assets()
    with ui.card().classes("w-full max-w-[88rem] mx-auto shadow-sm"):
        ui.label("Batch tools").classes("text-lg font-semibold")
        ui.label("Change many collection objects in one go: give them an updated identification, set a disposition, "
                 "mark them as confidential, move them to another collection, or add them to a permit, project or loan.") \
            .classes("text-sm").style("color:var(--tp-base-soft)")
        with ui.element("div").classes("ce-form") as form:
            head, body = form_section("Add records", "playlist_add", help="Put together the set you want to change. "
                                      "Several sources can be combined, nothing is in it twice.")
            with head:
                add_from_explore(explore_records, lambda co_ids, _: add(co_ids), to="the set", why_not="changed here")
            with body, ui.element("div").classes("ce-grid ce-g1"):
                with ui.element("div").classes("min-w-0"):
                    build_record_search(session_factory, lambda co_ids, _: add(co_ids, by_hand=True))
                source = ui.select({}, label="Add from permit, project or loan", with_input=True,
                                   on_change=lambda e: _add_source(e.value)).props("outlined dense").classes("w-full")
                explain(source, "Add from permit, project or loan", "Adds its collection objects as they are now. "
                        "Field occurrences and what is still to check are not added.")

        # ── Results + apply ──────────────────────────────────────────────────
        with form:
            with ui.element("div").classes("w-full") as change, form_section("Change them", "edit")[1]:
                what = ui.label().classes("text-sm font-medium")
                operations = ui.element("div").classes("w-full")
            # Last on the page: it can be long.
            results = ui.element("div").classes("ce-form").style("margin:0")
        _after_apply = build_refresh_all(refreshers)

        async def _add_source(key: str | None) -> None:
            if key is None:
                return
            await asyncio.sleep(0.05)       # within its own event the field would keep the name
            name = source.options.get(key, "")
            source.set_value(None)
            try:
                with session_factory() as s:
                    ids, seen, to_check = table_export.source_ids(s, key)
            except ValueError as exc:               # deleted meanwhile, or its filter names what is gone
                ui.notify(str(exc), type="negative", timeout=8000)
                _refresh_sources()
                return
            if ids:
                add(ids)
            left = table_export.not_included(len(to_check), len(seen))
            if left or not ids:
                ui.notify(" ".join((f"“{name}”:", *([] if ids else ["no collection objects to add."]), *left)),
                          type="warning" if to_check else "info", timeout=8000)

        def _copy_catalogs() -> None:
            chosen = set(_chosen())
            numbers = [m.catalog for m in st["rows"] if m.co_id in chosen and m.catalog]
            ui.run_javascript(f"navigator.clipboard.writeText({json.dumps(chr(10).join(numbers))})")
            ui.notify(f"Copied {len(numbers)} catalog number(s).", type="positive")

        def _to_explore() -> None:
            ids = [m.co_id for m in st["rows"] if m.co_id not in st["out"]]
            if not ids:
                ui.notify("All collection objects of the set are excluded.", type="info")
                return
            show_in_explore([EXPLORE_CHIP | {"key": ids}])

        # REVIEW 0.2.1: Choices made here are kept while the page is redrawn. Which of them can be out of date
        # when Apply is pressed?
        def _render_operations() -> None:
            """Drawn anew only when something else can be chosen, or a choice made there would be lost."""
            offered = {k: st[k] for k in ("repo_id", "permits", "loans", "targets")}
            if st.get("offered") != offered:
                st["offered"] = offered
                operations.clear()
                with operations:
                    _build_operations()
            # A disposition renamed or merged elsewhere: applying its old name would create it again.
            gone, st["offered_dispositions"] = st.get("offered_dispositions", set()) - st["dispositions"], st["dispositions"]
            field = st["disposition"]
            field["refresh"]()                  # its list, which follows by itself only later
            if (name := field["get_value"]()) and name.lower() in gone:
                field["set_value"](None)
                ui.notify(f"The disposition “{name}” no longer exists under this name. Choose it again.",
                          type="warning", timeout=8000)

        def _render_results() -> None:
            searched = st["find"].value if st.get("find") else None
            results.clear()
            change.set_visibility(False)
            results.set_visibility(bool(st["ids"]))
            if not st["ids"]:
                return
            _render_operations()
            with results:
                head, body = form_section("Records in the set", "list", help="All that will be changed. Exclude single ones with "
                                          "the button in front; they stay excluded when you add more.")
                with head:
                    explain(boxed_button("Show in Explore", "travel_explore", _to_explore), "Show in Explore",
                            "Shows what is included on the map, in the dashboard and the other views of Explore. "
                            "The filters set there come back when you remove the temporary filter.")
                    explain(boxed_button("Empty the set", "close", _empty), "Empty the set",
                            "Empties this page. The collection objects themselves are not changed.")
                with body:
                    with ui.row().classes("w-full items-center gap-3"):
                        numbers = ui.label().classes("text-sm font-medium")
                        ui.button("Copy catalog numbers", icon="content_copy",
                                  on_click=_copy_catalogs).props("flat dense no-caps size=sm")
                        ui.space()
                        find = st["find"] = ui.input(placeholder="Find in the list", value=searched).props(
                            'dense outlined clearable aria-label="Find in the list"').style("width:200px")
                    # What is not changed first — loud, never silently dropped.
                    if st["gone"]:
                        ui.label(f"⚠ {_n(st['gone'])} of the set no longer exist{'s' * (st['gone'] == 1)}.") \
                            .classes("text-sm text-warning")
                    if st["repo_id"] is None:
                        ui.label("⚠ No default collection is set. Choose one in Settings, or work on one "
                                 "of these.").classes("text-sm text-warning")
                    for repo_id, name, n in st["others"]:
                        with ui.row().classes("items-center gap-2"):
                            ui.label(f"⚠ {_n(n)} in {name}: not changed. Only one collection is changed at a time.") \
                                .classes("text-sm text-warning")
                            ui.button("Work on these instead", icon="swap_horiz",
                                      on_click=lambda _, r=repo_id: (_load(r), _render_results())) \
                                .props("flat dense no-caps size=sm")
                    names = {i: name for i, name, _ in st["others"]} | {st["repo_id"]: st["repo_name"]}
                    columns = [("use", ""), ("catalog", "Catalog number"), ("taxon", "Current taxon"), ("place", "Place"),
                               ("date", "Date"), ("disp", "Disposition"), ("conf", "Confidential"),
                               *([("where", "Collection")] if st["others"] else [])]
                    table = ui.table(
                        columns=[{"name": n, "label": label, "field": n, "align": "left", "sortable": n != "use"}
                                 for n, label in columns],
                        rows=[{"id": m.co_id, "catalog": id_svc.catalog_label(m.catalog), "taxon": m.taxon_label,
                               "place": m.place or "—", "date": m.date or "—", "disp": m.disposition or "—",
                               "conf": m.confidential or "—", "out": m.co_id in st["out"],
                               "elsewhere": m.repository_id != st["repo_id"], "where": names.get(m.repository_id, "")}
                              for m in st["rows"]],
                        row_key="id",   # not the catalog number — a specimen may have none
                    ).classes("w-full bt-list").props("flat dense virtual-scroll :rows-per-page-options=[0]")
                    table.add_slot("body", _ROW)
                    table.bind_filter_from(find, "value", lambda v: v or "")

                    def _switch(e) -> None:
                        co_id, out = e.args
                        (st["out"].add if out else st["out"].discard)(co_id)
                        for row in table.rows:              # as the page shows it already
                            if row["id"] == co_id:
                                row["out"] = out
                        _count()
                    table.on("switch", _switch)

            def _count() -> None:
                excluded, n = sum(m.co_id in st["out"] for m in st["rows"]), len(_chosen())
                numbers.set_text(f"{_n(len(st['rows']))}" + (f", {excluded:,} excluded" if excluded else ""))
                what.set_text(f"{_n(n)} in {st['repo_name']} will be changed.")
                change.set_visibility(bool(n))
            _count()

        def _build_operations() -> None:
            any_permit, open_loans = bool(st["permits"]), st["loans"]
            op = ui.toggle({"ident": "Identification", "disp": "Set disposition", "move": "Reassign collection",
                            "conf": "Confidential",
                            **({"permit": "Add to permit / project"} if any_permit else {}),
                            **({"loan": "Add to loan"} if open_loans else {})},
                           value="disp").props("no-caps").classes("mt-1")

            with ui.row().classes("w-full items-center gap-2 mt-1") as ident_row:
                identify = ui.button(ADD, icon="playlist_add_check", on_click=lambda: open_new_identification(
                    session_factory, _chosen(),
                    on_saved=lambda: (_after_apply(), _refetch()))).props("no-caps color=secondary")
                add_button_help(identify)

            with ui.row().classes("w-full items-end gap-2 mt-1") as disp_row:
                disp_field = st["disposition"] = build_vocab_field(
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

        # REVIEW 0.2.1: An empty field takes the disposition away; it asks first. Does any other operation
        # here change or empty something without asking or telling?
        async def _apply_disposition(disp_field) -> None:
            co_ids = _chosen()
            if not co_ids:
                return
            if typed := disp_field["unpicked"]():
                ui.notify(f"Choose “{typed}” from the list first.", type="warning")
                return
            name = disp_field["get_value"]()
            try:
                with session_factory() as s:
                    names = {d.id: d.name for d in disposition_vocab.list(s)}
                    now = batch.dispositions_now(s, source_repository_id=st["repo_id"], co_ids=co_ids)
            except ValueError as exc:
                ui.notify(str(exc), type="negative")
                return
            lost = {names[i]: n for i, n in now.most_common() if i and names[i].lower() != (name or "").lower()}
            body = "No disposition is chosen, so the one they have now is taken away." if not name else (
                "It replaces the one they have now." if lost else "None of them has another one now.")
            if lost:
                body += " Now: " + ", ".join(f"{n:,} {was}" for was, n in lost.items()) + "."
            if not await confirm(
                    title=f"Set the disposition of {_n(len(co_ids))} to “{name}”?" if name
                    else f"Remove the disposition from {_n(len(co_ids))}?", body=body,
                    action_label="Set" if name else "Remove", action_color="negative" if lost or not name else "secondary"):
                return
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
            ui.notify(f"{'Set' if disp_id else 'Removed the'} disposition {'on' if disp_id else 'from'} "
                      f"{n} collection object(s).", type="positive")
            _after_apply(); _refetch()

        async def _apply_confidential(on: str, value: bool) -> None:
            """Asks first: a removed mark lets a record be exported, and the mark of an event
            also concerns specimens that are not in the set."""
            scope = {"source_repository_id": st["repo_id"],
                     "co_ids": _chosen()}
            what = f"{len(scope['co_ids'])} collection object(s)"
            body = ("They are then left out of every export." if value else
                    "They can then be exported, unless something else withholds them, such as "
                    "a confidential collecting event or collector.")
            if on == "events":
                try:
                    with session_factory() as s:
                        reach = batch.event_reach(s, **scope, listed=st["ids"])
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
                if n := reach.others_listed:
                    body += (f" And {n} that {'is' if n == 1 else 'are'} in your list but not to be changed "
                             "(excluded, or in another collection): the event is the same.")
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

        async def _apply_permit(permit_sel) -> None:
            if not permit_sel.value:
                ui.notify("Choose a permit or project.", type="warning")
                return
            co_ids, permit_id = _chosen(), int(permit_sel.value)
            name = permit_sel.options[permit_sel.value]
            try:
                with session_factory() as s:
                    new, excluded = permits_svc.new_of(s, permit_id, co_ids)
                there = len(co_ids) - len(new) - len(excluded)
                if new:
                    body = ["They are marked as added by you, whatever its filters say."]
                    if there:
                        body.append(f"{there:,} {'belongs' if there == 1 else 'belong'} to it already.")
                    if excluded:
                        body.append(f"{len(excluded):,} excluded there by you {'stays' if len(excluded) == 1 else 'stay'} so.")
                    if not await confirm(title=f"Add {_n(len(new))} to {name}?", body=" ".join(body), action_label="Add",
                                         action_color="secondary"):
                        return
                with session_factory() as s, s.begin():
                    new, excluded = permits_svc.new_of(s, permit_id, co_ids)
                    permits_svc.decide(s, permit_id, new, permits_svc.ADDED)
            except ValueError as exc:
                ui.notify(str(exc), type="negative")
                return
            there = len(co_ids) - len(new) - len(excluded)
            said = [f"{_n(len(new))} added to {name}."]
            if there:
                said.append(f"{there:,} {'belongs' if there == 1 else 'belong'} to it already.")
            if excluded:
                said.append(f"{len(excluded):,} excluded there by you: not added.")
            ui.notify(" ".join(said), type="warning" if excluded else "positive" if new else "info",
                      timeout=8000 if excluded else 5000)
            if "digitize_checks" in refreshers:
                refreshers["digitize_checks"]()          # its limits are fuller now

        async def _apply_loan(loan_sel) -> None:
            if not loan_sel.value:
                ui.notify("Choose a loan.", type="warning")
                return
            co_ids, loan_id, name = _chosen(), loan_sel.value, loan_sel.options[loan_sel.value]
            try:
                with session_factory() as s:            # tried, not written: it says what would be refused
                    added, problems = loans_svc.add_specimens(s, loan_id, co_ids)
                    s.rollback()
                if added:
                    body = "They are then listed as part of this loan."
                    if problems:
                        body += (f" {len(problems):,} cannot be added: " + "; ".join(problems[:3])
                                 + (" …" if len(problems) > 3 else "") + ".")
                    if not await confirm(title=f"Add {_n(added)} to {name}?", body=body, action_label="Add",
                                         action_color="secondary"):
                        return
                with session_factory() as s, s.begin():
                    added, problems = loans_svc.add_specimens(s, loan_id, co_ids)
            except ValueError as exc:
                ui.notify(str(exc), type="negative")
                return
            for text in problems[:5]:
                ui.notify(text + ".", type="warning", timeout=8000)
            if len(problems) > 5:
                ui.notify(f"{len(problems) - 5} more were not added.", type="warning", timeout=8000)
            if added:
                ui.notify(f"Added {added} collection object(s) to {name}.",
                          type="positive")

        async def _apply_move(target_sel) -> None:
            co_ids = _chosen()
            if not co_ids:
                return
            if not target_sel.value:
                ui.notify("Choose a target collection.", type="warning")
                return
            where = target_sel.options[target_sel.value]
            if not await confirm(
                    title=f"Move {_n(len(co_ids))} to {where}?",
                    body=f"They then no longer belong to {st['repo_name']}. Their catalog numbers stay as they are.",
                    action_label="Reassign", action_color="negative"):
                return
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
            moved = set(co_ids)
            st["ids"] = [i for i in st["ids"] if i not in moved]
            _refetch()

        def _refetch() -> None:
            """Re-read the set so the table reflects the applied change."""
            _load(st["repo_id"])
            _render_results()

        def on_shown() -> None:
            """Specimens, loans and permits may have been changed on other pages. Drawn anew
            only then, or a choice made here would be lost."""
            _refresh_sources()
            if not st["ids"]:
                return
            def seen() -> dict:
                return {k: v for k, v in st.items() if k not in ("ids", "out", "find", "offered", "offered_dispositions", "disposition")}
            before = seen()
            _load(st["repo_id"])
            if before != seen():
                _render_results()

        def _refresh_sources() -> None:
            with session_factory() as s:
                set_options_if_changed(source, table_export.sources(s))

        _refresh_sources()
        _render_results()
    return {"add": add, "on_shown": on_shown}
