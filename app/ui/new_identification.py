"""The window behind "Add updated identification": one name for many specimens at once (#189).

Opened from the Overview (the valid name is filled in) and from Explore (the specimens of the
search). What happens is said before it is done. See docs/design.md "Updated identification".
"""
from __future__ import annotations

import html
import logging
from collections import Counter
from typing import Callable

from nicegui import ui

import app.services.explore as explore
import app.services.person_defaults as pd_svc
import app.services.taxa as taxa_svc
import app.ui.record_summary as rs
from app.models import Taxon, TaxonDetermination
from app.services.identifiers import catalog_label
from app.services.new_identification import MAX_SPECIMENS, identify
from app.services.persons import USED_AS_IDENTIFIED_BY
from app.services.type_status import typed_determinations
from app.ui import dialog_keys, ready_button
from app.ui.choice_field import build_choice_field
from app.ui.date_input import append_today_pin, attach_date_validation
from app.ui.dwc_help import explain
from app.ui.form_section import field_grid, form_section, text_field
from app.ui.person_field import build_person_field
from app.ui.taxon_search import build_taxon_search
from app.vocab import IDENTIFICATION_QUALIFIER_OPTIONS

_log = logging.getLogger(__name__)
ADD = "Add updated identification"
_SOFT = "color:var(--tp-base-soft)"
_CSS = """<style>
.ni-list { border:1px solid var(--tp-base-border); border-radius:6px; background:var(--tp-base-foreground);
    width:100%; max-height:330px; overflow:auto; }
.ni-row { display:grid; grid-template-columns:34px minmax(0,1fr); align-items:center;
    padding:4px 10px 4px 4px; border-top:1px solid var(--tp-base-muted); }
.ni-row:first-child { border-top:0; }
.ni-row .q-checkbox__inner { font-size:32px; }
.ni-out .rs-row { opacity:.5; }
.ni-step { display:flex; gap:8px; align-items:flex-start; font-size:.875rem; }
</style>"""


def add_button_help(button, *more: str) -> None:
    """The text behind the "?", the same wherever the button is."""
    explain(button, ADD, "Gives all these collection objects one new identification at once. The identification they "
            "have now is not deleted: it stays as an earlier one, with who made it, when, and the type status.",
            "You choose the name and the collection objects in a window, which says what happens before it is saved. "
            "Identification labels are printed only if you ask for them.", *more)


def _specimens(n: int) -> str:
    return f"{n} collection object{'s' * (n != 1)}"


