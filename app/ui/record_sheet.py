"""Condensed, read-only record "sheet" for the Records tab (#137).

A specimen (or event) shown as a museum-style sheet: three columns of panels over the full
width, composed only from what is present — empty groups don't render, so a rich record looks
rich and a bare one looks clean. Every stored field has its place here
(tests/test_record_sheet.py), and what can belong to the specimen, its event or a host stands
with its owner. An **Edit** button hands off to the existing editable form (`on_edit`).

Everything is snapshotted inside one session and rendered from plain values, so no
lazy-load touches a detached instance after the session closes.
"""
from __future__ import annotations

import asyncio
import html as _html
import json
from pathlib import Path

from nicegui import ui

import app.ui.record_summary as rs
from app.ui.dwc_help import explain, mark
from app.ui.form_section import boxed_button
from app.ui.map_picker import add_map_assets
from app.ui.printed_labels_view import build_event_labels, build_specimen_labels
from app.ui.permit_field import KINDS
from app.ui.specimen_map import build_specimen_map

from app.models import BiologicalAssociation, CollectionObject, CollectingEvent, FieldOccurrence
import app.services.catalog_numbers as catalog_numbers
import app.services.loans as loans_svc
import app.services.permits as permits_svc
import app.services.identifiers as id_svc
import app.services.specimens as sp_svc
import app.services.biological as bio_svc
import app.services.media as media_svc
import app.services.external_ids as extid_svc
import app.services.life_stage as ls_svc
import app.services.annotations as ann_svc
from app.ui.annotation_chips import add_chip_css, annotations_html
from app.ui.annotation_panel import build_annotation_button
from app.ui.external_id_panel import build_external_id_button
from app.ui.media_panel import build_media_button
import app.services.print_queue as pq_svc
from app.services import dwc_export, file_name_templates, media_export
from app.services.file_names import Facts
from app.ui import save_to
import app.services.explore as explore_svc
import app.services.field_occurrence as fo_svc
import app.services.taxa as taxa_svc
from app.services.type_status import type_status_text
from app.services.label_text import format_place, people_text
from app.services.labels import format_elevation

_CAT_ICON = {"Image": "image", "Sound": "volume_up", "Video": "movie",
             "Document": "description", "Sequence": "biotech", "Other": "insert_drive_file"}

_WHY_OBSERVATIONS = (
    "Field occurrences",
    "Add insects that were seen but not collected, or other species that were observed at "
    "that event (e.g. a plant list).",
    "Each one is saved with the basisOfRecord HumanObservation: somebody saw it, and nothing was "
    "collected. It has its own identification, but no catalog number and no labels.",
    "The hosts of the collection objects from this event are listed too. They are entered with the "
    "collection object and removed there.")

# The parts of a record that are edited in a window of their own (`record_windows`).
OBJECT, IDENTIFICATIONS, EVENT, ASSOCIATIONS = "object", "identifications", "event", "associations"

CSS = """<style>
.rsheet-hero  { font-size: 1.5rem; line-height: 1.2; }
.rsheet-hd    { font-size: .95rem; font-weight: 600; color: var(--tp-heading); margin: 2px 0 6px; }
.rsheet-grid  { display: grid; grid-template-columns: max-content 1fr; gap: 3px 14px;
                font-size: .86rem; }
.rsheet-grid dt { color: var(--tp-base-soft); }
.rsheet-grid dd { margin: 0; }
.rsheet-cols  { display: grid; gap: 16px; width: 100%; align-items: start;
                grid-template-columns: minmax(0,1.1fr) minmax(0,1fr) minmax(0,1fr); }
.rsheet-cols--event { grid-template-columns: minmax(0,1fr) minmax(0,1.25fr) minmax(0,.85fr); }
.rsheet-col   { display: flex; flex-direction: column; gap: 16px; min-width: 0; }
@media (max-width: 1350px) { .rsheet-cols { grid-template-columns: repeat(2, minmax(0,1fr)); } }
@media (max-width: 860px)  { .rsheet-cols { grid-template-columns: minmax(0,1fr); } }
.rsheet-place { font-size: 1rem; font-weight: 500; line-height: 1.35; }
.rsheet-pic   { width: 100%; max-height: 420px; object-fit: contain; display: block; border-radius: 6px;
                background: var(--tp-base-background); cursor: zoom-in; }
.rsheet-thumbs { display: flex; flex-wrap: wrap; gap: 8px; }
.rsheet-thumb { width: 84px; padding: 0; border: 0; background: none; cursor: pointer; text-align: left;
                font: inherit; font-size: .7rem; color: var(--tp-base-soft); }
.rsheet-thumb img { width: 84px; height: 62px; object-fit: cover; border-radius: 5px; opacity: .75;
                border: 2px solid transparent; }
.rsheet-thumb--on img { opacity: 1; border-color: var(--tp-secondary); }
.rsheet-thumb span { display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.rsheet-mcap  { font-size: .85rem; font-weight: 500; }
.rsheet-owner { font-size: .9rem; }
.rsheet-of    { margin: 4px 0 10px; padding-left: 12px; border-left: 1px solid var(--tp-base-border); }
.rsheet-file   { display: inline-flex; align-items: center; gap: 6px; font-size: .82rem;
                 padding: 5px 10px; border-radius: 8px; border: 1px solid var(--tp-base-border);
                 text-decoration: none; color: inherit; }
.rsheet-file:hover { background: var(--tp-hover); }
.rsheet-type   { font-size: .68rem; font-weight: 800; letter-spacing: .05em; color: var(--tp-on-fill);
                 background: var(--tp-fill-danger); border-radius: 4px; padding: 1px 7px; text-transform: uppercase; }
.rsheet-det    { border-bottom: 1px solid var(--tp-base-border); padding: 5px 0; font-size: .88rem; }
.rsheet-det:last-child { border-bottom: none; }
.rsheet-mline  { display: flex; align-items: flex-start; justify-content: space-between; gap: 8px; }
.rsheet-mline > .q-btn { flex: none; }
.rsheet-muted  { color: var(--tp-base-soft); font-size: .8rem; }
</style>"""


def _media_items(session, kind: str, target_id: int, source: str) -> list[dict]:
    from app.models import Person
    out = []
    for a in media_svc.list_attachments(session, target_kind=kind, target_id=target_id):
        m = a.media
        rh = session.get(Person, m.rights_holder_id) if m.rights_holder_id else None
        dims = f"{m.width}×{m.height}" if (m.width and m.height) else None
        out.append({
            "url": f"/media/{m.relative_path}",
            "rel": m.relative_path,
            "kind": kind,
            "category": m.category,
            "name": m.original_filename or m.relative_path.rsplit("/", 1)[-1],
            "caption": a.caption or "",
            "is_primary": bool(a.is_primary),
            "source": source,          # what it shows: Specimen / Collecting event / the host's name
            "license": m.license,
            "rights_holder": rh.full_name if rh else None,
            "capture_date": m.capture_date,
            "title": m.title,
            "creator": m.creator,
            "origin": m.source,
            "remarks": m.remarks,
            "dims": dims,
        })
    return out


