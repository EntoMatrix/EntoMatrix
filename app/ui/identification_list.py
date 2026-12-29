"""Shared identification (determination) list widget.

Three modes:
  In-memory  (co_id is None):        for Digitize — operates on a local list.
             state["get_dets"]()  → list of det dicts for the save handler.
             state["clear"]()     → resets the list (called after save).
  Deferred   (co_id, deferred=True): for Records — rows are loaded from the DB once and
             every edit/add/delete/set-current is STAGED in memory. Nothing is written
             until the card's "Save changes" calls state["commit"](session). The Records
             dirty-poll asks state["has_changes"]().
  Live       (co_id, deferred=False): each action hits the DB immediately. No caller uses
             this any more; kept because Import & Assign and Mounting may want it.

Why deferred is the default in Records: the card has one "Save changes" button, so an
identification silently committing on click contradicts it — a Delete could not be undone
by walking away, and there was no confirmation either. Staging makes the whole card atomic
and puts identification edits under the unsaved-changes banner (#54).

Auto-current logic:
  After every Add, the det with the most recent dateIdentified is automatically
  made current. If no dates are present, the most-recently-added det wins.
  The auto-selected row shows a small grey wand. It goes
  as soon as the user manually picks a different current.
"""
from __future__ import annotations

from datetime import date

from nicegui import ui

from app.ui.added_rows import added_list, added_row, added_text
from app.ui.type_status_field import build_type_status_field

from app.models import Taxon
import app.services.person_defaults as pd_svc
# Controlled vocabulary — single source of truth (app/vocab.py).
from app.vocab import (SEX_OPTIONS as _SEX_OPTIONS, SEX_SYMBOLS as _SEX_SYMBOL,
                       IDENTIFICATION_QUALIFIER_OPTIONS as _QUAL_OPTIONS)

_TYPE_STATUS_OPTIONS = [
    "Holotype", "Paratype", "Lectotype", "Paralectotype", "Neotype", "Syntype",
]
from app.services.taxa import (
    compose_scientific_name,
    compose_full_name,
    format_scientific_name,
    split_scientific_name_authorship,
)
from app.ui.taxon_search import build_taxon_search, _local_item_html
from app.ui.filled_mark import filled_field
from app.ui.date_input import attach_date_validation, append_today_pin
from app.services.persons import USED_AS_IDENTIFIED_BY
from app.ui.person_field import build_person_field
from app.ui.form_section import boxed_button, field_grid, form_section, head_warning, text_field
from app.ui.choice_field import build_choice_field
import app.services.specimens as sp_svc


def build_identification_fields(
    session_factory,
    *,
    default_idby,
    title: str = "Name",
    initial: dict | None = None,
    with_verbatim: bool = True,
    today_pin_always: bool = False,
    filled_in: bool = False,
    with_type: bool = True,
    **taxon_search,
) -> dict:
    """The fields of ONE identification: Name, Identified by, Sex and type, remarks.

    The single definition for adding one, editing one, and the Mounting dialog.
    ``initial`` uses the keys of the returned dict (taxon: ``taxon_id`` / ``taxon_label``);
    ``filled_in``: identified_by and date in ``initial`` are defaults, so they are marked.
    ``taxon_search`` goes to build_taxon_search. ``last_row`` is the row holding the
    remarks, for the caller's button; ``header`` is the right end of the first heading.
    """
    init = initial or {}
    with ui.element("div").classes("ce-form"):
        header, name_body = form_section(title, "account_tree")
        with field_grid("ce-g32"):
            _, by_body = form_section("Identified by", "person")
            sex_header, sex_body = form_section("Sex and type", "star_outline")
            sex_title = next(x for x in sex_header.parent_slot.children if isinstance(x, ui.label))
        last_row = ui.row().classes("w-full items-center no-wrap gap-2")
    fields: dict = {"last_row": last_row, "header": header, "verbatim": None}
    with name_body:
        with field_grid("ce-name"):
            with ui.element("div"):
                fields["taxon"] = build_taxon_search(
                    session_factory,
                    initial_taxon_id=init.get("taxon_id"),
                    initial_label=init.get("taxon_label") or "",
                    **taxon_search)
            # Closed open-nomenclature set (DB CHECK): opens on focus with cf. (first)
            # highlighted, so one Enter adds it. Cleared = definite ID.
            fields["qualifier"] = build_choice_field(
                _QUAL_OPTIONS, "qualifier", initial_value=init.get("qualifier") or None)
        if with_verbatim:
            fields["verbatim"] = text_field(
                "verbatimIdentification", value=init.get("verbatim") or "",
                placeholder="blank = the name above, composed automatically",
            ).tooltip(
                "Record the name exactly as it was used — e.g. "
                "'Carabus preslii pecoudellus Deuve, 1998'. The identification still links to "
                "the taxon chosen above (for search, grouping & export); this only sets the "
                "frozen verbatim identification. Leave blank to use the composed name.")
    with by_body:
        who, when = init.get("identified_by"), init.get("date")
        with filled_field("Filled in: your default person", filled_in and who,
                          lambda: fields["identified_by"]["get_value"]()):
            fields["identified_by"] = build_person_field(
                session_factory, "identifiedBy", used_in=USED_AS_IDENTIFIED_BY,
                default_fn=default_idby, initial_value=who)
        with filled_field("Filled in: today", filled_in and when, lambda: fields["date"].value):
            fields["date"] = text_field("dateIdentified", value=when or "",
                                        placeholder="YYYY-MM-DD").classes("w-full")
            append_today_pin(fields["date"], visible_when_empty=not today_pin_always)
            attach_date_validation(fields["date"], no_future=True)
    def show_type(on: bool) -> None:
        """A type is a specimen: an observation has no type status."""
        type_box.set_visibility(on)
        sex_title.set_text("Sex and type" if on else "Sex")
    fields["show_type"] = show_type
    with sex_body:
        fields["sex"] = ui.select(_SEX_OPTIONS, label="sex", value=init.get("sex") or None) \
            .props("outlined dense")
        with ui.element("div") as type_box:
            fields["type_status"] = build_type_status_field(
                initial_value=init.get("type_status") or None)
    show_type(with_type)
    with last_row:
        fields["remarks"] = text_field("remarks", value=init.get("remarks") or "") \
            .classes("flex-1")
    return fields


