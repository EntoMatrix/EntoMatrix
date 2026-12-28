"""The form for one permit or project (#180): conditions, limits, area and documents.

``permits_tab`` shows it in place of the permit's page. Nothing is written before Save, not
even an uploaded document.
"""
from __future__ import annotations

import copy
import json

from nicegui import ui
from sqlalchemy.exc import IntegrityError

import app.services.media as media_svc
from app.models import Permit
from app.services import permits as svc
from app.services import permit_area, saved_searches, stored_filters
from app.services.persons import USED_AS_RECORDED_BY
from app.services.taxa import format_scientific_name
from app.ui import ready_button
from app.ui.area_field import build_area_field
from app.ui.confirm_dialog import confirm
from app.ui.date_input import attach_date_validation, not_a_full_date
from app.ui.document_box import commit_documents, row_button, show_documents
from app.ui.document_box import snapshot as document_snapshot
from app.ui.dwc_help import explain
from app.ui.form_section import boxed_button, field_grid, form_section, text_field
from app.ui.people_field import build_people_field
from app.ui.permit_field import KINDS
from app.ui.taxon_search import build_taxon_search

FILTERS_HELP = ("Define filters to collect records automatically. Records that do not match the "
                "filters can still be added manually.")
_FIND_HELP = ("On: collection objects that match are found automatically.",
              "Off: only what you add counts. The filters are kept as information, and collection objects "
              "that do not fit the area or the taxa are marked.")
_EXPLORE_HELP = (
    "Finds the collection objects that match the filter set in Explore now, also those entered later.",
    "It replaces the other filters here: people, area and taxa, of a project also the time frame. Of a permit the time frame "
    "still holds, and the limits say how much may be taken. Nothing you entered is lost: remove the filter, and it holds again.",
    "To add only what is there now, use “Add from Explore” instead.")
_IN_EX = {      # what a taxon row does: (text, icon, class, its text behind the "?")
    "include": ("Include", "add_circle", "pm-in",
                "Will include a taxon and its descendants, and exclude everything that is not included."),
    "except": ("Exclude", "remove_circle", "pm-ex", "Will exclude the taxon and its descendants."),
}
# What time frame and people mean, by mode.
_ROLE = {svc.AUTO: ("collected within", "collected by any of them"),
         svc.MANUAL: ("for your information, not checked",) * 2}


LOAN = "loan"                      # a choice of "New", with a form of its own (loan_form)
_KIND_TEXT = {svc.PERMIT: "Save a PDF for a permit and add the records that are covered by it, either "
                          "manually or by the combination of area, timespan and person.",
              svc.PROJECT: "Manage a project, e.g. the list of collection objects that is included in a publication."}
# Suggested for a new entry when its kind is chosen.
_KIND_MODE = {svc.PERMIT: svc.AUTO, svc.PROJECT: svc.MANUAL}


def big_choice(options, on_pick):
    """Large buttons (key, name, icon, text), nothing preselected. Returns show(key)."""
    buttons = {}
    with ui.element("div").classes(f"pm-choice pm-choice--{len(options)}"):
        for key, name, icon, text in options:
            buttons[key] = ui.html(
                f'<span class="material-icons" aria-hidden="true">{icon}</span><span><b>{name}</b>'
                f'<small>{text}</small></span><span class="material-icons pm-chosen" '
                'aria-hidden="true">check_circle</span>', tag="button") \
                .props(f'type=button aria-pressed=false aria-label="{name}"') \
                .on("click", lambda _, k=key: on_pick(k))

    def show(chosen: str | None) -> None:
        for key, button in buttons.items():
            button.classes(**{"add" if key == chosen else "remove": "pm-choice--on"})
            button.props(f'aria-pressed={"true" if key == chosen else "false"}')
    return show


def choice_heading(build_choice):
    """The heading of a form and, below it, its large choice (``build_choice()`` renders it).
    Once chosen, the choice makes room for the form: the heading says what it is, and "Change"
    brings it back. Returns show(text, icon_html, chosen, changeable)."""
    with ui.row().classes("w-full items-center gap-2 no-wrap"):
        icon = ui.html("", tag="span").classes("pm-kind")
        label = ui.label().classes("section-label")
        change = ui.button("Change", icon="swap_horiz", on_click=lambda: (
            box.set_visibility(True), change.set_visibility(False))) \
            .props("flat dense no-caps size=sm")
    box = ui.element("div").classes("w-full")
    with box:
        build_choice()

    def show(text: str, icon_html: str, chosen: bool, changeable: bool = True) -> None:
        label.set_text(text)
        icon.set_content(icon_html)
        icon.set_visibility(bool(icon_html))
        box.set_visibility(not chosen)
        change.set_visibility(chosen and changeable)
    return show


