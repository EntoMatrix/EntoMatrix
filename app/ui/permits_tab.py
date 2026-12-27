"""The tab Permits/Projects/Loans (#180, #186): the list of permits, projects and loans, and one
permit with its map, conditions, limits and specimens. The rules are in
``app/services/permits.py``; the form is ``permit_form``. A loan has its own page and form:
``loan_page``, ``loan_form``. Docs: docs/permits.md, docs/loans.md.
"""
from __future__ import annotations

import asyncio
import html
from datetime import datetime

from nicegui import ui

from app.models import FieldOccurrence, Permit
from app.services import explore, loans, permit_area, permit_report
from app.services import permits as svc
from app.services.taxa import format_scientific_name
from app.ui import area_field, dialog_keys, loan_page, save_to
from app.ui import record_summary as rs
from app.ui.confirm_dialog import confirm
from app.ui.document_box import document_links
from app.ui.form_section import boxed_button, form_section
from app.ui.loan_field import CSS as LOAN_CSS
from app.ui.loan_form import build_loan_form
from app.ui.permit_field import kind_html, status_html
from app.ui.permit_form import build_permit_form, confirm_project, kind_choice
from app.ui.record_search import add_assets, build_record_search
from app.ui.specimen_map import build_specimen_map

SCOPE = "Permits/Projects/Loans"           # its name in the unsaved-changes banner
_PAGE = 50                             # specimen rows shown at once