def _typed(fields: dict) -> str:
    """What is typed in a field with a list, but not chosen: it is no value yet, and must not be lost unsaid."""
    return next((t for k in ("qualifier", "identified_by", "type_status") if (t := fields[k]["unpicked"]())), "")


def _typed_refused(fields: dict) -> bool:
    if typed := _typed(fields):
        ui.notify(f"“{typed}” is typed but not chosen: choose it from the list.", type="warning")
    return bool(typed)


def build_identification_list(
    session_factory,
    *,
    co_id: int | None = None,
    fo_id: int | None = None,
    initial_dets: list[dict] | None = None,
    on_changed: callable | None = None,
    deferred: bool = False,
) -> dict:
    """Render a determination list widget and return a state dict.

    co_id=None                 → in-memory mode (Digitize).
    co_id=int, deferred=True   → staged mode (Records): edits live in memory until
                                 state["commit"](session) runs inside the card's Save.
    co_id=int, deferred=False  → live mode: each action persists immediately.
    fo_id=int instead of co_id → the same for a field observation, which has no type status.
    """
    # Only live mode writes on click. Deferred and in-memory modes both mutate `_dets`;
    # the difference is that deferred rows carry a DB id and are reconciled against it
    # in commit().
    _saved = co_id is not None or fo_id is not None
    _persist = _saved and not deferred
    _with_type: list[bool] = [fo_id is None]
    # What was only seen is often a plant, so its names are offered for an observation. The
    # search reads the list anew each time, see _show_type.
    _SOURCES = ("local", "taxonworks", "datasets")
    _sources = [*_SOURCES] if fo_id is None else [*_SOURCES, "plants"]

    def _default_idby() -> str | None:
        with session_factory() as s:
            return pd_svc.get_defaults(s)[0]

    _dets: list[dict] = list(initial_dets or [])
    # Rows the user removed from a staged list; deleted from the DB on commit.
    _deleted_ids: list[int] = []

    # taxon_id of the most recently auto-set current determination.
    # None = no auto-selection active (user is in manual control).
    _auto_tid: list[int | None] = [None]

    def _reload_from_db() -> list[dict]:
        result: list[dict] = []
        with session_factory() as s:
            for d in sp_svc.get_determination_history(s, co_id, fo_id=fo_id):
                t = d.taxon
                # The determination name is FROZEN at save time (verbatim, now WITH
                # authorship); fall back to the live composed full name only for legacy
                # rows with none. Split into the parts the renderer needs: the bare name
                # (italic) and the authorship (roman). A legacy verbatim that carried no
                # author simply splits to an empty author — it renders as it was frozen.
                verbatim = d.verbatim_identification or (
                    compose_full_name(s, t) if t else ""
                )
                name_bare, authorship = split_scientific_name_authorship(verbatim)
                if t:
                    is_syn = t.accepted_name_usage_id is not None
                    acc_label = acc_name = acc_rank = acc_auth = None
                    if is_syn and t.accepted_name_usage_id:
                        acc = s.get(Taxon, t.accepted_name_usage_id)
                        if acc:
                            acc_label = format_scientific_name(acc)
                            acc_name, acc_rank = acc.scientific_name, acc.taxon_rank
                            acc_auth = acc.scientific_name_authorship
                else:
                    is_syn = False
                    acc_label = acc_name = acc_rank = acc_auth = None
                result.append({
                    "id":                       d.id,
                    "taxon_id":                 d.taxon_id,
                    "taxon_label":              verbatim,   # plain text for the search-box seed
                    "taxon_name":               name_bare,  # bare name for the renderer
                    "authorship":               authorship,
                    "verbatim_identification":  verbatim,
                    "is_synonym":               is_syn,
                    "accepted_label":           acc_label,
                    "taxon_rank":               t.taxon_rank if t else None,
                    "accepted_name":            acc_name,
                    "accepted_rank":            acc_rank,
                    "accepted_authorship":      acc_auth,
                    "sex":                      d.sex,
                    "type_status":              d.type_status,
                    "identified_by":            d.identified_by_person.full_name if d.identified_by_person else None,
                    "identified_by_id":         d.identified_by_id,
                    "date_identified":          d.date_identified,
                    "identification_qualifier": d.identification_qualifier,
                    "identification_remarks":   d.identification_remarks,
                    "is_current":               bool(d.is_current),
                })
        return result

    # Deferred mode loads the rows once; every later change stays in memory until commit().
    # (Live mode reloads on every _refresh; in-memory mode starts from `initial_dets`.)
    if _saved and deferred:
        _dets = _reload_from_db()
        for _d in _dets:
            _d["_orig_taxon_id"] = _d["taxon_id"]
            _d["_orig_verbatim"] = _d["verbatim_identification"]

    def _taxon_display(taxon_id: int) -> dict:
        """Read-only lookup for a staged taxon pick: name, synonym marker, frozen preview.

        Opens a session but writes nothing. The verbatim name shown here is what commit()
        will freeze — computed the same way (compose_full_name), so the row never previews a
        name different from the one it will store. `taxon_name` / `authorship` are the parts the
        renderer needs (bare name italic, author roman); `verbatim` is the frozen full string.
        """
        with session_factory() as s:
            t = s.get(Taxon, taxon_id)
            if t is None:
                return {}
            name_bare = compose_scientific_name(s, t)
            verbatim = compose_full_name(s, t)
            is_syn = t.accepted_name_usage_id is not None
            acc_label = acc_name = acc_rank = acc_auth = None
            if is_syn and t.accepted_name_usage_id:
                acc = s.get(Taxon, t.accepted_name_usage_id)
                if acc:
                    acc_label = format_scientific_name(acc)
                    acc_name, acc_rank = acc.scientific_name, acc.taxon_rank
                    acc_auth = acc.scientific_name_authorship
            t_rank = t.taxon_rank
            t_auth = t.scientific_name_authorship
        return {"taxon_id": taxon_id, "verbatim_identification": verbatim,
                "taxon_label": verbatim, "taxon_name": name_bare, "authorship": t_auth,
                "is_synonym": is_syn,
                "accepted_label": acc_label, "taxon_rank": t_rank,
                "accepted_name": acc_name, "accepted_rank": acc_rank,
                "accepted_authorship": acc_auth}

    _DIRTY_KEYS = ("id", "taxon_id", "verbatim_identification", "sex", "type_status", "identified_by",
                   "date_identified", "identification_qualifier",
                   "identification_remarks", "is_current")

    def _snapshot() -> list[tuple]:
        """Comparable view of the staged list, for the unsaved-changes poll."""
        return [tuple(d.get(k) for k in _DIRTY_KEYS) for d in _dets]

    _baseline: list[list[tuple]] = [_snapshot()]

    # ── Auto-current helpers ──────────────────────────────────────────────────

    def _pick_current_idx() -> int:
        """Return the index of the det that should be current.

        Most recent dateIdentified wins. Ties and no-date cases resolved by
        list position: the one added last here, else index 0 (loaded newest first).
        """
        dated = [
            (i, d["date_identified"])
            for i, d in enumerate(_dets)
            if d.get("date_identified")
        ]
        if dated:
            return max(dated, key=lambda x: x[1])[0]
        if not _saved or (_dets and _dets[-1]["id"] is None):
            return len(_dets) - 1        # staged ones are added at the end
        return 0


    def _auto_assign_and_mark() -> None:
        """Make the most-recent det current and light up its icon.

        In live mode, persists to DB and reloads. In memory mode, updates
        the _dets list in place.
        """
        if not _dets:
            _auto_tid[0] = None
            return

        target_idx = _pick_current_idx()
        target = _dets[target_idx]

        if not target["is_current"]:
            if _persist:
                with session_factory() as s:
                    with s.begin():
                        sp_svc.set_determination_as_current(s, co_id, target["id"], fo_id=fo_id)
                _dets[:] = _reload_from_db()
            else:
                for d in _dets:
                    d["is_current"] = False
                _dets[target_idx]["is_current"] = True

        # After any reload the target index may have shifted; find current by flag.
        current = next((d for d in _dets if d["is_current"]), None)
        _auto_tid[0] = current["taxon_id"] if current else None

    # ── Render ────────────────────────────────────────────────────────────────

    _edit: dict = {}        # the identification being edited: its "ix" and "changed"; empty: none

    def _editing(but: int | None = None) -> bool:
        """Is something changed in the edit form that is open (of another row than ``but``)?"""
        return bool(_edit) and _edit["ix"] != but and _edit["changed"]()

    def _edits_done(but: int | None = None) -> bool:
        """False, and a word about it, while an edit is open: drawing the list anew would
        erase it, and taking it over could store something half typed."""
        if _editing(but):
            ui.notify("You are still editing an identification. Press Save identification, or "
                      "Cancel editing to drop the changes.", type="warning", timeout=8000)
            return False
        return True

    def _refresh() -> None:
        nonlocal _dets
        _close_edit()
        if _persist:
            _dets = _reload_from_db()
        _draw_rows()

    def _draw_rows() -> None:
        list_col.clear()
        list_col.set_visibility(bool(_dets))     # empty, it would still take the card's gap
        with list_col:
            # The current one on top, whatever its place in the history.
            for i, d in sorted(enumerate(_dets), key=lambda x: not x[1]["is_current"]):
                _render_row(i, d)

    def _do_delete(det: dict, ix: int) -> None:
        if not _edits_done(but=ix):
            return
        if _persist:
            try:
                with session_factory() as s:
                    with s.begin():
                        sp_svc.delete_determination(s, det["id"])
            except Exception as exc:
                ui.notify(f"Failed: {exc}", type="negative")
                return
            _dets[:] = _reload_from_db()
        else:
            # Staged rows already in the DB are deleted on commit; a row added in this
            # session (no id) simply disappears.
            if det.get("id") is not None:
                _deleted_ids.append(det["id"])
            _dets.pop(ix)
        if det["is_current"]:            # the specimen must not be left without a current one
            _auto_assign_and_mark()
        if on_changed:
            on_changed()
        _refresh()

    def _render_row(idx: int, d: dict) -> None:
        # One renderer owns italics/authorship/qualifier — taxa.render_full_name (via
        # _local_item_html). Pass the bare name, its authorship, and the qualifier apart;
        # the name is italic by rank, the author roman, and the qualifier roman by the
        # two-group rule — cf./aff./nr./? prefix the whole name ("cf. Otiorhynchus
        # forticollis (Stierlin, 1861)"), sp./spp./indet./agg./gr. suffix it.
        chip_html = _local_item_html(
            d.get("taxon_name") or d["taxon_label"],
            is_synonym=d["is_synonym"],
            accepted=d.get("accepted_name") or d.get("accepted_label"),
            taxon_rank=d.get("taxon_rank"),
            authorship=d.get("authorship"),
            qualifier=d.get("identification_qualifier"),
            accepted_rank=d.get("accepted_rank"),
            accepted_authorship=d.get("accepted_authorship"),
        )
        sex_sym = _SEX_SYMBOL.get((d.get("sex") or "").lower())
        # The qualifier is rendered inline in the determination name (prefixed or
        # suffixed per its group), so it is intentionally not repeated in the meta line.
        meta_parts = [
            p for p in [
                d.get("type_status"),
                sex_sym,
                f"det. {d['identified_by']}" if d["identified_by"] else None,
                d["date_identified"],
            ] if p
        ]

        with ui.element("div").classes("w-full"):
            # ── info row ──────────────────────────────────────────────────
            with added_row("current" if d["is_current"] else "earlier", editing=_edit.get("ix") == idx):
                if d["is_current"]:
                    is_auto = (
                        _auto_tid[0] is not None
                        and d["taxon_id"] == _auto_tid[0]
                    )
                    ui.icon("check_circle", size="20px").tooltip("Current identification")
                    if is_auto:
                        (
                            ui.icon("auto_fix_high", size="14px")
                            .classes("added-auto")
                            .tooltip(
                                "Automatically selected — most recent dateIdentified. "
                                "Click 'Set current' on another row to override."
                            )
                        )
                else:
                    ui.icon("history", size="20px").tooltip("Earlier identification")

                added_text(chip_html, note=" · ".join(meta_parts))

                if not d["is_current"]:
                    def _do_set_current(_=None, det=d, ix=idx):
                        if not _edits_done():
                            return
                        _auto_tid[0] = None  # user takes manual control
                        if _persist:
                            try:
                                with session_factory() as s:
                                    with s.begin():
                                        sp_svc.set_determination_as_current(
                                            s, co_id, det["id"], fo_id=fo_id
                                        )
                                if on_changed:
                                    on_changed()
                            except Exception as exc:
                                ui.notify(f"Failed: {exc}", type="negative")
                                return
                        else:
                            for x in _dets:
                                x["is_current"] = False
                            _dets[ix]["is_current"] = True
                        _refresh()

                    ui.button("Set current", on_click=_do_set_current) \
                        .props("flat no-caps dense size=sm color=secondary")

                ui.button("", icon="edit", on_click=lambda _=None, ix=idx: _toggle_edit(ix)) \
                    .props('flat dense round size=sm aria-label="Edit identification"') \
                    .tooltip("Edit")
                ui.button("", icon="close", on_click=lambda _=None, det=d, ix=idx: _do_delete(det, ix)) \
                    .props('flat dense round size=sm aria-label="Remove identification"') \
                    .tooltip("Remove")

    # ── Edit one: in the place of the form for a new one ──────────────────────

    def _close_edit() -> None:
        """The form for a new one comes back. It is empty: `_toggle_edit` never hides an entry."""
        _edit.clear()
        edit_slot.clear()
        edit_slot.set_visibility(False)
        new_slot.set_visibility(True)

    def _cancel_edit() -> None:
        _close_edit()
        _draw_rows()

    def _toggle_edit(ix: int) -> None:
        """The pencil. It never drops changes, also not those of its own row: only Cancel editing does."""
        if not _edits_done():
            return
        if _entry_holds():
            ui.notify("You have started a new identification. Add it or clear it first.", type="warning")
            return
        again = _edit.get("ix") == ix
        _close_edit()
        if not again:
            _open_edit(ix, _dets[ix])
        _draw_rows()

    def _open_edit(idx: int, d: dict) -> None:
        new_slot.set_visibility(False)
        edit_slot.set_visibility(True)
        with session_factory() as s:
            t = s.get(Taxon, d["taxon_id"])
            composed = compose_full_name(s, t) if t else ""
        stored = d.get("verbatim_identification")
        shown = "" if stored == composed else stored or ""
        with edit_slot:
            # Correcting a mis-picked taxon (#54). This is a *correction*, not a
            # re-identification: it re-points taxon_id and re-freezes the verbatim name
            # on the same determination, leaving identifiedBy / dateIdentified alone. A
            # genuine re-identification is a new determination — use "Add identification"
            # below, which keeps the old one in the history.
            # The verbatim identification (name as used) is shown only where it says something
            # else than the taxon above. Blank recomposes from the taxon, so a taxon correction
            # re-freezes it.
            _e = build_identification_fields(
                session_factory, default_idby=_default_idby, today_pin_always=True,
                title="Edit identification", with_type=_with_type[0], sources=_sources,
                placeholder="Correct the taxon…",
                initial={
                    "taxon_id": d["taxon_id"], "taxon_label": d["taxon_label"],
                    "qualifier": d["identification_qualifier"],
                    "verbatim": shown,
                    "identified_by": d["identified_by"], "date": d["date_identified"],
                    "sex": d.get("sex"), "type_status": d.get("type_status"),
                    "remarks": d["identification_remarks"],
                })
            e_taxon, e_idby_state, e_dtid = _e["taxon"], _e["identified_by"], _e["date"]
            e_sex, e_type, e_qual = _e["sex"], _e["type_status"], _e["qualifier"]
            e_rem, e_verbatim = _e["remarks"], _e["verbatim"]

            def _resolve_edit_verbatim(s, new_tid, loaded_tid, field_val):
                """The verbatim to store on save: what stands in the field wins, also the old name
                kept with a corrected taxon. Blank as it was opened, with the same taxon: the stored
                name stays, whatever the taxon was renamed to meanwhile. Otherwise the taxon's name."""
                if field_ver := (field_val or "").strip():
                    return field_ver
                if new_tid == loaded_tid and not shown and stored:
                    return stored
                new_t = s.get(Taxon, new_tid)
                return compose_full_name(s, new_t) if new_t else None

            def _do_save_edit(
                _=None, det=d, ix=idx,
                idby=e_idby_state, sx=e_sex, ts=e_type, dt=e_dtid, ql=e_qual, rm=e_rem,
                tx=e_taxon, vb=e_verbatim,
            ) -> bool:
                # Kept now: staged, det IS the row, which the new taxon goes into below.
                old_tid = det["taxon_id"]
                new_tid = tx["taxon_id"]
                if new_tid in (None, -1):
                    ui.notify("Choose a taxon for the identification you are editing."
                              if new_tid is None else
                              "Taxon is still importing — wait a moment.", type="warning")
                    return False
                if _typed_refused(_e):
                    return False
                if _persist:
                    try:
                        with session_factory() as s:
                            with s.begin():
                                idby_id = idby["commit"](s)
                                verbatim = _resolve_edit_verbatim(
                                    s, new_tid, det["taxon_id"], vb.value)
                                sp_svc.update_determination_metadata(
                                    s, det["id"],
                                    sex=sx.value or None,
                                    type_status=ts["get_value"]() or None,
                                    identified_by_id=idby_id,
                                    date_identified=dt.value or None,
                                    identification_qualifier=ql["get_value"]() or None,
                                    identification_remarks=rm.value or None,
                                    verbatim_identification=verbatim,
                                )
                                if new_tid != det["taxon_id"]:
                                    sp_svc.update_determination_taxon(
                                        s, det["id"], taxon_id=new_tid,
                                        verbatim_identification=verbatim)
                        if on_changed:
                            on_changed()
                    except Exception as exc:
                        ui.notify(f"Failed: {exc}", type="negative")
                        return False
                else:
                    # Staged: nothing is written — not even the person. A new determiner
                    # typed here used to be created immediately, so abandoning the
                    # specimen left a stray name in the People list (#60). The NAME is
                    # held; commit()/the Digitize save resolves it to an id.
                    _dets[ix].update({
                        "sex":              sx.value or None,
                        "type_status":      ts["get_value"]() or None,
                        "identified_by":    idby["get_value"](),
                        "identified_by_id": None,
                        "date_identified":          dt.value or None,
                        "identification_qualifier": ql["get_value"]() or None,
                        "identification_remarks":   rm.value or None,
                    })
                    if new_tid != _dets[ix]["taxon_id"]:
                        _dets[ix].update(_taxon_display(new_tid))
                    # Verbatim / original-combination override (same rule as live mode).
                    with session_factory() as s:
                        verbatim = _resolve_edit_verbatim(
                            s, _dets[ix]["taxon_id"], old_tid, vb.value)
                    _dets[ix]["verbatim_identification"] = verbatim
                    _dets[ix]["taxon_label"] = verbatim or ""
                    nb, au = split_scientific_name_authorship(verbatim or "")
                    _dets[ix]["taxon_name"] = nb
                    _dets[ix]["authorship"] = au
                    # The chip re-renders from taxon_name + authorship + the current
                    # qualifier (see _render_row); _refresh() below repaints the row.
                return True

            def _edit_values(e=_e):
                return (e["taxon"]["taxon_id"], e["taxon"]["unpicked"](), _typed(e),
                        *(e[k]["get_value"]() for k in ("qualifier", "identified_by", "type_status")),
                        *(e[k].value or "" for k in ("date", "sex", "remarks", "verbatim")))
            was = _edit_values()
            if d.get("id") is not None:         # one not saved yet has no history to lose
                with _e["header"]:
                    head_warning("Editing an identification is usually not advisable. "
                                 "Create a new identification to keep the history.")
            _edit.update(ix=idx, changed=lambda: _edit_values() != was)
            with _e["last_row"]:
                boxed_button("Cancel editing", "close", _cancel_edit)
                boxed_button("Save identification", "check", lambda: _do_save_edit() and _refresh())
        # The list may be long: the form is above it, perhaps out of sight.
        ui.run_javascript(f"getHtmlElement({edit_slot.id})?.scrollIntoView({{block: 'nearest', behavior: 'smooth'}})")

    # ── Add new identification ────────────────────────────────────────────────
    # One form is shown: this one, or in its place the one of the identification being edited.
    with ui.element("div").classes("w-full") as new_slot:
        _add = build_identification_fields(session_factory, default_idby=_default_idby,
                                           title="New identification", with_type=_with_type[0], sources=_sources)
    edit_slot = ui.element("div").classes("w-full added-edit")

    def _show_type(on: bool) -> None:
        """Digitize: the list is shared by specimens and observations. Call it when empty."""
        _with_type[0] = on
        _sources[:] = _SOURCES if on else [*_SOURCES, "plants"]
        if not on:
            _add["type_status"]["set_value"](None)
        _add["show_type"](on)
    add_taxon_state, add_idby_state, add_dtid = _add["taxon"], _add["identified_by"], _add["date"]
    add_sex, add_type, add_qual = _add["sex"], _add["type_status"], _add["qualifier"]
    add_rem, add_verbatim = _add["remarks"], _add["verbatim"]

    def _entry_holds() -> bool:
        """Is anything at all in the add row, also a default put in by a pin?"""
        return bool(add_taxon_state["taxon_id"] or add_taxon_state["unpicked"]() or _typed(_add)
                    or any(_add[k]["get_value"]() for k in ("identified_by", "type_status", "qualifier"))
                    or any(_add[k].value for k in ("date", "sex", "remarks", "verbatim")))

    def _clear_entry() -> None:
        """Empty the add row."""
        add_taxon_state["clear"]()
        add_idby_state["set_value"](None)
        add_dtid.value = ""
        add_sex.value  = None    # "" would float the label
        add_type["set_value"](None)
        add_qual["set_value"](None)
        add_rem.value  = ""
        add_verbatim.value = ""

    def _do_add(_=None) -> bool:
        """Add the row being entered. True iff it was added — the stepper's Next
        and Save go on only on True."""
        new_tid = add_taxon_state["taxon_id"]
        if not new_tid:
            ui.notify("Select a taxon first.", type="warning")
            return False
        if new_tid == -1:
            ui.notify("Taxon is still importing — wait a moment.", type="warning")
            return False
        if not _edits_done() or _typed_refused(_add):
            return False

        if _persist:
            # Live-DB mode: always create not-current, then auto-assign.
            try:
                with session_factory() as s:
                    with s.begin():
                        idby_id = add_idby_state["commit"](s)
                        # Freeze the determination name at save time — WITH authorship.
                        # An explicit "identified as" (verbatim identification) wins; blank
                        # composes from the taxon.
                        new_t = s.get(Taxon, new_tid)
                        _cv = (add_verbatim.value or "").strip()
                        verbatim = _cv or (compose_full_name(s, new_t) if new_t else None)
                        sp_svc.create_determination(
                            s,
                            collection_object_id=co_id, field_occurrence_id=fo_id,
                            taxon_id=new_tid,
                            sex=add_sex.value or None,
                            type_status=add_type["get_value"]() or None,
                            identified_by_id=idby_id,
                            date_identified=add_dtid.value or None,
                            identification_qualifier=add_qual["get_value"]() or None,
                            identification_remarks=add_rem.value or None,
                            verbatim_identification=verbatim,
                            is_current=0,
                        )
                _dets[:] = _reload_from_db()
                _auto_assign_and_mark()
                if on_changed:
                    on_changed()
            except Exception as exc:
                ui.notify(f"Failed: {exc}", type="negative")
                return False
        else:
            # In-memory mode: append, then auto-assign.
            with session_factory() as s:
                t = s.get(Taxon, new_tid)
                if t:
                    is_syn = t.accepted_name_usage_id is not None
                    acc_label = acc_name = acc_rank = acc_auth = None
                    if is_syn and t.accepted_name_usage_id:
                        acc = s.get(Taxon, t.accepted_name_usage_id)
                        if acc:
                            acc_label = format_scientific_name(acc)
                            acc_name, acc_rank = acc.scientific_name, acc.taxon_rank
                            acc_auth = acc.scientific_name_authorship
                    # An explicit "identified as" (verbatim identification) wins; blank composes.
                    _cv = (add_verbatim.value or "").strip()
                    verbatim = _cv or compose_full_name(s, t)     # frozen at add time, WITH author
                    # Render from the verbatim itself (split author out), so a custom
                    # combination italicises/keeps-roman exactly as stored.
                    name_bare, authorship = split_scientific_name_authorship(verbatim)
                    t_rank = t.taxon_rank
                else:
                    _cv = (add_verbatim.value or "").strip()
                    verbatim = _cv or f"taxon #{new_tid}"
                    is_syn = False
                    name_bare, authorship = split_scientific_name_authorship(verbatim)
                    acc_label = acc_name = acc_rank = acc_auth = t_rank = None

            # No person is created here: a determiner typed for a specimen that is never
            # saved would linger in the People list (#60). The name is carried; the save
            # transaction resolves it.
            _dets.append({
                "id":                       None,
                "_orig_taxon_id":           None,
                "taxon_id":                 new_tid,
                "taxon_label":              verbatim,   # plain text for the search-box seed
                "taxon_name":               name_bare,  # bare name for the renderer
                "authorship":               authorship,
                "verbatim_identification":  verbatim,
                "is_synonym":               is_syn,
                "accepted_label":           acc_label,
                "taxon_rank":               t_rank,
                "accepted_name":            acc_name,
                "accepted_rank":            acc_rank,
                "accepted_authorship":      acc_auth,
                "sex":                      add_sex.value or None,
                "type_status":              add_type["get_value"]() or None,
                "identified_by":            add_idby_state["get_value"](),
                "identified_by_id":         None,
                "date_identified":          add_dtid.value or None,
                "identification_qualifier": add_qual["get_value"]() or None,
                "identification_remarks":   add_rem.value or None,
                "is_current":               False,
            })
            # The new one may take over; another one never does, that would undo a choice
            # of the user, and a Save would store it unseen.
            if (_pick_current_idx() == len(_dets) - 1
                    or not any(d["is_current"] for d in _dets)):
                _auto_assign_and_mark()
            if on_changed:
                on_changed()

        _clear_entry()
        _refresh()
        return True

    with _add["last_row"]:
        boxed_button("Add identification", "add", _do_add)
    with _add["header"]:
        clear_btn = boxed_button("Clear entry", "clear", lambda: _clear_entry())
        clear_btn.set_visibility(False)
        ui.timer(0.3, lambda: clear_btn.set_visibility(_entry_holds()))

    list_col = added_list()             # below the input, the current one on top
    _refresh()

    # ── State interface ───────────────────────────────────────────────────────

    def _state_get_dets() -> list[dict]:
        return list(_dets)

    def _state_clear() -> None:
        nonlocal _dets
        _dets = []
        _auto_tid[0] = None
        _clear_entry()
        _refresh()

    def _state_refresh_person_opts() -> None:
        add_idby_state["refresh"]()

    def _state_has_content() -> bool:
        """True if there are determinations, or the add row holds anything yet —
        including a staged taxon or a push-pin-filled identifiedBy / dateIdentified
        (which are set programmatically, not typed, so value inspection is the only
        reliable signal)."""
        return bool(_dets) or _entry_holds()

    def _state_half_entered() -> bool:
        """The add row holds something but no taxon. The user and today, as the pins put
        them in, do not count: they are defaults, not information about a specimen."""
        if add_taxon_state["taxon_id"]:
            return False
        who, when = add_idby_state["get_value"](), add_dtid.value
        return bool(add_taxon_state["unpicked"]() or _typed(_add)
                    or add_sex.value or add_type["get_value"]() or add_qual["get_value"]()
                    or add_rem.value or add_verbatim.value
                    or (when and when != date.today().isoformat())
                    or (who and who != _default_idby()))

    def _state_importing() -> bool:
        return add_taxon_state["taxon_id"] == -1

    def _state_has_pending() -> bool:
        """True while a taxon is staged in the add row but not yet added — the row that
        a Save would otherwise drop without a word."""
        return bool(add_taxon_state["taxon_id"])

    def _state_missing() -> tuple[list[str], bool]:
        """(what the identification lacks, is it still in the add row?). Recommended only:
        old labels often name neither. Nothing is said before a taxon is chosen."""
        if add_taxon_state["taxon_id"]:
            who, when, in_form = add_idby_state["get_value"](), add_dtid.value, True
        else:
            d = next((d for d in _dets if d["is_current"]), None)
            if d is None:
                return [], False
            who, when, in_form = d["identified_by"], d["date_identified"], False
        return [label for label, value in (("Identified by", who), ("Date identified", when))
                if not (value or "").strip()], in_form

    def _state_has_changes() -> bool:
        """Staged mode: has anything been added, edited, deleted or re-flagged?"""
        return bool(_deleted_ids) or _snapshot() != _baseline[0]

    def _state_commit(session) -> None:
        """Apply the staged determinations to the DB, inside the card's Save transaction.

        Reconciles against the rows loaded at build time: deletions first (so a delete +
        re-add of the same taxon cannot collide), then updates, then creations, and finally
        exactly one `is_current`. Person names are resolved here — not when they were typed
        (#60) — so abandoning the card leaves no stray person.
        """
        if not _saved:
            raise RuntimeError("commit() requires co_id or fo_id (staged Records mode)")
        import app.services.persons as persons_svc

        def _person_id(name: str | None) -> int | None:
            name = (name or "").strip()
            if not name:
                return None
            return persons_svc.get_or_create_person(session, full_name=name).id

        for det_id in _deleted_ids:
            sp_svc.delete_determination(session, det_id)

        # Copies: the save may still fail after this and be repeated with the same list.
        rows = [dict(d) for d in _dets]
        for d in rows:
            idby_id = d.get("identified_by_id") or _person_id(d.get("identified_by"))
            if d.get("id") is None:
                t = session.get(Taxon, d["taxon_id"])
                created = sp_svc.create_determination(
                    session,
                    collection_object_id=co_id, field_occurrence_id=fo_id,
                    taxon_id=d["taxon_id"],
                    sex=d.get("sex"),
                    type_status=d.get("type_status"),
                    identified_by_id=idby_id,
                    date_identified=d.get("date_identified"),
                    identification_qualifier=d.get("identification_qualifier"),
                    identification_remarks=d.get("identification_remarks"),
                    # The name as shown in the row: typed, or composed when it was added.
                    verbatim_identification=d.get("verbatim_identification")
                    or (compose_full_name(session, t) if t else None),
                    is_current=0,
                )
                d["id"] = created.id
            else:
                sp_svc.update_determination_metadata(
                    session, d["id"],
                    sex=d.get("sex"),
                    type_status=d.get("type_status"),
                    identified_by_id=idby_id,
                    date_identified=d.get("date_identified"),
                    identification_qualifier=d.get("identification_qualifier"),
                    identification_remarks=d.get("identification_remarks"),
                )
                verbatim = d.get("verbatim_identification")
                if (d.get("taxon_id") != d.get("_orig_taxon_id")
                        or verbatim != d.get("_orig_verbatim")):
                    # Re-points taxon_id and stores the name the row shows: re-frozen from the
                    # new taxon (#54), or as typed. Untouched rows keep theirs.
                    sp_svc.update_determination_taxon(
                        session, d["id"], taxon_id=d["taxon_id"],
                        **({"verbatim_identification": verbatim} if verbatim else {}))

        current = next((d for d in rows if d["is_current"]), None)
        if current is not None:
            sp_svc.set_determination_as_current(session, co_id, current["id"], fo_id=fo_id)

    return {
        "get_dets": _state_get_dets,
        "entry": lambda: {"taxon_id": add_taxon_state["taxon_id"],
                          "identification_qualifier": add_qual["get_value"]()},
        # A name proposed from outside (iNaturalist), for the add row.
        "has_name": lambda: bool(_dets or add_taxon_state["taxon_id"] or add_taxon_state["unpicked"]()),
        "taxon_ids": lambda: {d["taxon_id"] for d in _dets} | {add_taxon_state["taxon_id"]},
        "propose_taxon": lambda tid: add_taxon_state["choose"](tid),
        "search_taxon": lambda name: add_taxon_state["set_query"](name),
        "clear": _state_clear,
        "show_type": _show_type,
        "has_content": _state_has_content,
        "has_pending": _state_has_pending,
        "half_entered": _state_half_entered,
        "missing": _state_missing,
        "importing": _state_importing,
        "editing": _editing,
        "edits_done": _edits_done,
        "clear_entry": _clear_entry,
        "add_pending": _do_add,
        "has_changes": _state_has_changes,
        "commit": _state_commit,
        "refresh_person_opts": _state_refresh_person_opts,
    }
