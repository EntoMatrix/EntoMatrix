"""Specimen form section — shared specimen-field block across modes.

Renders the "Specimen" card (identifier, count, preparations, lifeStage,
disposition, basisOfRecord, institution/collection code, remarks) used by the
Digitize tab (standard + visiting modes) and the Records edit tab.

``identifier_policy`` controls how the identifier block behaves — it is the only
thing that differs between modes:

  "standard" — catalog_number picked from the reserved-codes dropdown;
               institution/collection code locked to config (display-only).
               Used for normal digitizing where correct numbering is enforced.
  "visiting" — the holding collection is PICKED from the Collections vocabulary
               (or added by name) and catalog_number is an OPTIONAL free-text field
               — a foreign collection's specimen may have no number at all
               (migration 0072). For digitizing specimens held elsewhere. Pure
               data capture — the caller does not reserve codes or print labels.
  "edit"     — the same rows for a saved one, in a window of Records and without
               a card of its own: the number its collection gave it is shown with a
               lock; with none from there it can be entered ONCE. Its numbers of other
               collections have their own section. Other fields seeded from ``initial`` (empty DB values
               stay empty — no create-defaults applied).

The builder is UI-only: it renders fields and exposes the widgets plus helpers
(``get_identifier_fields``, ``refresh_codes``, ``reset``).  Saving — code
assignment, print-queue enqueue, DB writes — stays in the calling tab, because
the modes have genuinely different save paths.
"""
from __future__ import annotations

from nicegui import ui

import app.services.identifiers as id_svc
import app.services.repositories as repo_svc
from app.services import catalog_numbers
from app.services.specimens import next_catalog_number
from app.models import Repository
from app.services.vocabularies import preparation_vocab, disposition_vocab
from app.ui.card_heading import card_heading
from app.ui.form_section import collapsed_section, field_grid, form_section, text_field
from app.ui.loan_field import build_loan_field
from app.ui.number_field import build_number_field
from app.ui.other_numbers import build_other_numbers
from app.ui.permit_field import build_permit_field, shake
from app.ui.repository_field import build_repository_field
from app.ui.vocab_field import build_vocab_field
from app.vocab import (
    LIFE_STAGE_OPTIONS, BASIS_OPTIONS, NEW_SPECIMEN_DEFAULTS,
)


