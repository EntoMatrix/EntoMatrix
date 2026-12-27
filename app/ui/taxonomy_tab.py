"""Taxonomy tab: the checklist tree (family → synonyms) with its rank / nomenclatural-code
filters, the taxon editor entry points and "Merge names".

Moved out of main.py. Returns a handle: ``on_shown()`` rebuilds the tree,
called by main.py's tab-change handler; ``show_code("ICZN" | "ICN" | "ALL")`` is behind the buttons
in the header.
"""
from __future__ import annotations

import json
from app.ui import dialog_keys
from nicegui import ui
import app.services.taxonomy as tax_svc
from app.ui.drawer_order import BOX_HTML, HELP as DRAWER_ORDER_HELP, build_order_buttons
from app.ui.checklist_view import build_checklist_view
from app.ui.dwc_help import explain
from app.ui.taxon_search import build_taxon_search
from app.ui.refresh_all import build_refresh_all
from app.ui.taxon_editor import open_taxon_window

from app.services.taxa import TAXON_RANKS as _TAXON_RANKS

# Ranks the checklist tree prints as a rank label beside the name: everything above
# species. Derived from TAXON_RANKS rather than hand-listed — a hand-listed subset
# silently omitted the ranks above 'order', so a superorder rendered with no label
# and no heading style, reading as a different kind of row rather than a higher one.
_TREE_RANK_LABELS: list[str] = _TAXON_RANKS[:_TAXON_RANKS.index("species")]


