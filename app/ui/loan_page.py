"""One loan (#186): what it is, how much of it is back, and its specimens. Shown by
``permits_tab``; the rules are in ``app/services/loans.py``."""
from __future__ import annotations

import asyncio
import html
from datetime import date, datetime

from nicegui import ui

from app.models import Loan
from app.services import explore, loan_report, permit_report
from app.services import loans as svc
from app.ui import dialog_keys, icons, save_to
from app.ui import record_summary as rs
from app.ui.confirm_dialog import confirm
from app.ui.date_input import attach_date_validation
from app.ui.document_box import document_links, row_button
from app.ui.form_section import boxed_button, form_section, text_field
from app.ui.loan_field import DIRECTIONS, bar_html, io_html, status_html
from app.ui.record_search import build_record_search

_PAGE = 50
AWAY, BACK, ALL = "away", "back", "all"


def _many(n: int) -> str:
    return f"{n} collection object{'' if n == 1 else 's'}"


def item_html(v: svc.LoanView) -> str:
    """The loan in the list on the left."""
    due = v.returned_on and f"returned {v.returned_on}" or v.date_due and f"due {v.date_due}"
    line = " · ".join(filter(None, [v.reference_number, due]))
    if v.status == svc.RETURNED:
        state = _many(v.entered)
    elif v.direction == svc.IN:
        state = (f'<span class="pm-mini"><span>{v.entered} of {v.expected} digitized</span>'
                 f'{bar_html(v.entered, v.expected)}</span>' if v.expected else
                 f"{v.entered} digitized")
    elif not v.entered:
        state = "no collection objects yet"
    elif v.status == svc.OVERDUE:
        state = f'<span class="pm-bad">{_many(v.away)} still out</span>'
    else:
        state = (f'<span class="pm-mini"><span>{v.back} of {v.entered} back</span>'
                 f'{bar_html(v.back, v.entered)}</span>')
    return (f'<span class="loan-item">{io_html(v.direction)}<span class="min-w-0">'
            f'<span class="pm-head"><b>{html.escape(v.name)}</b>{status_html(v)}</span>'
            f'<span class="pm-soft">{html.escape(line)}{"<br>" if line else ""}{state}</span>'
            "</span></span>")


async def ask_day(title: str, body: str, action: str, value: str | None = None) -> str | None:
    """The day of a return; None for Cancel."""
    with ui.dialog() as dlg, ui.card().style("width:420px; max-width:95vw"):
        ui.label(title).classes("text-lg font-medium")
        if body:
            ui.label(body).classes("text-sm").style("color:var(--tp-base-soft)")
        field = text_field("returned on", value=value or date.today().isoformat(),
                           placeholder="YYYY-MM-DD").classes("w-full")
        attach_date_validation(field, no_future=True)

        def _submit() -> None:
            try:
                day = svc.day(field.value, "returned on")
            except ValueError as exc:
                ui.notify(str(exc), type="warning")
                return
            if day is None or day > date.today().isoformat():
                ui.notify("Enter the day of the return, not one in the future.", type="warning")
                return
            dlg.submit(day)
        with ui.row().classes("w-full justify-end gap-2 mt-2"):
            ui.button("Cancel", on_click=lambda: dlg.submit(None)).props("flat no-caps")
            ui.button(action, on_click=_submit).props("no-caps color=secondary") \
                .classes(dialog_keys.ENTER)
    day = await dlg
    dlg.delete()
    return day