def _name_files(session, media: list[dict], own: Facts) -> None:
    """What each file is called when it is saved from the sheet: as set for the export (`media_export`)."""
    how = file_name_templates.usual(session)
    folder, names = media_export.sheet_names(
        [(m["kind"], Path(m["rel"]).suffix, m.get("host", {})) for m in media], own, how)
    for m, name in zip(media, names):
        m.update(file_name=name, folder=folder)


def _event_facts(event) -> dict:
    return {} if event is None else dict(
        date=event.event_date or "", locality=event.locality or event.municipality or event.verbatim_locality or "")


def _links(session, *targets: tuple[str, int]) -> list[dict]:
    return [{"value": e.value, "label": e.label, "source": e.source, "remarks": e.remarks}
            for kind, i in targets
            for e in extid_svc.list_identifiers(session, target_kind=kind, target_id=i)]


def _association(session, row) -> tuple[dict, list[dict]]:
    """One biological association with everything that hangs off it or off the observation it
    points at, and the media of both, named after the host."""
    a = session.get(BiologicalAssociation, row.id)
    taxon, qualifier = bio_svc.host_taxon(session, a)
    name = taxa_svc.render_full_name_of(taxon, qualifier=qualifier) if taxon \
        else _html.escape(row.object_label)
    short = (taxon.scientific_name if taxon else row.object_label) or "Host"
    targets = [("biological_association", a.id)]
    fo, observed = a.object_field_occurrence, {}
    if fo is not None:
        targets.append(("field_occurrence", fo.id))
        det = fo_svc.current_determination(session, fo)
        by = det.identified_by_person.full_name if det and det.identified_by_person else None
        now = taxa_svc.compose_full_name(session, det.taxon) if det else ""
        observed = {
            "Identified by": " · ".join(filter(None, (by, det.date_identified))) if det else None,
            "Identified as": det.verbatim_identification
                             if det and det.verbatim_identification != now else None,
            "Identification remarks": det.identification_remarks if det else None,
            "Observed": " · ".join(filter(None, (
                f"{fo.individual_count}×" if fo.individual_count > 1 else "", det.sex if det else None, fo.life_stage))),
            "Field occurrence remarks": fo.occurrence_remarks,
        }
    host = {"relationship": a.biological_relationship.name,
            "organism": media_export.words(taxon, qualifier) if taxon else row.object_label or ""}
    media = [m | {"host": host} for kind, i in targets for m in _media_items(session, kind, i, short)]
    return {"id": a.id, "fo_id": fo.id if fo else None, "short": short,
            "rel": row.rel_name, "name": name, "fields": observed | {"Notes": a.notes},
            "links": _links(session, *targets),
            "annotations": annotations_html(ann_svc.views_for(session, "association", a.id))}, media


def build_specimen_sheet(session_factory, co_id: int, *, on_edit, on_changed, on_delete, on_open_event=None) -> None:
    """Render the specimen sheet into the current container. ``on_edit(part)``: OBJECT, IDENTIFICATIONS, EVENT or
    ASSOCIATIONS is to be edited. ``on_changed``: something was
    added with one of its buttons, which save at once; build the sheet anew."""
    ui.add_head_html(rs.CSS)
    ui.add_head_html(CSS)
    add_chip_css()
    add_map_assets()

    with session_factory() as s:
        co = s.get(CollectionObject, co_id)
        if co is None:
            ui.label("Collection object not found.").classes("text-sm text-negative")
            return
        ev = co.collecting_event
        dets = sp_svc.get_determination_history(s, co_id)
        cur = next((d for d in dets if d.is_current), None) or (dets[0] if dets else None)
        cur_t = cur.taxon if cur else None

        # `determination=cur` reuses the current determination `get_determination_history`
        # already fetched above — see explore.py's identical `determination=td` fix
        # (#170 code review) for why this matters: without it, `export_decision` would
        # lazily re-derive it via `co.determinations`. Only one specimen is ever built
        # per `build_specimen_sheet` call, so this alone is not an N+1 the way the list
        # surfaces were, but it's still a redundant query and the same discipline.
        decision = dwc_export.export_decision(co, event=ev, determination=cur)
        ident = {
            "catalog": co.catalog_number,   # already carries its collection prefix (JJPC-00042)
            "collection": co.repository.collection_full_name if co.repository else "",
            "name": (cur_t.scientific_name or "") if cur_t else "",
            "rank": cur_t.taxon_rank if cur_t else None,
            "authorship": cur_t.scientific_name_authorship if cur_t else None,
            "sex": cur.sex if cur else None,
            "count": co.individual_count,
            "type_status": type_status_text(dets, cur),
            "identified_by": cur.identified_by_person.full_name
                             if (cur and cur.identified_by_person) else None,
            "date_identified": cur.date_identified if cur else None,
            "qualifier": cur.identification_qualifier if cur else None,
            "confidential": bool(co.confidential),
            "event_confidential": bool(ev.confidential) if ev else False,
            "confidential_taxon": decision.confidential_taxon,
            "recorded_by_state": decision.recorded_by_state,
            "determination_reasons": decision.determination_reasons,
        }
        curatorial = {
            "Preparation": co.preparation.name if co.preparation else None,
            "Life stage": co.life_stage,
            "Disposition": co.disposition.name if co.disposition else None,
            "Basis of record": co.basis_of_record,
            "Other catalog #s": catalog_numbers.SEPARATOR.join(
                [f"{r.number} ({r.namespace.name})" for r in co.catalog_numbers if r.number != co.catalog_number]
                + [t for t in [co.other_catalog_numbers] if t]) or None,
            "Collection": ident["collection"],
            "Remarks": co.occurrence_remarks,
        }
        det_hist = _det_rows(s, dets)
        # Media, links and annotations hang off the specimen, its event or a host (#137):
        # each is gathered with its owner's name.
        media = _media_items(s, "collection_object", co_id, "Collection object")
        if ev:
            media += _media_items(s, "collecting_event", ev.id, "Collecting event")
        assocs = []
        for row in bio_svc.get_associations_for_specimen(s, co_id):
            assoc, its_media = _association(s, row)
            assocs.append(assoc)
            media += its_media
        _name_files(s, media, Facts("collection_object", number=co.catalog_number or "", taxon=media_export.taxon_words(cur),
                                    collection=co.repository.collection_full_name or "", **_event_facts(ev)))
        life_stages = [{"stage": r.life_stage, "basis": r.basis_of_record, "date": r.event_date,
                        "remarks": r.remarks} for r in ls_svc.list_life_stages(s, co_id)]
        links = _links(s, ("collection_object", co_id))

        annotations = {
            "Collection object": annotations_html(ann_svc.views_for(s, "specimen", co_id)),
            "Collecting event": annotations_html(ann_svc.views_for(s, "event", ev.id)) if ev else "",
        }

        place = format_place(ev) if ev else ""
        ev_data = _event_data(ev)

    with session_factory() as s:
        permits = [(c, e) for c, e in permits_svc.permits_of(s, co_id)]
        loans = loans_svc.loans_of(s, co_id)

    def _in_queue() -> bool:
        with session_factory() as s:
            return pq_svc.specimen_in_queue(s, co_id)

    def _reprint() -> bool:
        # Queue a full reprint of this saved specimen (#38): locality + identifier +
        # one label per identification. Grouped under "Reprint" in the queue, where the
        # user reviews/prunes/prints. Does not touch the record — only stages labels.
        # Returns True on success so the button can disable itself (now already queued).
        try:
            with session_factory() as s:
                with s.begin():
                    summ = pq_svc.reprint_specimen(s, co_id)
        except Exception as exc:
            ui.notify(f"Reprint failed: {exc}", type="negative")
            return False
        if summ.total == 0:
            ui.notify("Nothing to reprint for this collection object.", type="warning")
            return False
        ui.notify(
            f"Queued {summ.total} label{'s' if summ.total != 1 else ''} for reprint — "
            "open the Print queue tab to review and print.",
            type="positive")
        return True

    def _add_buttons(kind: str, target_id: int, of: str, *, link=None, tags=False, named=True) -> None:
        _adders(session_factory, kind, target_id, of, link=link, tags=tags, named=named,
                on_close=on_changed)

    _render_specimen(ident, curatorial, det_hist, assocs, life_stages, links, media,
                     place, ev_data, on_edit=on_edit, on_delete=on_delete, on_open_event=on_open_event,
                     on_reprint=_reprint, in_queue=_in_queue,
                     annotations=annotations, permits=permits, loans=loans,
                     add_buttons=_add_buttons, co_id=co_id,
                     labels=lambda drawn: build_specimen_labels(session_factory, co_id, on_drawn=drawn))