def build_taxonomy_tab(session_factory, *, refreshers, on_open_explore=lambda groups: None):
    # Same names the code below used while it lived inline in main.py.
    _sf = session_factory
    _refreshers = refreshers

    def _with_session(fn):
        with _sf() as s:
            return fn(s)

    with ui.column().classes("w-full max-w-5xl mx-auto px-4 pt-2 pb-16 gap-4"):

        # Current code filter: None = all, "ICZN", "ICN". Its buttons are in the page's header.
        _nomen_filter: dict = {"code": "ICZN"}

        def _show_order(on: bool) -> None:
            """Boxes and move buttons, or the usual checklist."""
            filter_sel.value = None         # a filter would hide the neighbours to move past
            filter_sel.set_visibility(not on)
            tax_tree.classes(add="ordering") if on else tax_tree.classes(remove="ordering")
            order["box"].set_visibility(on)
            usual.set_visibility(not on)
            title.set_text("Drawer order" if on else "Checklist")
            order["start"]()

        def _order_moved() -> None:
            _refresh_tree()
            if "explore" in _refreshers:
                _refreshers["explore"]()

        with ui.card().classes("w-full shadow-sm gap-2"):
            with ui.row().classes("items-center gap-2 w-full"):
                title = explain(ui.label("Checklist").classes("section-label"), "Drawer order", *DRAWER_ORDER_HELP)
                ui.space()
                order = build_order_buttons(
                    _sf, code=lambda: _nomen_filter["code"], on_moved=_order_moved,
                    on_done=lambda: _show_order(False))
                order["box"].set_visibility(False)
                with ui.row().classes("items-center gap-2") as usual:
                    explain(ui.button("Reorder", icon="swap_vert", on_click=lambda: _show_order(True))
                            .props("flat dense no-caps"), "Drawer order", *DRAWER_ORDER_HELP)

                    refresh_all = build_refresh_all(_refreshers)

                    ui.button("New taxon", icon="add", on_click=lambda: open_taxon_window(
                        _sf, on_saved=lambda _i: refresh_all())).props("flat dense no-caps")

                    # The tree's per-row pencil (see _NODE_SLOT) emits the node id —
                    # 'taxon-<id>' for a name, 'syn-<id>' for a synonym row (itself a
                    # taxon, so it is editable the same way).
                    def _on_tax_edit(e):
                        node_id = str(e.args or "")
                        _, _, raw = node_id.rpartition("-")
                        if not raw.isdigit():
                            ui.notify(f"Cannot edit: unrecognised row {node_id!r}.",
                                      type="warning")
                            return
                        open_taxon_window(_sf, taxon_id=int(raw), on_saved=lambda _i: refresh_all())

                    ui.on("tax_edit", _on_tax_edit)

                    def _open_merge_dialog():
                        """Merge two duplicate names into one (de-duplication, NOT
                                synonymisation). Pick the row to keep + the row to delete; every
                                reference moves to the kept row. Guarded by merge_taxa_preview so a
                                synonym-shaped merge is refused with the reason shown."""
                        from app.services.taxa import merge_taxa, merge_taxa_preview
                        picks = {"keep": None, "absorb": None}
                        dlg = ui.dialog()
                        with dlg, ui.card().classes("min-w-[560px] max-w-[720px] gap-2"):
                            ui.label("Merge duplicate names").classes("section-label")
                            with ui.element("div").classes("w-full").style(
                                    "background:color-mix(in srgb, var(--tp-warning) 10%, transparent); "
                                    "border:1px solid color-mix(in srgb, var(--tp-warning) 35%, transparent); "
                                    "border-radius:6px; padding:8px 10px;"):
                                with ui.row().classes("items-start gap-2 no-wrap"):
                                    ui.icon("warning").style(
                                        "color:var(--tp-warning); margin-top:2px")
                                    ui.label(
                                        "Merge is for the SAME name written two ways — a "
                                        "typo, or an exact / subgenus duplicate. It is NOT "
                                        "synonymisation. It permanently DELETES one row and "
                                        "moves its collection objects, associations and children onto "
                                        "the other. If one name is a synonym of the other, "
                                        "cancel and record that with the pencil beside the name instead."
                                    ).classes("text-xs").style("color:var(--tp-warning)")

                            ui.label("Keep this name").classes(
                                "text-xs font-medium mt-1")
                            build_taxon_search(
                                _sf, on_select=lambda tid: _pick("keep", tid),
                                sources=("local",),
                                placeholder="Search the checklist…")
                            ui.label("Merge & DELETE this one").classes(
                                "text-xs font-medium mt-1")
                            build_taxon_search(
                                _sf, on_select=lambda tid: _pick("absorb", tid),
                                sources=("local",),
                                placeholder="Search the checklist…")

                            preview_box = ui.column().classes("w-full gap-0 mt-1")
                            with ui.row().classes("justify-end w-full mt-2 gap-2"):
                                ui.button("Cancel", on_click=dlg.close).props("flat")
                                merge_btn = ui.button("Merge", icon="merge_type") \
                                    .props("color=negative")
                                merge_btn.set_enabled(False)

                        def _pick(which, tid):
                            picks[which] = tid
                            _refresh_preview()

                        def _refresh_preview():
                            preview_box.clear()
                            merge_btn.set_enabled(False)
                            if not (picks["keep"] and picks["absorb"]):
                                return
                            with _sf() as s:
                                prev = merge_taxa_preview(
                                    s, picks["keep"], picks["absorb"])
                            with preview_box:
                                if prev.blocker:
                                    ui.label(f"⚠ {prev.blocker}").classes("text-sm") \
                                      .style("color:var(--tp-warning)")
                                    return
                                ui.label(
                                    f"Move to “{prev.keep_label}”: "
                                    f"{prev.determinations} determination(s), "
                                    f"{prev.associations} association(s), "
                                    f"{prev.children} child taxon(s), "
                                    f"{prev.synonyms} synonym(s)."
                                ).classes("text-sm")
                                ui.label(f"Then delete “{prev.absorb_label}”.") \
                                  .classes("text-xs").style("color:var(--tp-base-soft)")
                            merge_btn.set_enabled(True)

                        def _do_merge():
                            try:
                                with _sf() as s:
                                    with s.begin():
                                        merge_taxa(s, picks["keep"], picks["absorb"])
                            except Exception as exc:      # noqa: BLE001
                                ui.notify(f"Merge failed: {exc}", type="negative")
                                return
                            ui.notify("Names merged.", type="positive")
                            dlg.close()
                            refresh_all()

                        merge_btn.on_click(_do_merge)
                        dlg.on_value_change(
                            lambda e: dlg.delete() if not e.value else None)
                        dlg.open()

                    ui.button("Merge names", icon="merge_type") \
                      .props("flat dense no-caps") \
                      .tooltip("Merge two duplicate names (typos / exact duplicates) "
                               "into one — not for synonymising") \
                      .on_click(_open_merge_dialog)

            # Filter select — searchable across all rank levels
            def _filter_options() -> dict[str, str]:
                """Only names the tree can show: those of the chosen code."""
                return _with_session(lambda s: tax_svc.checklist_options(s, _nomen_filter["code"]))

            filter_sel = (
                ui.select(
                    options=_filter_options(),
                    with_input=True,
                    clearable=True,
                    label="Filter by taxon…",
                )
                .props("outlined dense")
                .classes("w-full exact-first")
                .tooltip("Type a name at any rank to filter the checklist")
            )

            tree_data = _with_session(
                lambda s: tax_svc.build_taxonomy_tree(s, nomenclatural_code="ICZN")
            )

            _NODE_SLOT = r"""
                        <div style="display:flex; align-items:baseline; gap:7px; padding:2px 0 1px; cursor:pointer; flex:1;">
                          __BOX__
                          <span class="tax-indent" :style="{width: props.node.depth * 22 + 'px'}"></span>
                          <span class="tax-rank">{{ __RANK_LABELS__.includes(props.node.rank) ? props.node.rank : '' }}</span>
                          <span :class="'rank-' + props.node.rank"><span
                                v-if="props.node.synonym"
                                style="color:var(--tp-base-soft); font-style:normal;">=&nbsp;</span>{{ props.node.name }}</span>
                          <span v-if="props.node.auth"
                                style="font-style:normal; font-size:.78rem;
                                       color:var(--tp-base-soft);">{{ props.node.auth }}</span>
                          <q-icon v-if="props.node.lock" name="lock" size="14px" style="color:var(--tp-warning)">
                            <q-tooltip>{{ props.node.lock }}</q-tooltip>
                          </q-icon>
                          <span v-if="props.node.spp_count > 0"
                                class="tax-stat-chip tax-stat-spp">
                            {{ props.node.spp_count }}&nbsp;spp.
                          </span>
                          <button v-if="props.node.spec_count > 0" type="button"
                                  class="tax-stat-chip tax-stat-spec" @keydown.stop @keypress.stop
                                  @click.stop="_tpEmit('tax_specimens', props.node.id)">
                            {{ props.node.spec_count }}&nbsp;{{ props.node.spec_count === 1 ? 'collection object' : 'collection objects' }}
                            <q-tooltip>Show in Explore</q-tooltip>
                          </button>
                          <a v-if="props.node.tw_url"
                             :href="props.node.tw_url" target="_blank"
                             class="tax-row-action tax-tw-link" @click.stop>↗
                            <q-tooltip>Open in TaxonPages</q-tooltip>
                          </a>
                          <q-icon name="edit" size="14px"
                                  class="tax-row-action tax-edit-hint"
                                  @click.stop="_tpEmit('tax_edit', props.node.id)">
                            <q-tooltip>Edit this taxon</q-tooltip>
                          </q-icon>
                        </div>
                    """.replace("__RANK_LABELS__", json.dumps(_TREE_RANK_LABELS)).replace("__BOX__", BOX_HTML)

            # Always create the tree widget so it can be updated after saves.
            tax_tree = ui.tree(
                nodes=tree_data,
                label_key="label",
                children_key="children",
            ).classes("w-full checklist-tree").props("no-connectors dense icon=expand_more")
            tax_tree.props['no-nodes-label'] = ("No names yet. Begin with “New taxon”: its parent is a kingdom, e.g. "
                                                "Animalia, or a name you have entered before.")
            tax_tree.add_slot("default-header", _NODE_SLOT)
            view = build_checklist_view(tax_tree)
            tax_tree.move(target_index=-1)       # below its bar

            def _open_specimens(node_id: str) -> None:
                facet = _with_session(lambda s: tax_svc.specimens_facet(s, node_id))
                if facet:
                    on_open_explore([{"op": "and", "facets": [facet]}])

            ui.on("tax_specimens", lambda e: _open_specimens(e.args))

            def _nodes_for(key: str | None) -> list:
                """The tree for the active nomenclatural code and filter key — the one
                builder behind every rebuild, so a refresh can never show a different
                tree than the filter select says it shows."""
                key = key or ""
                code = _nomen_filter["code"]
                if not key:
                    return _with_session(
                        lambda s: tax_svc.build_taxonomy_tree(s, nomenclatural_code=code)
                    )
                part = key.split(":", 1)
                rank, val = part[0], part[1] if len(part) > 1 else ""
                if rank in ("species", "taxon"):
                    return _with_session(
                        lambda s, v=val: tax_svc.build_taxonomy_tree(
                            s, filter_id=int(v), nomenclatural_code=code
                        )
                    )
                return _with_session(
                    lambda s, r=rank, v=val: tax_svc.build_taxonomy_tree(
                        s, filter_rank=r, filter_value=v,
                        nomenclatural_code=code
                    )
                )

            def _on_filter_change(e):
                tax_tree._props['nodes'] = _nodes_for(e.value)
                tax_tree.update()
                view["unfold"](all_open=bool(filter_sel.value))

            filter_sel.on_value_change(_on_filter_change)

            def _show_code(tab: str):
                """"ICZN", "ICN" or "ALL"."""
                _nomen_filter["code"] = None if tab == "ALL" else tab
                filter_sel.value = None
                _refresh_tree()
                order["start"]()
                view["unfold"](all_open=bool(filter_sel.value))

            def _refresh_tree():
                opts = _filter_options()
                # The filtered taxon may be gone (deleted / merged / synonymised): drop
                # the filter rather than keep showing a name that no longer exists.
                if filter_sel.value and filter_sel.value not in opts:
                    filter_sel.value = None
                filter_sel.options = opts
                filter_sel.update()
                # Honour the active filter — rebuilding unfiltered here left the select
                # showing a family while the tree showed everything.
                tax_tree._props['nodes'] = _nodes_for(filter_sel.value)
                tax_tree.update()

            _refreshers["taxonomy_tree"] = _refresh_tree

            def _on_shown():
                """The tab became visible: rebuild and open the tree as it was left."""
                _refresh_tree()
                view["unfold"](all_open=bool(filter_sel.value))

    return {"on_shown": _on_shown, "show_code": _show_code}
