"""The fields of a field observation (HumanObservation): the one form for them, in Digitize, in
Records and in the window of a specimen's host. Its identifications are the list a specimen has
(`identification_list`), its event the form a specimen has (`collecting_event_form`).
"""
from __future__ import annotations

from collections.abc import Callable
from contextlib import nullcontext

from nicegui import ui

import app.services.field_occurrence as fo_svc
from app.models import FieldOccurrence
from app.ui import ready_button
from app.ui.card_heading import card_heading
from app.ui.dwc_help import TERMS, explain
from app.ui.external_id_panel import build_external_id_button
from app.ui.form_section import field_grid, form_section, text_field
from app.ui.identification_list import build_identification_list
from app.ui.media_panel import build_media_button
from app.vocab import LIFE_STAGE_OPTIONS

_NEW = {"individual_count": 1, "life_stage": "", "occurrence_remarks": "", "confidential": 0}


def build_observation_form(*, initial: dict | None = None, heading: str = "Field occurrence",
                           framed: bool = True, footer_slot: Callable | None = None,
                           import_slot: Callable[[], dict] | None = None) -> dict:
    """The card with what is the observation's own. ``initial``: a saved one, else empty with a
    Clear button. ``framed``: a card with its heading, not only the fields. ``footer_slot``: the
    buttons for links and media, beside "Confidential". ``import_slot``: draws another section below
    the fields and returns its ``blockers``, ``has_content`` and ``reset``.

    Keys: ``card``, ``count_in``, ``get_fields()`` (the arguments of `field_occurrence`),
    ``values()``, ``blockers()``, ``has_content()``, ``reset()``."""
    start = _NEW | {k: v if v is not None else "" for k, v in (initial or {}).items()}

    with (ui.card().classes("w-full shadow-sm") if framed
          else ui.column().classes("w-full gap-2")) as card:
        if framed:
            with ui.row().classes("items-center gap-2 mb-1 w-full"):
                card_heading(heading)
                ui.label("· seen, not collected").classes("text-sm").style("color:var(--tp-base-soft)")
                if initial is None:
                    ui.space()
                    ui.button("Clear", icon="clear", on_click=lambda: reset()) \
                        .props("flat dense no-caps size=sm").tooltip("Clear this card's unsaved fields")
            ui.separator()
        with ui.element("div").classes("ce-form"):
            with form_section("Field occurrence", "visibility")[1]:
                with field_grid("ce-g3"):
                    count_in = ui.number("individualCount", value=start["individual_count"], min=0,
                                         precision=0).props("outlined dense") \
                        .tooltip("How many were seen")
                    stage_in = ui.input("lifeStage", value=start["life_stage"],
                                        autocomplete=[x for x in LIFE_STAGE_OPTIONS if x]) \
                        .props("outlined dense")
                    explain(ui.input("basisOfRecord", value=start.get("basis_of_record") or fo_svc.BASIS_OF_RECORD)
                            .props("outlined dense readonly tabindex=-1"),
                            "dwc:basisOfRecord", TERMS["basisOfRecord"]["definition"],
                            "Always HumanObservation for a field occurrence: somebody saw it, and nothing was "
                            "collected. The app fills it in. What was collected is entered as a collection object.")
                remarks_in = text_field("occurrenceRemarks", value=start["occurrence_remarks"])
            extra = import_slot() if import_slot else None
        with ui.row().classes("w-full items-center justify-between"):
            conf_chk = ui.checkbox("Confidential", value=bool(start["confidential"])).props("dense") \
                .tooltip("Withhold from public export. Local-only flag.")
            with ui.row().classes("items-center gap-1") if footer_slot else nullcontext():
                if footer_slot:
                    footer_slot()

    def values() -> dict:
        return {"individual_count": count_in.value,
                "life_stage": (stage_in.value or "").strip(),
                "occurrence_remarks": (remarks_in.value or "").strip(),
                "confidential": int(conf_chk.value)}

    def get_fields() -> dict:
        v = values()
        return v | {"individual_count": int(v["individual_count"]),
                    "life_stage": v["life_stage"] or None,
                    "occurrence_remarks": v["occurrence_remarks"] or None}

    def blockers() -> list[dict]:
        return ([] if count_in.value is not None else [
            {"what": "individualCount", "field": "individualCount", "text": "individualCount is missing"}]) \
            + (extra["blockers"]() if extra else [])

    def reset() -> None:
        count_in.value, stage_in.value = _NEW["individual_count"], _NEW["life_stage"]
        remarks_in.value = ""
        conf_chk.value = False
        if extra:
            extra["reset"]()

    return {"card": card, "count_in": count_in, "get_fields": get_fields, "values": values,
            "blockers": blockers, "reset": reset, "has_content": lambda: values() != _NEW or bool(extra and extra["has_content"]())}