def open_new_identification(session_factory, co_ids: list[int], *, taxon_id: int | None = None,
                            on_saved: Callable[[], None]) -> None:
    """``taxon_id`` fills in the name. ``on_saved`` runs after the save."""
    co_ids = list(dict.fromkeys(co_ids))
    if not co_ids:
        ui.notify("There are no collection objects in this list.", type="warning")
        return
    if len(co_ids) > MAX_SPECIMENS:
        ui.notify(f"These are {len(co_ids)} collection objects. At most {MAX_SPECIMENS} can get an "
                  "updated identification at once, so narrow the search down first.", type="warning")
        return
    with session_factory() as s:
        found = {r.co_id: r for r in explore.query_specimens(
            s, [{"op": "and", "facets": [{"kind": "co_ids", "key": tuple(co_ids)}]}])}
        rows = [found[i] for i in co_ids if i in found]
        types = typed_determinations(s, co_ids)
        old_names = {i: taxa_svc.render_full_name_of(s.get(Taxon, i))
                     for i in {r.taxon_id for r in rows} if i}
        t = s.get(Taxon, taxon_id) if taxon_id else None
        label = taxa_svc.format_scientific_name(t) if t else ""
    chosen = {r.co_id: True for r in rows}
    names: dict[int, str] = {}
    last: list = [None]

    def default_person() -> str | None:
        with session_factory() as s:
            return pd_svc.get_defaults(s)[0]

    def name_of(tid: int) -> str:
        if tid not in names:
            with session_factory() as s:
                names[tid] = taxa_svc.render_full_name_of(s.get(Taxon, tid))
        return names[tid]

    ui.add_head_html(_CSS)
    with ui.dialog() as dialog, ui.card() \
            .classes("gap-2 ni-window").style("width:860px; max-width:95vw"):      # Quasar caps at 560px
        title = ui.label().classes("section-label")
        with ui.element("div").classes("ce-form"):
            _, body = form_section("Name", "account_tree")
            with body, field_grid("ce-name"):
                with ui.element("div"):
                    taxon = build_taxon_search(session_factory, initial_taxon_id=taxon_id if t else None,
                                               initial_label=label, autofocus=True)
                qualifier = build_choice_field(IDENTIFICATION_QUALIFIER_OPTIONS, "qualifier")
            _, body = form_section("Identified by", "person")
            with body, field_grid("ce-g32"):
                person = build_person_field(session_factory, "identifiedBy", used_in=USED_AS_IDENTIFIED_BY,
                                            default_fn=default_person)
                date = text_field("dateIdentified", placeholder="YYYY-MM-DD")
                append_today_pin(date)
                attach_date_validation(date, no_future=True)
            header, body = form_section("Collection objects", "list")
            with header:
                count = ui.label().classes("text-sm").style(_SOFT)
            with body, ui.element("div").classes("ni-list"):
                for r in rows:
                    with ui.element("div").classes("ni-row") as line:
                        def choose(e, i=r.co_id, box=line) -> None:
                            chosen[i] = bool(e.value)
                            box.classes(**{"remove" if e.value else "add": "ni-out"})
                            paint()
                        ui.checkbox(value=True, on_change=choose).props(
                            f'dense aria-label="{html.escape(catalog_label(r.catalog))}"')
                        ui.html(rs.explore_row_html(r)).classes("min-w-0")
            _, body = form_section("What happens", "checklist")
            section = body.parent_slot.parent
            with body:
                steps = ui.column().classes("gap-1 w-full")
        with ui.row().classes("w-full items-center gap-2 mt-1 no-wrap"):
            labels = ui.checkbox("").props("dense")
            ui.space()
            note = ready_button.ready_note(lambda: None)
            ui.button("Cancel", on_click=dialog.close).props("flat no-caps")
            go = ui.button("", icon="check", on_click=lambda: save()) \
                .props("no-caps unelevated").classes("btn-save shrink-0 " + dialog_keys.ENTER)
        outlines = ready_button.field_outlines(".ni-window")

    def picked() -> list:
        return [r for r in rows if chosen[r.co_id]]

    def blockers() -> list[dict]:
        out = []
        if not taxon["taxon_id"]:
            out.append({"what": "name", "text": "Name is missing"})
        elif taxon["taxon_id"] == -1:
            out.append({"what": "name", "text": "The name is still being added"})
        if not picked():
            out.append({"what": "specimens", "text": "No collection object is chosen"})
        if person["unpicked"]():
            out.append({"what": "identifiedBy", "text": f"“{person['unpicked']()}” is typed but not chosen"})
        return out

    def happens() -> list[tuple[str, str]]:
        tid, some = taxon["taxon_id"], picked()
        if not some or not tid or tid == -1:
            return []
        out = [("add", f"{_specimens(len(some))} get{'s' * (len(some) == 1)} the identification {name_of(tid)}")]
        same = sum(r.taxon_id == tid for r in some)
        if same:
            out.append(("info", f"{_specimens(same)} {'has' if same == 1 else 'have'} this name already "
                        "and get" + ("s" if same == 1 else "") + " it again, as a new identification"))
        old = Counter(r.taxon_id for r in some if r.taxon_id)
        if len(old) == 1:
            out.append(("history", f"{old_names[next(iter(old))]} stays as an earlier identification"))
        elif old:
            out.append(("history", f"Their {len(old)} names so far stay as earlier identifications"))
        if any(r.sex for r in some):
            out.append(("content_copy", "The sex is taken over from the earlier identification"))
        typed = [r.co_id for r in some if r.co_id in types]
        if typed:
            what = ", ".join(sorted({d.type_status.lower() for i in typed for d in types[i]}))
            out.append(("workspace_premium", f"{_specimens(len(typed))} {'is a type' if len(typed) == 1 else 'are types'} "
                        f"({html.escape(what)}): the type status stays with the name it belongs to"))
        return out

    def paint() -> None:
        some, missing = picked(), blockers()
        empty = [w for w, v in (("identifiedBy", person["get_value"]()), ("dateIdentified", date.value)) if not v]
        now = (len(some), [b["text"] for b in missing], empty, happens())
        if now == last[0]:
            return
        last[0] = now
        n = len(some)
        title.set_text(f"Updated identification for {_specimens(n)}")
        count.set_text(f"{n} of {len(rows)} chosen")
        labels.set_text(f"Queue {n} identification label{'s' * (n != 1)}")
        go.set_text(f"Identify {_specimens(n)}")
        note(go, *ready_button.summary(missing, empty, in_view=True), False)
        outlines(["Enter genus or species name"] if not taxon["taxon_id"] else [], empty)
        section.set_visibility(bool(now[3]))
        steps.clear()
        with steps:
            for icon, text in now[3]:
                with ui.element("div").classes("ni-step"):
                    ui.icon(icon, size="18px").style("color:var(--tp-secondary); margin-top:1px")
                    ui.html(text)

    def save() -> None:
        missing = blockers()
        if missing:
            ui.notify("Not saved: " + "; ".join(b["text"] for b in missing) + ".", type="warning")
            return
        ids = [r.co_id for r in picked()]
        go.disable()                # a second click would identify them twice
        try:
            with session_factory() as s, s.begin():
                n = identify(s, ids, taxon_id=taxon["taxon_id"], identified_by_id=person["commit"](s),
                             date_identified=date.value or None, qualifier=qualifier["get_value"](),
                             queue_labels=bool(labels.value))
        except Exception as exc:
            _log.warning("Updated identification not saved", exc_info=True)
            go.enable()
            ui.notify(f"Not saved: {exc}", type="negative", multi_line=True)
            return
        queued = " Labels are in the print queue." if labels.value else ""
        ui.notify(f"{_specimens(n)} identified.{queued}", type="positive")
        dialog.close()
        on_saved()

    with dialog:
        ui.timer(0.4, paint)        # the fields' own values, as everywhere (CLAUDE.md §6)
    paint()
    dialog.on_value_change(lambda e: dialog.delete() if not e.value else None)
    dialog.open()