def _adders(session_factory, kind: str, target_id: int, of: str, *, on_close, link=None,
            tags: bool = False, named: bool = True) -> None:
    """The buttons that add something to one record of the sheet: media, a link (``link``: the
    record it belongs to) and tags. ``of`` names the record in the windows and tooltips."""
    build_media_button(session_factory, target_kind=kind, target_id_getter=lambda: target_id,
                       icon="add_photo_alternate", label="Add media" if named else "",
                       tooltip=f"Media of {of}", on_close=on_close)
    if link:
        build_external_id_button(session_factory, target_kind=link[0],
                                 target_id_getter=lambda: link[1], label="Add link" if named else "",
                                 tooltip=f"Links of {of}, e.g. an iNaturalist observation",
                                 on_close=on_close)
    if tags:
        build_annotation_button(
            session_factory, target={"collection_object": "specimen", "collecting_event": "event"}[kind],
            target_id_getter=lambda: target_id, label="Tags" if named else "",
            tooltip=f"Tags & attributes of {of}", on_close=on_close)


def _det_rows(session, dets) -> list[dict]:
    """The identifications of a specimen or an observation for ``_det_block``, the current first."""
    return [{
        "name": (d.taxon.scientific_name or "") if d.taxon else (d.verbatim_identification or ""),
        # The name used back then, only where the taxon is called something else today.
        "used": d.verbatim_identification if d.taxon and d.verbatim_identification
                != taxa_svc.compose_full_name(session, d.taxon) else None,
        "sex": d.sex,
        "remarks": d.identification_remarks,
        "rank": d.taxon.taxon_rank if d.taxon else None,
        "authorship": d.taxon.scientific_name_authorship if d.taxon else None,
        "by": d.identified_by_person.full_name if d.identified_by_person else None,
        "date": d.date_identified,
        "qualifier": d.identification_qualifier,
        "type_status": d.type_status,
        "current": bool(d.is_current),
    } for d in sorted(dets, key=lambda d: not d.is_current)]


def _event_data(ev) -> dict:
    """What the sheet of a specimen or an observation shows of its event."""
    return {
        "event_id": ev.id if ev else None,
        "date": ev.event_date if ev else None,
        "recorded_by": ev.recorded_by if ev else None,
        "habitat": ev.habitat_obj.name if (ev and ev.habitat_obj) else None,
        "protocol": ev.sampling_protocol_obj.name if (ev and ev.sampling_protocol_obj) else None,
        "lat": ev.decimal_latitude if ev else None,
        "lon": ev.decimal_longitude if ev else None,
        "unc": ev.coordinate_uncertainty_in_meters if ev else None,
    }


def _co_summary(session, co) -> dict:
    """rs.specimen_html kwargs for one specimen under its event (locality omitted — the
    event IS the locality above)."""
    dets = sp_svc.get_determination_history(session, co.id)
    cur = next((d for d in dets if d.is_current), None) or (dets[0] if dets else None)
    t = cur.taxon if cur else None
    # `determination=cur` — see `build_specimen_sheet`'s identical comment (#170 code
    # review): avoids `export_decision` lazily re-deriving what `dets` already found.
    decision = dwc_export.export_decision(co, event=co.collecting_event, determination=cur)
    return {
        "co_id": co.id,
        "catalog": co.catalog_number,
        "name": (t.scientific_name or "") if t else "",
        "rank": t.taxon_rank if t else None,
        "authorship": t.scientific_name_authorship if t else None,
        "qualifier": cur.identification_qualifier if cur else None,
        "hosts": [h for a in co.subject_associations if (h := bio_svc.association_host(session, a))],
        "sex": cur.sex if cur else None,
        "count": co.individual_count,
        "identified_by": cur.identified_by_person.full_name
                         if (cur and cur.identified_by_person) else None,
        "date_identified": cur.date_identified if cur else None,
        "confidential": bool(co.confidential),
        "event_confidential": bool(co.collecting_event.confidential) if co.collecting_event else False,
        "confidential_taxon": decision.confidential_taxon,
        "recorded_by_state": decision.recorded_by_state,
        "determination_reasons": decision.determination_reasons,
    }


