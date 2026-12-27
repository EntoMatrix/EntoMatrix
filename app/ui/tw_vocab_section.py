"""Controlled Vocabularies → "Tags & data attributes" and "Biological relationships"
(spec 2026-10-14 "Controlled Vocabularies tab — two new sub-tabs").

Both sub-tabs are one builder: list, entry window and merge window of the other vocabularies
(`vocab_windows.py`), and for TaxonWorks a link chip per row, a Verify button (one fetch per
kind, user-triggered only) and a link dialog (searchable TaxonWorks list; a TW term
already linked to another local entry is shown disabled with that entry's name). Nothing is decided silently: a renamed TW term opens a
dialog with use TW name / keep local name / unlink per entry.
"""
from __future__ import annotations

from types import SimpleNamespace
from typing import Awaitable, Callable

from nicegui import ui

import app.services.annotations as ann
import app.services.biological as bio
import app.services.taxonworks as tw_svc
import app.services.tw_links as links
from app.models import AnnotationTerm, BiologicalRelationship
from app.ui.confirm_dialog import choose, confirm
from app.ui.annotation_chips import add_chip_css, chip_html, swatch_html
from app.ui.form_section import boxed_button, field_grid, form_section, text_field
from app.ui.tw_only import tw_only
from app.ui.vocab_windows import (ROW_DELETE, ROW_EDIT, ROW_MERGE, build_entry_window,
                                  build_merge_window, vocab_list)

_KIND_LABEL = {"tag": "Tag", "data_attribute": "Data attribute"}
_LINK_KIND = {"tag": links.KEYWORD, "data_attribute": links.PREDICATE}
_TERM_KIND = {links.KEYWORD: "tag", links.PREDICATE: "data_attribute"}
_STATE_CHIP = {"local_only": ("local only", "grey-6"),
               "verified": ("TaxonWorks ✓", "positive"),
               "not_verified": ("not verified", "warning")}
_ALLOW_COLS = (("allow_specimen", "collection objects"), ("allow_event", "events"),
               ("allow_association", "associations"))


def build_annotation_terms_section(session_factory) -> None:
    _build_section(session_factory, terms=True)


def build_relationships_section(session_factory) -> None:
    _build_section(session_factory, terms=False)


def chip_label(state_label: str, local_name: str, tw_name: str | None,
               linked: bool) -> str:
    """A linked entry whose TaxonWorks name differs from the local one says so on the
    chip: the export uses the TW name, so the mismatch must not be invisible."""
    if linked and tw_name is not None and tw_name != local_name:
        return f"{state_label} as '{tw_name}'"
    return state_label


def chip_tooltip(linked: bool, tw_name: str | None) -> str:
    if linked:
        return f"Linked to TaxonWorks '{tw_name}' — unlink first to change"
    return "Click to link to a TaxonWorks term"


def needs_name_choice(local_name: str, picked_name: str) -> bool:
    """Ask Keep local / Use TaxonWorks name when the picked TW name differs
    (case-sensitive, after strip)."""
    return (local_name or "").strip() != (picked_name or "").strip()


def _chip(row, host: str, detail: dict) -> tuple[str, str]:
    state = links.link_state(row, host)
    outcome = detail.get(row.id)
    if state == "not_verified" and outcome is not None:
        if outcome.state == "name_differs":
            return f'name differs: "{outcome.tw_name}"', "negative"
        if outcome.state == "not_found":
            return "not found on this instance", "negative"
    label, color = _STATE_CHIP[state]
    return chip_label(label, row.name, row.tw_name, row.tw_id is not None), color


_GONE = "This entry no longer exists — it was deleted elsewhere. The list will refresh."


