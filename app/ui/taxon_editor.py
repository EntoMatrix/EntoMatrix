"""The taxon window: one form for a new and for an existing name (#184).

See docs/design.md "Taxon window".
"""
from __future__ import annotations

from nicegui import ui

import app.services.taxa as taxa_svc
import app.services.taxonworks as tw_svc
from app.models import Taxon
from app.services.taxa import TAXON_RANKS, ranks_for
from app.ui import dialog_keys
from app.ui.form_section import collapsed_section, field_grid, form_section, text_field
from app.ui.ready_button import field_outlines, focus_field, summary
from app.ui.taxon_search import build_taxon_search
from app.ui.tw_only import tw_only

_SOFT = "color:var(--tp-base-soft)"
_NAME, _PARENT, _RANK, _ACCEPTED = "name element *", "parent taxon *", "rank *", "{} name *"
_CSS = """<style>
.te-toggle { border: 1px solid var(--tp-base-border); border-radius: 4px; }
.te-toggle .q-btn { min-height: 36px; }
.te-name { font-size: 1.1rem; line-height: 1.4; min-width: 0; overflow-wrap: anywhere; }
</style>"""


def rank_options(init_rank: str | None, nomenclatural_code: str | None = None) -> list[str]:
    """Rank choices for the editor: the ranks *this code* has, always including the taxon's
    current rank.

    Ranks are code-specific (ranks_for()), so a beetle is never offered 'variety' and a plant
    is never offered 'superfamily'. With no code known yet (a new taxon before its parent is
    chosen) every rank is offered and the list narrows as soon as the parent supplies one.

    A row may hold a rank outside our vocabulary — e.g. 'spec.', IPNI's abbreviation, stored
    by the old POWO path when its fetch failed silently (#96) — or one that is simply wrong for
    its code. Either way it is kept in the list: `ui.select` raises ValueError on a value that
    is not among its options, which aborted the whole form build and left such a taxon
    uneditable AND undeletable — the one row you most need to repair was the one row the editor
    refused to open. A bad state must always be reachable by the tool that repairs it.
    """
    opts = ranks_for(nomenclatural_code)
    if init_rank and init_rank not in opts:
        opts.insert(0, init_rank)
    return opts


def _above(rank: str | None) -> list[str]:
    """The ranks a parent of ``rank`` can have."""
    return TAXON_RANKS[:TAXON_RANKS.index(rank)] if rank in TAXON_RANKS else list(TAXON_RANKS)