def build_event_sheet(session_factory, ev_id: int, *, on_edit, on_changed, on_delete, on_open_specimen=None,
                      on_open_event=None, on_open_observation=None, on_add_objects=None) -> None:
    """Read-only collecting-event sheet: the place (map + habitat media), the specimens
    collected and the field observations made there, each linking to its own record."""
    import app.services.events as ev_svc
    ui.add_head_html(rs.CSS)
    ui.add_head_html(CSS)
    add_chip_css()
    add_map_assets()

    with session_factory() as s:
        ev = s.get(CollectingEvent, ev_id)
        if ev is None:
            ui.label("Event not found.").classes("text-sm text-negative")
            return
        place = format_place(ev)
        ev_data = {
            "date": ev.event_date, "verbatim_date": ev.verbatim_event_date,
            "recorded_by": ev.recorded_by,
            "habitat": ev.habitat_obj.name if ev.habitat_obj else None,
            "protocol": ev.sampling_protocol_obj.name if ev.sampling_protocol_obj else None,
            "lat": ev.decimal_latitude, "lon": ev.decimal_longitude,
            "unc": ev.coordinate_uncertainty_in_meters,
            "confidential": bool(ev.confidential),
            "verbatim_locality": ev.verbatim_locality,
        }
        detail = {
            "Continent": ev.continent,
            "Country": ev.country_obj.name if ev.country_obj else None,
            "State / province": ev.state_province_obj.name if ev.state_province_obj else None,
            "Region": ev.administrative_region_obj.name if ev.administrative_region_obj else None,
            "County": ev.county_obj.name if ev.county_obj else None,
            "Municipality": ev.municipality,
            "Island": ev.island_obj.name if ev.island_obj else None,
            "Elevation": format_elevation(ev.minimum_elevation_in_meters,
                                          ev.maximum_elevation_in_meters) or None,
            "Field number": ev.field_number,
            "Location remarks": ev.location_remarks,
            "Event remarks": ev.event_remarks,
        }
        original = {
            "Original label": ev.verbatim_label,
            "Verbatim locality": ev.verbatim_locality,
            "Verbatim date": ev.verbatim_event_date,
            "Verbatim elevation": ev.verbatim_elevation,
            "Verbatim coordinates": ev.verbatim_coordinates,
            "Coordinate system": ev.verbatim_coordinate_system,
            # The datum of every coordinate entered here; only another one says something.
            "Datum": ev.geodetic_datum if ev.geodetic_datum != "WGS84" else None,
            "Coordinate precision": ev.coordinate_precision,
            "Georeferenced by": ev.georeferenced_by,
            "Georeferenced on": ev.georeferenced_date,
            "Protocol": ev.georeference_protocol,
            "Sources": ev.georeference_sources,
            "Verification": ev.georeference_verification_status,
            "Georeference remarks": ev.georeference_remarks,
        }
        media = _media_items(s, "collecting_event", ev_id, "Collecting event")
        _name_files(s, media, Facts("collecting_event", record=f"#{ev_id}", **_event_facts(ev)))
        specimens = [_co_summary(s, co) for co in ev.collection_objects]
        observations = explore_svc.query_observations(
            s, where=[FieldOccurrence.collecting_event_id == ev_id])
        nearby = ev_svc.nearest_events(s, ev_id, n=5)
        ann_html = annotations_html(ann_svc.views_for(s, "event", ev_id))

    from app.ui.add_observations import open_add_observations
    from app.ui.event_locality_labels import open_event_locality_dialog
    _render_event(place, ev_data, detail, original, media, specimens, observations, nearby,
                  on_open_observation=on_open_observation,
                  on_add_observations=lambda: open_add_observations(
                      session_factory, ev_id, on_saved=on_changed),
                  on_edit=on_edit, on_delete=on_delete, on_open_specimen=on_open_specimen, on_open_event=on_open_event,
                  on_print_labels=lambda: open_event_locality_dialog(session_factory, ev_id),
                  on_add_objects=(lambda: on_add_objects(ev_id)) if on_add_objects else None,
                  annotations=ann_html,
                  add_buttons=lambda: _adders(session_factory, "collecting_event", ev_id,
                                              "this collecting event", tags=True, on_close=on_changed),
                  labels=lambda: _event_labels(session_factory, ev_id))


def _render_event(place, ev, detail, original, media, specimens, observations, nearby, *,
                  on_edit, on_delete, on_open_specimen, on_open_event, on_open_observation, on_add_observations, on_print_labels=None, on_add_objects=None,
                  annotations: str = "", add_buttons, labels) -> None:
    # ── locality banner ──
    with ui.card().classes("w-full shadow-sm"):
        with ui.row().classes("items-start gap-3 w-full no-wrap"):
            with ui.column().classes("flex-1 min-w-0 gap-1"):
                lock = rs.lock_html(own=ev["confidential"])
                ui.html(f'<div class="rsheet-hero" style="font-size:1.25rem">'
                        f'{mark("Location", _html.escape(place)) or "— no locality —"} {lock}</div>')
                meta = _event_meta_html(ev)
                if meta:
                    ui.html(f'<div class="rsheet-muted">{meta}</div>')
            # Same order as the specimen sheet: what can be added, Edit, then its print action.
            with ui.row().classes("items-center gap-2 shrink-0"):
                add_buttons()
                ui.button("Edit", icon="edit", on_click=on_edit).props("no-caps unelevated")
                if on_print_labels:
                    # Locality labels for this event without a specimen (nothing recorded).
                    ui.button("Print labels", icon="print", on_click=on_print_labels) \
                        .props("no-caps outline") \
                        .tooltip("Add locality labels for this event to the print queue")
                _delete_button(on_delete)

    by_id = {sp["co_id"]: sp for sp in specimens}
    with ui.element("div").classes("rsheet-cols rsheet-cols--event"):
        with ui.element("div").classes("rsheet-col"):
            has_point = ev["lat"] is not None and ev["lon"] is not None
            if has_point or any(detail.values()):
                with _panel("Place")[1]:
                    _sheet_map(ev, list(by_id) or [0],
                               lambda i: (_specimen_popup(by_id[i], place, ev) if i in by_id
                                          else rs.event_html(summary=place, n_specimens=0,
                                                             confidential=ev["confidential"])),
                               on_open=on_open_specimen if by_id else None)
                    _grid(detail)
            if any(original.values()):
                with _panel("Original label & georeference")[1]:
                    _grid(original)
        with ui.element("div").classes("rsheet-col"):
            head, body = _panel(f"Collection objects ({len(specimens)})")
            if on_add_objects:
                with head:
                    ui.button("Add collection objects", icon="add", on_click=on_add_objects) \
                        .props("flat dense no-caps size=sm").tooltip("Opens Digitization with this collecting event")
            with body.classes(remove="gap-2", add="gap-0"):
                for sp in specimens:
                    _specimen_row(sp, on_open_specimen)
                if not specimens:
                    ui.html('<div class="rsheet-muted">No collection objects.</div>')
            head, body = _panel(f"Field occurrences ({len(observations)})", why=_WHY_OBSERVATIONS)
            with head:
                ui.button("Add field occurrences", icon="add", on_click=on_add_observations) \
                    .props("flat dense no-caps size=sm") \
                    .tooltip("Several at once, from iNaturalist links or by name")
            with body.classes(remove="gap-2", add="gap-0"):
                for r in observations:
                    row = ui.html(rs.explore_row_html(r, locality="", event_date=None, recorded_by=None)) \
                        .classes("ex-spec-row w-full")
                    if on_open_observation:
                        row.on("click", lambda _, i=r.fo_id: on_open_observation(i))
            labels()
        with ui.element("div").classes("rsheet-col"):
            if media:
                _media_panel(media)
            if annotations:
                with _panel("Tags & attributes")[1]:
                    ui.html(annotations)
            if nearby:
                with _panel("Nearby events")[1].classes(remove="gap-2", add="gap-0"):
                    for e in nearby:
                        km = e["distance_m"] / 1000
                        dist = f"{e['distance_m']:.0f} m" if km < 1 else f"{km:.1f} km"
                        row = ui.element("div").classes("ex-spec-row w-full")
                        with row:
                            ui.html(f'<div style="font-size:.85rem">{_html.escape(e["label"])}'
                                    f'</div><div class="rsheet-muted">{dist} away · '
                                    f'{e["n_specimens"]} collection object(s)</div>')
                        if on_open_event:
                            row.on("click", lambda _, i=e["id"]: on_open_event(i))


