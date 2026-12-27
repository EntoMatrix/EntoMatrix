"""Import / Export → Export → "Report" of a permit or project, "Loan list" of a loan: the files that have a
form of their own (`permit_report`, `loan_report`). Drawn into the Export page when it was opened from there."""
from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Callable

from nicegui import ui

from app.services import loan_report, permit_report, permits
from app.ui import save_to
from app.ui.form_section import form_section


def _button(name: str, build: Callable[[], bytes]) -> None:
    @save_to.on_page
    async def _export() -> None:
        go.disable()
        try:
            data_of = build()                       # the ticks as they are now
            path = await save_to.save_file(permit_report.file_name(name, datetime.now()))
            if path is None:
                return
            await asyncio.to_thread(lambda: save_to.write_file(path, data_of()))
        except (RuntimeError, ValueError, OSError) as exc:
            ui.notify(str(exc), type="negative", timeout=0, close_button=True)
            return
        finally:
            go.enable()
        await save_to.written(path)

    with ui.row().classes("w-full items-center justify-end gap-3"):
        ui.label("Excel (.xlsx)").classes("text-sm").style("color:var(--tp-base-soft)")
        go = ui.button("Export", icon="save_alt", on_click=_export).props("no-caps").classes("btn-save")


def _confidential(text: Callable[[bool], str], any_: bool) -> ui.checkbox:
    _, body = form_section("Confidential", "visibility_off")
    with body:
        box = ui.checkbox("Include confidential records", value=False).props("dense")
        box.set_enabled(any_)
        ui.label().classes("text-sm").bind_text_from(box, "value", text)
    return box


def permit(session_factory, permit_id: int, title: str) -> None:
    with session_factory() as s:
        view = permits.view_of(s, permit_id)
        hidden = permit_report.confidential_count(s, permit_id)
        holders = permit_report.confidential_people(s, permit_id)
        taxa = permit_report.confidential_taxa_named(s, permit_id)
    with ui.element("div").classes("ce-form"):
        _, body = form_section("Contents", "view_list")
        with body:
            rows = ui.checkbox("One row per collection object", value=True).props("dense")
            totals = ui.checkbox("Totals per species" + (", with the limits" if view.limits else ""),
                                 value=True).props("dense")
            n = view.individuals(permits.CHECK)
            check = ui.checkbox(f"Collection objects to check ({n}), on their own sheet", value=True).props("dense")
            check.set_visibility(bool(n))
        conf = _confidential(lambda on: permit_report.confidential_text(on, hidden, people=holders, taxa=taxa),
                             bool(hidden or holders or taxa))

    def build():
        options = dict(specimens=rows.value, totals=totals.value, to_check=check.value, include_confidential=conf.value)

        def data() -> bytes:
            with session_factory() as s:
                return permit_report.build(s, permit_id, **options)
        return data
    _button(title, build)


def loan(session_factory, loan_id: int, title: str) -> None:
    with session_factory() as s:
        hidden = loan_report.confidential_count(s, loan_id)
        hosts = loan_report.confidential_hosts(s, loan_id)
    with ui.element("div").classes("ce-form"):
        _, body = form_section("Contents", "view_list")
        with body:
            ui.label("One row per collection object, to go with the parcel.").classes("text-sm")
        conf = _confidential(lambda on: permit_report.confidential_text(on, hidden, taxa=hosts), bool(hidden or hosts))

    def build():
        include = conf.value

        def data() -> bytes:
            with session_factory() as s:
                return loan_report.build(s, loan_id, include_confidential=include)
        return data
    _button(title, build)