CSS = """<style>
.pm-wrap { display: grid; grid-template-columns: 310px minmax(0, 1fr); gap: 16px; align-items: start; }
.pm-pair { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; }
.pm-top { display: grid; grid-template-columns: 1.05fr 1fr; gap: 14px; margin: 14px 0; }
.pm-top > * { min-width: 0; }
.pm-g2 { grid-template-columns: repeat(2, minmax(0, 1fr)); }
.pm-g4 { grid-template-columns: 1.9fr 1.2fr 1fr 1.3fr; }
@media (max-width: 1000px) {
  .pm-wrap, .pm-top, .pm-pair, .pm-choice--3 { grid-template-columns: minmax(0, 1fr); }
  .pm-g4 { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
.pm-item { display: block; width: 100%; text-align: left; padding: 10px 12px; margin-top: 4px;
           border: 1px solid transparent; border-left-width: 3px; border-radius: 8px; cursor: pointer;
           color: inherit; background: none; font-size: .82rem; line-height: 1.45; }
.pm-item b { display: block; font-size: .95rem; font-weight: 600; }
.pm-item:hover { background: var(--tp-hover); }
.pm-item--on { border-color: var(--tp-base-border); border-left-color: var(--tp-secondary);
               background: var(--tp-section); }
.pm-group { margin: 16px 0 2px; } .pm-group > :last-child { margin-left: auto; font-weight: 500;
           letter-spacing: 0; color: var(--tp-base-soft); }
.pm-head { display: flex; gap: 8px; align-items: flex-start; justify-content: space-between; }
.pm-head b { min-width: 0; overflow-wrap: anywhere; }
.pm-mini { display: grid; grid-template-columns: auto minmax(40px, 1fr) auto; gap: 8px;
           align-items: center; margin-top: 4px; } .pm-mini .pm-bar { height: 6px; }
.pm-mini > :first-child { overflow: hidden; text-overflow: ellipsis; max-width: 110px; }
.pm-choice { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; width: 100%; }
.pm-choice--3 { grid-template-columns: repeat(3, minmax(0, 1fr)); }
.pm-choice button { display: flex; gap: 14px; align-items: flex-start; text-align: left;
           padding: 14px 16px; border: 1.5px solid var(--tp-base-border); border-radius: 10px;
           background: var(--tp-section); color: inherit; cursor: pointer; }
.pm-choice button:hover, .pm-choice button:focus-visible { border-color: var(--tp-secondary); }
.pm-choice .material-icons { font-size: 30px; color: var(--tp-secondary); }
.pm-choice b { display: block; font-size: 1rem; font-weight: 600; }
.pm-choice small { font-size: .86rem; line-height: 1.4; color: var(--tp-base-soft); }
.pm-choice .pm-chosen { display: none; margin-left: auto; font-size: 22px; }
.pm-choice .pm-choice--on { border-color: var(--tp-secondary);
           background: color-mix(in srgb, var(--tp-secondary) 9%, var(--tp-base-foreground)); }
.pm-choice--on .pm-chosen { display: block; }
.pm-soft { color: var(--tp-base-soft); } .pm-warn { color: var(--tp-warning); }
.pm-bad { color: var(--tp-danger); }
.pm-kv { display: grid; grid-template-columns: 90px minmax(0, 1fr); gap: 5px 10px; font-size: .9rem; }
.pm-kv > :nth-child(odd) { color: var(--tp-base-soft); }
.pm-lim { display: grid; grid-template-columns: minmax(80px, 130px) 1fr auto; gap: 2px 10px;
          align-items: center; font-size: .9rem; padding: 3px 0; }
.pm-lim small { grid-column: 2 / 4; }
.pm-bar { height: 9px; border-radius: 5px; background: var(--tp-base-muted); overflow: hidden; display: flex; }
.pm-bar i { background: var(--tp-secondary); }
.pm-bar i.m { background: repeating-linear-gradient(45deg, var(--tp-warning) 0 3px, transparent 3px 6px); }
.pm-bar--over i { background: var(--tp-danger); }
.pm-seg { border: 1px solid var(--tp-base-border); border-radius: 20px; padding: 5px 14px;
          font-size: .875rem; font-weight: 500; color: inherit; background: none; cursor: pointer; }
.pm-seg--warn { color: var(--tp-warning); border-color: var(--tp-warning); }
.pm-seg--on { background: var(--tp-secondary); color: var(--tp-on-fill); border-color: transparent; }
.pm-row { display: flex; gap: 10px; align-items: center; padding: 8px 4px;
          border-top: 1px solid var(--tp-base-border); }
.pm-row .ex-spec-row { flex: 1; min-width: 0; border: 0; cursor: pointer; }
.pm-why { display: flex; gap: 5px; align-items: center; font-size: .8rem; margin-top: 2px; }
.pm-map { position: relative; border: 1px solid var(--tp-base-border); border-radius: 8px; overflow: hidden; }
.pm-legend { display: flex; flex-wrap: wrap; gap: 2px 12px; padding: 5px 10px; font-size: .78rem; }
.pm-legend i { display: inline-block; width: 9px; height: 9px; border-radius: 50%; margin-right: 4px; }
.pm-doc { display: inline-flex; gap: 5px; align-items: center; padding: 4px 9px; max-width: 220px;
          color: var(--tp-secondary) !important; text-decoration: none; font-size: .875rem; }
.pm-doc span:last-child { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.pm-mode { display: flex; gap: 10px; align-items: flex-start; padding: 5px 6px; cursor: pointer;
           border-radius: 6px; }
.pm-mode:hover { background: var(--tp-hover); }
.pm-mode--on .pm-radio { color: var(--tp-secondary); }
.pm-taxon { display: grid; grid-template-columns: minmax(0, 1fr) 190px 32px; gap: 8px; align-items: center; }
.pm-form--project .pm-g4 { grid-template-columns: minmax(0, 1fr); }
.pm-taxon > .tw-search-wrap:has(+ .hidden),
.pm-taxon > .tw-search-wrap:has(+ .q-btn) { grid-column: 1 / 3; }
/* A quiet drop zone: the upload widget lies over it, invisible, and takes drop and click. */
.pm-drop { position: relative; border: 1.5px dashed var(--tp-base-border); border-radius: 6px;
           padding: 12px 10px; text-align: center; color: var(--tp-base-soft); font-size: .85rem; }
.pm-drop:hover { border-color: var(--tp-secondary); color: var(--tp-secondary); }
.pm-drop .q-uploader { position: absolute; inset: 0; width: 100%; max-height: none; opacity: 0; }
.pm-drop .q-uploader__header, .pm-drop .q-uploader__header-content { height: 100%; }
.pm-drop .q-uploader__list { display: none; }
.pm-drop .q-uploader__input { position: absolute; inset: 0; width: 100%; height: 100%; cursor: pointer; }
</style>"""