def _render_specimen(ident, curatorial, det_hist, assocs, life_stages, links, media,
                     place, ev, *, on_edit, on_delete, on_open_event, on_reprint,
                     in_queue, labels, annotations: dict | None = None,
                     permits=(), loans=(), add_buttons, co_id: int) -> None:
    # ── identity banner ──
    with ui.card().classes("w-full shadow-sm"):
        with ui.row().classes("items-start gap-3 w-full no-wrap"):
            with ui.column().classes("flex-1 min-w-0 gap-1"):
                # The open-nomenclature qualifier is rendered INTO the name (two-group rule
                # in taxa._place_qualifier), not as a separate trailing chip — one convention
                # everywhere a determination is shown (CLAUDE.md §2).
                name = (mark("scientificName", rs.name_html(
                            ident["name"], ident["rank"], ident["authorship"], ident["qualifier"]))
                        if ident["name"] else '<span class="rs-none">— no identification —</span>')
                bits = mark("sex" if ident["sex"] else "individualCount",
                            rs._bits(ident["sex"], ident["count"]))
                typ = _type_html(ident["type_status"])
                ui.html(f'<div class="rsheet-hero">{name} {bits} {typ}</div>')
                det = mark("identifiedBy",
                           rs._det_html(ident["identified_by"], ident["date_identified"]))
                cat = mark("catalogNumber", _html.escape(id_svc.catalog_label(ident["catalog"])))
                lock = rs.lock_html(own=ident["confidential"], from_event=ident["event_confidential"],
                                    taxon=ident["confidential_taxon"])
                consent = rs.consent_badge_html(ident["recorded_by_state"])
                doubt = rs.identification_doubt_badge_html(ident["determination_reasons"])
                ui.html(f'<span class="rs-cat">{cat}</span>'
                        f'  ·  <span class="rsheet-muted">{_html.escape(ident["collection"] or "")}</span>'
                        f'  {det}  {lock}{consent}{doubt}')
            with ui.row().classes("items-center gap-2 shrink-0"):
                add_buttons("collection_object", co_id, "this collection object",
                            link=("collection_object", co_id), tags=True)
                ui.button("Edit", icon="edit", on_click=lambda: on_edit(OBJECT)).props("no-caps unelevated") \
                    .tooltip("Edit the collection object: collection, numbers, preparations, permits, remarks")
                # The tooltip lives on a wrapper, not the button: a disabled Quasar
                # button swallows hover, so a tooltip on the button itself would not
                # show once it greys out. One tooltip, text updated in place (calling
                # .tooltip() twice would stack two that both show on hover).
                with ui.element("div").classes("inline-flex"):
                    reprint_btn = ui.button("Reprint", icon="print").props("no-caps outline")
                    reprint_tip = ui.tooltip("")

                def _set_reprint_disabled(disabled: bool):
                    reprint_btn.set_enabled(not disabled)
                    reprint_tip.set_text(
                        "Already in the print queue" if disabled
                        else "Reprint this collection object's labels")

                def _do_reprint():
                    if on_reprint():           # queued OK → now already in the queue
                        _set_reprint_disabled(True)

                reprint_btn.on("click", _do_reprint)
                _set_reprint_disabled(in_queue())
                _delete_button(on_delete)

    with ui.element("div").classes("rsheet-cols"):
        with ui.element("div").classes("rsheet-col"):
            if media:
                _media_panel(media)
            _identifications_panel(det_hist, on_edit)
        with ui.element("div").classes("rsheet-col"):
            _event_panel(place, ev, "Collected by", on_open_event, _specimen_popup(ident, place, ev),
                         on_change=lambda: on_edit(EVENT))
            head, body = _panel("Life & ecology")
            with body:
                _ecology_block(assocs, life_stages, links, add_buttons)
                if not assocs:
                    boxed_button("Add biological association", "add", lambda: on_edit(ASSOCIATIONS)).classes("self-start")
            if assocs:
                _head_button(head, "edit", "edit", lambda: on_edit(ASSOCIATIONS), "Edit the biological associations")
        with ui.element("div").classes("rsheet-col"):
            with _panel("In the collection")[1]:
                _grid(curatorial)
                labels(lambda: _set_reprint_disabled(in_queue()))
            shown = {k: v for k, v in (annotations or {}).items() if v}
            if shown:
                with _panel("Tags & attributes")[1]:
                    for label, html in shown.items():
                        ui.html(f'<div class="rsheet-muted">{label}</div>{html}')
            if loans or permits:
                kinds = list(dict.fromkeys(c.kind for c, _ in permits))
                title = [KINDS[k][1] for k in kinds] + (["Loans"] if loans else [])
                with _panel(", ".join(title))[1]:
                    for v, back in loans:
                        ui.html(_loan_html(v, back))
                    for c, e in sorted(permits, key=lambda p: kinds.index(p[0].kind)):
                        how = {"covered": "matches its filters" if c.kind == permits_svc.PROJECT
                               else "covered", "not_covered": "added by you, does not match its filters" if c.kind == permits_svc.PROJECT
                               else "added by you, not covered", "added": "added by you"}.get(e.group, "to check")
                        if e.group == "covered" and e.added:
                            how += ", added by you"
                        kind = f"{KINDS[c.kind][0].lower()}, " if len(title) > 1 and c.kind else ""
                        ui.html(f'<div>{_html.escape(c.title)} <span class="rsheet-muted">· {kind}{how}</span>'
                                + "".join(f'<div class="rsheet-muted">{_html.escape(r)}</div>'
                                          for r in e.reasons) + "</div>")


