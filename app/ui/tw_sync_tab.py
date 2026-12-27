"""The TaxonWorks page (#149, #184): one Check, the graph it fills, and below it the specimens of
the box you choose: what is new and can be exported, what differs, what stays here and why.

It only draws and starts things. Decided elsewhere: what may go out (`dwc_export`), names and OTU
ids (`tw_sync`), what is there and what differs (`tw_compare` and its siblings,
`tw_divergence`), what blocks an export (`tw_export_preview`). Drawn by `tw_flow` (the graph),
`tw_divergence_view` (what differs) and `tw_export_view` (the export).

- **One collection at a time.** TaxonWorks' DwC-A import maps to a single Namespace per upload, so
  a file with rows of two collections has nowhere consistent to land.
- **A Check is asked for, never started by drawing the page**: it reads a shared public server.
  Only coming back to a page that was checked already checks again (`on_shown`): a specimen may
  have been edited, or the file uploaded, and the importer is CREATE-ONLY.
- **The page explains itself behind the "?"** (`dwc_help.explain`). On the page there is only what
  is the case and what to do.
- Nothing is written to TaxonWorks. The only writes are OTU ids the user looks up again, and the
  export file in ``data/taxonworks_exports/``.
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from datetime import datetime
from urllib.parse import urlsplit

from nicegui import ui
from sqlalchemy.orm import selectinload

import app.ui.tw_divergence_view as tw_divergence_view
import app.ui.tw_export_view as tw_export_view
import app.services.tw_annotation_compare as tw_annotation_compare
import app.services.tw_association_compare as tw_association_compare
import app.services.repositories as repo_svc
import app.services.taxonworks as tw_svc
import app.services.tw_compare as tw_compare
import app.services.tw_divergence as tw_divergence
import app.services.tw_media_compare as tw_media_compare
from app.config import get_config, save_config, taxonworks_export_dir
from app.models import CollectingEvent, CollectionObject, Taxon, TaxonDetermination
from app.services import annotation_export, dwc_export, file_manager, taxa as taxa_svc, \
    tw_sync
from app.services.explore import specimen_rows_by_id
from app.services.taxa import confidential_taxa
from app.services.tw_export_preview import build_export_preview
from app.services.batch_ops import descendant_taxon_ids
from app.ui import tw_flow
from app.ui.dwc_help import explain
from app.ui.form_section import boxed_button
from app.ui.refresh_all import build_refresh_all
from app.ui.taxon_editor import open_taxon_window
from app.ui.taxon_search import build_taxon_search

_log = logging.getLogger(__name__)

_ICON_DIVERGED = "sync_problem"
_SOFT = "color:var(--tp-base-soft)"
# The boxes of the graph that list specimens; after a Check the first that has any is opened.
_LISTED = ("leaked", "not_uploaded", "diverged", "not_fully_checked", "synced", "not_eligible",
           "eligible", "total")
_DWCA_URL_PATH = "/tasks/dwca_import/index"     # config/routes/tasks.rb, `scope :dwca_import`

CSS = """<style>
.tw-pick { display:inline-flex; align-items:center; gap:6px; border:1px solid var(--tp-base-border);
    border-radius:8px; padding:0 10px; height:40px; font-size:.9rem; cursor:pointer; background:none;
    color:inherit; font-family:inherit; }
