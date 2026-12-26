"""Field-occurrence editor — the full-edit escape hatch (decided 2026-07-11).

Data entry only ever surfaces the qualifier on an association; this modal lets the user
edit the *whole* HumanObservation and its determination when there is a need — taxon,
qualifier, identifiedBy, dateIdentified, typeStatus, plus basisOfRecord / individualCount /
sex / lifeStage / remarks / confidential. Opened from an association row in Records.
"""
from __future__ import annotations

from nicegui import ui

import app.services.field_occurrence as fo_svc
from app.config import get_config
from app.models import FieldOccurrence
from app.services.taxa import format_scientific_name
from app.vocab import IDENTIFICATION_QUALIFIER_OPTIONS, SEX_OPTIONS
from app.ui import dialog_keys, ready_button
from app.ui.date_input import attach_date_validation
from app.ui.dwc_help import explain
from app.ui.form_section import field_grid, form_section, text_field
from app.ui.taxon_search import build_taxon_search
from app.ui.type_status_field import build_type_status_field
from app.services.persons import USED_AS_IDENTIFIED_BY
from app.ui.person_field import build_person_field
from app.ui.choice_field import build_choice_field
from app.ui.external_id_panel import build_external_id_button
from app.ui.media_panel import build_media_button

# basisOfRecord for an observation — the field_occurrence CHECK set (migration 0059).
_FO_BASIS_OPTIONS = ["HumanObservation", "MachineObservation"]