def _head_button(head, text: str, icon: str, on_click, tooltip: str = "") -> None:
    """In the heading of a panel, what is done with it."""
    with head:
        button = ui.button(text, icon=icon, on_click=on_click).props("flat dense no-caps size=sm")
        if tooltip:
            button.tooltip(tooltip)


def _identifications_panel(dets, on_edit) -> None:
    head, body = _panel("Identifications")
    with body:
        if dets:
            _head_button(head, "edit", "edit", lambda: on_edit(IDENTIFICATIONS), "Edit the identifications")
            body.classes(remove="gap-2", add="gap-0")
            _det_block(dets)
        else:
            boxed_button("Add identification", "add", lambda: on_edit(IDENTIFICATIONS)).classes("self-start")


def _event_panel(place: str, ev: dict, people: str, on_open_event, popup: str, *, on_change=None) -> None:
    """The event on the sheet of a specimen or an observation. ``people``: what its
    collectors are called there; ``popup``: the text at the dot on the map; ``on_change``: to choose another one."""
    if not ev["event_id"] and not on_change:
        return
    head, body = _panel("Collecting event")
    if not ev["event_id"]:
        with body:
            boxed_button("Choose collecting event", "add", on_change).classes("self-start")
        return
    if on_change:
        _head_button(head, "change", "swap_horiz", on_change, "Choose another collecting event")
    with body:
        if place:
            ui.html(f'<div class="rsheet-place">{mark("Location", _html.escape(place))}</div>')
        _grid({"Date": ev["date"],
               people: people_text(ev["recorded_by"]) if ev["recorded_by"] else None,
               "Habitat": ev["habitat"], "Sampling protocol": ev["protocol"]})
        if on_open_event:
            _head_button(head, "open", "open_in_new", lambda: on_open_event(ev["event_id"]))
        _sheet_map(ev, [0], lambda _: popup)


def build_observation_sheet(session_factory, fo_id: int, *, on_edit, on_delete, on_changed,
                            on_open_event=None, on_open_specimen=None) -> None:
    """The sheet of a field observation, from the same panels as a specimen's."""
    ui.add_head_html(rs.CSS)
    ui.add_head_html(CSS)
    add_map_assets()
    with session_factory() as s:
        rows = explore_svc.query_observations(s, where=[FieldOccurrence.id == fo_id])
        if not rows:
            ui.label("Field occurrence not found.").classes("text-sm text-negative")
            return
        row = rows[0]
        fo = s.get(FieldOccurrence, fo_id)
        dets = _det_rows(s, fo.determinations)
        media = _media_items(s, "field_occurrence", fo_id, "Field occurrence")
        targets, hosted = [("field_occurrence", fo_id)], []
        for a in fo.object_associations:
            targets.append(("biological_association", a.id))
            media += [m | {"host": {"relationship": a.biological_relationship.name}}
                      for m in _media_items(s, "biological_association", a.id, "Biological association")]
            if a.subject_collection_object is not None:
                hosted.append((a.biological_relationship.name, _co_summary(s, a.subject_collection_object)))
        media += _media_items(s, "collecting_event", fo.collecting_event_id, "Collecting event")
        _name_files(s, media, Facts("field_occurrence", **_event_facts(fo.collecting_event), taxon=media_export.taxon_words(
            next((d for d in fo.determinations if d.is_current), None))))
        links = _links(s, *targets)
        facts = {"Individuals": fo.individual_count, "Life stage": fo.life_stage,
                 "Basis of record": fo.basis_of_record, "Occurrence remarks": fo.occurrence_remarks}
        place, ev = format_place(fo.collecting_event), _event_data(fo.collecting_event)

    with ui.card().classes("w-full shadow-sm"):
        with ui.row().classes("items-start gap-3 w-full no-wrap"):
            with ui.column().classes("flex-1 min-w-0 gap-1"):
                name = mark("scientificName", rs.name_html(
                    row.taxon_name, row.taxon_rank, row.authorship, row.identification_qualifier)) \
                    if row.taxon_name else '<span class="rs-none">— no identification —</span>'
                ui.html(f'<div class="rsheet-hero">{name} '
                        f'{mark("sex" if row.sex else "individualCount", rs._bits(row.sex, row.count))}</div>')
                lock = rs.lock_html(own=row.confidential, from_event=row.event_confidential,
                                    taxon=row.confidential_taxon)
                ui.html(f'{rs.observation_html(row.host_of)}  ·  '
                        f'<span class="rsheet-muted">seen, not collected</span>  '
                        f'{mark("identifiedBy", rs._det_html(row.identified_by, row.date_identified))}  {lock}')
            with ui.row().classes("items-center gap-2 shrink-0"):
                _adders(session_factory, "field_occurrence", fo_id, "this field occurrence",
                        link=("field_occurrence", fo_id), on_close=on_changed)
                ui.button("Edit", icon="edit", on_click=lambda: on_edit(OBJECT)).props("no-caps unelevated") \
                    .tooltip("Edit the field occurrence: count, life stage, remarks, links, media")
                if not hosted:          # a host goes with the association on its specimen
                    _delete_button(on_delete)

    with ui.element("div").classes("rsheet-cols"):
        with ui.element("div").classes("rsheet-col"):
            if media:
                _media_panel(media)
            _identifications_panel(dets, on_edit)
        with ui.element("div").classes("rsheet-col"):
            # A host shares the event of its collection object, so it has none to choose.
            _event_panel(place, ev, "Observed by", on_open_event, rs.explore_row_html(row),
                         on_change=None if hosted else lambda: on_edit(EVENT))
        with ui.element("div").classes("rsheet-col"):
            with _panel("Field occurrence")[1]:
                _grid(facts)
            if links:
                with _panel("Links")[1]:
                    ui.html(_links_html(links))
            if hosted:
                with _panel("Host of")[1].classes(remove="gap-2", add="gap-0"):
                    for relationship, sp in hosted:
                        ui.html(f'<div class="rsheet-muted">{_html.escape(relationship)}</div>')
                        _specimen_row(sp, on_open_specimen)