def draw_loan(session_factory, v: svc.LoanView, st: dict, *, on_edit, on_changed, on_redraw,
              on_open_specimen, on_digitize) -> None:
    """Render into the current context. ``st``: {"group", "shown"} of this page."""
    incoming = v.direction == svc.IN
    done = v.status == svc.RETURNED
    with session_factory() as s:
        loan = s.get(Loan, v.id)
        docs = [(d.media.original_filename or "document", d.media.relative_path)
                for d in loan.documents]
        purpose, description, remarks = loan.purpose, loan.description, loan.remarks
        repository_id = loan.repository_id
        rows = svc.specimens(s, v.id)

    def _write(change) -> bool:
        try:
            with session_factory() as s, s.begin():
                change(s)
        except ValueError as exc:
            ui.notify(str(exc), type="negative", timeout=8000)
            return False
        on_changed()
        return True

    async def _all_returned() -> None:
        left = (v.expected or 0) - v.entered if incoming else 0
        body = (f"{left} of its {v.expected} collection objects are not digitized." if left > 0 else
                "" if incoming else f"{_many(v.away)} still out will be marked as returned.")
        day = await ask_day("Everything went back?" if incoming else "Everything came back?", body,
                            "All returned")
        if day:
            _write(lambda s: svc.return_all(s, v.id, day))

    async def _other_day(co_id: int, before: str) -> None:
        day = await ask_day("Day of the return", "", "Save", before)
        if day:
            _write(lambda s: svc.set_returned(s, v.id, co_id, day))

    # ── heading ──────────────────────────────────────────────────────────────
    with ui.row().classes("w-full items-center gap-3"):
        ui.html(io_html(v.direction, big=True))
        with ui.column().classes("gap-0 min-w-0"):
            ui.label(f"{DIRECTIONS[v.direction][0]} loan, "
                     f"{'from others to you' if incoming else 'from you to others'}") \
                .classes("text-sm pm-soft")
            with ui.row().classes("items-center gap-2"):
                ui.label(v.name).classes("text-xl font-semibold")
                ui.html(status_html(v), tag="span")
        ui.space()
        document_links(docs)
        boxed_button("Edit", "edit", on_edit).classes("shrink-0")
        if not incoming:
            boxed_button("Export loan list", "table_view", lambda: _export_dialog(
                session_factory, v)).set_enabled(bool(rows))
        main = "btn-save shrink-0"
        if done:
            boxed_button("Undo return", "undo", lambda: _write(lambda s: svc.reopen(s, v.id)))
        elif incoming:
            boxed_button("All returned", "check", _all_returned)
            ui.button("Digitize this loan", icon=icons.DIGITIZE, on_click=lambda: on_digitize(v.id)) \
                .props("no-caps").classes(main)
        else:
            ui.button("All returned", icon="check", on_click=_all_returned) \
                .props("no-caps").classes(main).set_enabled(bool(v.away))

    # ── contents and details ─────────────────────────────────────────────────
    with ui.element("div").classes("pm-top w-full"):
        with ui.element("div").classes("min-w-0"):
            _, body = form_section("Contents" if incoming else "Add collection objects",
                                   "inventory_2" if incoming else "playlist_add")
            with body:
                if incoming:
                    left = (v.expected or 0) - v.entered
                    text = f"{_many(v.entered)} digitized" if not v.expected else (
                        f"{v.entered} of {_many(v.expected)} digitized"
                        + (f", {left} to go" if left > 0 else ""))
                    ui.label(text)
                    if v.expected:
                        ui.html(bar_html(v.entered, v.expected)).classes("w-full")
                        if left < 0:
                            ui.label(f"{-left} more than the number entered for this loan.") \
                                .classes("text-sm pm-warn")
                    if description:
                        ui.label(description).classes("text-sm pm-soft")
                if done:
                    ui.label("This loan is returned. To add collection objects, undo that first.") \
                        .classes("text-sm pm-soft")
                else:
                    ui.label("Collection objects that are already in the database:" if incoming else
                             "Here, or many at once with the Batch tools.") \
                        .classes("text-sm pm-soft")

                    def _add(found: list[int], _=()) -> None:
                        try:
                            with session_factory() as s, s.begin():
                                added, problems = svc.add_specimens(s, v.id, found)
                        except ValueError as exc:
                            ui.notify(str(exc), type="negative", timeout=8000)
                            return
                        for text in problems:
                            ui.notify(text + ".", type="warning", timeout=8000)
                        if added:
                            ui.notify(f"{added} added.", type="positive")
                            on_changed()
                    build_record_search(session_factory, _add,
                                        repository_id=repository_id if incoming else None)
        with ui.element("div").classes("min-w-0"):
            _, body = form_section("Details", "list_alt")
            with body, ui.element("div").classes("pm-kv"):
                for label, value in (
                        ("Person", v.person if v.collection else None),
                        ("Their loan no." if incoming else "Loan no.", v.reference_number),
                        ("Purpose", purpose),
                        ("Received" if incoming else "Sent", v.date_start),
                        ("Due back", v.date_due or "not set"), ("Returned", v.returned_on),
                        ("Remarks", remarks)):
                    if value:
                        ui.label(label)
                        ui.label(value).classes(
                            "pm-soft" if value == "not set" else "pm-bad"
                            if label == "Due back" and v.status == svc.OVERDUE else "") \
                            .style("white-space:pre-line")

    # ── specimens ────────────────────────────────────────────────────────────
    groups = {AWAY: ("Here" if incoming else "Still out", [r for r in rows if not r[2]]),
              BACK: ("Returned", [r for r in rows if r[2]]), ALL: ("All", rows)}
    if st["group"] not in groups:
        st["group"] = ALL if done else AWAY
    with ui.row().classes("w-full items-center gap-2"):
        for key, (name, members) in groups.items():
            on = key == st["group"]
            ui.html(f"{name} {sum(r[1] for r in members)}", tag="button") \
                .props(f'type=button aria-pressed={"true" if on else "false"}') \
                .classes("pm-seg" + (" pm-seg--on" if on else "")) \
                .on("click", lambda _, k=key: (st.update(group=k, shown=_PAGE), on_redraw()))
    members = groups[st["group"]][1]
    page = members[:st["shown"]]
    with session_factory() as s:
        found = {r.co_id: r for r in explore.query_specimens(
            s, [{"kind": "co_ids", "key": [r[0] for r in page]}])} if page else {}
    with ui.element("div").classes("w-full"):
        if not members:
            ui.label("No collection objects yet." if not rows else "None.").classes("text-sm pm-soft py-3")
        for co_id, _, back in page:
            row = found.get(co_id)
            if row is None:            # deleted in this moment, in another window
                continue
            with ui.element("div").classes("pm-row"):
                ui.html(rs.explore_row_html(row)).classes("ex-spec-row") \
                    .on("click", lambda _, i=co_id: on_open_specimen(i))
                if back is None:
                    boxed_button("Returned", "check", lambda i=co_id: _write(
                        lambda s: svc.set_returned(s, v.id, i, date.today().isoformat()))) \
                        .classes("shrink-0").tooltip("Returned today")
                    row_button("close", "Remove from this loan", lambda i=co_id: _remove(i))
                else:
                    ui.button(f"returned {back}", on_click=lambda i=co_id, b=back: _other_day(i, b)) \
                        .props("flat dense no-caps").classes("shrink-0").tooltip("Change the day")
                    if not (incoming and done):
                        boxed_button("Undo", "undo", lambda i=co_id: _write(
                            lambda s: svc.set_returned(s, v.id, i, None))).classes("shrink-0")
        if len(members) > len(page):
            ui.button(f"Show more ({len(members) - len(page)} left)", on_click=lambda: (
                st.update(shown=st["shown"] + 4 * _PAGE), on_redraw())).props("flat no-caps dense")

    async def _remove(co_id: int) -> None:
        if await confirm(title="Remove from this loan?", action_label="Remove",
                         body="As if it had never been in it. If it came back, press "
                              "“Returned” instead. The collection object itself stays."):
            _write(lambda s: svc.remove_specimen(s, v.id, co_id))


