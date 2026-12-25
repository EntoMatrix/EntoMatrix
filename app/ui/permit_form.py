"""The form for one permit or project (#180): conditions, limits, area and documents.

``permits_tab`` shows it in place of the permit's page. Nothing is written before Save, not
even an uploaded document.
"""
from __future__ import annotations

from nicegui import ui
from sqlalchemy.exc import IntegrityError

import app.services.media as media_svc
from app.models import Permit
from app.services import permits as svc
from app.services import permit_area
from app.services.persons import USED_AS_RECORDED_BY
from app.services.taxa import format_scientific_name
from app.ui import dialog_keys, ready_button
from app.ui.confirm_dialog import confirm
from app.ui.date_input import attach_date_validation
from app.ui.document_box import commit_documents, drop_zone, row_button, show_documents
from app.ui.document_box import snapshot as document_snapshot
from app.ui.form_section import boxed_button, field_grid, form_section, text_field
from app.ui.people_field import build_people_field
from app.ui.permit_field import KINDS
from app.ui.taxon_search import build_taxon_search

_MODES = (
    (svc.AUTO, "Find automatically", "By time frame, people, area and taxa below. You can still "
                                     "add or exclude single specimens."),
    (svc.MANUAL, "Add manually", "Only what you add counts. Specimens that do not fit the area "
                                 "or the taxa are marked."),
)
# What time frame and people mean, by mode.
_ROLE = {svc.AUTO: ("collected within", "collected by any of them"),
         svc.MANUAL: ("for your information, not checked",) * 2}


LOAN = "loan"                      # a choice of "New", with a form of its own (loan_form)
_KIND_TEXT = {svc.PERMIT: "What you are allowed to do: reference number, who issued it, limits.",
              svc.PROJECT: "Why specimens belong together: a study, a site, a book."}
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
                      + ([(LOAN, "Loan", "swap_horiz", "Specimens that are away for a while: lent "
                           "to somebody, or to you.")] if with_loan else []), on_pick)


async def confirm_project(lost: list[str]) -> bool:
    return await confirm(title="Make it a project?", action_label="Remove and make it a project",
                         body="A project has no reference number, issuing office or limits. "
                              f"This will be removed: {', '.join(lost)}.")