def _delete_button(on_delete) -> None:
    """The last of a sheet's actions, on all three alike."""
    ui.button("Delete", icon="delete", on_click=on_delete).props("no-caps outline")


def _event_labels(session_factory, ev_id: int) -> None:
    _, body = _panel("Locality labels")
    build_event_labels(session_factory, ev_id, body, card=body.parent_slot.parent)


def _panel(title: str, *, why: tuple[str, ...] = ()) -> tuple:
    """A panel of the sheet: its heading row, for buttons at the right, and its body. ``why``: the
    text behind its "?", for a panel that needs more than the class it stands for."""
    with ui.card().classes("w-full shadow-sm gap-2"):
        with ui.row().classes("w-full items-center gap-1 no-wrap") as head:
            heading = ui.label(title).classes("rsheet-hd").style("margin:0")
            if why:
                explain(heading, *why)
            ui.space()
        body = ui.column().classes("w-full gap-2")
    return head, body


def _loan_html(v, back: str | None) -> str:
    out = v.direction == loans_svc.OUT
    text = f"{'Lent to' if out else 'On loan from'} {_html.escape(v.title)}"
    when = f"returned {back}" if back else " · ".join(filter(None, [
        "still out" if out else "still here", v.date_due and f"due back {v.date_due}"]))
    late = not back and v.status == loans_svc.OVERDUE
    return (f'<div>{text} <span class="rsheet-muted"'
            f'{" style=color:var(--tp-danger)" if late else ""}>· {when}</span></div>')


def _rows_html(fields: dict[str, str]) -> str:
    """Label and value (HTML) per row; "" when no row has a value."""
    rows = "".join(f"<dt>{_html.escape(k)}</dt><dd>{v}</dd>" for k, v in fields.items() if v)
    return f'<dl class="rsheet-grid">{rows}</dl>' if rows else ""


def _grid(fields: dict) -> None:
    html = _rows_html({k: _html.escape(str(v)) for k, v in fields.items() if v is not None})
    if html:
        ui.html(html)


def _event_meta_html(ev: dict) -> str:
    """Date · collector · habitat · protocol, each present one with its Darwin Core term."""
    return "  ·  ".join(x for x in (
        mark("eventDate", _html.escape(ev["date"] or "")),
        mark("recordedBy", _html.escape(f'leg. {people_text(ev["recorded_by"])}' if ev["recorded_by"] else "")),
        mark("habitat", _html.escape(ev["habitat"] or "")),
        mark("samplingProtocol", _html.escape(ev["protocol"] or ""))) if x)


def _type_html(type_status: str | None) -> str:
    return mark("typeStatus", f'<span class="rsheet-type">{_html.escape(type_status)}</span>'
                if type_status else "")


def _det_block(dets) -> None:
    for d in dets:
        name = mark("scientificName", rs.name_html(
            d["name"], d["rank"], d["authorship"], d["qualifier"])) if d["name"] else "—"
        ty = " " + _type_html(d["type_status"])
        sex = " " + mark("sex", rs._bits(d["sex"], None))
        cur = ' <span class="rs-badge">current</span>' if d["current"] else ""
        meta = "  ·  ".join(x for x in (
            mark("identifiedBy", _html.escape(f'det. {d["by"]}' if d["by"] else "")),
            mark("dateIdentified", _html.escape(d["date"] or ""))) if x)
        used = mark("verbatimIdentification", taxa_svc.render_full_name_frozen(
            d["used"], qualifier=d["qualifier"], taxon_rank=d["rank"]) if d["used"] else "")
        lines = [f'<div class="rsheet-muted">{x}</div>'
                 for x in (meta, used and f"identified as {used}") if x]
        if d["remarks"]:
            lines.append(f'<div>{mark("identificationRemarks", _html.escape(d["remarks"]))}</div>')
        cls = "rsheet-det rsheet-det--cur" if d["current"] else "rsheet-det"
        ui.html(f'<div class="{cls}">{name}{sex}{ty}{cur}{"".join(lines)}</div>').classes("w-full")


def _links_html(links) -> str:
    out = []
    for e in links:
        text = _html.escape(e["label"] or e["value"])
        # Only a web address becomes a link: the value is free text.
        web = e["value"].lower().startswith(("http://", "https://"))
        shown = (f'<a href="{_html.escape(e["value"])}" target="_blank" rel="noopener">{text}</a>'
                 if web else text if not e["label"] else f'{text}: {_html.escape(e["value"])}')
        more = " · ".join(_html.escape(x) for x in (e["source"], e["remarks"]) if x)
        out.append(f'<div>🔗 {shown}{f" <span class=rsheet-muted>· {more}</span>" if more else ""}</div>')
    return "".join(out)


def _ecology_block(assocs, life_stages, links, add_buttons) -> None:
    """Each fact under its owner: first the specimen's own, then per association its host's."""
    if life_stages or links:
        stages = "".join("<div>" + " · ".join(
            f'<span class="rsheet-muted">{_html.escape(x)}</span>' if i > 1 else _html.escape(x)
            for i, x in enumerate((r["stage"], r["date"], r["basis"], r["remarks"])) if x) + "</div>"
            for r in life_stages)
        ui.html('<div class="rsheet-owner">This collection object</div><div class="rsheet-of">'
                + _rows_html({"Life stages": stages, "Links": _links_html(links)}) + "</div>") \
            .classes("w-full")
    for a in assocs:
        fields = {k: _html.escape(str(v)) for k, v in a["fields"].items() if v}
        inner = _rows_html(fields | {"Links": _links_html(a["links"])}) + a["annotations"]
        with ui.element("div").classes("w-full"):
            with ui.row().classes("w-full items-center gap-0 no-wrap"):
                ui.html(f'<div class="rsheet-owner">'
                        f'{mark("relationshipOfResource", _html.escape(a["rel"]))} {a["name"]}</div>') \
                    .classes("flex-1 min-w-0")
                # An iNaturalist page of the host is one of its observation, as in the editor.
                add_buttons("biological_association", a["id"], a["short"], named=False,
                            link=("field_occurrence", a["fo_id"]) if a["fo_id"]
                            else ("biological_association", a["id"]))
            if inner:
                ui.html(f'<div class="rsheet-of">{inner}</div>')


def _specimen_row(sp: dict, on_open_specimen) -> None:
    """One specimen of ``_co_summary`` in a panel; a click opens it."""
    row = ui.html(rs.specimen_html(**{k: v for k, v in sp.items() if k != "co_id"})) \
        .classes("ex-spec-row w-full")
    if on_open_specimen:
        row.on("click", lambda: on_open_specimen(sp["co_id"]))