def build_specimen_form(
    session_factory,
    *,
    identifier_policy: str = "standard",
    initial: dict | None = None,
    footer_slot=None,
) -> dict:
    """Render the Specimen card. Returns a handle dict.

    See module docstring for the three ``identifier_policy`` values.

    initial:        edit-mode snapshot with keys individual_count, preparations,
                    life_stage, disposition, basis_of_record, occurrence_remarks,
                    collection_name (seeds the collection picker) and
                    id, numbers and number_there (what it is called in each namespace).

    Handle keys:
      card             — the ui.card element (for visibility toggling)
      policy           — the identifier_policy string
      cat_num, count_in, stage_sel, disp_field, basis_sel,
      inst_code_disp, coll_code_disp, rem_in   — the field widgets.
      prep_field       — the preparations controlled-vocab field handle (a dict
                        with get_value/set_value/commit; commit(session)→preparation_id).
                        inst/coll_code_disp exist only in standard mode (read-only
                        echoes of the default collection).
      repo_field       — the collection picker handle (visiting + edit; None in
                        standard, where the default collection applies).
      get_identifier_fields()
                       — {catalog_number, collection_code, institution_code} of a
                         NEW specimen (the codes are filled in standard mode only).
                         RAISES in edit mode — see the function.
      commit_repository(session)
                       — the repository_id to store: the default collection
                         (standard) or the picked/added one (visiting, edit).
                         Raises ValueError when there is none.
      blockers(), collect(session), values()
                       — what keeps it from being saved, its columns for the save,
                         and the same by name, to see whether something was changed.
      refresh_codes()  — re-query reserved-code options into cat_num (standard only)
      reset()          — clear to create-mode defaults (standard/visiting)
    """
    is_edit     = identifier_policy == "edit"
    is_visiting = identifier_policy == "visiting"
    is_standard = identifier_policy == "standard"
    init = initial or {}

    def _with_session(fn):
        with session_factory() as s:
            return fn(s)

    def _reserved_opts() -> dict:
        return _with_session(id_svc.reserved_codes)

    def _default_repo_codes() -> tuple[str, str]:
        """(collection_code, institution_code) of the flagged default collection, or
        ('', '') if none is set (#83). Standard mode stamps a new specimen with the
        default repository; an empty code makes the caller fail loud rather than stub one."""
        with session_factory() as s:
            r = repo_svc.get_default(s)
            return (r.collection_code, r.institution_code or "") if r else ("", "")

    # Field seed values.  Edit mode mirrors the record (empty stays empty);
    # standard/visiting apply create defaults.
    if is_edit:
        v_count = init.get("individual_count") or 1
        v_preps = init.get("preparations") or ""
        v_stage = init.get("life_stage")          # None -> shown empty
        v_disp  = init.get("disposition")
        v_basis = init.get("basis_of_record")
        v_rem   = init.get("occurrence_remarks") or ""
        v_other = init.get("other_catalog_numbers") or ""
    else:
        v_count = NEW_SPECIMEN_DEFAULTS["individual_count"]
        # preparations pre-fills with the flagged Tier-1 default preparation (empty if
        # none is flagged) — data-driven via the vocab (migration 0052), editable.
        with session_factory() as _s:
            v_preps = preparation_vocab.get_default_name(_s) or ""
        v_stage = NEW_SPECIMEN_DEFAULTS["life_stage"]
        v_disp  = None   # disposition starts empty; set manually or in bulk (Batch tools)
        v_basis = NEW_SPECIMEN_DEFAULTS["basis_of_record"]
        v_rem = ""
        v_other = ""

    # Defaults; reassigned per policy below. ``number``: the handle of catalogNumber, not in standard mode.
    cat_num = inst_code_disp = coll_code_disp = repo_field = loan_field = None
    # Last reserved-code set pushed to the identifier select. The live-refresh
    # (timer) and refresh_codes() both re-push only when this CHANGES — see A4
    # note on refresh_codes().
    _last_codes: list[str] | None = None

    # In Records the window is the card, with its heading.
    with (ui.column().classes("w-full gap-2") if is_edit else ui.card().classes("w-full shadow-sm")) as card:
        if not is_edit:
            with ui.row().classes("items-center gap-2 mb-1 w-full"):
                card_heading("Collection object")
                if is_visiting:
                    ui.label("· held in another collection") \
                        .classes("text-sm").style("color:var(--tp-base-soft)")
                ui.space()
                ui.button("Clear", icon="clear", on_click=lambda: reset()) \
                    .props("flat dense no-caps size=sm") \
                    .tooltip("Clear this card's unsaved fields")
            ui.separator()

        def _count():
            return ui.number("individuals", value=v_count, min=1, precision=0) \
                .props("outlined dense") \
                .tooltip("Number of individuals (individualCount)")

        def _preparations() -> dict:
            return build_vocab_field(session_factory, preparation_vocab, "preparations",
                                     initial_value=v_preps or None)

        with ui.element("div").classes("ce-form"):
            _, object_body = form_section("Object", "qr_code_2")
            if is_edit:                 # its numbers so far; for a new one rarely needed, so in "Details"
                numbers_head, numbers_body = form_section("Other catalog numbers", "tag")
                with numbers_body:
                    other_numbers = build_other_numbers(
                        session_factory, known=init.get("numbers") or (), object_id=init.get("id"),
                        collection=lambda: _collection_id(), head=numbers_head)
            details_body, refresh_details = collapsed_section(
                "Details", "tune", lambda: _details_summary())

        with object_body:
            if is_visiting:
                loan_field = build_loan_field(session_factory, on_pick=lambda v, on: _take_loan(v, on))
            if not is_standard:
                # Identity up top: which collection holds it (picked from the vocabulary,
                # or added by name), and its catalog number there — if it has one.
                with field_grid("ce-g32"):
                    with ui.element("div").classes("lock-in w-full min-w-0") as repo_box:
                        repo_field = build_repository_field(
                            session_factory, "Collection *", exclude_default=is_visiting,
                            initial_value=init.get("collection_name") or None,
                            on_change=lambda: _collection_changed(), classes="w-full")
                    with ui.element("div").classes("w-full min-w-0"):
                        number = build_number_field(
                            "catalogNumber",
                            placeholder="none yet in this collection" if is_edit else "leave empty if it has none",
                            tooltip="The number this collection object carries in that collection. "
                                    "Optional — a collection object without one is recorded without "
                                    "one, but can never be exported. If the collection "
                                    "has a prefix, it stands in front.",
                            hint="Can’t be changed after saving." if is_edit else "")
                        cat_num = number["input"]
                        if is_edit:
                            given = text_field("catalogNumber").classes("w-full").props("readonly").tooltip(
                                "The number this collection gave it. It can no longer be changed.")
                            with given.add_slot("append"):
                                ui.icon("lock", size="18px").style("color:var(--tp-base-soft)")
            if is_visiting:
                with repo_box:
                    lock_btn = ui.button(icon="lock_open") \
                        .on("click.stop", lambda: _toggle_lock()) \
                        .props("flat dense round size=sm tabindex=-1")   # Enter: to the number
                    with lock_btn:
                        lock_tip = ui.tooltip("")
                # A chosen value is not an input, so a click is the attempt to change it.
                repo_box.on("click", lambda: _lock["on"] and _shake_lock())
                with number["box"]:
                    ui.label("add previous number +1").classes("count-tab")
                    # Over the field, not in it: its tooltip would open as well.
                    count_btn = ui.button("+1", on_click=lambda: _toggle_count()) \
                        .props("flat dense no-caps tabindex=-1").classes("count-btn")
                    with count_btn:
                        count_tip = ui.tooltip("")
            with field_grid("ce-g212" if is_standard else "ce-g14"):
                if is_standard:
                    _last_codes = list(_reserved_opts())
                    cat_num = ui.select(
                        options={c: c for c in _last_codes},
                        with_input=True,
                        clearable=True,
                        label="identifier *",
                    ).props("outlined dense")
                count_in = _count()
                prep_field = _preparations()
            permit_field = build_permit_field(session_factory, lockable=not is_edit,
                                              initial=init.get("permit_ids") or ())
        if is_standard:
            # Skip the DB read while the card is hidden (Mounting / Visiting mode);
            # refresh_codes() itself only re-pushes when the set changed (A4).
            def _refresh_code_opts():
                if card.visible:
                    refresh_codes()
            ui.timer(2.0, _refresh_code_opts)

        with details_body:
            with field_grid("ce-g3"):
                stage_sel = ui.select(LIFE_STAGE_OPTIONS, label="lifeStage", value=v_stage) \
                    .props("outlined dense")
                # disposition is an open controlled vocab (#76) — same custom-dropdown
                # UX as preparations; commit(session) → disposition_id at save time.
                disp_field = build_vocab_field(
                    session_factory, disposition_vocab, "disposition",
                    initial_value=v_disp or None)
                basis_sel = ui.select(BASIS_OPTIONS, label="basisOfRecord", value=v_basis) \
                    .props("outlined dense")
            if is_standard:
                _coll0, _inst0 = _default_repo_codes()
                _tip = "The default collection (set in Settings) — applies to every new record"
                with field_grid("ce-g32"):
                    inst_code_disp = text_field("institutionCode", value=_inst0) \
                        .props("readonly").tooltip(_tip)
                    coll_code_disp = text_field("collectionCode", value=_coll0) \
                        .props("readonly").tooltip(_tip)
            if not is_edit:
                other_numbers = build_other_numbers(session_factory, collection=lambda: _collection_id())
            # Texts from before namespaces, or an import: shown as long as there is one.
            othercat_in = text_field("otherCatalogNumbers (without namespace)", value=v_other)
            othercat_in.set_visibility(bool(v_other))
            rem_in = text_field("materialEntityRemarks", value=v_rem)

        def _details_summary() -> str:
            """What the closed section holds, so nothing in it is overlooked."""
            return " · ".join(v for v in (
                stage_sel.value, disp_field["get_value"](), basis_sel.value,
                *(() if is_edit else other_numbers["texts"]()), (othercat_in.value or "").strip(), (rem_in.value or "").strip()) if v)

        refresh_details()

        # Footer: the Confidential flag (left) shares one line with the caller's
        # widgets (media / external-id / life-stage buttons, right) to save vertical
        # space. A confidential specimen is dropped entirely from the DwC export.
        with ui.row().classes("w-full items-center justify-between"):
            conf_chk = (
                ui.checkbox(
                    "Confidential",
                    value=(bool(init.get("confidential")) if is_edit else False),
                )
                .props("dense")
                .tooltip("Withhold from public export — a confidential collection object is "
                         "left out entirely. Local-only flag.")
            )
            if footer_slot is not None:
                with ui.row().classes("items-center gap-1"):
                    footer_slot()

        if is_standard:
            def _refresh_identity_display():
                if not card.visible:   # hidden in Mounting / Visiting mode
                    return
                coll, inst = _default_repo_codes()
                inst_code_disp.value = inst
                coll_code_disp.value = coll
            ui.timer(2.0, _refresh_identity_display)

    def get_identifier_fields() -> dict:
        """The identifier of a new specimen: catalog_number, plus the default
        collection's collection_code / institution_code in standard mode (visiting
        leaves the codes empty — its collection is ``commit_repository``'s business,
        and its catalog_number may be empty).

        This is the specimen *identifier* (catalog number), not its identification
        (taxon determination), and it is a value to write — never a row locator.

        Edit mode has no triplet: an existing row is located by its primary key,
        catalog_number is immutable, and institution_code is not edited. Asking
        here is a programming error, so it RAISES rather than returning a blank
        institution_code that a caller could silently save (a loud failure beats a
        silent wrong value — CLAUDE.md §2).
        """
        if is_edit:
            raise RuntimeError(
                "edit mode has no identifier triplet — the row is saved by id, "
                "what the form holds is ``collect``."
            )
        if is_visiting:
            return {
                "catalog_number":   _entered_number(),
                "collection_code":  "",
                "institution_code": "",
            }
        coll, inst = _default_repo_codes()  # standard: stamp with the default collection
        return {
            "catalog_number":   cat_num.value or "",
            "collection_code":  coll,
            "institution_code": inst,
        }

    def commit_repository(session) -> int:
        """The repository_id this specimen belongs to. Standard: the flagged default
        collection. Visiting / edit: the picked collection, created by name if new.
        Call inside the save transaction. Never guesses — no collection, no save."""
        if is_standard:
            repo = repo_svc.get_default(session)
            if repo is None:
                raise ValueError("No default collection set. Open Settings to choose one.")
            return repo.id
        repo_id = repo_field["commit"](session)
        if repo_id is None:
            raise ValueError("Choose the collection this collection object belongs to.")
        return repo_id

    def refresh_codes() -> None:
        """Re-query reserved codes into the identifier select — but push new options
        only when the set actually CHANGED. A4: calling set_options every timer tick
        resets Quasar's in-progress client-side filter, clobbering the
        type→arrow-keys→enter→tab selection workflow. Reserved codes rarely change
        mid-session, so the filter stays put while the user types."""
        nonlocal _last_codes
        if not is_standard:
            return
        codes = list(_reserved_opts())
        if codes != _last_codes:
            _last_codes = codes
            cat_num.set_options({c: c for c in codes})

    # ── Catalog number: prefix, and "+1" (visiting only) ─────────────────────
    # "filled" is the number the app put into the field with "+1", "" for none. It is replaced as
    # long as nothing else was entered.
    # "stem" is what the counted numbers start with, "" for plain digits. "+1" sets it, so a
    # single other number in between does not lead the series astray. "open": there is no
    # number of the series yet, the stem is only where to look for one.
    _number: dict = {"filled": "", "count": False, "stem": "", "open": False, "incremental": False}

    def _collection_id() -> int | None:
        """The collection the object is in, or is about to be put into; None for a new name."""
        with session_factory() as s:
            if is_standard:
                default = repo_svc.get_default(s)
                return default.id if default else None
            return repo_svc.id_by_name(s, (repo_field["get_value"]() or "").strip())

    def _next_number() -> str | None:
        repo_id = _collection_id()
        with session_factory() as s:
            found = repo_id and next_catalog_number(
                s, repo_id, _number["stem"], strict=not _number["open"])
        if not found:
            return None
        _number["stem"], following = found
        _number["open"] = False
        return following

    def _entered_number() -> str:
        """"" if there is only what the numbers start with."""
        entered = number["get"]()
        return "" if _number["count"] and entered.strip() == _number["stem"].strip() else entered

    def _fill_number() -> None:
        _number["filled"] = (_number["count"] and _next_number()) or ""
        number["set"](_number["filled"])

    def _apply_prefix() -> None:
        untouched = number["get"]() in ("", _number["filled"])
        with session_factory() as s:
            prefix, _number["incremental"] = repo_svc.catalog_number_settings(s, repo_field["get_value"]())
            whole = repo_svc.reserved_before(s, repo_field["get_value"]())
        changed = prefix != number["prefix"]()
        number["set_prefix"](prefix, whole)
        if is_edit:
            _show_given()
            return
        if not _number["incremental"] or changed:            # its series began with the old one
            _set_count(False)
        if untouched:
            _fill_number()
        lock_btn.set_visibility(bool(repo_field["get_value"]()))
        count_btn.set_visibility(_number["incremental"])     # the collection's own setting

    def _show_given() -> None:
        """The number the object has in the collection chosen, else the field to enter one."""
        repo_id = _collection_id()
        with session_factory() as s:
            namespace = catalog_numbers.namespace_id(s, repo_id) if repo_id else None
        there = (init.get("number_there") or {}).get(namespace)
        # After a merge of namespaces it may have one there that it does not go by, perhaps without the prefix. Only that
        # one can be entered.
        _number["has"] = [n for _, ns, _, n, _ in init.get("numbers") or () if ns == namespace] if there is None else []
        if _number["has"]:
            number["set_prefix"]("")
        number["box"].set_visibility(there is None)
        given.set_visibility(there is not None)
        given.value = there or ""
        if there is not None:
            number["set"]("")
        other_numbers["leave_out"](namespace if there is not None else None, there)

    def follow_settings() -> None:
        """Prefix or "incremental" was changed in Controlled Vocabularies meanwhile."""
        with session_factory() as s:
            now = repo_svc.catalog_number_settings(s, repo_field["get_value"]())
        if now != (number["prefix"](), _number["incremental"]):
            _apply_prefix()

    def _set_count(on: bool) -> None:
        _number["count"] = on
        count_btn.props(f'aria-label="{"Stop adding +1" if on else "Add previous number +1"}" '
                        f"aria-pressed={'true' if on else 'false'}")
        count_tip.set_text("On: every collection object gets the previous number +1. Click to stop." if on
                           else "Add previous number +1, for this and the next collection objects")
        number["box"].classes(**{"add" if on else "remove": "count-on"})

    def _toggle_count() -> None:
        prefix = number["prefix"]()                             # may itself end in a digit
        value = number["get"]() or prefix
        if _number["count"]:
            _set_count(False)
            if value == _number["filled"]:
                _fill_number()
            return
        beginning = prefix + value[len(prefix):].rstrip("0123456789")
        typed = beginning != value
        _number["stem"], _number["open"] = (beginning, False) if typed else (value, True)
        _set_count(True)
        if not _lock["on"]:              # the next specimen has to be in the same collection
            _set_lock(True)
            sync_lock()
        loan_field["lock"]()             # and in the same loan
        if not typed:
            if _next_number():
                _fill_number()
            else:
                ui.notify("This collection has no number"
                          + (f" starting with “{_number['stem']}”" if _number["stem"] else "")
                          + " yet. Type the first one; the next collection objects get +1.",
                          type="info")
        bump_count()

    def bump_count() -> None:
        ui.run_javascript("""setTimeout(() => {
            if (matchMedia('(prefers-reduced-motion: reduce)').matches) return;
            document.querySelectorAll('.count-on .count-btn .q-btn__content, .count-chip')
                .forEach(e => e.animate({transform: ['scale(1)', 'scale(1.3)', 'scale(1)']}, 500));
        }, 100)""")

    def counting() -> str | None:
        """While "+1" is on: the number as it would be saved ("" = none). Else None."""
        return get_identifier_fields()["catalog_number"] if _number["count"] else None

    def taken_number() -> str | None:
        """Why the entered number cannot be used in the collection, None if it can; marks the field."""
        entered = _entered_number()
        repo_id = _collection_id() if entered else None
        with session_factory() as s:
            taken = catalog_numbers.why_not(s, repo_id, entered, init.get("id")) if repo_id else None
        has = _number.get("has")
        number["say"](taken, f"It has {' and '.join(has)} from there already. Enter that one, if it is to go by it."
                      if has and not entered else "")
        return taken

    def blockers() -> list[dict]:
        """What keeps the card from being saved: ``key``, ``what`` / ``text`` for the page, ``error`` for the refusal,
        ``field`` where the cursor goes."""
        out: list[dict] = []

        def add(key, what, text, error, field=None):
            out.append({"key": key, "what": what, "text": text, "error": error, "field": field})
        if is_standard:
            # Membership derives from the default collection's code (#83); institutionCode is optional.
            if not (ident := get_identifier_fields())["collection_code"]:
                add("spec-default-collection", "Default collection", "No default collection is set (Settings)",
                    "No default collection set. Open Settings to choose one.")
            elif not ident["catalog_number"]:
                add("spec-identifier", "Identifier code", "Identifier code is missing",
                    "Select an identifier code first.", "identifier")
        else:
            # Only the collection is required. A foreign collection's specimen may have no
            # catalog number at all (migration 0072).
            if not (repo_field["get_value"]() or "").strip():
                add("spec-collection", "Collection", "Collection is missing",
                    "Choose the collection this collection object belongs to.", "Collection")
            if taken := taken_number():
                add("spec-number-taken", "another catalog number", taken, f"{taken}. Enter another number.", "catalogNumber")
        if why := other_numbers["problem"]():
            add("spec-other-number", "otherCatalogNumbers", why, f"{why}.", "Namespace")
        return out

    def collect(session) -> dict:
        """The columns of the collection object as they stand in the card, for the save transaction. New names of
        vocabularies are created."""
        return {
            "catalog_number":    _entered_number() if not is_standard else cat_num.value or "",
            "repository_id":     commit_repository(session),        # membership is the FK (#75)
            "individual_count":  int(count_in.value or 1),
            "preparation_id":    prep_field["commit"](session),
            "life_stage":        stage_sel.value,
            "disposition_id":    disp_field["commit"](session),
            "basis_of_record":   basis_sel.value,
            "occurrence_remarks": rem_in.value,
            "other_catalog_numbers": othercat_in.value,
            "confidential":      1 if conf_chk.value else 0,
        }

    def values() -> dict:
        """The same without a session, by name: to see whether something was changed."""
        return {
            "collection": (repo_field["get_value"]() or "").strip() if repo_field else None,
            "number": _entered_number() if not is_standard else cat_num.value,
            "count": int(count_in.value or 1), "preparations": prep_field["get_value"](), "stage": stage_sel.value or "",
            "disposition": disp_field["get_value"](), "basis": basis_sel.value or "", "remarks": (rem_in.value or "").strip(),
            "other_text": (othercat_in.value or "").strip(), "other_numbers": other_numbers["value"](),
            "confidential": bool(conf_chk.value), "permits": permit_field["get_ids"](),
        }

    # ── Lock: the collection stays for the next specimen (visiting only) ──────
    # "id" is the locked collection's row (None while it is still a new name): a rename or
    # deletion elsewhere must not make the next save create the old name again.
    _lock: dict = {"on": False, "id": None}

    def _shake_lock() -> None:
        shake(lock_btn)

    def _set_lock(on: bool) -> None:
        _lock["on"], _lock["id"] = on, None
        repo_field["set_readonly"](on)
        lock_btn.props(f"icon={'lock' if on else 'lock_open'} "
                       f'aria-label="{"Unlock" if on else "Lock"} collection"')
        lock_tip.set_text("Locked: this collection stays for the next collection objects. Click to unlock."
                          if on else "Keep this collection for the next collection objects")
        repo_box.classes(add="field-locked") if on else repo_box.classes(remove="field-locked")
        if not on and _number["count"]:
            _toggle_count()

    def _toggle_lock() -> None:
        if not _lock["on"] and not repo_field["get_value"]():
            ui.notify("Choose the collection first, then lock it.", type="warning")
            return
        _set_lock(not _lock["on"])
        # The chosen loan stays with its collection, and cannot stay without it.
        loan_field["lock" if _lock["on"] else "unlock"]()
        sync_lock()
        if _lock["on"]:
            _shake_lock()

    def _collection_changed() -> None:
        """By the user: another collection cannot be in the chosen loan."""
        loan = loan_field["view"]() if loan_field else None
        if loan is not None and repo_field["get_value"]() != loan.collection:
            loan_field["clear"]()
        _apply_prefix()

    def _take_loan(loan, locked: bool) -> None:
        """A loan was chosen: its collection comes with it, and is locked with it."""
        if repo_field["get_value"]() != loan.collection:
            _set_lock(False)
            repo_field["refresh"]()
            repo_field["set_value"](loan.collection)
            _apply_prefix()
        if locked and not _lock["on"]:
            _set_lock(True)
            sync_lock()
        elif _lock["on"]:
            loan_field["lock"]()

    def sync_lock() -> None:
        """Follow the locked collection when it was renamed; let go of a deleted one."""
        if not _lock["on"]:
            return
        name = repo_field["get_value"]()
        with session_factory() as s:
            if _lock["id"] is None:
                _lock["id"] = repo_svc.id_by_name(s, name)
                return
            repo = s.get(Repository, _lock["id"])
            now = repo.collection_full_name if repo else None
        if now == name:
            return
        locked_id, counted = _lock["id"], _number["count"]
        _number["count"] = False         # not switched off: only the name is exchanged
        _set_lock(False)
        repo_field["refresh"]()
        repo_field["set_value"](now)
        if now:
            _set_lock(True)
            _lock["id"] = locked_id
            _number["count"] = counted
        else:
            _set_count(False)
            ui.notify(f"The locked collection “{name}” no longer exists. Choose another one.",
                      type="warning")
        _apply_prefix()

    if is_visiting:
        _set_count(False)
        _set_lock(False)
        _apply_prefix()
        ui.timer(2.0, lambda: (sync_lock(), follow_settings()))
    if is_edit:
        _apply_prefix()

    def locked_collection() -> str | None:
        """The name of the locked collection, None when nothing is locked."""
        return repo_field["get_value"]() if _lock["on"] else None

    def has_content() -> bool:
        """True if the user has entered uncommitted data in this card.

        Edit mode never reports content (it mirrors an existing record, not new
        data). A field that starts with a value (count, preparations, lifeStage,
        basisOfRecord) counts once it differs from that.
        """
        if is_edit:
            return False
        if (cat_num.value if is_standard else _entered_number() not in ("", _number["filled"])):
            return True
        # preparations is now a Tier-1 default (the flagged preparation, seeded as
        # v_preps) — count it only when the user changed it away from that default,
        # so a freshly loaded form doesn't falsely report unsaved changes.
        if (prep_field["get_value"]() or "").strip() != (v_preps or "").strip():
            return True
        if stage_sel.value != NEW_SPECIMEN_DEFAULTS["life_stage"] or basis_sel.value != NEW_SPECIMEN_DEFAULTS["basis_of_record"] \
                or disp_field["get_value"]():
            return True
        if (rem_in.value or "").strip() or (othercat_in.value or "").strip() or any(other_numbers["value"]()):
            return True
        try:
            if int(count_in.value or 1) != NEW_SPECIMEN_DEFAULTS["individual_count"]:
                return True
        except (TypeError, ValueError):
            pass
        # A locked collection is carried over, not entered for this specimen.
        if is_visiting and not _lock["on"] and (repo_field["get_value"]() or "").strip():
            return True
        if is_visiting and loan_field["has_content"]():
            return True
        return bool(conf_chk.value) or permit_field["has_content"]()

    def reset() -> None:
        if cat_num is not None:
            cat_num.value = "" if is_visiting else None
            _number["filled"] = ""
        if is_visiting:
            loan_field["reset"]()
            if not _lock["on"]:
                repo_field["set_value"](None)
            _apply_prefix()
        count_in.value  = NEW_SPECIMEN_DEFAULTS["individual_count"]
        with session_factory() as _s:
            prep_field["set_value"](preparation_vocab.get_default_name(_s) or None)
        stage_sel.value = NEW_SPECIMEN_DEFAULTS["life_stage"]
        disp_field["set_value"](None)   # disposition starts empty; set manually
        basis_sel.value = NEW_SPECIMEN_DEFAULTS["basis_of_record"]
        rem_in.value      = ""
        othercat_in.value = ""
        othercat_in.set_visibility(False)
        other_numbers["reset"]()
        conf_chk.value    = False
        permit_field["reset"]()
        refresh_details()

    return {
        "card":           card,
        "policy":         identifier_policy,
        "cat_num":        cat_num,
        "count_in":       count_in,
        "prep_field":     prep_field,
        "stage_sel":      stage_sel,
        "disp_field":     disp_field,
        "basis_sel":      basis_sel,
        "inst_code_disp": inst_code_disp,
        "coll_code_disp": coll_code_disp,
        "repo_field":     repo_field,
        "commit_repository": commit_repository,
        "locked_collection": locked_collection,
        "sync_lock":      sync_lock,
        "locked":         lambda: [n for n in (
            "Loan " + loan_field["view"]().title if loan_field and loan_field["is_locked"]()
            else locked_collection(), *permit_field["locked_names"]()) if n],
        "shake_lock":     lambda: (_lock["on"] and _shake_lock(), permit_field["shake"]()),
        "counting":       counting if is_visiting else lambda: None,
        "bump_count":     bump_count,
        "blockers":       blockers,
        "collect":        collect,
        "values":         values,
        "unlock":         lambda: (is_visiting and (_set_lock(False), loan_field["unlock"]()), permit_field["unlock"]()),
        "rem_in":         rem_in,
        "othercat_in":    othercat_in,
        "other_numbers":  other_numbers,
        "conf_chk":       conf_chk,
        "permit_field":   permit_field,
        "loan_field":     loan_field,          # visiting only
        "get_identifier_fields": get_identifier_fields,
        "refresh_codes":  refresh_codes,
        "reset":          reset,
        "has_content":    has_content,
    }