def _build_section(session_factory, *, terms: bool) -> None:
    add_chip_css()
    model = AnnotationTerm if terms else BiologicalRelationship
    kinds = (links.KEYWORD, links.PREDICATE) if terms else (links.RELATIONSHIP,)
    tw_on = tw_svc.is_configured()      # off: the lists without anything about links (#182)
    noun = "term" if terms else "relationship"
    detail: dict[int, links.VerifyOutcome] = {}   # latest Verify, this session only

    def _get(s, row_id: int):
        row = s.get(model, row_id)
        if row is None:
            raise ValueError(_GONE)
        return row

    with ui.card().classes("w-full shadow-sm"):
        def _rows() -> list[dict]:
            host = tw_svc.configured_host()
            out = []
            with session_factory() as s:
                for kind in kinds:
                    for r in links.rows_of_kind(s, kind):
                        label, color = _chip(r, host, detail)
                        row = {"id": r.id, "name": r.name, "linked": r.tw_id is not None,
                               "link_kind": kind}
                        if tw_on:
                            row.update(chip=label, chip_color=color, tw_name=r.tw_name or "",
                                       chip_tip=chip_tooltip(row["linked"], r.tw_name))
                        if terms:
                            row.update(kind=_KIND_LABEL[r.kind], css_color=r.css_color or "",
                                       allow=", ".join(label for c, label in _ALLOW_COLS if getattr(r, c)),
                                       **{c: bool(getattr(r, c)) for c, _ in _ALLOW_COLS})
                        out.append(row)
            return out

        cols = [{"name": "name", "label": "Name", "field": "name", "align": "left",
                 "sortable": True}]
        if terms:
            cols += [{"name": "kind", "label": "Type", "field": "kind", "align": "left",
                      "sortable": True},
                     {"name": "allow", "label": "Offered for", "field": "allow", "align": "left"},
                     {"name": "colour", "label": "Colour", "field": "css_color",
                      "align": "left", "search": False}]
        if tw_on:
            cols += [{"name": "chip", "label": "TaxonWorks", "field": "chip", "align": "left"}]
        link_buttons = """
              <q-btn v-if="!props.row.linked" flat dense round icon="link" size="xs" aria-label="Link"
                     @click="$parent.$emit('link', props.row)">
                <q-tooltip>Link to a TaxonWorks term</q-tooltip></q-btn>
              <q-btn v-else flat dense round icon="link_off" size="xs" aria-label="Unlink"
                     @click="$parent.$emit('unlink', props.row)">
                <q-tooltip>Unlink — becomes local only (asks first)</q-tooltip></q-btn>""" if tw_on else """
              <q-btn v-if="props.row.linked" flat dense round icon="link_off" size="xs"
                     aria-label="Unlink" @click="$parent.$emit('unlink', props.row)">
                <q-tooltip>Remove the stored link (asks first)</q-tooltip></q-btn>"""
        header: dict = {}

        def _tw_buttons() -> None:
            header["verify"] = boxed_button("Verify", "cloud_sync", lambda: _verify()) \
                .tooltip("Fetch the TaxonWorks list once and re-check every link")
            # The kind of a new term comes from the tab it is picked in.
            add = boxed_button("Add from TaxonWorks", "cloud_download", lambda: _open_link(
                (links.KEYWORD, links.PREDICATE) if terms else (links.RELATIONSHIP,), None))
            for button in (header["verify"], add):
                tw_only(button.classes("shrink-0"))

        table, _refresh = vocab_list(
            "Tags & data attributes" if terms else "Biological relationships",
            ("Flags and name → value facts for collection objects, events and associations."
             + tw_on * " Link a term to TaxonWorks to export it; an unlinked term stays local.")
            if terms else
            ("The relationship vocabulary of biological associations (e.g. feeds on)."
             + tw_on * " An optional TaxonWorks link is set here only — never on launch."),
            f"Add {noun}", columns=cols, load_rows=_rows, more=_tw_buttons,
            actions=link_buttons + ROW_EDIT + ROW_MERGE + ROW_DELETE, on_add=lambda: open_entry())
        if terms:
            table.add_slot("body-cell-colour", """
                <q-td :props="props">
                  <span v-if="props.row.css_color" class="ann-swatch"
                        :style="{background: props.row.css_color,
                                 border: '1px solid var(--tp-field-border)'}"></span>
                </q-td>""")
        if tw_on:
            table.add_slot("body-cell-chip", """
            <q-td :props="props">
              <q-badge :color="props.row.chip_color" :label="props.row.chip"
                       class="cursor-pointer" @click="$parent.$emit('link', props.row)">
                <q-tooltip>{{ props.row.chip_tip }}</q-tooltip>
              </q-badge>
            </q-td>""")

        # ── writes ──────────────────────────────────────────────────────────
        def _write(fn, ok_msg: str | None = None) -> bool:
            try:
                with session_factory() as s:
                    with s.begin():
                        fn(s)
            except ValueError as exc:
                ui.notify(str(exc), type="warning", multi_line=True, timeout=8000)
                return False
            except Exception as exc:
                ui.notify(f"Failed: {exc}", type="negative", multi_line=True)
                return False
            _refresh()
            if ok_msg:
                ui.notify(ok_msg, type="positive")
            return True

        def _usage_count(rid: int) -> int:
            with session_factory() as s:
                return (ann.term_usage(s, rid) if terms
                        else bio.relationship_usage(s, rid))

        def _usage(rid: int) -> str:
            return f"{_usage_count(rid)} record(s)"

        async def _unlink(row: dict) -> None:
            tail = ("is no longer exported" if terms
                    else "is no longer matched to a TaxonWorks relationship")
            # Unlinking is local, so it works with TaxonWorks off too: merging a linked entry
            # asks for it.
            if not tw_on:
                if not await confirm(
                        title="Remove the link?",
                        body=(f"'{row['name']}' was linked to an entry outside this database. "
                              f"It stays here, on {_usage(int(row['id']))}; only the link goes."),
                        action_label="Unlink", action_color="warning"):
                    return
            elif not await confirm(
                    title="Unlink from TaxonWorks?",
                    body=(f"'{row['name']}' is linked to TaxonWorks '{row['tw_name']}' and "
                          f"used on {_usage(int(row['id']))}. Unlinked, it stays here but "
                          f"{tail}, and re-linking needs a fresh TaxonWorks fetch."),
                    action_label="Unlink", action_color="warning"):
                return
            detail.pop(int(row["id"]), None)
            _write(lambda s: links.unlink(s, _get(s, int(row["id"]))),
                   f"'{row['name']}' is local only now.")

        async def _delete(row: dict) -> None:
            n = _usage_count(int(row["id"]))
            if n:
                # The service refuses this delete; say so instead of asking first.
                ui.notify(f"Cannot delete '{row['name']}': still used by {n} record(s). "
                          f"Merge it into another entry instead.",
                          type="warning", multi_line=True, timeout=8000)
                return
            if not await confirm(title="Delete?",
                                 body=f"Delete '{row['name']}'? It is not used by any "
                                      f"record. This cannot be undone.",
                                 action_label="Delete"):
                return
            if terms:
                _write(lambda s: ann.delete_term(s, int(row["id"])), "Deleted.")
            else:
                _write(lambda s: bio.relationship_vocab.delete(s, int(row["id"])), "Deleted.")

        def _offered_for() -> dict:
            """What a term can be put on; specimens to begin with."""
            with ui.row().classes("items-center gap-4 w-full"):
                ui.label("Offered for").classes("text-sm")
                return {c: ui.checkbox(label, value=c == "allow_specimen").props("dense")
                        for c, label in _ALLOW_COLS}

        # ── link dialog ─────────────────────────────────────────────────────
        def _open_link(kinds_shown: tuple[str, ...], row_id: int | None) -> None:
            """Link an existing row (``row_id``; one list of its own kind) or create one
            from a TW term picked in the Tags / Data attributes tab. Each kind's candidates are fetched lazily, the first
            time its panel is shown."""
            host = tw_svc.configured_host()
            tab_label = {links.KEYWORD: "Tags", links.PREDICATE: "Data attributes"}

            with ui.dialog() as dlg, ui.card().classes("w-[540px]"):
                ui.label("Link to a TaxonWorks term" if len(kinds_shown) > 1 else
                         f"Link to a TaxonWorks {kinds_shown[0]}").classes("section-label mb-1")
                ui.label(f"From {host}. Picking a term links it and confirms it at once.") \
                    .classes("text-xs").style("color:var(--tp-base-soft)")

                offered = _offered_for() if terms and row_id is None else {}
                picking = {"busy": False}    # one pick at a time; set for good on success

                async def _pick(c: links.TwTerm, kind: str) -> None:
                    # A second click while a pick is in flight (or after it succeeded and
                    # the dialog is closing) would create / link a second entry.
                    if picking["busy"]:
                        return
                    picking["busy"] = True
                    done = False
                    try:
                        done = await _do_pick(c, kind)
                    finally:
                        if not done:
                            picking["busy"] = False

                async def _do_pick(c: links.TwTerm, kind: str) -> bool:
                    warning: list[str | None] = [None]
                    rename_to: str | None = None
                    if row_id is not None:
                        with session_factory() as s:
                            cur = s.get(model, row_id)
                            local = cur.name if cur is not None else None
                        if local is not None and needs_name_choice(local, c.name):
                            ans = await choose(
                                title="Names differ",
                                body=f"Local name '{local}', TaxonWorks name '{c.name}'.",
                                options=[("keep", "Keep local name", "secondary"),
                                         ("use", "Use TaxonWorks name", "primary")])
                            if ans is None:
                                return False
                            if ans == "use":
                                rename_to = c.name

                    def fn(s):
                        if row_id is None:
                            row = (ann.create_term(s, kind=_TERM_KIND[kind], name=c.name,
                                                   **{c: box.value for c, box in offered.items()})
                                   if terms else bio.create_relationship(s, c.name))
                        else:
                            row = _get(s, row_id)
                            if rename_to is not None:
                                if terms:
                                    ann.update_term(s, row_id, name=rename_to)
                                else:
                                    bio.rename_relationship(s, row_id, rename_to)
                        warning[0] = links.link(s, row, c)   # host comes from the fetch (c.host)
                    if not _write(fn, f"Linked to TaxonWorks '{c.name}'."):
                        return False
                    if row_id is not None:
                        detail.pop(row_id, None)
                    if warning[0]:
                        ui.notify(warning[0], type="warning", multi_line=True, timeout=8000)
                    dlg.close()
                    return True

                def _panel(kind: str) -> Callable[[], Awaitable[None]]:
                    """Build one kind's search + list; return its async ``load``."""
                    search = ui.input(placeholder="Search TaxonWorks…") \
                        .props("dense outlined clearable debounce=150").classes("w-full mt-2")
                    box = ui.element("div").classes("w-full mt-1 overflow-y-auto") \
                        .style("max-height:20rem")
                    state: dict = {"cands": None, "held": {}, "loading": False}

                    def _note(text: str, color: str = "var(--tp-base-soft)") -> None:
                        box.clear()
                        with box:
                            ui.label(text).classes("text-sm px-3 py-2").style(f"color:{color}")

                    def _render() -> None:
                        if state["cands"] is None:
                            return
                        needle = (search.value or "").strip().casefold()
                        hits = [c for c in state["cands"] if needle in c.name.casefold()]
                        if not hits:
                            _note("No TaxonWorks term matches.")
                            return
                        box.clear()
                        with box:
                            for c in hits[:200]:
                                holder = state["held"].get(c.id)
                                el = ui.element("div").classes(
                                    "w-full flex items-center gap-2 px-3 py-2 rounded "
                                    + ("opacity-50" if holder else
                                       "cursor-pointer hover:bg-[var(--tp-hover)]"))
                                with el:
                                    colour, _w = ann.tw_css_color(c.css_color)
                                    ui.html(chip_html(c.name, colour))
                                    ui.label(f"id {c.id}").classes("text-xs") \
                                        .style("color:var(--tp-base-soft)")
                                    if holder:
                                        ui.label(f"linked to '{holder}'") \
                                            .classes("text-xs ml-auto")
                                if not holder:
                                    el.on("click", lambda _, c=c: _pick(c, kind))

                    async def load() -> None:
                        if state["cands"] is not None or state["loading"]:
                            return
                        state["loading"] = True
                        _note("Loading from TaxonWorks…")
                        try:
                            cands = await links.fetch_candidates(kind)
                        except Exception as exc:
                            if not (dlg.is_deleted or box.is_deleted):
                                _note(str(exc) if isinstance(exc, tw_svc.TaxonWorksUnreachable)
                                      else f"Could not load: {exc}", "var(--q-negative)")
                            return
                        finally:
                            state["loading"] = False
                        if dlg.is_deleted or box.is_deleted:
                            return              # closed mid-fetch: nothing left to render
                        with session_factory() as s:
                            state["held"] = {r.tw_id: r.name
                                             for r in links.rows_of_kind(s, kind)
                                             if r.tw_id is not None and r.id != row_id}
                        state["cands"] = cands
                        _render()

                    search.on_value_change(lambda _: _render())
                    return load

                loaders: dict[str, Callable[[], Awaitable[None]]] = {}
                if len(kinds_shown) > 1:
                    with ui.tabs(value=kinds_shown[0]).props("dense align=left") as tabs:
                        for k in kinds_shown:
                            ui.tab(k, label=tab_label[k]).props("no-caps")
                    with ui.tab_panels(tabs, value=kinds_shown[0]).classes("w-full"):
                        for k in kinds_shown:
                            with ui.tab_panel(k).classes("p-0"):
                                loaders[k] = _panel(k)

                    async def _on_tab(e) -> None:
                        await loaders[e.value]()
                    tabs.on_value_change(_on_tab)
                else:
                    loaders[kinds_shown[0]] = _panel(kinds_shown[0])
                with ui.row().classes("w-full justify-end mt-2"):
                    ui.button("Cancel", on_click=dlg.close).props("flat no-caps")
            dlg.on_value_change(lambda e: dlg.delete() if not e.value else None)
            dlg.open()
            ui.timer(0.05, loaders[kinds_shown[0]], once=True)

        # ── verify + name-differs resolution ────────────────────────────────
        def _open_name_differs(outcomes: list[links.VerifyOutcome]) -> None:
            with ui.dialog() as dlg, ui.card().classes("w-[580px]"):
                ui.label("Renamed on TaxonWorks").classes("section-label")
                ui.label("Choose per entry — nothing is decided for you.") \
                    .classes("text-sm").style("color:var(--tp-base-soft)")
                for o in outcomes:
                    with ui.column().classes("w-full gap-1 mt-2") as rbox:
                        ui.label(f"'{o.name}' — TaxonWorks now calls it '{o.tw_name}'") \
                            .classes("text-sm font-medium")
                        with ui.row().classes("gap-2"):
                            for choice, label in (("use_tw", "Use TW name"),
                                                  ("keep_local", "Keep local name"),
                                                  ("unlink", "Unlink")):
                                def _resolve(_, o=o, choice=choice, rbox=rbox):
                                    # The outcome carries the observed host + TW name.
                                    if _write(lambda s: links.resolve_name_difference(
                                            s, _get(s, o.row_id), o, choice)):
                                        detail.pop(o.row_id, None)
                                        rbox.clear()
                                        with rbox:
                                            ui.label(f"'{o.name}': done.").classes("text-sm")
                                ui.button(label, on_click=_resolve) \
                                    .props("flat dense no-caps")
                with ui.row().classes("w-full justify-end mt-3"):
                    ui.button("Close", on_click=dlg.close).props("flat no-caps")
            dlg.on_value_change(lambda e: dlg.delete() if not e.value else None)
            dlg.open()

        async def _verify() -> None:
            header["verify"].props("loading")
            outcomes: list[links.VerifyOutcome] = []
            try:
                # Every network fetch first, with NO session open: an uncommitted write
                # held across an await would lock the database for the whole app.
                host, fetched = await links.fetch_for_verify(kinds)
                with session_factory() as s:
                    for kind in kinds:
                        outcomes += links.apply_verification(s, kind, fetched[kind],
                                                             host=host)
                    s.commit()
            except tw_svc.TaxonWorksUnreachable as exc:
                ui.notify(str(exc), type="negative", multi_line=True, timeout=8000)
                return
            except Exception as exc:
                ui.notify(f"Verify failed: {exc}", type="negative", multi_line=True)
                return
            finally:
                header["verify"].props(remove="loading")
            detail.clear()
            detail.update({o.row_id: o for o in outcomes})
            _refresh()
            for o in outcomes:
                if o.color_warning:
                    ui.notify(f"{o.name}: {o.color_warning}", type="warning", multi_line=True)
            ok = sum(o.state == "verified" for o in outcomes)
            ui.notify(f"{ok} of {len(outcomes)} link(s) confirmed on {host}.",
                      type="positive" if ok == len(outcomes) else "warning")
            differs = [o for o in outcomes if o.state == "name_differs"]
            if differs:
                _open_name_differs(differs)

        # ── entry and merge window ──────────────────────────────────────────
        def _form() -> dict:
            _, body = form_section(noun.capitalize(), "sell" if terms else "sync_alt")
            with body:
                name = text_field("Name *")
                if not terms:
                    return {"name": name, "show": lambda row: name.set_value(row["name"] if row else ""),
                            "values": lambda: {"name": name.value}}
                kind = ui.toggle(_KIND_LABEL, value="tag").props("no-caps").style("justify-self:start")
                boxes = _offered_for()
            _, body = form_section("Colour", "palette")
            with body, field_grid("ce-g1"):
                with ui.row().classes("items-center gap-2 w-full no-wrap"):
                    colour = text_field("Colour", placeholder="#254d0d").classes("flex-1")
                    swatch = ui.html(swatch_html(None))
                hint = ui.label("Colour from TaxonWorks while linked." if tw_on else
                                "Colour of a linked term.").classes("text-xs") \
                    .style("color:var(--tp-base-soft)")
            shown = {"linked": False}

            def live() -> None:
                try:
                    swatch.set_content(swatch_html(ann.normalize_css_color(colour.value)))
                except ValueError:
                    swatch.set_content(swatch_html(None))
            colour.on_value_change(live)

            def show(row: dict | None) -> None:
                row = row or {"allow_specimen": True}
                name.value = row.get("name", "")
                kind.value = _TERM_KIND[row["link_kind"]] if "link_kind" in row else "tag"
                for c, box in boxes.items():
                    box.value = bool(row.get(c))
                colour.value = row.get("css_color", "")
                shown["linked"] = bool(row.get("linked"))
                colour.props(**{"add" if shown["linked"] else "remove": "readonly"})
                hint.set_visibility(shown["linked"])

            return {"name": name, "show": show, "values": lambda: {
                "name": name.value, "kind": kind.value, **{c: b.value for c, b in boxes.items()},
                **({} if shown["linked"] else {"css_color": colour.value})}}

        def _save(s, row_id, values) -> None:
            if terms:
                ann.create_term(s, **values) if row_id is None else ann.update_term(s, row_id, **values)
            elif row_id is None:
                bio.create_relationship(s, values["name"])
            else:
                bio.rename_relationship(s, row_id, values["name"])

        def _sides(absorb_id: int) -> tuple:
            """Only entries of the same type; none is pre-selected."""
            with session_factory() as s:
                absorb = s.get(model, absorb_id)
                labels = {} if absorb is None else {
                    r.id: r.name for r in links.rows_of_kind(s, links.kind_of(absorb))}
            return labels, {i: n for i, n in labels.items() if i != absorb_id}, None

        def _preview(s, *, keep_id: int, absorb_id: int):
            absorb = _get(s, absorb_id)
            if absorb.tw_id is not None:
                raise ValueError(f"Unlink '{absorb.name}' first — a merge never moves a link.")
            if not terms:
                return bio.relationship_vocab.merge_preview(s, keep_id=keep_id, absorb_id=absorb_id)
            plan = ann.merge_preview(s, keep_id=keep_id, absorb_id=absorb_id)
            if plan.conflicts:
                raise ValueError("Cannot be merged, different values on: " + "; ".join(plan.conflicts[:5])
                                 + (len(plan.conflicts) > 5) * f" (+{len(plan.conflicts) - 5} more)")
            return SimpleNamespace(reference_count=plan.repoint + plan.fold)

        open_entry = build_entry_window(session_factory, noun, build=_form, save=_save,
                                        after=lambda: _refresh())
        open_merge = build_merge_window(
            session_factory, noun + "s", sides=_sides, preview=_preview, after=lambda: _refresh(),
            merge=ann.merge_terms if terms else bio.merge_relationships)

        async def _link_clicked(row: dict) -> None:
            if row["linked"]:
                ui.notify(f"Linked to TaxonWorks '{row['tw_name']}'. Unlink it first to "
                          f"link another term.", type="info")
                return
            _open_link((row["link_kind"],), int(row["id"]))

        table.on("link", lambda e: _link_clicked(e.args))
        table.on("unlink", lambda e: _unlink(e.args))
        table.on("edit", lambda e: open_entry(e.args))
        table.on("merge", lambda e: open_merge(e.args))
        table.on("delete", lambda e: _delete(e.args))