def _specimen_popup(sp: dict, place: str, ev: dict) -> str:
    return rs.specimen_html(
        catalog=sp["catalog"], name=sp["name"], rank=sp["rank"], authorship=sp["authorship"],
        qualifier=sp["qualifier"], sex=sp["sex"], count=sp["count"], locality=place,
        event_date=ev["date"], recorded_by=ev["recorded_by"],
        identified_by=sp["identified_by"], date_identified=sp["date_identified"],
        confidential=sp["confidential"], event_confidential=sp["event_confidential"],
                confidential_taxon=sp["confidential_taxon"],
        recorded_by_state=sp["recorded_by_state"],
        determination_reasons=sp["determination_reasons"])


def _sheet_map(ev: dict, ids: list[int], popup_html, *, on_open=None) -> None:
    """The event's place in its panel: one dot per id, with the uncertainty circle. In the line
    above it the coordinates and the zoom buttons, which belong to the map, not to the event."""
    if ev["lat"] is None or ev["lon"] is None:
        return
    with ui.row().classes("items-center justify-between gap-x-2 gap-y-0 w-full"):
        _coordinates(ev)
        zooms = ui.row().classes("items-center gap-1 no-wrap").props('role=group aria-label="Zoom"')
    build_specimen_map([(i, ev["lat"], ev["lon"], ev["unc"]) for i in ids], popup_html,
                       height="340px", on_open=on_open, zooms=zooms, wheel_zoom=False)


def _coordinates(ev: dict) -> None:
    """Coordinates with their copy button, on both sheets."""
    lat, lon, unc = ev["lat"], ev["lon"], ev["unc"]
    unc_html = mark("coordinateUncertaintyInMeters", f"±{int(unc)} m" if unc else "")
    # Copy exactly like Specimen Digitization: lat, lon, radius — tab-separated.
    copy_text = f'{lat}\t{lon}\t{"" if unc is None else int(unc)}'

    def _copy(t=copy_text):
        ui.run_javascript(f"navigator.clipboard.writeText({json.dumps(t)})")
        ui.notify("Coordinates copied", type="positive")

    with ui.row().classes("items-center gap-1"):
        ui.html(f'<span class="rsheet-muted">{mark("decimalLatitude", f"{lat:.5f}")}, '
                f'{mark("decimalLongitude", f"{lon:.5f}")} {unc_html}</span>')
        ui.button(icon="content_copy", on_click=_copy).props("flat dense round size=sm") \
            .tooltip("Copy latitude, longitude and radius (tab-separated)")


def _media_text(m) -> str:
    """Under a file: what it shows and is called, then who, when and under which licence."""
    title = " · ".join(_html.escape(x) for x in (m["title"], m["caption"]) if x)
    meta = " · ".join(_html.escape(x) for x in (
        m["source"], m["category"], m["capture_date"], m["dims"], m["creator"],
        m["rights_holder"] and f'© {m["rights_holder"]}', m["license"], m["origin"], m["remarks"]) if x)
    return (f'<div class="rsheet-mcap">{title}</div>' if title else "") + \
        f'<div class="rsheet-muted">{meta}</div>'


@save_to.on_page
async def _save_copies(media: list[dict], button) -> None:
    """One where the user says, several into a new folder there, then shown in the file manager."""
    files = [(m["rel"], m["file_name"]) for m in media]
    button.disable()
    try:
        if len(files) == 1:
            path = await save_to.save_file(files[0][1])
            if path is None:
                return
            await asyncio.to_thread(media_export.save_copy, files[0][0], path)
        else:
            parent = await save_to.save_folder("Folder for the files")
            if parent is None:
                return
            path = (await asyncio.to_thread(media_export.save_together, files, parent, media[0]["folder"]))[0]
    except OSError as e:
        ui.notify(f"Not saved: {e}", type="negative", timeout=8000)
        return
    finally:
        if not button.is_deleted:
            button.enable()
    await save_to.written(path, "" if len(files) == 1 else f"{len(files)} files saved in {path.parent}")


def _media_panel(media) -> None:
    head, body = _panel("Media")
    if len(media) > 1:
        with head:
            every = ui.button(f"Save all ({len(media)})", icon="save_alt").props("flat dense no-caps size=sm")
            every.on_click(lambda: _save_copies(media, every))
    with body:
        _media_block(media)


def _media_line(m: dict) -> None:
    """What stands under a file, and "Save a copy" beside it."""
    with ui.element("div").classes("rsheet-mline"):
        ui.html(_media_text(m)).classes("min-w-0")
        one = ui.button("Save a copy", icon="save_alt").props("flat dense no-caps size=sm") \
            .tooltip(f"File name: {m['file_name']}")
        one.on_click(lambda: _save_copies([m], one))


def _media_block(media) -> None:
    """One picture large, all of them small below, each named after what it shows; other files
    as links."""
    pictures = [m for m in media if m["category"] == "Image"]
    pages, thumbs = [], []

    def show(n: int) -> None:
        for i, page in enumerate(pages):
            page.set_visibility(i == n)
        for i, thumb in enumerate(thumbs):
            thumb.classes(add="rsheet-thumb--on") if i == n else thumb.classes(remove="rsheet-thumb--on")

    for m in pictures:
        url = _html.escape(m["url"])
        with ui.element("div").classes("w-full") as page:
            ui.html(f'<a href="{url}" target="_blank" rel="noopener"><img class="rsheet-pic" src="{url}" '
                    f'loading="lazy" alt="{_html.escape(m["caption"] or m["name"])}"></a>')
            _media_line(m)
        pages.append(page)
    if len(pictures) > 1:
        with ui.element("div").classes("rsheet-thumbs"):
            for i, m in enumerate(pictures):
                with ui.element("button").classes("rsheet-thumb").props('type=button') \
                        .on("click", lambda _, i=i: show(i)) as thumb:
                    ui.html(f'<img src="{_html.escape(m["url"])}" loading="lazy" '
                            f'alt="{_html.escape(m["caption"] or m["name"])}">'
                            f'<span>{_html.escape(m["source"])}</span>')
                thumbs.append(thumb)
    show(next((i for i, m in enumerate(pictures) if m["is_primary"]), 0))
    for m in media:
        if m["category"] != "Image":
            icon = _CAT_ICON.get(m["category"], "insert_drive_file")
            ui.html(f'<a class="rsheet-file" href="{_html.escape(m["url"])}" target="_blank" '
                    f'rel="noopener"><span class="material-icons" style="font-size:18px">{icon}</span>'
                    f'{_html.escape(m["name"])}</a>')
            _media_line(m)