.tw-pick:hover, .tw-pick:focus-visible { border-color:var(--tp-secondary); outline:none; }
.tw-dot { width:8px; height:8px; border-radius:50%; background:var(--tp-base-border); flex:none; }
.tw-dot.ok { background:var(--tp-success); } .tw-dot.old { background:var(--tp-warning); }
.tw-dot.bad { background:var(--tp-danger); }
</style>"""

# Behind the "?".
_HELP_COLLECTION = ("TaxonWorks allows only one collection (namespace) per upload. "
                    "Select a collection to work on:")
_HELP_SCOPE = ("Only specimens currently determined within this taxon (and its "
               "descendants) are in scope — e.g. Curculionoidea only. Leave "
               "empty for the whole collection. Applies to the export file and "
               "to the report below.")
_HELP_UPLOAD_1 = ("1. Map (institutionCode, collectionCode) → a Namespace in "
                  "TW's DwC-A Import settings, or every row stages as NotReady "
                  "(the catalogNumber has nowhere to live).")
_HELP_UPLOAD_REST = (
    "3. The file is TAB-separated, with \" as the string "
    "delimiter (TaxonWorks' own default) — upload it as-is; a "
    "comma file would parse as one column.",
    "4. Consider enabling \"restrict to existing nomenclature\" "
    "in the import settings, so an import can never silently "
    "create a new name.")
_HELP_CANNOT = (
    "TaxonWorks' DwC importer has no path for these — create them in TaxonWorks by hand.",
    "· Biological associations — associatedTaxa is [Not mapped].",
    "· Media / depictions.",
    "· Annotations on biological associations, and annotation terms that are local only.",
    "· Life-stage history.",
    "· Disposition.",
    "· Other catalog numbers (otherCatalogNumbers).",
    "· Synonymy — taxonomicStatus is [Not mapped]; TW derives status from the name it matches, "
    "not from an imported value.",
    "· municipality / locality are dropped by TW's importer, which is why our export folds them "
    "into verbatimLocality.")
_HELP_UNVOUCHED = ("These names still carry an OTU id this server would not "
                   "confirm, which is what keeps the ids marked untrusted. "
                   "Fix each one here: pick the right name where TaxonWorks "
                   "offers a choice, or clear the id when the name is not on "
                   "this server.")
_REASON_TEXT = {
    "ambiguous": "TaxonWorks has several names with this spelling — "
                 "pick the right one, it cannot be guessed",
    "missing": "this name is not on TaxonWorks at all, so the stored "
               "id belongs to some other server",
    "rank_mismatch": "TaxonWorks has this spelling only at another rank",
    "error": "the lookup failed, so nothing could be confirmed",
    "foreign": "on this server the id belongs to another name, or to none",
    "match": "TaxonWorks has this name, but no OTU for it",
    "not checked": "not covered by this run",
}
_CONSENT_OPT_TEXT = {
    "name_removed": "Export the record with their name removed",
    "consented_only": "Do not export",
}


def _main_button(text: str, icon: str, on_click):
    return ui.button(text, icon=icon, on_click=on_click).props("no-caps unelevated").classes("btn-save")


def _status_line(icon: str, color: str, text: str, *, classes: str) -> None:
    """Icon + sentence; the icon stays top left while the text wraps."""
    with ui.row().classes("items-start gap-1 flex-nowrap"):
        ui.icon(icon).props(f"color={color} size=16px").classes("mt-0.5")
        ui.label(text).classes(f"flex-1 {classes}")


def build_tw_sync_tab(session_factory, refreshers: dict | None = None, open_explore=None,
                      open_specimen=None, open_terms: Callable[[], None] | None = None) -> dict:
    """``open_explore(groups)`` hands a facet-group list to Explore, ``open_specimen(id)`` opens one
    in Records, ``open_terms()`` the list of tags and data attributes. Without them (a test) those
    buttons do nothing.

    Returns ``{"on_shown": async callable}`` for main.py to await when the tab becomes active."""
    for css in (CSS, tw_flow.CSS, tw_divergence_view.CSS, tw_export_view.CSS):
        ui.add_head_html(css)
    refreshers = {} if refreshers is None else refreshers
    refresh_all = build_refresh_all(refreshers)
    state: dict = {
        "repo_id": None, "repo_code": "",
        # Per collection: {repo_id: {"result", "report", "checks", "label", "checked_at",
        # "export": {...}}}. `export` is the plan the Export button writes; it is dropped when a
        # new Check starts or data changes.
        "compare": {}, "checking_repo": None,
        # Bumped by anything that makes a running Check's plan stale (scope or collection
        # changed, a save elsewhere): a Check that ends with another one stores no plan.
        "generation": 0,
        # The names whose stored OTU id this server would not vouch for, from the last lookup.
        "unvouched": (),
        "box": None, "error": "", "reasons": {}, "counts": {},
    }

    with session_factory() as _s:
        _default_repo = repo_svc.get_default(_s)
        state["repo_id"] = _default_repo.id if _default_repo else None
        state["repo_code"] = repo_svc.display_label(_default_repo) if _default_repo else ""

    def _repo_options(s) -> dict:
        return {r.id: repo_svc.display_label(r)
                for r in repo_svc.list_repositories(s)}

    def _scoped_cos(s, scope_id, *, repo_id: int | None = None,
                     expanded_scope_ids: set[int] | None = None) \
            -> list[CollectionObject]:
        """One collection's specimens, restricted to the optional taxon scope.
        Re-run per session that needs the rows — the returned instances must never
        outlive `s` (`export_occurrences` lazy-loads off them).

        `expanded_scope_ids`: the scope with all below it, when the caller has it already.

        One collection at a time (required, not a convenience) — TaxonWorks'
        DwC-A import maps to a single Namespace per upload, so a file mixing rows
        from two collections has nowhere consistent to land.
        """
        q = (
            s.query(CollectionObject)
            # `export_decision` (called per row by `_load_report`/`ineligible_specimens`/
            # `eligible_specimens`) reads `co.collecting_event.recorded_by_person` — without
            # this eager-load every one of those calls is a fresh lazy-loaded round trip
            # (code review fix: this option existed on the pre-scoping query this replaced
            # and was silently dropped when the query moved here).
            .options(
                selectinload(CollectionObject.collecting_event)
                .selectinload(CollectingEvent.recorded_by_person)
            )
            .filter(CollectionObject.repository_id ==
                    (repo_id if repo_id is not None else state["repo_id"]))
            .order_by(CollectionObject.catalog_number)
        )
        if scope_id is not None:
            # Every descendant (species under a genus, subspecies under a
            # species, …) counts as "in scope" — the same expansion Batch tools
            # uses for "all specimens of a taxon" (batch_ops.py).
            scope_ids = (expanded_scope_ids if expanded_scope_ids is not None
                         else descendant_taxon_ids(s, scope_id))
            q = q.join(
                TaxonDetermination,
                (TaxonDetermination.collection_object_id == CollectionObject.id)
                & (TaxonDetermination.is_current == 1),
            ).filter(TaxonDetermination.taxon_id.in_(scope_ids))
        return q.all()

    def _open_catalog_numbers(catalog_numbers, label: str) -> None:
        """The generic hand-off to Explore for "these specific specimens" — every
        report-table cell below that isn't the whole-collection case goes through this
        one function, so there is exactly one place that builds a `catalog_numbers`
        facet group (app/services/explore.py)."""
        if open_explore is None:
            return
        # A specimen in a foreign collection may have no catalog number, and this
        # hand-off addresses specimens by number — say so rather than drop them quietly.
        numberless = sum(1 for c in catalog_numbers if not c)
        catalog_numbers = [c for c in catalog_numbers if c]
        if numberless:
            ui.notify(
                f"{numberless} specimen(s) without a catalog number cannot be listed "
                "here — find them in Explore by their collection.",
                type="warning", multi_line=True, timeout=8000)
        if not catalog_numbers:
            ui.notify("Nothing to show — this is empty.", type="info")
            return
        open_explore([{"op": "and", "facets": [{
            "kind": "catalog_numbers", "label": label,
            "key": tuple(catalog_numbers), "tag": "TaxonWorks sync",
        }]}])

    # ── the page ──────────────────────────────────────────────────────────────

    def _forget_scope_if_gone() -> tuple[int | None, str]:
        """The remembered taxon and its name. If it was deleted, the whole collection is in
        scope again, and that is said: a stale id would quietly give an empty report."""
        cfg = get_config()
        if cfg.tw_scope_taxon_id is None:
            return None, ""
        with session_factory() as s:
            t = s.get(Taxon, cfg.tw_scope_taxon_id)
            if t is not None:
                return t.id, taxa_svc.compose_scientific_name(s, t)
        cfg.tw_scope_taxon_id = None
        save_config(cfg)
        ui.notify("The remembered taxon no longer exists. The whole collection is shown.",
                  type="warning")
        return None, ""

    scope_id, scope_label = _forget_scope_if_gone()

    with ui.card().classes("w-full shadow-sm gap-4"):
        with ui.row().classes("w-full items-center gap-2"):
            with ui.row().classes("items-center gap-2 no-wrap") as title:
                ui.icon("cloud_sync", size="22px").style("color:var(--tp-secondary)")
                ui.label("TaxonWorks").classes("section-label")
            explain(title, "What cannot be exported", *_HELP_CANNOT)
            # Takes the free space of the row before the spacer does, for the whole name.
            with ui.element("div").style("flex:20 1 11rem; max-width:24rem") as wc_box:
                with session_factory() as _s:
                    wc_select = ui.select(_repo_options(_s), value=state["repo_id"], with_input=True) \
                        .props('outlined dense aria-label="collection"').classes("w-full")
            explain(wc_box, "Collection", _HELP_COLLECTION)
            with ui.element("button").classes("tw-pick").props("type=button") as scope_chip:
                ui.icon("filter_alt", size="18px").style(_SOFT)
                scope_text = ui.html("All taxa")
                scope_clear = ui.icon("close", size="18px").style(_SOFT).tooltip("Whole collection")
            explain(scope_chip, "Restrict to a taxon (optional)", _HELP_SCOPE)
            ui.space()
            with ui.row().classes("items-center gap-2 no-wrap"):
                dot = ui.element("span").classes("tw-dot")
                status_lbl = ui.label("").classes("text-sm").style(_SOFT)
            check_btn = _main_button("Check now", "refresh", lambda: _check())
        with ui.element("div").classes("w-full") as scope_box:
            scope_state = build_taxon_search(
                session_factory, sources=("local",), placeholder="Only this taxon, e.g. Curculionoidea",
                initial_taxon_id=scope_id, initial_label=scope_label,
                on_select=lambda tid: _remember_scope(tid), on_clear=lambda: _remember_scope(None))
        scope_box.set_visibility(False)
        error_box = ui.column().classes("w-full")
        graph = ui.html("").classes("w-full")
        body = ui.column().classes("w-full gap-0")

    def _set_status(text: str, look: str = "") -> None:
        status_lbl.set_text(text)
        dot.classes(remove="ok old bad", add=look)

    def _repo_row() -> dict:
        return {"repo_id": state["repo_id"], "collection": state["repo_code"]}

    async def _check() -> None:
        if state["repo_id"] is None:
            ui.notify("Choose a collection first.", type="warning")
            return
        if state["checking_repo"] is not None:
            ui.notify("A check is already running.", type="warning")
            return
        await _on_check_repo(_repo_row())

    def _open_graph_box(key: str) -> None:
        if key == "check":
            return _check()                     # returned, so that NiceGUI awaits it
        if key in _LISTED:
            state["box"] = key
            _render()
        return None

    graph.on("click", lambda e: _open_graph_box(e.args),
             js_handler="(e) => { const g = e.target.closest('[data-box]'); if (g) emit(g.dataset.box); }")
    graph.on("keydown.enter", lambda e: _open_graph_box(e.args),
             js_handler="(e) => { const g = e.target.closest('[data-box]'); if (g) emit(g.dataset.box); }")

    def _drop_plans() -> bool:
        """The plans go before anything is drawn: if drawing fails, an outdated file must not
        stay writable (it may hold a record just marked as confidential)."""
        state["generation"] += 1                # a running Check stores no plan
        return bool([d.pop("export") for d in state["compare"].values() if "export" in d])

    def _on_collection(e) -> None:
        if not e.value or e.value == state["repo_id"]:
            return
        with session_factory() as s:
            r = s.get(repo_svc.Repository, e.value)
            if r is None:
                return
            state["repo_id"], state["repo_code"] = r.id, repo_svc.display_label(r)
        _drop_plans()
        state["compare"].clear()
        state["box"], state["error"] = None, ""
        _render()

    wc_select.on_value_change(_on_collection)

    def _sync_scope() -> None:
        tid = get_config().tw_scope_taxon_id
        name = ""
        if tid is not None:
            with session_factory() as s:
                t = s.get(Taxon, tid)
                if t is not None:
                    name = taxa_svc.scientific_name_html(taxa_svc.compose_scientific_name(s, t), t.taxon_rank)
        scope_text.set_content(name or "All taxa")
        scope_clear.set_visibility(bool(name))

    def _remember_scope(taxon_id: int | None) -> None:
        cfg = get_config()
        if cfg.tw_scope_taxon_id == taxon_id:
            return
        cfg.tw_scope_taxon_id = taxon_id
        save_config(cfg)
        _drop_plans()
        state["compare"].clear()                # those numbers were about another scope
        state["box"], state["error"] = None, ""
        if taxon_id is not None:
            scope_box.set_visibility(False)
        _sync_scope()
        _render()

    def _toggle_scope() -> None:
        scope_box.set_visibility(not scope_box.visible)

    scope_chip.on("click", _toggle_scope)
    scope_clear.on("click.stop", lambda: (scope_state["clear"](), _remember_scope(None),
                                          scope_box.set_visibility(False)))

    def _count() -> None:
        """The numbers of the graph. What stays here and why is decided here and now, not at the
        last Check: a consent or a flag may have changed since."""
        repo_id, tid = state["repo_id"], get_config().tw_scope_taxon_id
        state["counts"], state["reasons"], state["ids"] = {}, {}, {}
        if repo_id is None:
            return
        with session_factory() as s:
            cos = _scoped_cos(s, tid, repo_id=repo_id)
            hidden = confidential_taxa(s)
            for co in cos:
                decision = dwc_export.export_decision(co, confidential_taxa=hidden)
                state["ids"][co.id] = co.catalog_number
                if not decision.eligible:
                    state["reasons"][co.id] = decision.reasons
        n, held = len(cos), len(state["reasons"])
        state["counts"] = {"total": n, "not_eligible": held, "eligible": n - held}
        data = state["compare"].get(repo_id)
        if data is not None:
            state["counts"] |= {k: data["report"].count(k) for k in tw_divergence.STATES}
            state["counts"]["not_uploaded"] = len(data["result"].not_on_tw)

    def _render() -> None:
        _count()
        data, checking = state["compare"].get(state["repo_id"]), state["checking_repo"]
        counts = state["counts"]
        if data is not None and not counts.get(state["box"] or ""):
            state["box"] = next((k for k in _LISTED if counts.get(k)), None)
        if data is None and state["box"] not in ("total", "eligible", "not_eligible"):
            state["box"] = None
        graph.set_content(tw_flow.flow_svg(counts, selected=state["box"], checked=data is not None))
        check_btn.set_text("Check now" if data is None and not state["error"] else "Check again")
        check_btn.set_enabled(checking is None and state["repo_id"] is not None)
        if checking is not None:
            _set_status(status_lbl.text if status_lbl.text.endswith("…") else "Checking…")
        elif state["error"]:
            _set_status("Not checked", "bad")
        elif data is None:
            _set_status(urlsplit(get_config().tw_base).netloc or "no server set")
        elif "export" not in data:
            _set_status("Changed since the check", "old")
        else:
            _set_status(f"Checked {data['checked_at']:%H:%M}", "ok")
        error_box.clear()
        if state["error"]:
            with error_box, tw_export_view.warn("TaxonWorks could not be checked", state["error"]):
                pass
        body.clear()
        with body:
            if state["repo_id"] is None:
                ui.label("Choose a collection.").classes("text-lg font-semibold")
            elif not counts.get("total"):
                ui.label("No specimens here.").classes("text-lg font-semibold")
            elif state["box"] == "not_uploaded":
                _render_export(data)
            elif state["box"] in tw_divergence.STATES:
                tw_divergence_view.render_divergence_report(
                    data["report"], session_factory=session_factory, state=state["box"],
                    on_open_catalog_numbers=_open_catalog_numbers, label=data["label"],
                    on_open_specimen=open_specimen)
            elif state["box"]:
                _render_local(state["box"])

    def _render_local(box: str) -> None:
        """Total, Eligible, Not eligible: what the database says, no Check needed."""
        ids = [i for i in state["ids"] if box == "total" or (i in state["reasons"]) == (box == "not_eligible")]
        n = tw_export_view.specimens(len(ids))
        with ui.row().classes("w-full items-center gap-2 no-wrap pb-2"):
            title = {"total": n, "eligible": f"{n} can go to TaxonWorks", "not_eligible": f"{n} "
                     f"stay{'s' * (len(ids) == 1)} here"}[box]
            ui.label(title).classes("text-lg font-semibold")
            ui.space()
            boxed_button("Show in Explore", "travel_explore", lambda: _open_catalog_numbers(
                [state["ids"][i] for i in ids],
                state["repo_code"] + {"total": "", "eligible": " — eligible", "not_eligible": " — not eligible"}[box]))
        if box == "not_eligible":
            nonconsent = get_config().tw_export_nonconsent or "name_removed"
            ui.label("Collectors who did not explicitly consent: "
                     + _CONSENT_OPT_TEXT.get(nonconsent, nonconsent)).classes("text-sm pb-2").style(_SOFT)
        shown = ids[:tw_export_view.SHOWN + 200]
        with session_factory() as s:
            rows = specimen_rows_by_id(s, set(shown))
        tw_export_view.render_rows(
            [(state["ids"][i], rows.get(i), tuple(state["reasons"].get(i, ()))) for i in ids], open_specimen)

    # ── the export ────────────────────────────────────────────────────────────

    def _headline(text: str, *, icon: str = "", look: str = ""):
        with ui.row().classes("w-full items-center gap-3 no-wrap pb-3"):
            if icon:
                ui.icon(icon, size="24px").style(f"color:{look}")
            with ui.column().classes("gap-0 min-w-0"):
                ui.label(text).classes("text-lg font-semibold")
                under = ui.element("div")
            ui.space()
            right = ui.row().classes("items-center gap-2 no-wrap")
        return right, under

    def _upload_help(element, preparations) -> None:
        second = ("2. These preparation values must exist as PreparationTypes in TW: "
                  + ", ".join(preparations) + "." if preparations else
                  "2. No preparation values are used by the rows ready to export.")
        explain(element, "Before uploading in TaxonWorks:", _HELP_UPLOAD_1, second, *_HELP_UPLOAD_REST)

    def _open_upload() -> None:
        ui.navigate.to(f"{tw_svc.web_base()}{_DWCA_URL_PATH}", new_tab=True)

    def _render_export(data: dict) -> None:
        entry = data.get("export")
        n_new = state["counts"]["not_uploaded"]
        if entry is None:
            running = state["checking_repo"] is not None
            right, under = _headline(f"{tw_export_view.specimens(n_new)} not on TaxonWorks yet")
            if not running:
                with under:
                    ui.label("Data changed during the check. Check again to export." if data.get("export_stale")
                             else "Check again to export.").classes("text-sm").style(_SOFT)
            return
        preview, result = entry["preview"], entry["result"]
        fixes = tw_export_view.problems(preview, result)
        if entry["exported"] is not None:
            path, at, n = entry["exported"]
            right, under = _headline(tw_export_view.exported_line(at, n), icon="check_circle",
                                     look="var(--tp-success)")
            with under:
                ui.label(path.name).classes("text-sm cursor-pointer").style("color:var(--tp-secondary)") \
                    .tooltip("Show in the file manager") \
                    .on("click", lambda: asyncio.to_thread(file_manager.reveal, path))
            with right:
                _upload_help(_main_button("Upload in TaxonWorks", "open_in_new", _open_upload),
                             result.preparations_used)
            return
        if fixes:
            right, _ = _headline(f"{len(fixes)} thing{'s' * (len(fixes) != 1)} to fix before the export",
                                 icon="error_outline", look="var(--tp-warning)")
        else:
            right, _ = _headline(f"{tw_export_view.specimens(len(preview.ready))} ready")
        with right:
            btn = _main_button("Export", "save", lambda: _export_click())
            if not preview.can_export or state["checking_repo"] is not None:
                btn.classes(remove="btn-save").props("color=grey").set_enabled(False)
            _upload_help(right, result.preparations_used)

        by_number = entry["local_ids"]
        def edit_taxon(tid) -> None:
            open_taxon_window(session_factory, taxon_id=tid, on_saved=lambda _i: refresh_all())
        again = (("Check again", "refresh", lambda _t: _check()),)
        earlier = (("Upload in TaxonWorks", "open_in_new", lambda _t: _open_upload()),)
        if preview.can_export_anyway:
            earlier += (("Export anyway", "save", lambda _t: _confirm_export_anyway(preview)),)
        tw_export_view.render_fixes(fixes, {
            "recheck": again, "earlier": earlier,
            "create": (("Create there", "open_in_new", lambda _t: ui.navigate.to(
                f"{tw_svc.web_base()}/tasks/nomenclature/new_taxon_name", new_tab=True)),),
            "taxon": (("Edit here", "edit", edit_taxon),),
            "specimen": (("Edit here", "edit",
                          lambda cn: open_specimen and open_specimen(by_number[cn])),),
            "specimens": (("Show in Explore", "travel_explore", lambda cns: _open_catalog_numbers(
                list(cns), f"{data['label']} — rejected by TaxonWorks")),),
            "collection": (("Edit collection", "edit", lambda _t: open_terms and open_terms()),),
            "terms": (("Edit terms", "sell", lambda _t: open_terms and open_terms()),),
        })
        _render_otu_ids()

        with session_factory() as s:
            rows = specimen_rows_by_id(s, {by_number[cn] for cn in preview.ready if cn in by_number})
        ready = [(cn, rows.get(by_number.get(cn)), ()) for cn in preview.ready]
        in_export = {t for named in entry["taxa_of"].values() for t in named}
        advisory = [c for c in data["checks"] if c.status == "match" and c.notes and c.taxon_id in in_export]
        if fixes and ready:
            with ui.expansion(f"{tw_export_view.specimens(len(ready))} ready", icon="check_circle") \
                    .props("dense").classes("w-full"):
                tw_export_view.render_rows(ready, open_specimen)
        elif ready:
            tw_export_view.render_rows(ready, open_specimen)
        tw_export_view.render_details(result, advisory)

    def _confirm_export_anyway(preview) -> None:
        with ui.dialog() as dlg, ui.card().classes("max-w-lg"):
            ui.label("Export again anyway?").classes("section-label")
            ui.label(
                "These specimens are already in an earlier export file that "
                "is not uploaded yet. TaxonWorks' importer only creates "
                "records: uploading both files creates every specimen twice, "
                "and the duplicates cannot be deleted through the API."
            ).classes("text-sm")
            for f in preview.exported_files:
                ui.label(f).classes("text-sm").style(_SOFT)
            with ui.row().classes("w-full justify-end gap-2 mt-2"):
                ui.button("Cancel", on_click=dlg.close).props("flat no-caps")

                async def _go() -> None:
                    dlg.close()
                    await _export_click(override=True)
                ui.button("Export anyway", icon="save", on_click=_go).props("no-caps color=negative")
        dlg.on_value_change(lambda e: dlg.delete() if not e.value else None)
        dlg.open()

    async def _export_click(override: bool = False) -> None:
        # Read again at click time: the button may have been drawn before a newer Check started or
        # failed. `override` comes only from the confirm dialog and lifts only the earlier file.
        entry = (state["compare"].get(state["repo_id"]) or {}).get("export")
        if entry is None or state["checking_repo"] is not None or state.get("exporting"):
            ui.notify("Check again first.", type="warning")
            return
        preview, result = entry["preview"], entry["result"]
        if not (preview.can_export or (override and preview.can_export_anyway)) or entry["exported"]:
            ui.notify("This cannot be exported (again). Check again first.", type="warning")
            return
        at = datetime.now()
        state["exporting"] = True
        try:
            path = await asyncio.to_thread(lambda: dwc_export.write_export_file(
                result.tsv, folder=taxonworks_export_dir(), now=at))
        except (OSError, ValueError) as exc:
            ui.notify(f"The file could not be written: {exc}", type="negative", multi_line=True, timeout=8000)
            return
        finally:
            state["exporting"] = False
        entry["exported"] = (path, at, result.row_count)
        _render()

    # ── OTU ids ───────────────────────────────────────────────────────────────

    def _render_otu_ids() -> None:
        """The ids stored here may be another server's: said only then, with the cure."""
        host, recorded, trusted = tw_sync.otu_instance_state()
        if not trusted:
            with session_factory() as s:
                n = len(tw_sync.taxa_with_stored_otu_ids(s))
            if n:
                with tw_export_view.warn(
                        "The stored OTU ids are from another server" if recorded
                        else "It is not certain that the stored OTU ids are from this server",
                        f"{n} name{'s' * (n != 1)} · " + (f"{recorded}, now {host}" if recorded else host)
                        + " · does not block the export"):
                    boxed_button("Look them up again", "sync", lambda: _reconcile_for(state["repo_id"]))
        if not state["unvouched"]:
            return
        with ui.expansion(f"{len(state['unvouched'])} OTU ids not confirmed", icon="help_outline") \
                .props("dense").classes("w-full") as box:
            for row in state["unvouched"]:
                with tw_export_view.warn(
                        taxa_svc.scientific_name_html(row.name, row.rank),
                        f"OTU id {row.stored_otu_id} · {_REASON_TEXT.get(row.reason, row.reason)}"
                        + (f" ({'; '.join(row.notes)})" if row.reason == "error" and row.notes else "")):
                    for cand in row.candidates:
                        # With the author: homonyms differ in nothing else.
                        caption = " ".join(x for x in (cand.cached, cand.authorship or "") if x)
                        boxed_button(f"Use {caption}", "check", lambda _e, t=row.taxon_id,
                                     n=cand.taxon_name_id, c=caption: _apply_manual_otu(t, n, c))
                    if row.reason != "error":       # nothing speaks against the id
                        boxed_button("Clear id", "close", lambda _e, t=row.taxon_id, c=row.name:
                                     _apply_manual_otu(t, None, c))
        explain(box, "OTU ids not confirmed", _HELP_UNVOUCHED)

    async def _reconcile_for(repo_id: int) -> None:
        """Re-point every stored OTU id, not just this export's names.

        The scope is `taxa_with_stored_otu_ids` — the rows the provenance
        stamp actually makes a claim about — unioned with whatever this
        collection's compare already checked (those may hold no id yet and
        can earn one). Reusing the compare's checks alone could never reach
        the ancestor rows that carry most of the ids, so `unvouched` could
        never reach zero; see the service docstring.
        """
        data = state["compare"].get(repo_id)
        state["unvouched"] = ()         # of the run before, perhaps on another server
        _set_status("Looking up the names…")
        try:
            with session_factory() as s:
                taxa_list = tw_sync.taxa_with_stored_otu_ids(s)
                seen = {t.id for t in taxa_list}
                for c in (data["checks"] if data else ()):
                    if c.taxon_id not in seen:
                        extra = s.get(Taxon, c.taxon_id)
                        if extra is not None:
                            taxa_list.append(extra)
                            seen.add(c.taxon_id)
                if not taxa_list:
                    ui.notify("No taxon carries a TaxonWorks OTU id yet.",
                              type="info")
                    _render()
                    return
                # `check_names` needs the session live across its requests
                # (it composes each name from ORM attributes while they are
                # in flight) — the same note as `_on_check_repo`'s call.
                checks = await tw_sync.check_names(s, taxa_list)
                # Contrary evidence retracts the stamp before anything is
                # written, so a failure below cannot leave a false claim of
                # trust standing.
                tw_sync.invalidate_otu_provenance(checks)
                res = tw_sync.reconcile_otu_ids(s, checks)
                s.commit()
        except Exception as exc:                    # noqa: BLE001
            ui.notify(f"Failed: {exc}", type="negative", multi_line=True)
            _render()
            return
        state["unvouched"] = res.unvouched_rows
        host_after = urlsplit(get_config().tw_base).netloc
        if res.provenance_recorded:
            ui.notify(
                f"Re-pointed {res.changed} OTU id(s) — every stored id now "
                f"belongs to {host_after}.", type="positive")
        else:
            # Not a clean sweep: say which ids are still foreign, or the
            # count alone reads as "done" while the banner still says
            # untrusted (and it is right to).
            failed = [r for r in res.unvouched_rows if r.reason == "error"]
            ui.notify(
                f"Re-pointed {res.changed} OTU id(s), but {res.unvouched} "
                f"could not be confirmed on {host_after}"
                + (f", {len(failed)} of them because the lookup failed: {'; '.join(failed[0].notes)}"
                   if failed else ".")
                + " The reasons are in the list below. The stored ids stay marked untrusted until then.",
                type="warning", multi_line=True, timeout=8000)
        _render()

    async def _apply_manual_otu(
        taxon_id: int, taxon_name_id: int | None, label: str
    ) -> None:
        """Store one OTU id chosen by hand — a picked candidate, or nothing.

        `taxon_name_id=None` clears the stored id. Clearing is a real fix,
        not a cop-out: when a name is not on this instance, an id captured
        on another server is a false claim about this one, and no id claims
        nothing (§2).
        """
        try:
            otu_id = None
            if taxon_name_id is not None:
                otu_id = await tw_svc.fetch_otu_id_for_taxon_name(
                    taxon_name_id)
                if otu_id is None:
                    ui.notify(
                        f"TaxonWorks has no OTU for {label} — nothing to "
                        f"store. Create the OTU there first.",
                        type="warning", multi_line=True, timeout=8000)
                    return
            with session_factory() as s:
                tw_sync.set_stored_otu_id(s, taxon_id, otu_id)
                s.commit()
        except Exception as exc:                     # noqa: BLE001
            ui.notify(f"Failed: {exc}", type="negative", multi_line=True)
            return
        # Drop the row from the pending list; the stamp is deliberately NOT
        # granted here — only a full reconcile may make that DB-wide claim.
        state["unvouched"] = tuple(
            r for r in state["unvouched"] if r.taxon_id != taxon_id
        )
        ui.notify(
            f"Stored OTU id {otu_id} for {label}." if otu_id is not None
            else f"Cleared the stored OTU id for {label}.",
            type="positive")
        _render()

    # ── the check ─────────────────────────────────────────────────────────────

    async def _on_check_repo(row: dict) -> None:
        """One Check: everything on this page comes from it. ``row``: repo_id, collection."""
        _status = _set_status
        if state["checking_repo"] is not None:
            ui.notify("A check is already running.", type="warning")
            return
        repo_id = row["repo_id"]
        state["checking_repo"] = repo_id
        started_generation = state["generation"]
        # A failed re-check must never leave the previous export plan
        # standing: drop it now, a successful Check stores a fresh one.
        (state["compare"].get(repo_id) or {}).pop("export", None)
        state["error"] = ""
        _render()
        _status("Checking…")
        # The taxon restriction applies to the compare too: the same specimens as in the graph.
        scope_id = get_config().tw_scope_taxon_id
        try:
            with session_factory() as s:
                cos = _scoped_cos(s, scope_id, repo_id=repo_id)
                taxa_list = tw_sync.taxa_to_export(s, cos)
                catalog_numbers = [co.catalog_number for co in cos]
                local_ids = {co.catalog_number: co.id for co in cos}
                first_read_ids = {co.id for co in cos}

            # Identity first, fields second — and in that order for a
            # reason (CLAUDE.md §5c). `/identifiers` is the authoritative
            # answer to "does TaxonWorks hold this catalog number", in one
            # request for the whole project; `dwc_occurrences` is a
            # generated projection whose `catalogNumber` is populated on
            # ~1/500 rows and which can lag a fresh import, so reading
            # existence from it would report a just-uploaded specimen as
            # absent and re-upload it into a CREATE-ONLY importer. It is
            # asked only for the field values, and only about numbers the
            # index already says are there.
            def _on_index_progress(done: int, total: int) -> None:
                _status(
                    f"Reading TaxonWorks' "
                    f"catalog-number index ({done} of {total})…"
                )

            index = await tw_compare.fetch_catalog_index(
                on_progress=_on_index_progress)
            present = [c for c in catalog_numbers if index.has(c)]

            def _on_progress(done: int, total: int) -> None:
                _status(
                    f"Compared {done} "
                    f"of {total} specimen(s) against TaxonWorks…"
                )

            tw_by_cat = await tw_compare.fetch_tw_rows_for_catalog_numbers(
                present, on_progress=_on_progress)

            _status(
                f"Checking "
                f"{len(taxa_list)} name(s) against TaxonWorks…"
            )
            with session_factory() as s:
                scope_taxon_ids = (
                    descendant_taxon_ids(s, scope_id)
                    if scope_id is not None else None
                )
                cmp_result = tw_compare.compare_repository(
                    s, tw_by_cat, repository_id=repo_id, index=index,
                    scope_taxon_ids=scope_taxon_ids)
                # `check_names` needs a live session for the whole call —
                # it composes each name from ORM attributes while the
                # requests are in flight (its own docstring); this is
                # bounded by tw_sync's own concurrency limit, and no
                # session is held across the TaxonWorks lookups above.
                checks = await tw_sync.check_names(s, taxa_list)
            # Any stored id this instance does not recognise falsifies the
            # provenance stamp on the spot — the compare only checks the
            # export's own names, so this rarely fires here, but evidence
            # is evidence and it costs nothing to act on it.
            tw_sync.invalidate_otu_provenance(checks)

            # The export plan: the scoped specimens
            # not on TaxonWorks (#149 Step 3.1: eligible AND not on TW).
            # Existence is read from the `/identifiers` index fetched
            # above, never from `dwc_occurrences` (CLAUDE.md §5c): that
            # projection can lag a fresh import, and a false "not on
            # TaxonWorks" puts the specimen back into a CREATE-ONLY
            # importer's file. Local work only — and in its own session,
            # because `export_occurrences` lazy-loads off each specimen,
            # so no ORM row may cross an `await`.
            # Restricted to exactly the specimens read (and whose names were
            # checked) at the start: one added meanwhile never slips in. A
            # determination changed meanwhile can still bring a taxon the
            # name check never saw — `build_export_preview` blocks that one
            # as "not checked" (fail closed).
            with session_factory() as s:
                cos_new = [co for co in _scoped_cos(s, scope_id,
                                                     repo_id=repo_id)
                           if co.id in first_read_ids
                           and not index.has(co.catalog_number)]
                export_result = dwc_export.export_occurrences(s, cos_new)
                taxa_of = tw_sync.eligible_taxon_ids(cos_new)
                already_on_tw = len(catalog_numbers) - len(cos_new)

            # The term pre-flight (only when the plan emits annotation
            # columns and none is already blocked). Its failure does not
            # fail the Check: the terms count as not checked, and the
            # page says so.
            _status("Checking annotation terms…")
            term_checks = None
            terms_error = None
            try:
                term_checks = (
                    await annotation_export.check_terms(
                        export_result.annotation_columns)
                    if export_result.annotation_columns
                    and not export_result.annotation_blocked
                    else [])
            except tw_svc.TaxonWorksUnreachable as terms_exc:
                terms_error = str(terms_exc)

            # Earlier export files not yet uploaded: a specimen already in
            # one must not go into a second file (CREATE-ONLY importer).
            # Disk reads, so off the event loop.
            keys = dwc_export.export_keys(export_result.tsv)
            try:
                found, archive_errors = await asyncio.to_thread(
                    lambda: dwc_export.previously_exported(
                        taxonworks_export_dir(), keys))
            except OSError as arch_exc:
                found, archive_errors = {}, (
                    (str(arch_exc.filename or "Earlier export files"), str(arch_exc)),)

            export_preview = build_export_preview(
                export_result, taxa_of=taxa_of, name_checks=checks,
                term_checks=term_checks, terms_error=terms_error,
                already_on_tw=already_on_tw,
                previously_exported={keys[k]: v for k, v in found.items()},
                archive_errors=archive_errors)

            # #149 step 1.6 — media. Reuses the SAME `index` already pulled
            # above (no second `/identifiers` request) and runs in the same
            # bulk shape as the occurrence compare: a couple of requests for
            # the whole collection, never one per specimen. Isolated in its
            # own try/except (#162) — a diagnostic-only sub-feature failing
            # must not discard the occurrence/name compare that already
            # succeeded at real cost (many TaxonWorks requests above).
            _status("Comparing media…")
            media_result = None
            media_error = None
            try:
                with session_factory() as s:
                    media_result = await tw_media_compare.run_media_compare(
                        s, repository_id=repo_id, index=index)
                    # `ensure_md5` backfills md5_fingerprint on legacy rows
                    # via flush() only — without a commit here it is
                    # silently rolled back on session close and every row
                    # re-hashes from disk on the next Check (#154).
                    s.commit()
            except tw_svc.TaxonWorksUnreachable as media_exc:
                # Stated once, as the report's red banner (D10).
                media_error = str(media_exc)

            _status("Comparing annotations…")
            ann_result = None
            ann_error = None
            try:
                with session_factory() as s:
                    ann_result = await tw_annotation_compare.run_annotation_compare(
                        s, repository_id=repo_id, index=index)
            except tw_svc.TaxonWorksUnreachable as ann_exc:
                # Stated once, as the report's red banner (D10).
                ann_error = str(ann_exc)

            _status("Comparing biological associations…")
            assoc_result = None
            assoc_error = None
            try:
                with session_factory() as s:
                    assoc_result = await tw_association_compare \
                        .run_association_compare(s, repository_id=repo_id,
                                                 index=index)
            except tw_svc.TaxonWorksUnreachable as assoc_exc:
                assoc_error = str(assoc_exc)
        except Exception as exc:
            if not isinstance(exc, tw_svc.TaxonWorksUnreachable):
                _log.exception("The TaxonWorks check failed")
            if state["repo_id"] == repo_id:         # else it is not about what is shown
                state["error"] = str(exc) or type(exc).__name__
            state["checking_repo"] = None
            _render()
            return
        state["checking_repo"] = None
        if get_config().tw_scope_taxon_id != scope_id:
            # Its numbers are about other specimens than the graph now counts.
            ui.notify("The taxon was changed during the check. Check again.", type="warning")
            _render()
            return

        # The one per-specimen divergence report. Specimens only on
        # one side of an ambiguous catalog number (not exactly one TW
        # entry) get no TW id here and are handled by the builder.
        tw_ids = {cat: entries[0].tw_object_id
                  for cat in local_ids
                  if len(entries := index.get(cat)) == 1}
        failed = {k: v for k, v in (
            ("association", assoc_error), ("annotation", ann_error),
            ("media", media_error)) if v is not None}
        report = tw_divergence.build_divergence_report(
            local_ids=local_ids, tw_ids=tw_ids, compare=cmp_result,
            annotations=ann_result, associations=assoc_result,
            media=media_result, failed=failed)

        # Data changed while the Check ran: its export plan describes the
        # old data (or the old scope) and must not arm the Export button.
        plan_current = tw_export_view.plan_is_current(
            started_generation, state["generation"])
        state["compare"][repo_id] = {
            "result": cmp_result, "report": report,
            "annotations_error": ann_error, "media_error": media_error, "checks": checks, "media": media_result,
            "annotations": ann_result,
            "associations": assoc_result, "associations_error": assoc_error,
            "label": row["collection"],
            # A new Check replaces the whole entry, so `exported` resets:
            # exporting again needs a fresh Check (spec D3).
            "export_stale": not plan_current,
            "checked_at": datetime.now(),
        }
        if plan_current:
            state["compare"][repo_id]["export"] = {
                "result": export_result, "taxa_of": taxa_of,
                "term_checks": term_checks, "terms_error": terms_error,
                "already_on_tw": already_on_tw, "local_ids": local_ids,
                "preview": export_preview, "exported": None,
                "checked_at": datetime.now(),
            }
        # Drawn from the database again, not patched: what is eligible may have changed since.
        _render()

    def _on_data_changed() -> None:
        """main.py's cross-tab refresh, called by every save and by Settings."""
        _drop_plans()
        with session_factory() as s:
            wc_select.set_options(_repo_options(s))
        _render()

    async def _on_shown() -> None:
        """Back on a page that was checked: check again, see the module docstring."""
        if state["checking_repo"] is None and state["compare"].get(state["repo_id"]):
            await _check()
        else:
            _render()

    refreshers["twsync"] = _on_data_changed
    _sync_scope()
    _render()
    return {"on_shown": _on_shown}