def open_taxon_window(session_factory, *, taxon_id: int | None = None, prefill: dict | None = None,
                      on_saved=None) -> None:
    """New name, or the name ``taxon_id``. ``prefill`` (new only) seeds the fields from an
    imported row (`taxa.build_manual_taxon_prefill`). ``on_saved(id)`` runs after a save,
    ``on_saved(None)`` after a delete.

    The nomenclatural code is never entered: it is the parent's."""
    init, synonyms, usage = dict(prefill or {}), [], []
    synonym_ids, covered, own_name = [], 0, None
    with session_factory() as s:
        if taxon_id:
            t = s.get(Taxon, taxon_id)
            if t is None:
                ui.notify("This name no longer exists.", type="warning")
                return
            init = {k: getattr(t, k) for k in (
                "taxon_rank", "scientific_name_authorship", "parent_name_usage_id",
                "accepted_name_usage_id", "nomenclatural_code", "taxonworks_otu_id", "confidential")}
            init["name_element"] = t.name_element or taxa_svc.element_from_name(
                t.scientific_name or "", t.taxon_rank or "")
            synonyms = [taxa_svc.render_full_name_of(x) for x in s.query(Taxon).filter(
                Taxon.accepted_name_usage_id == taxon_id).order_by(Taxon.scientific_name)]
            usage = taxa_svc.taxon_usage(s, taxon_id)
            synonym_ids = [i for (i,) in s.query(Taxon.id).filter(Taxon.accepted_name_usage_id == taxon_id)]
            covered = taxa_svc.specimens_under(s, taxon_id)
            own_name = t.scientific_name if t.confidential else None
        # The names withheld through another one than this.
        hidden = {i: n for i, n in taxa_svc.confidential_taxa(s).items() if n != own_name}
        flagged_ranks = dict(s.query(Taxon.scientific_name, Taxon.taxon_rank).filter(Taxon.confidential == 1))

        def label_of(tid: int | None) -> str:
            row = s.get(Taxon, tid) if tid else None
            return taxa_svc.format_scientific_name(row) if row else ""
        parent_label = label_of(init.get("parent_name_usage_id"))
        accepted_label = label_of(init.get("accepted_name_usage_id"))
    # Only a kingdom has none. Another name without a parent has lost it and gets the field.
    is_root = bool(taxon_id) and not init.get("parent_name_usage_id") and init["taxon_rank"] == "kingdom"
    fields: dict = {}

    ui.add_head_html(_CSS)
    with ui.dialog() as dialog, ui.card().classes("w-[540px] max-w-full gap-2 taxon-window"):
        ui.label("Edit taxon" if taxon_id else "New taxon").classes("section-label")
        with ui.row().classes("items-center gap-2 no-wrap w-full").style("min-height:28px"):
            zoo = ui.icon("pest_control", size="20px").style(_SOFT)
            plant = ui.label("🌿")
            preview = ui.html().classes("te-name")
        with ui.element("div").classes("ce-form"):
            _, body = form_section("Name", "edit_note")
            with body, field_grid("ce-g11"):
                fields["name"] = text_field(_NAME, value=init.get("name_element") or "")
                fields["author"] = text_field(
                    "authorship", value=init.get("scientific_name_authorship") or "")
            header, body = form_section("Placement", "account_tree")
            with header:
                code_lbl = ui.label().classes("text-sm").style(_SOFT)
            with body, field_grid("ce-g32"):
                fields["parent"] = build_taxon_search(
                    session_factory, sources=("local",), label=_PARENT, placeholder=_PARENT,
                    initial_taxon_id=init.get("parent_name_usage_id"), initial_label=parent_label,
                    ranks=lambda: _above(fields["rank"].value), offer_kingdoms=True,
                    on_select=lambda _i: check(), on_clear=lambda: check()) \
                    if not is_root else None
                rank0 = init.get("taxon_rank") or ("species" if not taxon_id else None)
                fields["rank"] = ui.select(rank_options(rank0), label=_RANK, value=rank0) \
                    .props("outlined dense")
            _, body = form_section("Synonymy", "compare_arrows")
            with body:
                status = ui.toggle({"valid": "", "synonym": "Synonym of …"},
                                   value="synonym" if init.get("accepted_name_usage_id") else "valid") \
                    .props("no-caps unelevated spread").classes("w-full te-toggle")
                with ui.column().classes("w-full gap-1") as accepted_box:
                    fields["accepted"] = build_taxon_search(
                        session_factory, sources=("local",), label="valid name *",
                        placeholder="valid name *",
                        initial_taxon_id=init.get("accepted_name_usage_id"),
                        initial_label=accepted_label,
                        on_select=lambda _i: check(), on_clear=lambda: check())
                    ui.label("Identifications keep the name they were given. Search and counts treat "
                             "both names as one.").classes("text-sm").style(_SOFT)
                if synonyms:
                    with ui.row().classes("items-baseline gap-x-2 gap-y-0"):
                        ui.label("Synonyms of this name:").classes("text-sm").style(_SOFT)
                        ui.html(", ".join(synonyms)).classes("text-sm")
            with ui.element("div") as tw_box:
                otu0 = init.get("taxonworks_otu_id")
                body, show_otu = collapsed_section(
                    "TaxonWorks", "cloud_sync",
                    lambda: f"OTU id {fields['otu'].value}" if (fields["otu"].value or "").strip()
                    else "no OTU id")
                with body:
                    fields["otu"] = text_field("OTU id", value=str(otu0) if otu0 else "")
                show_otu()
            tw_only(tw_box)
            with ui.element("div").classes("w-full"):
                fields["conf"] = ui.checkbox("Confidential", value=bool(init.get("confidential"))) \
                    .props("dense")
                conf_note = ui.html().classes("text-sm").style(_SOFT)
        with ui.row().classes("w-full items-center gap-2 mt-1 no-wrap"):
            if taxon_id:
                delete_btn = ui.button("Delete", icon="delete_outline", on_click=lambda: ask_delete()) \
                    .props("flat no-caps dense")
                delete_btn.set_enabled(not usage)
                if usage:
                    ui.label("in use: " + ", ".join(usage)).classes("text-sm").style(_SOFT)
            ui.space()
            missing = ui.label().classes("text-sm text-right").style("color:var(--tp-danger)")
            ui.button("Cancel", on_click=dialog.close).props("flat no-caps")
            save_btn = ui.button("Save", on_click=lambda: save()) \
                .props("no-caps unelevated").classes("btn-save " + dialog_keys.ENTER)
        outlines = field_outlines(".taxon-window")      # in the window: goes when it goes

    def values() -> dict:
        parent_id = fields["parent"]["taxon_id"] if fields["parent"] else None
        with session_factory() as s:
            parent = s.get(Taxon, parent_id) if parent_id else None
            code = parent.nomenclatural_code if parent else init.get("nomenclatural_code")
            parent_rank = parent.taxon_rank if parent else None
        otu = (fields["otu"].value or "").strip()
        return {"name_element": (fields["name"].value or "").strip(),
                "taxon_rank": fields["rank"].value or "",
                "scientific_name_authorship": (fields["author"].value or "").strip() or None,
                "parent_name_usage_id": parent_id,
                "accepted_name_usage_id": fields["accepted"]["taxon_id"] if status.value == "synonym" else None,
                "nomenclatural_code": code,
                "_parent_rank": parent_rank, "_otu": otu,
                "confidential": bool(fields["conf"].value),
                "taxonworks_otu_id": int(otu) if otu.isascii() and otu.isdigit() else None}

    def blockers(v: dict) -> list[dict]:
        """What stops Save; ``field`` is the label of the field to outline."""
        out, rank, code = [], v["taxon_rank"], v["nomenclatural_code"]
        def add(field: str, what: str, text: str) -> None:
            out.append({"field": field, "what": what, "text": text})
        if not v["name_element"]:
            add(_NAME, "name", "A name is needed")
        if not is_root and not v["parent_name_usage_id"]:
            add(_PARENT, "parent", "A parent is needed")
        if not rank:
            add(_RANK, "rank", "A rank is needed")
        elif code and rank not in ranks_for(code):
            add(_RANK, "rank", f"{code} has no rank “{rank}”")
        elif v["_parent_rank"] and v["_parent_rank"] not in _above(rank):
            add(_RANK, "rank", f"The parent is a {v['_parent_rank']}: it must rank above {rank}")
        if status.value == "synonym" and not v["accepted_name_usage_id"]:
            word = _word(code)
            add(_ACCEPTED.format(word), f"{word} name", f"The {word} name is needed")
        if v["_otu"] and v["taxonworks_otu_id"] is None:
            add("OTU id", "OTU id", "The OTU id must be a number")
        return out

    shown: dict = {"code": None}

    def show_confidential(v: dict) -> None:
        """What the flag does, or that another name already withholds this one."""
        related = (v["parent_name_usage_id"], v["accepted_name_usage_id"], *synonym_ids)
        through = next((hidden[i] for i in related if i in hidden), None)
        fields["conf"].set_visibility(not through or fields["conf"].value)
        if through:
            conf_note.set_content(f"Confidential through {taxa_svc.scientific_name_html(through, flagged_ranks.get(through))}")
        elif fields["conf"].value:
            n = f"{covered} collection object{'s' * (covered != 1)} now" if taxon_id else "collection objects"
            conf_note.set_content(
                f"Withheld from export with everything below it and all its synonyms: {n}, and all to come."
                + (" What is already on TaxonWorks stays there; the comparison lists it."
                   if covered and tw_svc.is_configured() else ""))
        else:
            conf_note.set_content("")

    def check() -> None:
        v = values()
        code, rank = v["nomenclatural_code"], v["taxon_rank"]
        full = ""
        if v["name_element"] and rank and (v["parent_name_usage_id"] or is_root):
            with session_factory() as s:
                full = taxa_svc._compose_transient(
                    s, name_element=v["name_element"], taxon_rank=rank,
                    parent_id=v["parent_name_usage_id"], nomenclatural_code=code)
        preview.set_content(
            taxa_svc.render_full_name(full, authorship=v["scientific_name_authorship"], taxon_rank=rank)
            if full else f'<span class="text-sm" style="{_SOFT}">The full name appears here</span>')
        zoo.set_visibility(bool(full) and code == "ICZN")
        plant.set_visibility(bool(full) and code == "ICN")
        if shown["code"] != (code or ""):
            shown["code"] = code or ""
            code_lbl.set_text(("" if is_root else "code from the parent") if not code
                              else code if is_root else f"{code}, from the parent")
            fields["rank"].set_options(rank_options(fields["rank"].value, code))
            word = _word(code)
            status.set_options({"valid": f"{word.capitalize()} name", "synonym": "Synonym of …"})
            fields["accepted"]["set_label"](_ACCEPTED.format(word))
        accepted_box.set_visibility(status.value == "synonym")
        show_confidential(v)
        found = blockers(v)
        missing.set_text(summary(found, [])[1])
        save_btn.classes(**{"add" if found else "remove": "btn-required"})
        outlines([b["field"] for b in found], [])

    for field in ("name", "author", "rank", "otu", "conf"):
        fields[field].on_value_change(check)
    status.on_value_change(check)
    check()

    def save() -> None:
        v = values()
        found = blockers(v)
        if found:
            focus_field(found[0]["field"])
            return
        data = {k: x for k, x in v.items() if not k.startswith("_")}
        try:
            with session_factory() as s, s.begin():
                saved = taxa_svc.update_taxon(s, taxon_id, **data) if taxon_id \
                    else taxa_svc.create_taxon_direct(s, **data)
                saved_id = saved.id
        except Exception as exc:
            ui.notify(f"Not saved: {exc}", type="negative", multi_line=True)
            return
        ui.notify("Taxon saved." if taxon_id else "Taxon added.", type="positive")
        dialog.close()
        if on_saved:
            on_saved(saved_id)

    def ask_delete() -> None:
        with ui.dialog() as sure, ui.card().classes("gap-3"):
            ui.html("Delete " + preview.content + "?")
            with ui.row().classes("w-full justify-end gap-2"):
                ui.button("Cancel", on_click=sure.close).props("flat no-caps")
                ui.button("Delete", icon="delete", on_click=lambda: delete(sure)) \
                    .props("no-caps unelevated color=negative")
        sure.on_value_change(lambda e: sure.delete() if not e.value else None)
        sure.open()

    def delete(sure) -> None:
        sure.close()
        try:
            with session_factory() as s, s.begin():
                taxa_svc.delete_taxon(s, taxon_id)
        except Exception as exc:
            ui.notify(f"Not deleted: {exc}", type="negative", multi_line=True)
            return
        ui.notify("Taxon deleted.", type="positive")
        dialog.close()
        if on_saved:
            on_saved(None)

    # Built per opening: deleted on close, or its parts stay behind for the session.
    dialog.on_value_change(lambda e: dialog.delete() if not e.value else None)
    dialog.open()
    if not taxon_id:
        ui.timer(0.25, lambda: focus_field(_NAME, opening=True), once=True)


def _word(code: str | None) -> str:
    """Botany and mycology speak of accepted names, zoology of valid ones."""
    return "accepted" if code == "ICN" else "valid"