def build_permit_form(session_factory, permit_id: int | None, *, on_saved, on_cancel,
                      on_deleted, on_loan=None, kind_first: str | None = None) -> dict:
    """Render into the current context. Returns {has_changes}. A new entry may become a loan
    (``on_loan``), or come from there with its kind chosen (``kind_first``)."""
    with session_factory() as s:
        p = s.get(Permit, permit_id) if permit_id is not None else None
        was = {name: getattr(p, name, None) or "" for name in (
            "title", "type", "reference_number", "issued_by", "date_from", "date_to", "remarks")}
        kind: list[str | None] = [p.kind if p else None]
        mode = [p.mode if p else svc.AUTO]
        area: dict = {"wkt": p.area_wkt, "name": p.area_name} if p and p.area_wkt else {}
        people_names = [x.person.full_name for x in p.people] if p else []
        taxa = [(t.kind, t.taxon_id, format_scientific_name(t.taxon) if t.taxon else "", t.maximum)
                for t in p.taxa] if p else []
        documents = [{"id": d.id, "name": d.media.original_filename or d.media.relative_path}
                     for d in p.documents] if p else []
        types = svc.known_types(s)
    rows: list[dict] = []              # {"kind", "taxon", "maximum", "box"}

    # ── area and documents ───────────────────────────────────────────────────

    def _show_area() -> None:
        area_box.clear()
        with area_box:
            if area:
                info = permit_area.from_wkt(area["wkt"])
                with ui.row().classes("w-full items-center gap-2 no-wrap"):
                    ui.icon("polyline", size="20px").style("color:var(--tp-secondary)")
                    with ui.column().classes("gap-0 min-w-0"):
                        ui.label(area["name"]).classes("ellipsis w-full")
                        ui.label(area.get("summary") or info.summary).classes("text-xs") \
                            .style("color:var(--tp-base-soft)")
                    ui.space()
                    row_button("close", "Remove area", lambda: (area.clear(), _show_area()))
                return
            drop_zone("Drop a file here or click: GeoPackage, Shapefile (.zip), GeoJSON, KML",
                       ",".join(permit_area.SUFFIXES), _area_file)
            ui.button("Paste WKT", on_click=_paste_wkt).props("flat dense no-caps size=sm") \
                .classes("self-start")

    def _set_area(info) -> None:
        area.update(wkt=info.wkt, name=info.name, summary=info.summary)
        _show_area()

    def _area_file(name: str, data: bytes) -> None:
        try:
            _set_area(permit_area.from_file(data, name))
        except permit_area.AreaError as exc:
            ui.notify(str(exc), type="negative", timeout=10000, close_button=True)

    def _paste_wkt() -> None:
        # In the form, not in the area box: that one is emptied when the area arrives.
        with form, ui.dialog() as dlg, ui.card().style("width:560px; max-width:95vw"):
            ui.label("Paste WKT").classes("section-label")
            ui.label("Longitude and latitude in WGS 84. For another coordinate system write its "
                     "number in front: SRID=25832;POLYGON (…)").classes("text-sm") \
                .style("color:var(--tp-base-soft)")
            text = ui.textarea("WKT").props("outlined dense autofocus").classes("w-full")
            problem = ui.label().classes("text-sm").style("color:var(--tp-danger)")

            def _use() -> None:
                try:
                    _set_area(permit_area.from_wkt(text.value or ""))
                except permit_area.AreaError as exc:
                    problem.set_text(str(exc))
                else:
                    dlg.close()

            with ui.row().classes("w-full justify-end gap-2"):
                ui.button("Cancel", on_click=dlg.close).props("flat no-caps")
                ui.button("Use", on_click=_use).props("no-caps").classes(
                    f"btn-save {dialog_keys.ENTER}")
        dlg.on_value_change(lambda e: dlg.delete() if not e.value else None)
        dlg.open()

    # ── taxa ─────────────────────────────────────────────────────────────────

    def _add_taxon(row_kind: str, taxon_id=None, label="", maximum=None) -> None:
        row: dict = {"kind": row_kind}
        with (include_box if row_kind == "include" else except_box):
            with ui.element("div").classes("pm-taxon") as row["box"]:
                row["taxon"] = build_taxon_search(
                    session_factory, initial_taxon_id=taxon_id, initial_label=label,
                    placeholder="taxon, with everything in it" if row_kind == "include"
                    else "except this taxon, with everything in it")
                if row_kind == "include":
                    row["maximum"] = ui.number("at most (specimens)", value=maximum, min=1,
                                               precision=0, format="%d").props("outlined dense")
                    row["maximum"].set_visibility(kind[0] != svc.PROJECT)
                row_button("close", "Remove row", lambda: (rows.remove(row), row["box"].delete()))
        rows.append(row)

    def _maximum(row: dict) -> int | None:
        field = row.get("maximum")
        return int(field.value) if field is not None and field.value is not None else None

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

        _, body = form_section("Which specimens", "playlist_add_check")
        with body:
            mode_buttons = {}
            for key, name, text in _MODES:
                with ui.element("div").classes("pm-mode").on(
                        "click", lambda _, k=key: _set_mode(k)) as mode_buttons[key]:
                    ui.icon("radio_button_unchecked", size="20px").classes("pm-radio")
                    with ui.column().classes("gap-0"):
                        ui.label(name).classes("font-medium")
                        ui.label(text).classes("text-sm").style("color:var(--tp-base-soft)")
                mode_buttons[key].props(f'role=radio tabindex=0 aria-label="{name}"').on(
                    "keydown.space.prevent", lambda _, k=key: _set_mode(k))

        with ui.element("div").classes("pm-pair"):
            header, body = form_section("Time frame", "event")
            with header:
                date_role = ui.label().classes("text-xs").style("color:var(--tp-base-soft)")
            with body, field_grid("pm-g2"):
                first = text_field("from", value=was["date_from"], placeholder="2026-04-01")
                last = text_field("to", value=was["date_to"], placeholder="2026-10-31")
                attach_date_validation(first)
                attach_date_validation(last)
            header, body = form_section("People", "person")
            with header:
                people_role = ui.label().classes("text-xs").style("color:var(--tp-base-soft)")
            with body:
                people = build_people_field(session_factory, "person", further_label="or this person",
                                            used_in=USED_AS_RECORDED_BY)
                people["set_value"](None, people_names)

        with ui.element("div").classes("pm-pair"):
            _, area_box = form_section("Area", "map")
            _, document_box = form_section("Documents", "picture_as_pdf")

        header, body = form_section("Taxa and limits", "account_tree")
        taxa_name = header.parent_slot.parent.default_slot.children[1]
        with body:
            include_box = ui.element("div").classes("ce-grid ce-g1")
            except_box = ui.element("div").classes("ce-grid ce-g1")
            with ui.row().classes("items-center gap-2"):
                boxed_button("Add taxon", "add", lambda: _add_taxon("include"))
                boxed_button("Except a taxon", "remove", lambda: _add_taxon("except"))
                taxa_hint = ui.label().classes("text-sm") \
                    .style("color:var(--tp-base-soft)")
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
            for field in (type_, number, issued_by):
                field.set_value("")
            for row in rows:
                if "maximum" in row:
                    row["maximum"].set_value(None)
        first_choice = permit_id is None and kind[0] is None
        # A new entry follows the suggestion until the user has chosen a mode.
        if permit_id is None and (first_choice or mode[0] == _KIND_MODE[kind[0]]):
            _set_mode(_KIND_MODE[value])
        kind[0] = value
        _show_kind()
        _check()
        if first_choice:
            start[0] = _snapshot()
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
        for field in (type_, number, issued_by, *(r["maximum"] for r in rows if "maximum" in r)):
            field.set_visibility(permit)
        taxa_name.set_text("Taxa and limits" if permit else "Taxa")
        taxa_hint.set_text("No taxon: all taxa." + (
            " No number: no limit. A number without a taxon limits all specimens together."
            if permit else ""))

    def _set_mode(value: str) -> None:
        mode[0] = value
        for key, box in mode_buttons.items():
            on = key == value
            box.classes(**{"add" if on else "remove": "pm-mode--on"})
            box.props(f'aria-checked={"true" if on else "false"}')
            box.default_slot.children[0].props(
                f'name={"radio_button_checked" if on else "radio_button_unchecked"}')
        date_role.set_text(_ROLE[value][0])
        people_role.set_text(_ROLE[value][1])

    # ── state ────────────────────────────────────────────────────────────────

    def _snapshot() -> tuple:
        return (kind[0], mode[0], *((f.value or "").strip() for f in (
                    title, type_, number, issued_by, first, last, remarks)),
                people["get_value"](), area.get("wkt"),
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
        for row in rows:
            typed = row["taxon"]["unpicked"]()
            if typed or row["taxon"]["taxon_id"] == -1:
                out.append({"what": "taxon",
                            "text": f"Pick “{typed}” from the list, or empty the field"
                            if typed else "A taxon is still being fetched"})
        return out

    def _check() -> None:
        blockers = _blockers()
        empty = [label for label, value in (("from", first.value), ("to", last.value),
                                            ("person", people["get_value"]())) if not value]
        nothing = mode[0] == svc.AUTO and len(empty) == 3 and not area and not any(
            r["taxon"]["taxon_id"] for r in rows)
        if kind[0] == svc.PROJECT:      # nothing depends on them there
            empty = []
        look, text = ready_button.summary(blockers, empty, in_view=True)
        if nothing and not blockers:
            look, text = "recommended", "Without a condition nothing is found"
        note(save, look, text, False)
        outlines(["title"] if not (title.value or "").strip() else [], empty)

    def _save() -> None:
        problem = next(iter(_blockers()), None)
        if problem:
            ui.notify(problem["text"], type="warning")
            if problem["what"] == "title":
                ready_button.focus_field("title")
            return
        used = [r for r in rows if not _is_empty(r)]
        unlink = []
        try:
            with session_factory() as s, s.begin():
                saved = svc.save_permit(s, permit_id, svc.PermitInput(
                    title=title.value, kind=kind[0], mode=mode[0], type=type_.value,
                    reference_number=number.value, issued_by=issued_by.value,
                    date_from=first.value, date_to=last.value, remarks=remarks.value,
                    area_wkt=area.get("wkt"), area_name=area.get("name"),
                    people=people["commit"](s),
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
                             body="Its conditions, limits and your decisions are lost. "
                                  "No specimen is changed."):
            return
        with session_factory() as s, s.begin():
            files = svc.delete_permit(s, permit_id)
        media_svc.delete_unused_files(session_factory, files)
        on_deleted()

    _set_mode(mode[0])
    _show_area()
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
    return {"has_changes": lambda: _snapshot() != start[0]}