_SOFT, _WARN, _BAD = "pm-soft", "pm-warn", "pm-bad"
_COLOURS = {svc.COVERED: "var(--tp-secondary)", svc.CHECK: "var(--tp-warning)",
            svc.ADDED: "var(--tp-map-added)", svc.EXCLUDED: "var(--tp-map-excluded)"}
_GROUPS = {svc.COVERED: "Covered", svc.CHECK: "To check", svc.ADDED: "Added by you",
           svc.EXCLUDED: "Excluded by you"}
_SEEN = "field occurrences"                 # the group of these, only on the page


def _many(n: int, one: str = "collection object") -> str:
    return f"{n} {one}{'' if n == 1 else 's'}"


def dates_text(c: svc.Conditions) -> str:
    if c.date_from and c.date_to:
        return f"{c.date_from} to {c.date_to}"
    return f"from {c.date_from}" if c.date_from else f"until {c.date_to}" if c.date_to else ""


def limit_text(lim: svc.LimitState) -> tuple[str, str]:
    """("12 of 20 +2?", the warning below it or "")."""
    text = f"{lim.sure} of {lim.maximum}" + (f" +{lim.unsure}?" if lim.unsure else "")
    if lim.over:
        return text, f"{lim.over} over the limit"
    if lim.may_be_over:
        return text, f"Over the limit if all {lim.unsure} to check count"
    return text, "Limit reached" if lim.sure == lim.maximum else ""


def _limit_html(lim: svc.LimitState) -> str:
    text, warning = limit_text(lim)
    colour = _BAD if lim.over else _WARN if warning else ""
    return (f'<div class="pm-lim"><span>{html.escape(lim.label)}</span>'
            f'{_bar(lim)}<span class="{colour}">{text}</span>'
            + (f'<small class="{colour}">{warning}</small>' if warning else "") + "</div>")


def _item_html(v: svc.PermitView) -> str:
    c = v.conditions
    line = " · ".join(filter(None, [c.reference_number, dates_text(c)]))
    parts = [f'<span class="{_SOFT}">{_many(v.individuals(svc.COVERED, svc.ADDED))}</span>']
    if n := v.individuals(svc.CHECK):
        parts.append(f'<span class="{_WARN}">{n} to check</span>')
    if n := len(v.field_occurrences):
        parts.append(f'<span class="{_SOFT}">{_many(n, "field occurrence")}</span>')
    if any(lim.over for lim in v.limits):
        parts.append(f'<span class="{_BAD}">over the limit</span>')
    # The fullest limit; how full an expired permit was is on its page.
    lim = None if c.has_ended else max(
        v.limits, key=lambda x: (x.sure + x.unsure) / x.maximum, default=None)
    return (f'<span class="pm-head"><b>{html.escape(c.title)}</b>{status_html(c)}</span>'
            f'<span class="{_SOFT}">{html.escape(line)}</span>'
            f'{"<br>" if line else ""}{" · ".join(parts)}' + (_mini_limit(lim) if lim else ""))


def _mini_limit(lim: svc.LimitState) -> str:
    text, warning = limit_text(lim)
    colour = _BAD if lim.over else _WARN if warning else _SOFT
    return (f'<span class="pm-mini"><span class="{_SOFT}">{html.escape(lim.label)}</span>'
            f'{_bar(lim)}<span class="{colour}">{text}</span></span>')


def _bar(lim: svc.LimitState) -> str:
    sure = min(100, 100 * lim.sure / lim.maximum)
    maybe = min(100 - sure, 100 * lim.unsure / lim.maximum)
    return (f'<span class="pm-bar{" pm-bar--over" if lim.over else ""}"><i style="width:{sure:.1f}%">'
            f'</i><i class="m" style="width:{maybe:.1f}%"></i></span>')


