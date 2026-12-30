"""The form for one loan (#186), outgoing or incoming; ``permits_tab`` shows it.

Nothing is written before Save, not even an uploaded document or a specimen added here.
"""
from __future__ import annotations

from nicegui import ui

import app.services.media as media_svc
from app.models import CollectionObject, Loan
from app.services import loans as svc
from app.services.persons import USED_AS_CONTACT
from app.ui import document_box, ready_button
from app.ui.confirm_dialog import confirm
from app.ui.date_input import append_today_pin, attach_date_validation, not_a_full_date
from app.ui.document_box import row_button
from app.ui.form_section import boxed_button, field_grid, form_section, text_field
from app.ui.loan_field import DIRECTIONS, io_html
from app.ui.permit_form import LOAN, big_choice, choice_heading, kind_choice
from app.ui.person_field import build_person_field
from app.ui.record_search import build_record_search
from app.ui.repository_field import build_repository_field

# Whose use counts for the names offered first.
_USED = (("loan", "person_id"), *USED_AS_CONTACT)
_PLAIN = ("reference_number", "purpose", "date_start", "date_due", "remarks")


def build_loan_form(session_factory, loan_id: int | None, *, on_saved, on_cancel, on_deleted,
                    on_other_kind=None) -> dict:
    """Render into the current context. Returns {has_changes}. ``on_other_kind(kind)``: a new
    entry is to be a permit or project after all."""
    with session_factory() as s:
        loan = s.get(Loan, loan_id) if loan_id is not None else None
        was = {n: getattr(loan, n, None) or "" for n in _PLAIN}
        was |= {"contents": tuple(svc.contents(s, loan_id)) if loan else (),
                "collection": loan.repository.collection_full_name if loan and loan.repository else None,
                "person": loan.person.full_name if loan and loan.person else None}
        documents = [{"id": d.id, "name": d.media.original_filename or d.media.relative_path}
                     for d in loan.documents] if loan else []
        direction: list[str | None] = [loan.direction if loan else None]
        fixed_collection = bool(loan and loan.direction == svc.IN and loan.specimens)
        title = svc.view(s, loan_id).title if loan else ""
    staged: list[tuple[int, str]] = []       # specimens added to a new outgoing loan
    f: dict = {}                             # the fields of the direction shown

    marked: dict = {}

    def _choice() -> None:
        if loan_id is None:             # the direction of a loan never changes later
            kind_choice(lambda k: on_other_kind(k) if k != LOAN else None, with_loan=True)(LOAN)
            ui.element("div").style("height:10px")
            marked["show"] = big_choice([(d, *DIRECTIONS[d]) for d in DIRECTIONS],
                                        lambda d: _pick_direction(d))
    show_heading = choice_heading(_choice)

    def _show_direction() -> None:
        d = direction[0]
        if loan_id is None:
            marked["show"](d)
        name = f"{DIRECTIONS[d][0].lower()} loan" if d else "loan: outgoing or incoming?"
        show_heading(("New " if loan_id is None else "Edit ") + name, io_html(d) if d else "",
                     d is not None, changeable=loan_id is None)
    form = ui.element("div").classes("ce-form pm-form loan-form")

    with ui.row().classes("w-full items-center gap-3 mt-3 no-wrap"):
        if loan_id is not None:
            ui.button("Delete", icon="delete", on_click=lambda: _delete()) \
                .props("flat no-caps color=negative")
        ui.space()
        with ui.element("div") as note_box:
            note = ready_button.ready_note(lambda: None)
        ui.button("Cancel", on_click=on_cancel).props("flat no-caps")
        save = ui.button("Save", icon="save", on_click=lambda: _save()).props("no-caps") \
            .classes("btn-save")
    outlines = ready_button.field_outlines(".loan-form")

    def _values() -> dict:
        if not f:
            return dict(was)
        return {**{n: (f[n].value or "") if n in f else was[n] for n in _PLAIN},
                "contents": _contents() if "lines" in f else was["contents"],
                "collection": f["collection"]["get_value"](), "person": f["person"]["get_value"]()}

    def _contents() -> tuple:
        """The lines as typed, empty ones left out; ``check_lines`` judges them."""
        typed = ((r["count"].value, r["what"].value or "") for r in f["lines"])
        return tuple((n, what) for n, what in typed if n is not None or what.strip())

    def _add_line(count: int | None = None, what: str | None = None) -> None:
        row: dict = {}
        with f["lines_box"], ui.element("div").classes("ce-grid ce-line") as row["box"]:
            # No min or precision: Quasar would change what was typed, check_lines refuses it instead.
            row["count"] = ui.number("number of collection objects", value=count).props("outlined dense")
            row["what"] = text_field("description, e.g. unidentified beetles", value=what or "")
            row_button("close", "Remove line", lambda: _remove_line(row))
        f["lines"].append(row)

    def _remove_line(row: dict) -> None:
        f["lines"].remove(row)
        row["box"].delete()
        if not f["lines"]:
            _add_line()

    def _show_total() -> None:
        try:
            total = sum(n for n, _ in svc.check_lines(_contents()))
        except ValueError:
            f["total"].set_text("")             # said at Save
            return
        f["total"].set_text(f"{total:,} collection object{'s' if total != 1 else ''}" if total else "")

    def _bad_line() -> str | None:
        if direction[0] != svc.IN:
            return None
        try:
            svc.check_lines(_contents())
        except ValueError as exc:
            return str(exc)
        return None

    def _pick_direction(value: str) -> None:
        """Only while the loan is new. What both kinds have stays as entered."""
        if value == direction[0]:
            _show_direction()               # looked at the choice, and stays with it
            return
        was_empty = direction[0] is None
        was.update(_values())
        direction[0] = value
        _draw()
        if was_empty:
            start[0] = _snapshot()

    def _draw() -> None:
        incoming = direction[0] == svc.IN
        _show_direction()
        for part in (form, save, note_box):
            part.set_visibility(direction[0] is not None)
        form.clear()
        f.clear()
        if direction[0] is None:
            return
        with form:
            _, body = form_section("From which collection" if incoming else "To whom",
                                   "museum" if incoming else "person")
            with body, field_grid("ce-g3" if incoming else "ce-g11"):
                def _collection():
                    f["collection"] = build_repository_field(
                        session_factory, "collection *" if incoming else "collection",
                        exclude_default=True, initial_value=was["collection"], classes="w-full")
                    if fixed_collection:
                        f["collection"]["set_readonly"](True)
                        f["collection"]["element"].tooltip(
                            "Collection objects of this collection are in the loan, so it cannot change.")

                def _person():
                    f["person"] = build_person_field(
                        session_factory, "contact person" if incoming else "person",
                        used_in=_USED, initial_value=was["person"], classes="w-full")
                for part in (_collection, _person) if incoming else (_person, _collection):
                    part()
                f["reference_number"] = text_field(
                    "their loan no." if incoming else "loan no.", value=was["reference_number"])
                if not incoming:
                    f["purpose"] = text_field("purpose, e.g. identification", value=was["purpose"])
            header, body = form_section("Dates", "event")
            with header:
                ui.label("Without a due date it is never overdue.").classes("text-xs pm-soft")
            with body, field_grid("ce-g3"):
                f["date_start"] = text_field("received" if incoming else "sent",
                                             value=was["date_start"], placeholder="YYYY-MM-DD")
                append_today_pin(f["date_start"])
                f["date_due"] = text_field("due back", value=was["date_due"],
                                           placeholder="YYYY-MM-DD")
                for field in (f["date_start"], f["date_due"]):
                    attach_date_validation(field)
            if incoming:
                header, body = form_section("Contents", "inventory_2")
                with header:
                    ui.label("The total shows how much is left to digitize.").classes("text-xs pm-soft")
                with body:
                    f["lines"] = []
                    f["lines_box"] = ui.element("div").classes("ce-grid ce-g1")
                    for line in was["contents"] or ((None, ""),):
                        _add_line(*line)
                    with ui.row().classes("w-full items-center mt-2 no-wrap"):
                        boxed_button("Add line", "add", lambda: (_add_line(), _check()))
                        ui.space()
                        f["total"] = ui.label()
            elif loan_id is None:
                _, body = form_section("Collection objects", "playlist_add")
                with body:
                    f["number"], f["add"] = build_record_search(session_factory, _stage)
                    f["staged"] = ui.element("div").classes("w-full")
                    _show_staged()
            _, body = form_section("Documents", "picture_as_pdf")
            document_box.show_documents(body, documents)
            f["remarks"] = ui.textarea("remarks", value=was["remarks"]) \
                .props("outlined dense autogrow rows=1").classes("w-full")

    def _lent() -> list[tuple[int, str]]:
        """The specimens added here; an incoming loan has none, they are only kept in case
        the direction is changed back."""
        return staged if direction[0] == svc.OUT else []

    def _stage(co_ids: list[int], _=()) -> bool:
        refused = False
        with session_factory() as s:
            for co_id in co_ids:
                co = s.get(CollectionObject, co_id)
                if any(co_id == i for i, _ in staged):
                    ui.notify(f"{co.catalog_number} is already in the list.", type="warning")
                    continue
                if why := svc.refusal(s, Loan(direction=svc.OUT), co):
                    ui.notify(why + ".", type="warning", timeout=8000)
                    refused = True
                else:
                    staged.append((co_id, co.catalog_number or f"collection object #{co_id}"))
        _show_staged()
        return not refused

    def _show_staged() -> None:
        f["staged"].clear()
        with f["staged"], ui.row().classes("w-full gap-2"):
            for item in staged:
                ui.chip(item[1], removable=True).props("dense").on(
                    "remove", lambda _, i=item: (staged.remove(i), _show_staged()))

    # ── state ────────────────────────────────────────────────────────────────

    def _snapshot() -> tuple:
        return (direction[0], tuple(sorted((k, v or "") for k, v in _values().items())
                                    ) if f else (), tuple(staged),
                (f["number"].value or "").strip() if "number" in f else "", document_box.snapshot(documents))

    def _missing() -> str | None:
        if direction[0] == svc.IN:
            return None if f["collection"]["get_value"]() else "Collection is missing"
        return None if f["collection"]["get_value"]() or f["person"]["get_value"]() \
            else "Person or collection is missing"

    def _bad_date() -> tuple[str, str] | None:
        """(label, what to tell) of a date that is only a year or a month."""
        for key, label in (("date_start", "received" if direction[0] == svc.IN else "sent"),
                           ("date_due", "due back")):
            if text := not_a_full_date(f[key].value, label):
                return label, text
        return None

    def _check() -> None:
        if not f:
            return
        missing, bad, line = _missing(), _bad_date(), _bad_line()
        if "total" in f:
            _show_total()
        note(save, "required" if missing or bad or line else "",
             missing or (bad[1] if bad else line or ""), False)
        outlines(([] if not missing else ["collection"] if direction[0] == svc.IN
                  else ["person", "collection"]) + ([bad[0]] if bad else []), [])

    def _save() -> None:
        if missing := _missing():
            ui.notify(missing, type="warning")
            ready_button.focus_field("collection" if direction[0] == svc.IN else "person")
            return
        if bad := _bad_date():
            ui.notify(bad[1], type="warning")
            ready_button.focus_field(bad[0])
            return
        if line := _bad_line():
            ui.notify(line, type="warning")
            return
        # Typed but not added yet: never dropped without a word.
        if "number" in f and (f["number"].value or "").strip():
            if not f["add"]():
                return
        for key in ("person", "collection"):
            if typed := f[key]["unpicked"]():
                ui.notify(f"Choose “{typed}” from the list, or empty the field.", type="warning")
                return
        v = _values()
        try:
            with session_factory() as s, s.begin():
                saved = svc.save_loan(s, loan_id, svc.LoanInput(
                    direction=direction[0], repository_id=f["collection"]["commit"](s),
                    person_id=f["person"]["commit"](s), contents=list(v["contents"]),
                    **{n: v[n] for n in _PLAIN}))
                if lent := _lent():
                    _, problems = svc.add_specimens(s, saved.id, [i for i, _ in lent])
                    if problems:
                        raise ValueError("; ".join(problems) + ".")
                unlink = document_box.commit_documents(s, documents, saved.documents, saved.id, svc)
                saved_id = saved.id
        except Exception as exc:         # also a full disk while a scan is stored
            ui.notify(f"Not saved: {getattr(exc, 'orig', None) or exc}", type="negative", timeout=8000)
            return
        media_svc.delete_unused_files(session_factory, unlink)
        ui.notify("Saved.", type="positive")
        on_saved(saved_id)

    async def _delete() -> None:
        if not await confirm(title=f"Delete the loan “{title}”?", action_label="Delete",
                             body="Which collection objects were in it, and when they came back, is lost. "
                                  "No collection object is deleted."):
            return
        with session_factory() as s, s.begin():
            files = svc.delete_loan(s, loan_id)
        media_svc.delete_unused_files(session_factory, files)
        on_deleted()

    _draw()
    _check()
    ui.timer(0.5, _check)
    start = [_snapshot()]
    return {"has_changes": lambda: _snapshot() != start[0]}