def _export_dialog(session_factory, v: svc.LoanView) -> None:
    with session_factory() as s:
        hidden = loan_report.confidential_count(s, v.id)
        hosts = loan_report.confidential_hosts(s, v.id)

    def _file(include: bool):
        with session_factory() as s:
            return loan_report.build(s, v.id, include_confidential=include)

    with ui.dialog() as dlg, ui.card().style("width:480px; max-width:95vw"):
        ui.label("Export loan list").classes("section-label")
        ui.label("An Excel file with one row per collection object.").classes("text-sm")
        conf = ui.checkbox("Include confidential collection objects", value=False).props("dense")
        conf.set_visibility(bool(hidden or hosts))
        ui.label().classes("text-sm pm-soft").bind_text_from(conf, "value", lambda on: (
            permit_report.confidential_text(on, hidden, taxa=hosts)))
        with ui.row().classes("w-full justify-end gap-2 mt-2"):
            ui.button("Cancel", on_click=dlg.close).props("flat no-caps")

            @save_to.on_page
            async def _export() -> None:
                go.disable()
                try:
                    path = await save_to.save_file(permit_report.file_name(f"Loan {v.title}", datetime.now()))
                    if path is None:
                        go.enable()
                        return
                    await asyncio.to_thread(lambda: save_to.write_file(path, _file(conf.value)))
                except (RuntimeError, ValueError, OSError) as exc:
                    ui.notify(str(exc), type="negative", timeout=0, close_button=True)
                    go.enable()
                    return
                await save_to.written(path)
                dlg.close()
            go = ui.button("Export", on_click=_export).props("no-caps") \
                .classes(f"btn-save {dialog_keys.ENTER}")
    dlg.on_value_change(lambda e: dlg.delete() if not e.value else None)
    dlg.open()