def open_field_occurrence_editor(session_factory, fo_id: int, *,
                                 association_id: int | None = None,
                                 on_saved=None) -> None:
    """Open a modal to fully edit the field occurrence `fo_id` and its determination.

    `association_id` (the biological_association this observation is the object of) lets the
    modal offer the association's **media** button; the **iNaturalist URL** attaches to the
    observation (this field occurrence) itself.
    """
    with session_factory() as s:
        fo = s.get(FieldOccurrence, fo_id)
        if fo is None:
            ui.notify("Observation not found.", type="negative")
            return
        det = fo_svc.current_determination(s, fo)
        cur = {
            "basis_of_record": fo.basis_of_record,
            "individual_count": fo.individual_count,
            "sex": fo.sex or "",
            "life_stage": fo.life_stage or "",
            "occurrence_remarks": fo.occurrence_remarks or "",
            "confidential": bool(fo.confidential),
            "taxon_id": det.taxon_id if det else None,
            "taxon_label": format_scientific_name(det.taxon) if det and det.taxon else "",
            "qualifier": (det.identification_qualifier if det else "") or "",
            "identified_by": (det.identified_by_person.full_name
                              if det and det.identified_by_person else None),
            "date_identified": (det.date_identified if det else "") or "",
            "type_status": (det.type_status if det else "") or "",
        }
        bio_codes = list(get_config().bio_assoc_default_codes)

    dlg = ui.dialog()
    with dlg, ui.card().classes("w-[640px] max-w-full gap-2 fo-window"):
        with ui.row().classes("w-full items-center gap-2"):
            heading = ui.label("Edit observation").classes("section-label")
            explain(heading, "Observation",
                    "The host / sighting recorded as its own HumanObservation. Data entry only "
                    "sets the qualifier; everything here is editable when needed.")
            ui.space()
            # iNaturalist URL / resource identifier → the observation (this field
            # occurrence); media → the biological association it is the object of.
            build_external_id_button(
                session_factory, target_kind="field_occurrence",
                target_id_getter=lambda: fo_id,
                tooltip="Observation resource identifier (iNaturalist URL)")
            if association_id is not None:
                build_media_button(
                    session_factory, target_kind="biological_association",
                    target_id_getter=lambda: association_id, tooltip="Association media")

        with ui.element("div").classes("ce-form"):
            with form_section("Identification", "biotech")[1]:
                ts = build_taxon_search(
                    session_factory,
                    nomenclatural_codes=bio_codes,
                    sources=("local", "taxonworks", "plants", "datasets"),
                    placeholder="Taxon…",
                    initial_taxon_id=cur["taxon_id"],
                    initial_label=cur["taxon_label"],
                )
                with field_grid("ce-g11"):
                    qual_field = build_choice_field(
                        IDENTIFICATION_QUALIFIER_OPTIONS, "Qualifier",
                        initial_value=cur["qualifier"] or None, classes="w-full")
                    type_field = build_type_status_field(
                        initial_value=cur["type_status"] or None, classes="w-full")
                    idby = build_person_field(session_factory, "identifiedBy",
                                              used_in=USED_AS_IDENTIFIED_BY,
                                              initial_value=cur["identified_by"], classes="w-full")
                    date_in = text_field("dateIdentified", value=cur["date_identified"])
                    attach_date_validation(date_in, no_future=True)

            with form_section("Observation", "visibility")[1]:
                with field_grid("ce-g11"):
                    basis_sel = ui.select(_FO_BASIS_OPTIONS, value=cur["basis_of_record"],
                                          label="basisOfRecord").props("outlined dense")
                    count_in = ui.number("individualCount", value=cur["individual_count"],
                                         min=0, precision=0).props("outlined dense")
                    sex_sel = ui.select(SEX_OPTIONS, value=cur["sex"], label="sex") \
                        .props("outlined dense")
                    stage_in = text_field("lifeStage", value=cur["life_stage"])
                remarks_in = ui.textarea("occurrenceRemarks", value=cur["occurrence_remarks"]) \
                    .props("outlined dense autogrow rows=1").classes("w-full")
                conf_chk = ui.checkbox("Confidential (withhold from export)",
                                       value=cur["confidential"]).props("dense")

        def _blockers() -> list[dict]:
            """An emptied field was once saved as it had been, or as 1, without a word."""
            out = []
            typed = ts["unpicked"]()
            if ts["taxon_id"] == -1:
                out.append({"what": "taxon", "field": "Taxon", "text": "The taxon is still being fetched"})
            elif typed:
                out.append({"what": "taxon", "field": "Taxon", "text": f"Pick “{typed}” from the list"})
            elif ts["taxon_id"] is None:
                out.append({"what": "taxon", "field": "Taxon", "text": "Taxon is missing"})
            if count_in.value is None:
                out.append({"what": "individualCount", "field": "individualCount",
                            "text": "individualCount is missing"})
            return out

        def _check() -> None:
            found = _blockers()
            note(save, *ready_button.summary(found, []), False)
            outlines([b["field"] for b in found], [])

        def _save():
            if found := _blockers():
                ready_button.focus_field(found[0]["field"])
                return
            try:
                with session_factory() as s, s.begin():
                    fo_svc.update_field_occurrence(
                        s, fo_id,
                        fo_fields={
                            "basis_of_record": basis_sel.value,
                            "individual_count": int(count_in.value),
                            "sex": sex_sel.value or None,
                            "life_stage": (stage_in.value or "").strip() or None,
                            "occurrence_remarks": (remarks_in.value or "").strip() or None,
                            "confidential": 1 if conf_chk.value else 0,
                        },
                        det_fields={
                            "taxon_id": ts["taxon_id"],
                            "identification_qualifier": qual_field["get_value"](),
                            "identified_by_id": idby["commit"](s),
                            "date_identified": (date_in.value or "").strip() or None,
                            "type_status": type_field["get_value"](),
                        },
                    )
            except Exception as exc:
                ui.notify(f"Not saved: {exc}", type="negative")
                return
            ui.notify("Observation saved.", type="positive")
            dlg.close()
            if on_saved:
                on_saved()

        with ui.row().classes("w-full justify-end items-center gap-2 mt-1"):
            note = ready_button.ready_note(lambda: None)
            ui.button("Cancel", on_click=dlg.close).props("flat no-caps")
            save = ui.button("Save", on_click=_save).props("no-caps unelevated") \
                .classes(f"btn-save {dialog_keys.ENTER}")
        outlines = ready_button.field_outlines(".fo-window")
        _check()
        ui.timer(0.5, _check)                   # goes with the window

    # Delete the dialog when it closes, per the timer-leak rule.
    dlg.on_value_change(lambda e: dlg.delete() if not e.value else None)
    dlg.open()