def kind_choice(on_pick, *, with_loan: bool = False):
    """Permit or project (or loan)?"""
    return big_choice([(k, KINDS[k][0], KINDS[k][2], text) for k, text in _KIND_TEXT.items()]
                      + ([(LOAN, "Loan", "swap_horiz", "Keep track of ingoing and outgoing loans.")] if with_loan else []), on_pick)


async def confirm_project(lost: list[str]) -> bool:
    return await confirm(title="Make it a project?", action_label="Remove and make it a project",
                         body="A project has no reference number, issuing office or limits. "
                              f"This will be removed: {', '.join(lost)}.")


def _frame(header):
    """The whole section a header belongs to."""
    return header.parent_slot.parent.parent_slot.parent


def _follows(found: dict | None) -> stored_filters.OpenFilter | None:
    """A copy that takes along what is merged or renamed while the form is open."""
    return None if found is None else stored_filters.OpenFilter(copy.deepcopy(found))


def _plain(found: dict | None) -> dict | None:
    """The filter alone, to store or to compare."""
    return None if found is None else {k: v for k, v in found.items() if k != "changed"}


def build_permit_form(session_factory, permit_id: int | None, *, on_saved, on_cancel,
                      on_deleted, explore_filter, on_loan=None, kind_first: str | None = None) -> dict:
    """Render into the current context. Returns {has_changes}. A new entry may become a loan
    (``on_loan``), or come from there with its kind chosen (``kind_first``).
    ``explore_filter()``: the filter set in Explore now, None without one."""
    with session_factory() as s:
        p = s.get(Permit, permit_id) if permit_id is not None else None
        was = {name: getattr(p, name, None) or "" for name in (
            "title", "type", "reference_number", "issued_by", "date_from", "date_to", "remarks")}
        kind: list[str | None] = [p.kind if p else None]
        mode = [p.mode if p else svc.AUTO]
        area_was = permit_area.stored(p.area_wkt, p.area_name, p.area_source) \
            if p and p.area_wkt else None
        people_names = [x.person.full_name for x in p.people] if p else []
        taxa = [(t.kind, t.taxon_id, format_scientific_name(t.taxon) if t.taxon else "", t.maximum)
                for t in p.taxa] if p else []
        documents = [{"id": d.id, "name": d.media.original_filename or d.media.relative_path}
                     for d in p.documents] if p else []
        types = svc.known_types(s)
        # A filter of Explore, now and as it was: both follow a merge or a new name on another page, as the stored one does.
        found_by, found_by_was = ([_follows(json.loads(p.explore_filter)) if p and p.explore_filter else None] for _ in range(2))
    rows: list[dict] = []              # {"kind", "taxon", "maximum", "box"}

    # ── taxa ─────────────────────────────────────────────────────────────────

    def _add_taxon(row_kind: str, taxon_id=None, label="", maximum=None) -> None:
        row: dict = {"kind": row_kind}

        def _switch() -> None:
            row["kind"] = "except" if row["kind"] == "include" else "include"
            _show_row(row)
            _check()
        with taxa_box, ui.element("div").classes("pm-taxon") as row["box"]:
            row["button"] = boxed_button("", "", _switch)
            row["taxon"] = build_taxon_search(session_factory, initial_taxon_id=taxon_id, initial_label=label,
                                              placeholder="taxon, with everything in it")
            row["maximum"] = ui.number("at most (collection objects)", value=maximum, min=1,
                                       precision=0, format="%d").props("outlined dense")
            row_button("close", "Remove row", lambda: (rows.remove(row), row["box"].delete(), _check()))
        rows.append(row)
        _show_row(row)

    def _show_row(row: dict) -> None:
        """What it does with its taxon; only what a permit includes can have a limit."""
        text, icon, look, says = _IN_EX[row["kind"]]
        row["button"].set_text(text)
        row["button"].props(f'icon={icon} aria-label="{text}, click to switch"').classes(add=look, remove="pm-in pm-ex")
        explain(row["button"], text, says, "Click to switch.")
        row["maximum"].set_visibility(kind[0] != svc.PROJECT and row["kind"] == "include")

    def _maximum(row: dict) -> int | None:
        value = row["maximum"].value if row["kind"] == "include" else None
        return int(value) if value is not None else None

    # ── the form ─────────────────────────────────────────────────────────────

    marked: dict = {}

    def _choice() -> None:
        marked["show"] = kind_choice(lambda k: _pick_kind(k), with_loan=permit_id is None)
    show_heading = choice_heading(_choice)
    with ui.element("div").classes("ce-form pm-form") as form:
        header, body = form_section("Permit", "gavel")
        kind_icon, kind_name = header.parent_slot.parent.default_slot.children[:2]
        with body, field_grid("pm-g4"):
            title = text_field("title *", value=was["title"])
            type_ = text_field("kind, e.g. collecting permit", value=was["type"], autocomplete=types)
            number = text_field("reference no.", value=was["reference_number"])
            issued_by = text_field("issued by", value=was["issued_by"])

        header, conditions = form_section("Filters", "filter_alt", help=FILTERS_HELP)
        with header:
            find = explain(ui.switch("Find collection objects by these filters", on_change=lambda e: _set_mode(
                svc.AUTO if e.value else svc.MANUAL)).props("dense").classes("text-sm"),
                "Find by these filters", *_FIND_HELP)
            explain(boxed_button("Use filter set from Explore", "travel_explore", lambda: _use_explore()),
                    "Use filter set from Explore", *_EXPLORE_HELP)
        parts: dict = {}                    # the sections one of the two kinds of filter needs
        with conditions, ui.element("div").classes("pm-pair") as pair:
            header, body = form_section("Time frame", "event")
            parts["time"] = _frame(header)
            with header:
                date_role = ui.label().classes("text-xs").style("color:var(--tp-base-soft)")
            with body, field_grid("pm-g2"):
                first = text_field("from", value=was["date_from"], placeholder="2026-04-01")
                last = text_field("to", value=was["date_to"], placeholder="2026-10-31")
                attach_date_validation(first)
                attach_date_validation(last)
            header, body = form_section("From Explore", "travel_explore")
            parts["explore"] = _frame(header)
            with header:
                boxed_button("Remove filter", "close", lambda: (found_by.__setitem__(0, None), _show_filters(), _check()))
            with body:
                explore_words = ui.label().classes("text-sm")
            header, body = form_section("People", "person")
            parts["people"] = _frame(header)
            with header:
                people_role = ui.label().classes("text-xs").style("color:var(--tp-base-soft)")
            with body:
                people = build_people_field(session_factory, "person", further_label="or this person",
                                            used_in=USED_AS_RECORDED_BY)
                people["set_value"](None, people_names)
        with conditions:
            header, body = form_section("Area", "map")
            parts["area"] = _frame(header)
            with body:
                area_field = build_area_field(session_factory, value=area_was)
                area = area_field["value"]
            header, body = form_section("Taxa and limits", "account_tree")
            taxa_name = header.parent_slot.parent.default_slot.children[1]
            parts["taxa"] = _frame(header)
            with body:
                taxa_box = ui.element("div").classes("ce-grid ce-g1")
                with ui.row().classes("items-center gap-2"):
                    boxed_button("Add taxon", "add", lambda: _add_taxon("include"))
                    taxa_hint = ui.label().classes("text-sm").style("color:var(--tp-base-soft)")
        _, document_box = form_section("Documents", "picture_as_pdf")
        remarks = ui.textarea("remarks", value=was["remarks"]) \
            .props("outlined dense autogrow rows=1").classes("w-full")

    with ui.row().classes("w-full items-center gap-3 mt-3 no-wrap"):
        if permit_id is not None:
            ui.button("Delete", icon="delete", on_click=lambda: _delete()) \
                .props("flat no-caps color=negative")
        ui.space()
        with ui.element("div") as note_box:
            note = ready_button.ready_note(lambda: None)
        ui.button("Cancel", on_click=on_cancel).props("flat no-caps")
        save = ui.button("Save", icon="save", on_click=lambda: _save()).props("no-caps") \
            .classes("btn-save")
    outlines = ready_button.field_outlines(".pm-form")

    async def _pick_kind(value: str) -> None:
        if value == kind[0]:
            _show_kind()                    # looked at the choice, and stays with it
            return
        if value == LOAN:
            await on_loan()
            return
        if value == svc.PROJECT:
            lost = svc.permit_only(type_.value, number.value, issued_by.value, map(_maximum, rows))
            if lost and not await confirm_project(lost):
                return
            # A project shows none of its own filters beside one from Explore: what is half entered would be in the way.
            if found_by[0] and (half := next((b for b in _blockers() if b["what"] != "title"), None)):
                ui.notify(half["text"], type="warning")
                _show_kind()
                return
            for field in (type_, number, issued_by):
                field.set_value("")
            for row in rows:
                row["maximum"].set_value(None)
        first_choice = permit_id is None and kind[0] is None
        # A new entry follows the suggestion until the user has chosen a mode.
        if permit_id is None and not found_by[0] and (first_choice or mode[0] == _KIND_MODE[kind[0]]):
            _set_mode(_KIND_MODE[value])
        kind[0] = value
        _show_kind()
        _check()
        if first_choice:
            start[0], found_by_was[0] = _snapshot(), _follows(_plain(found_by[0]))
        if not (title.value or "").strip():
            ready_button.focus_field("title")

    def _show_kind() -> None:
        """Only what a permit, or a project, has; nothing before the choice."""
        k = kind[0]
        marked["show"](k)
        show_heading(("Edit " if permit_id is not None else "New ") + k if k
                     else "New: permit, project or loan?" if permit_id is None
                     else "Is this a permit or a project?",
                     f'<span class="material-icons" aria-hidden="true">{KINDS[k][2]}</span>' if k else "",
                     k is not None)
        for part in (form, save, note_box):
            part.set_visibility(k is not None)
        if k is None:
            return
        form.classes(**{"add" if k == svc.PROJECT else "remove": "pm-form--project"})
        kind_name.set_text(KINDS[k][0])
        kind_icon.props(f"name={KINDS[k][2]}")
        permit = k == svc.PERMIT
        for field in (type_, number, issued_by):
            field.set_visibility(permit)
        for row in rows:
            _show_row(row)
        _show_filters()

    # REVIEW 0.2.1: Replaces all other conditions by the filter from Explore. Is anything lost without a word,
    # or saved although it no longer shows (kind changed, Cancel, switching back)?
    def _use_explore() -> None:
        new = explore_filter()
        if new is None:
            ui.notify("Nothing is filtered in Explore yet.", type="info")
            return
        # What is half entered would be hidden then, and in the way of Save.
        if half := next((b for b in _blockers() if b["what"] != "title"), None):
            ui.notify(half["text"], type="warning")
            return
        try:
            with session_factory() as s:
                saved_searches.refuse_what_is_not_found_again(s, new["groups"], svc.NOT_BY_A_LIST)
        except ValueError as exc:
            ui.notify(str(exc), type="warning", timeout=8000)
            return
        found_by[0] = _follows(new)
        _set_mode(svc.AUTO)
        _show_filters()
        _check()

    def _show_filters() -> None:
        """Its own filters, or the one from Explore; of a permit the time frame and the limits stay."""
        permit, other = kind[0] != svc.PROJECT, found_by[0]
        for name, shown in (("explore", bool(other)), ("time", permit or not other), ("people", not other),
                            ("area", not other), ("taxa", permit or not other)):
            parts[name].set_visibility(shown)
        pair.classes(**{"add" if other and not permit else "remove": "pm-pair--one"})
        if other:
            with session_factory() as s:
                words, lost = svc.explore_words(s, other)
            explore_words.set_text(words + (". This names something that no longer exists, so nothing is found: "
                                            "set it again." if lost else ""))
            explore_words.style("color:" + ("var(--tp-danger)" if lost else "inherit"))
        taxa_name.set_text(("Limits" if other else "Taxa and limits") if permit else "Taxa")
        taxa_hint.set_text("Only rows with a number count: at most so many of what the filter finds." if other else
                           "No taxon: all taxa." + (" No number: no limit. A number without a taxon limits all "
                                                    "collection objects together." if permit else ""))
        date_role.set_text(_ROLE[mode[0]][0])

    def _set_mode(value: str) -> None:
        mode[0] = value
        find.value = value == svc.AUTO
        date_role.set_text(_ROLE[value][0])
        people_role.set_text(_ROLE[value][1])

    # ── state ────────────────────────────────────────────────────────────────

    def _snapshot() -> tuple:
        return (kind[0], mode[0], *((f.value or "").strip() for f in (
                    title, type_, number, issued_by, first, last, remarks)),
                people["get_value"](), (area() and area().wkt),
                document_snapshot(documents),
                tuple((r["kind"], r["taxon"]["taxon_id"], r["taxon"]["unpicked"](), _maximum(r))
                      for r in rows if not _is_empty(r)))

    def _is_empty(row: dict) -> bool:
        return row["taxon"]["taxon_id"] is None and not row["taxon"]["unpicked"]() \
            and _maximum(row) is None

    def _blockers() -> list[dict]:
        out = []
        if not (title.value or "").strip():
            out.append({"what": "title", "text": "Title is missing"})
        if region := area_field["unpicked"]():
            out.append({"what": "area", "text": f"Choose the region “{region}” from the list, or empty the field"})
        dates = {"from": first.value, "to": last.value}
        short = [{"what": w, "text": t} for w, v in dates.items() if (t := not_a_full_date(v, w))]
        out += short
        if not short and first.value and last.value and first.value.strip() > last.value.strip():
            out.append({"what": "to", "text": "“to” is before “from”"})
        ids = [i for r in rows if (i := r["taxon"]["taxon_id"]) not in (None, -1)]
        if len(ids) != len(set(ids)):
            out.append({"what": "taxon", "text": "The same taxon is in the list twice"})
        for row in rows:
            typed = row["taxon"]["unpicked"]()
            if row["kind"] == "except" and row["taxon"]["taxon_id"] is None and not typed \
                    and row["maximum"].value is not None:
                out.append({"what": "taxon", "text": "Pick the taxon to exclude, or remove the row"})
            if typed or row["taxon"]["taxon_id"] == -1:
                out.append({"what": "taxon",
                            "text": f"Pick “{typed}” from the list, or empty the field"
                            if typed else "A taxon is still being fetched"})
        return out

    def _check() -> None:
        if found_by[0] and found_by[0].pop("changed", False):
            _show_filters()
        blockers = _blockers()
        empty = [label for label, value in (("from", first.value), ("to", last.value),
                                            ("person", people["get_value"]())) if not value]
        nothing = mode[0] == svc.AUTO and not found_by[0] and len(empty) == 3 and not area() and not any(
            r["taxon"]["taxon_id"] for r in rows)
        if found_by[0]:
            empty = [e for e in empty if e != "person"]
        if kind[0] == svc.PROJECT:      # nothing depends on them there
            empty = []
        look, text = ready_button.summary(blockers, empty, in_view=True)
        if nothing and not blockers:
            look, text = "recommended", "Without a filter nothing is found"
        note(save, look, text, False)
        outlines([b["what"] for b in blockers if b["what"] in ("title", "from", "to")], empty)

    # REVIEW 0.2.1: What is hidden for the chosen kind must not be stored, and what is stored must be visible.
    def _save() -> None:
        problem = next(iter(_blockers()), None)
        if problem:
            ui.notify(problem["text"], type="warning")
            if problem["what"] in ("title", "from", "to"):
                ready_button.focus_field(problem["what"])
            return
        used = [r for r in rows if not _is_empty(r)]
        unlink, place = [], area()
        try:
            with session_factory() as s, s.begin():
                saved = svc.save_permit(s, permit_id, svc.PermitInput(
                    title=title.value, kind=kind[0], mode=mode[0], type=type_.value,
                    reference_number=number.value, issued_by=issued_by.value,
                    date_from=first.value, date_to=last.value, remarks=remarks.value,
                    area_wkt=place and place.wkt, area_name=place and place.name,
                    area_source=place and place.source,
                    people=people["commit"](s), explore_filter=_plain(found_by[0]),
                    include=[svc.TaxonRow(r["taxon"]["taxon_id"], _maximum(r))
                             for r in used if r["kind"] == "include"],
                    excepted=[r["taxon"]["taxon_id"] for r in used if r["kind"] == "except"]))
                unlink = commit_documents(s, documents, saved.documents, saved.id, svc)
                saved_id = saved.id
        except IntegrityError:
            ui.notify("Not saved: a taxon or person of this permit was merged or deleted in the "
                      "meantime. Pick it again.", type="negative", timeout=8000)
            return
        except Exception as exc:
            ui.notify(f"Not saved: {exc}", type="negative", timeout=8000)
            return
        media_svc.delete_unused_files(session_factory, unlink)
        ui.notify("Saved.", type="positive")
        on_saved(saved_id)

    async def _delete() -> None:
        if not await confirm(title=f"Delete “{was['title']}”?", action_label="Delete",
                             body="Its filters, limits and your decisions are lost. "
                                  "No collection object is changed."):
            return
        with session_factory() as s, s.begin():
            files = svc.delete_permit(s, permit_id)
        media_svc.delete_unused_files(session_factory, files)
        on_deleted()

    _set_mode(mode[0])
    show_documents(document_box, documents)
    for row_kind, taxon_id, label, maximum in taxa:
        _add_taxon(row_kind, taxon_id, label, maximum)
    if not taxa:
        _add_taxon("include")
    _show_kind()
    _check()
    ui.timer(0.5, _check)
    start = [_snapshot()]
    if kind_first:
        ui.timer(0, lambda: _pick_kind(kind_first), once=True)
    return {"has_changes": lambda: _snapshot() != start[0] or _plain(found_by[0]) != _plain(found_by_was[0])}