def identification_blockers(dets: dict) -> list[dict]:
    """What keeps an identification list from being saved: an entry or an edit that is not finished."""
    if dets["importing"]():
        return [{"what": "taxon", "field": None, "text": "The taxon is still being fetched"}]
    if dets["half_entered"]():
        return [{"what": "taxon", "field": "Enter genus",
                 "text": "Choose a taxon for the identification you started, or clear it"}]
    if dets["editing"]():
        return [{"what": "identification", "field": None, "text": "An identification is still being edited"}]
    return []


def build_observation_editor(session_factory, fo_id: int, *, parts: tuple[str, ...] = ("fields", "identifications"),
                             media: Callable | None = None) -> dict | None:
    """One saved observation but its event, staged until ``commit(session)``: its ``fields`` with links and media, its
    ``identifications``, or both. None: it is gone. ``media``: draws another media button (the host of a specimen: that of
    the association).

    ``commit`` returns the files to delete after the commit."""
    with session_factory() as s:
        fo = s.get(FieldOccurrence, fo_id)
        if fo is None:
            return None
        initial = {k: getattr(fo, k) for k in (*fo_svc.FIELDS, "basis_of_record")}
    staged: list[dict] = []

    def footer() -> None:
        target = dict(target_kind="field_occurrence", target_id_getter=lambda: fo_id, deferred=True)
        staged.append(build_external_id_button(
            session_factory, tooltip="Links of this field occurrence (iNaturalist URL)", **target))
        if media:
            media()
        else:
            staged.append(build_media_button(session_factory, tooltip="Media of this field occurrence", **target))

    form = build_observation_form(initial=initial, framed=False, footer_slot=footer) if "fields" in parts else None
    dets = None
    if "identifications" in parts:
        with ui.column().classes("w-full gap-2"):
            dets = build_identification_list(session_factory, fo_id=fo_id, deferred=True)
    loaded = form["values"]() if form else None

    def blockers() -> list[dict]:
        out = form["blockers"]() if form else []
        if dets:
            out += identification_blockers(dets) or ([] if dets["get_dets"]() or dets["has_pending"]() else [
                {"what": "taxon", "field": "Enter genus", "text": "Taxon is missing"}])
        return out

    def commit(session) -> list[str]:
        if form:
            fields = form["get_fields"]()
            if fields["confidential"] == loaded["confidential"]:
                del fields["confidential"]      # it may have been marked elsewhere meanwhile
            fo_svc.update_field_occurrence(session, fo_id, **fields)
        if dets:
            dets["commit"](session)
        return [path for x in staged for path in x["commit"](session, fo_id) or []]

    def has_changes() -> bool:
        return bool(form and (form["values"]() != loaded or any(x["has_changes"]() for x in staged))
                    or dets and (dets["has_changes"]() or dets["has_pending"]() or dets["half_entered"]()
                                 or dets["editing"]()))

    return {
        "blockers": blockers, "commit": commit, "has_changes": has_changes,
        # A complete identification still in its form is added, as everywhere.
        "add_entered": lambda: not dets or not dets["has_pending"]() or dets["add_pending"](),
    }


def refuse(blockers: list[dict]) -> bool:
    """Say the first thing that keeps the observation from being saved, and go there."""
    if not blockers:
        return False
    ui.notify(blockers[0]["text"] + ".", type="negative")
    if blockers[0]["field"]:
        ready_button.focus_field(blockers[0]["field"])
    return True