def build_permits_tab(session_factory, refreshers: dict, *, on_open_specimen, on_open_observation,
                      on_digitize_loan) -> dict:
    """Returns {on_shown, has_content}. Nothing is computed before the tab is first shown."""
    ui.add_head_html(CSS)
    ui.add_head_html(area_field.CSS)
    ui.add_head_html(LOAN_CSS)
    add_assets()
    # What is open: a permit ("id") or a loan ("loan"), never both.
    st: dict = {"id": None, "loan": None, "group": None, "shown": _PAGE, "form": None,
                "views": [], "loans": []}

    with ui.element("div").classes("pm-wrap w-full"):
        with ui.card().classes("w-full gap-1 shadow-sm"):
            with ui.row().classes("w-full items-center no-wrap"):
                ui.label("Permits/Projects/Loans").classes("section-label")
                ui.space()
                boxed_button("New", "add", lambda: _go(None, new=True))
            list_box = ui.element("div").classes("w-full")
        main = ui.card().classes("w-full shadow-sm")

    def _view() -> svc.PermitView | None:
        return next((v for v in st["views"] if v.conditions.id == st["id"]), None)

    def _loan() -> loans.LoanView | None:
        return next((v for v in st["loans"] if v.id == st["loan"]), None)

    def refresh() -> None:
        """Compute again and draw; an open form stays as it is."""
        with session_factory() as s:
            st["views"], st["loans"] = svc.views(s), loans.views(s)
        if _view() is None and _loan() is None:
            st.update(id=None, loan=None, group=None)
            if st["views"]:
                st["id"] = st["views"][0].conditions.id
            elif st["loans"]:
                st["loan"] = st["loans"][0].id
        _draw_list()
        if st["form"] is None:
            _draw_page()

    def _draw_list() -> None:
        list_box.clear()
        with list_box:
            if not st["views"] and not st["loans"]:
                ui.label("None yet.").classes("text-sm pm-soft mt-2")
            kind = ""                   # none yet; None is an entry without a kind
            for v in st["views"]:
                pid = v.conditions.id
                on = pid == st["id"]
                if v.conditions.kind != kind:
                    kind = v.conditions.kind
                    n = sum(x.conditions.kind == kind for x in st["views"])
                    ui.html(f"{kind_html(kind, plural=True)}<span>{n}</span>") \
                        .classes("pm-kind pm-group").props("role=heading aria-level=2")
                ui.html(_item_html(v), tag="button").props(
                    f'type=button aria-current={"true" if on else "false"}') \
                    .classes("pm-item" + (" pm-item--on" if on else "")) \
                    .on("click", lambda _, i=pid: _go(i))
            if st["loans"]:
                ui.html('<span class="material-icons" aria-hidden="true">swap_horiz</span>Loans'
                        f'<span>{len(st["loans"])}</span>') \
                    .classes("pm-kind pm-group").props("role=heading aria-level=2")
            for direction, text in ((loans.OUT, "Outgoing: from you to others"),
                                    (loans.IN, "Incoming: from others to you")):
                group = [v for v in st["loans"] if v.direction == direction]
                if group:
                    ui.label(text).classes("text-xs pm-soft mt-2").props("role=heading aria-level=3")
                for v in group:
                    on = v.id == st["loan"]
                    ui.html(loan_page.item_html(v), tag="button").props(
                        f'type=button aria-current={"true" if on else "false"}') \
                        .classes("pm-item" + (" pm-item--on" if on else "")) \
                        .on("click", lambda _, i=v.id: _go(None, loan_id=i))

    async def _go(permit_id: int | None, *, loan_id: int | None = None, new: bool = False) -> None:
        """Show another permit or loan, or an empty form. Unsaved changes are not lost unasked."""
        if not new and st["form"] is None and (permit_id, loan_id) == (st["id"], st["loan"]):
            return
        if not await _may_leave():
            return
        if new:
            _open_form(None)
        else:
            st.update(id=permit_id, loan=loan_id, group=None, shown=_PAGE)
            _close_form()

    async def _may_leave() -> bool:
        form = st["form"]
        return form is None or not form["has_changes"]() or await confirm(
            title="Discard your changes?", body="The changes in this form are not saved.",
            action_label="Discard")

    # ── form ─────────────────────────────────────────────────────────────────

    def _open_form(permit_id: int | None, *, loan: bool = False, loan_id: int | None = None,
                   kind: str | None = None) -> None:
        """The form of a permit, or with ``loan`` that of a loan; ``kind`` is chosen already."""
        main.clear()

        async def _cancel() -> None:
            if await _may_leave():
                _close_form()

        def _saved(saved_id: int) -> None:
            st.update(id=None if loan else saved_id, loan=saved_id if loan else None,
                      group=None, shown=_PAGE)
            _close_form()
            _others_changed()

        async def _other_kind(kind: str | None = None) -> None:
            """A new entry becomes a loan (None), or a permit or project after all."""
            if await _may_leave():
                _open_form(None, loan=kind is None, kind=kind)

        common = dict(on_saved=_saved, on_cancel=_cancel,
                      on_deleted=lambda: (_close_form(), _others_changed()))
        with main:
            st["form"] = build_loan_form(session_factory, loan_id, on_other_kind=_other_kind,
                                         **common) if loan else \
                build_permit_form(session_factory, permit_id, on_loan=_other_kind,
                                  kind_first=kind, **common)

    def _close_form() -> None:
        st["form"] = None
        refresh()

    def _others_changed() -> None:
        for key in ("permit_opts", "loan_opts", "person_opts"):
            if key in refreshers:
                refreshers[key]()

    # ── page ─────────────────────────────────────────────────────────────────

    def _draw_page() -> None:
        main.clear()
        v, loan = _view(), _loan()
        with main:
            if loan is not None:
                loan_page.draw_loan(
                    session_factory, loan, st, on_redraw=_draw_page,
                    on_changed=lambda: (refresh(), _others_changed()),
                    on_edit=lambda: _open_form(None, loan=True, loan_id=loan.id),
                    on_open_specimen=on_open_specimen, on_digitize=on_digitize_loan)
                return
            if v is None:
                _draw_empty()
                return
            c = v.conditions
            auto = c.mode == svc.AUTO
            groups = (list(_GROUPS) if auto else [svc.ADDED]) + ([_SEEN] if v.field_occurrences else [])
            if st["group"] not in groups:
                st["group"] = groups[0]
            with session_factory() as s:
                p = s.get(Permit, c.id)
                people = ", ".join(x.person.full_name for x in p.people)
                names = {t.taxon_id: format_scientific_name(t.taxon) for t in p.taxa if t.taxon}
                docs = [(d.media.original_filename or "document", d.media.relative_path)
                        for d in p.documents]
                line = " · ".join(filter(None, [p.type, p.reference_number, p.issued_by]))
                permit_only = svc.permit_only(p.type, p.reference_number, p.issued_by,
                                              [t.maximum for t in p.taxa])
                area_name, remarks = p.area_name, p.remarks
                if area_name and p.area_source:
                    area_name += f" · {p.area_source}"
            if c.kind is None:
                ui.label("Is this a permit or a project?").classes("section-label")
                kind_choice(lambda kind: _tell_kind(c.id, kind, permit_only))
                ui.separator().classes("my-2")
            with ui.row().classes("w-full items-center gap-2 no-wrap"):
                with ui.column().classes("gap-0 min-w-0"):
                    if c.kind is not None:
                        ui.html(kind_html(c.kind)).classes("pm-kind")
                    with ui.row().classes("items-center gap-2"):
                        ui.label(c.title).classes("text-xl font-semibold")
                        ui.html(status_html(c), tag="span")
                    if line:
                        ui.label(line).classes("text-sm pm-soft")
                ui.space()
                document_links(docs)
                boxed_button("Edit", "edit", lambda: _open_form(c.id)).classes("shrink-0")
                ui.button("Export report", icon="table_view", on_click=lambda: _report_dialog(v)) \
                    .props("no-caps").classes("btn-save shrink-0")

            with ui.element("div").classes("pm-top w-full"):
                if auto:
                    _draw_map(v)
                else:
                    _, body = form_section("Add records", "playlist_add")
                    with body:
                        ui.label("Only what you add counts: while digitizing, with the Batch tools, "
                                 "in Records, or here.").classes("text-sm")
                        _search_field()
                with ui.element("div").classes("min-w-0"):
                    _, body = form_section("Conditions", "rule")
                    unset = "all" if auto else "not set"
                    with body, ui.element("div").classes("pm-kv"):
                        for label, value, empty in (
                                ("Time frame", dates_text(c), "any" if auto else unset),
                                ("People", people, "anybody" if auto else unset),
                                ("Area", area_name, "anywhere" if auto else unset),
                                ("Taxa", ", ".join(names[t] for t in c.taxa), "all"),
                                ("Except", ", ".join(names[t] for t in c.excepted), None),
                                ("Remarks", remarks, None)):
                            if value or empty:
                                ui.label(label)
                                ui.label(value or empty).classes("" if value else _SOFT) \
                                    .style("white-space:pre-line")
                    if v.limits:
                        ui.element("div").style("height:8px")
                        _, body = form_section("Limits", "speed")
                        with body:
                            ui.html("".join(map(_limit_html, v.limits)))

            with ui.row().classes("w-full items-center gap-2"):
                for g in groups:
                    n = len(v.field_occurrences) if g == _SEEN else v.individuals(g)
                    on = g == st["group"]
                    ui.html(f"{_GROUPS.get(g, 'Field occurrences')} {n}", tag="button").props(
                        f'type=button aria-pressed={"true" if on else "false"}').classes(
                        "pm-seg" + (" pm-seg--on" if on else "")
                        + (" pm-seg--warn" if g == svc.CHECK and n and not on else "")) \
                        .on("click", lambda _, k=g: (st.update(group=k, shown=_PAGE), _draw_page()))
            with ui.element("div").classes("w-full"):
                _draw_rows(v)

    async def _tell_kind(permit_id: int, kind: str, permit_only: list[str]) -> None:
        if kind == svc.PROJECT and permit_only and not await confirm_project(permit_only):
            return
        try:
            with session_factory() as s, s.begin():
                svc.set_kind(s, permit_id, kind, drop_permit_only=True)
        except ValueError as exc:
            ui.notify(str(exc), type="negative")
        refresh()
        _others_changed()

    def _draw_empty() -> None:
        with ui.column().classes("w-full items-center gap-2 py-10"):
            ui.icon("gavel", size="40px").style("color:var(--tp-base-faint)")
            ui.label("Group collection objects under a name: a collecting or export permit, or a project.")
            ui.label("Give it a time frame, people, an area and taxa, and it finds its collection objects by "
                     "itself. Or add them by hand. Loans are kept here too, in both directions.").classes("text-sm pm-soft")
            ui.button("New permit, project or loan", icon="add", on_click=lambda: _go(None, new=True)) \
                .props("no-caps").classes("btn-save mt-2")

    def _draw_map(v: svc.PermitView) -> None:
        kinds = {svc.CHECK: "check", svc.ADDED: "added", svc.EXCLUDED: "excluded"}
        here = [e for e in v.entries if e.facts.lat is not None and e.facts.lon is not None]
        points = [(e.facts.co_id, e.facts.lat, e.facts.lon, e.facts.uncertainty_m,
                   kinds.get(e.group)) for e in here]
        reasons = {e.facts.co_id: e for e in v.entries}

        def _popup(co_id: int) -> str:
            with session_factory() as s:
                row = _rows(s, [co_id]).get(co_id)
            if row is None:
                return "This collection object no longer exists."
            return rs.explore_row_html(row) + _why_html(reasons[co_id])

        with ui.element("div").classes("pm-map"):
            wkt = v.conditions.area_wkt
            build_specimen_map(points, _popup, height="290px", on_open=on_open_specimen,
                               wheel_zoom=False, key=f"permit-{v.conditions.id}",
                               area=permit_area.outline(wkt) if wkt else None)
            missing = len(v.entries) - len(here)
            ui.html("".join(f'<span><i style="background:{_COLOURS[g]}"></i>{_GROUPS[g].lower()}</span>'
                            for g in _GROUPS if v.group(g))
                    + (f'<span class="{_SOFT}">{missing} without coordinates</span>' if missing else "")) \
                .classes("pm-legend")

    def _rows(s, co_ids: list[int]) -> dict:
        return {r.co_id: r for r in explore.query_specimens(s, [{"kind": "co_ids", "key": co_ids}])} \
            if co_ids else {}

    def _why_html(e: svc.Entry) -> str:
        if not e.reasons:
            return ""
        colour = _WARN if e.group in (svc.CHECK, svc.ADDED) else _SOFT
        return "".join(f'<div class="pm-why {colour}"><span class="material-icons" '
                       f'style="font-size:15px">warning_amber</span>{html.escape(r)}</div>'
                       for r in e.reasons)

    def _draw_rows(v: svc.PermitView) -> None:
        group = st["group"]
        if group == _SEEN:
            _draw_field_occurrences(v)
            return
        entries = v.group(group)
        page = entries[:st["shown"]]
        with session_factory() as s:
            rows = _rows(s, [e.facts.co_id for e in page])
        if group == svc.ADDED and v.conditions.mode == svc.AUTO:
            with ui.element("div").classes("w-full mb-2"):
                _search_field()
        if not entries:
            empty = {svc.COVERED: "No collection object meets the conditions."
                     if v.conditions.any_condition else
                     "There is no condition yet, so nothing is found.",
                     svc.CHECK: "Nothing to check."}.get(group, "None.")
            ui.label(empty).classes("text-sm pm-soft py-3")
        for e in page:
            row = rows.get(e.facts.co_id)
            if row is None:            # deleted in this moment, in another window
                continue
            with ui.element("div").classes("pm-row"):
                ui.html(rs.explore_row_html(row) + _why_html(e)).classes("ex-spec-row") \
                    .on("click", lambda _, i=row.co_id: on_open_specimen(i))
                _actions(v, e)
        if len(entries) > len(page):
            more = len(entries) - len(page)
            ui.button(f"Show more ({more} left)", on_click=lambda: (
                st.update(shown=st["shown"] + 4 * _PAGE), _draw_page())) \
                .props("flat no-caps dense")

    def _actions(v: svc.PermitView, e: svc.Entry) -> None:
        def _button(text: str, icon: str, decision: str | None) -> None:
            boxed_button(text, icon, lambda: _decide([e.facts.co_id], decision)) \
                .classes("shrink-0")
        if e.group == svc.CHECK:
            _button("Count it", "check", svc.ADDED)
            _button("Exclude", "block", svc.EXCLUDED)
        elif e.group == svc.COVERED:
            _button("Exclude", "block", svc.EXCLUDED)
        elif v.conditions.mode == svc.MANUAL:
            _button("Remove", "close", None)
        else:
            _button("Undo", "undo", None)

    def _decide(co_ids: list[int], decision: str | None) -> None:
        try:
            with session_factory() as s, s.begin():
                svc.decide(s, st["id"], co_ids, decision)
        except ValueError as exc:
            ui.notify(str(exc), type="negative")
        refresh()
        _others_changed()

    def _search_field() -> None:
        def _add(co_ids: list[int], fo_ids: list[int]) -> None:
            v = _view()
            new = [i for i in co_ids if i not in {e.facts.co_id for e in v.group(svc.ADDED)}]
            try:
                with session_factory() as s, s.begin():
                    svc.decide(s, st["id"], new, svc.ADDED)
                    n = len(new) + svc.add_field_occurrences(s, st["id"], fo_ids)
            except ValueError as exc:
                ui.notify(str(exc), type="negative")
                return
            # Before the page is drawn anew, and this field with it.
            if n:
                ui.notify(f"{_many(n, 'collection object' if co_ids else 'field occurrence')} added.", type="positive")
            else:
                ui.notify("Already added.", type="info")
            st["group"] = svc.ADDED if co_ids else _SEEN
            refresh()
            _others_changed()
        build_record_search(session_factory, _add, observations=True)

    def _draw_field_occurrences(v: svc.PermitView) -> None:
        ui.label("Added by you. Limits and totals do not count them.").classes("text-sm pm-soft")
        ids = v.field_occurrences[:st["shown"]]
        with session_factory() as s:
            rows = {r.fo_id: r for r in explore.query_observations(s, where=[FieldOccurrence.id.in_(ids)])}

        def _remove(fo_id: int) -> None:
            with session_factory() as s, s.begin():
                svc.remove_field_occurrence(s, st["id"], fo_id)
            refresh()
        for i in ids:
            if (row := rows.get(i)) is None:
                continue
            with ui.element("div").classes("pm-row"):
                ui.html(rs.explore_row_html(row)).classes("ex-spec-row") \
                    .on("click", lambda _, i=i: on_open_observation(i))
                boxed_button("Remove", "close", lambda i=i: _remove(i)).classes("shrink-0")
        if more := len(v.field_occurrences) - len(ids):
            ui.button(f"Show more ({more} left)", on_click=lambda: (
                st.update(shown=st["shown"] + 4 * _PAGE), _draw_page())).props("flat no-caps dense")

    # ── report ───────────────────────────────────────────────────────────────

    def _report_dialog(v: svc.PermitView) -> None:
        with session_factory() as s:
            hidden = permit_report.confidential_count(s, v.conditions.id)
            holders = permit_report.confidential_people(s, v.conditions.id)
            taxa = permit_report.confidential_taxa_named(s, v.conditions.id)
        with ui.dialog() as dlg, ui.card().style("width:560px; max-width:95vw"):
            ui.label("Export report").classes("section-label")
            with ui.element("div").classes("ce-form"):
                _, body = form_section("Contents", "view_list")
                with body:
                    rows = ui.checkbox("One row per collection object", value=True).props("dense")
                    totals = ui.checkbox("Totals per species" + (", with the limits" if v.limits else ""),
                                         value=True).props("dense")
                    n = v.individuals(svc.CHECK)
                    check = ui.checkbox(f"Collection objects to check ({n}), on their own sheet", value=True) \
                        .props("dense")
                    check.set_visibility(bool(n))
                _, body = form_section("Confidential", "visibility_off")
                with body:
                    conf = ui.checkbox("Include confidential collection objects", value=False).props("dense")
                    conf.set_enabled(bool(hidden or holders or taxa))
                    ui.label().classes("text-sm").bind_text_from(conf, "value", lambda on: (
                        permit_report.confidential_text(on, hidden, people=holders, taxa=taxa)))
            with ui.row().classes("w-full items-center gap-2 mt-2"):
                ui.label("Excel (.xlsx)").classes("text-sm pm-soft")
                ui.space()
                ui.button("Cancel", on_click=dlg.close).props("flat no-caps")

                @save_to.on_page
                async def _export() -> None:
                    go.disable()
                    options = dict(specimens=rows.value, totals=totals.value, to_check=check.value,
                                   include_confidential=conf.value)
                    try:
                        path = await save_to.save_file(permit_report.file_name(v.conditions.title, datetime.now()))
                        if path is None:
                            go.enable()
                            return
                        await asyncio.to_thread(
                            lambda: save_to.write_file(path, _report(v.conditions.id, options)))
                    except (RuntimeError, ValueError, OSError) as exc:
                        ui.notify(str(exc), type="negative", timeout=0, close_button=True)
                        go.enable()
                        return
                    await save_to.written(path)
                    dlg.close()
                go = ui.button("Export", on_click=_export).props("no-caps") \
                    .classes(f"btn-save {dialog_keys.ENTER}")
        dlg.on_value_change(lambda e: dlg.delete() if not e.value else None)
        dlg.open()

    def _report(permit_id: int, options: dict) -> bytes:
        with session_factory() as s:
            return permit_report.build(s, permit_id, **options)

    return {"on_shown": refresh,
            "has_content": lambda: st["form"] is not None and st["form"]["has_changes"]()}
