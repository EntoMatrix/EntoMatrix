"""Overview: the page the app opens on, with the figures of the collection and the taxonomic
health checks (#185).

One tile per check with "OK" or the number of open points; the list below shows the tile that
was clicked. It shows what is stored and asks TaxonWorks only on the button, so it works offline.
Last the version of the app (version_card.py).
See docs/design.md "Overview".
"""
from __future__ import annotations

import asyncio
import gc
import html
import re
from datetime import datetime
from typing import Callable

from nicegui import ui

import app.services.explore as explore
import app.services.media as media_svc
import app.services.taxa as taxa_svc
import app.services.taxonworks as tw
import app.services.tw_sync as tw_sync
import app.services.tw_taxonomy_compare as compare
import app.services.taxonomy_health as health
import app.ui.record_summary as rs
from app.services.deleting import Orphans, orphans
from app.services.collection_figures import Figures, collection_figures, percent
from app.models import CollectionObject, Taxon, TaxonDetermination
from app.ui import dialog_keys
from app.ui.confirm_dialog import confirm
from app.ui.dwc_help import explain, mark
from app.ui.new_identification import ADD, add_button_help, open_new_identification
from app.ui.form_section import boxed_button, form_section
from app.ui.refresh_all import build_refresh_all
from app.ui.taxon_editor import _word, open_taxon_window
from app.ui.version_card import build_version_card

REMIND_AFTER_DAYS = 30
_SHOWN = 25             # groups or rows at once; the tile gives the whole number
KEEP = "Keep old identification"
KEEP_HELP = ("Changes nothing on the collection objects or their labels: they stay identified under the name they were "
             "given. They are no longer counted here and move to a closed line below the list, where you can "
             "take it back. They are listed again if their name or its valid name changes.")
_SOFT = "color:var(--tp-base-soft)"
_LATER = "tp-taxonomy-reminder"

CSS = """<style>
.ov-figs { display:grid; grid-template-columns:.7fr .7fr 1.3fr 2.1fr; gap:12px 0; width:100%; }
@media (max-width:900px) { .ov-figs { grid-template-columns:1fr 1fr; } }
.ov-fig { padding:2px 14px; border-left:1px solid var(--tp-base-border); min-width:0; }
.ov-fig:first-child { border-left:0; }
.ov-fig small { font-size:.8rem; font-weight:400; color:var(--tp-base-soft); margin-right:10px; }
.ov-bar { height:4px; border-radius:4px; background:var(--tp-base-muted); margin:6px 0; overflow:hidden; }
.ov-bar i { display:block; height:100%; background:var(--tp-secondary); }
.ov-show { font:inherit; font-size:.8rem; color:var(--tp-secondary); background:none; border:0; padding:0; cursor:pointer; }
.ov-show:hover { text-decoration:underline; }
.hc-tiles { display:grid; grid-template-columns:repeat(auto-fit, minmax(190px, 1fr)); gap:10px; width:100%; }
.hc-tile { border:1px solid var(--tp-base-border); border-radius:8px; padding:12px 14px; min-width:0;
    background:var(--tp-section); cursor:pointer; text-align:left; font:inherit; color:inherit; }
.hc-tile:hover, .hc-tile:focus-visible { border-color:var(--tp-secondary); outline:none; }
.hc-tile.on { border-color:var(--tp-secondary); box-shadow:0 0 0 1px var(--tp-secondary); }
.hc-n { font-size:1.7rem; line-height:1.2; font-weight:600; }
.hc-t { font-size:.875rem; font-weight:600; } .hc-d { font-size:.8rem; color:var(--tp-base-soft); }
.hc-ok { color:var(--tp-success); }
.hc-todo { color:var(--tp-warning); } .hc-none { color:var(--tp-base-soft); }
.hc-item { display:grid; grid-template-columns:minmax(0,1fr) auto; gap:4px 16px; align-items:center;
    width:100%; border-top:1px solid var(--tp-base-muted); padding:10px 0; }
.hc-rows { grid-column:1/-1; }
.hc-rows .ex-spec-row { cursor:pointer; border-radius:4px; padding:2px 4px; }
.hc-rows .ex-spec-row:hover { background:var(--tp-hover); }
.ov-file { display:flex; align-items:center; gap:12px; min-width:0; text-decoration:none; }
.ov-list { gap:0; } .ov-list > .hc-item:first-child { border-top:0; padding-top:0; }
.ov-list > .hc-item:last-child { padding-bottom:0; }
.ov-file:hover .truncate { text-decoration:underline; }
.ov-thumb { position:relative; flex:none; width:84px; height:62px; border-radius:5px; overflow:hidden; display:flex;
    align-items:center; justify-content:center; background:var(--tp-base-muted); color:var(--tp-base-soft); }
.ov-thumb img { position:absolute; inset:0; z-index:1; width:100%; height:100%; object-fit:cover; }
.hc-pair { display:grid; grid-template-columns:auto minmax(0,1fr); gap:2px 14px; align-items:baseline; }
.hc-l { font-size:.8rem; color:var(--tp-base-soft); } .hc-l.v { color:var(--tp-secondary); font-weight:700; }
.hc-rel { font-size:.85rem; color:var(--tp-base-soft); }
.hc-step { display:flex; gap:8px; align-items:flex-start; font-size:.875rem; }
.hc-warn { display:flex; gap:8px; align-items:flex-start; border:1px solid var(--tp-warning);
    color:var(--tp-warning); border-radius:8px; padding:8px 12px; font-size:.875rem; }
</style>"""

_ISSUES = {"PARENT_NAME_USAGE_ID_INVALID": "its parent does not exist",
           "ACCEPTED_NAME_USAGE_ID_INVALID": "its valid name does not exist",
           "CHAINED_SYNONYM": "its valid name is itself a synonym"}


# ── data ──────────────────────────────────────────────────────────────────────

def days_ago(stamp: str, now: datetime | None = None) -> int:
    return ((now or datetime.now()).date() - datetime.fromisoformat(stamp).date()).days


def when_text(days: int) -> str:
    return "today" if days <= 0 else "yesterday" if days == 1 else f"{days} days ago"


def last_here(session):
    """The last comparison, if it was with the server set up now."""
    last = compare.last_compared(session)
    return last if last and last.host == tw.configured_host() else None


# ── small parts ───────────────────────────────────────────────────────────────

def _brief_html(brief: dict) -> str:
    return taxa_svc.render_full_name(brief["name"], authorship=brief["authorship"], taxon_rank=brief["rank"])


def _source_html(text: str) -> str:
    """A reference as TaxonWorks writes it; of its markup only italics is let through."""
    return re.sub(r"&lt;(/?)(?:i|em)&gt;", r"<\1i>", html.escape(html.unescape(text)))


def _pair(rows: list[tuple[str, str, bool]]) -> str:
    return '<div class="hc-pair">' + "".join(
        f'<span class="hc-l{" v" if strong else ""}">{html.escape(label)}</span><span>{value}</span>'
        for label, value, strong in rows) + "</div>"


def _words(code: str) -> tuple[str, str]:
    """(label of the name in use, label of the other one)"""
    good = _word(code)
    return good, "invalid" if good == "valid" else "synonym"


def _step(icon: str, text: str) -> None:
    with ui.element("div").classes("hc-step"):
        ui.icon(icon, size="18px").style("color:var(--tp-secondary); margin-top:1px")
        ui.html(text)


# ── the tab ───────────────────────────────────────────────────────────────────

def _n(n: int, one: str) -> str:
    return f"{n} {one}{'s' * (n != 1)}"


def build_overview_tab(session_factory, refreshers: dict, *, on_open_specimen: Callable[[int], None],
                       on_open_explore: Callable[[list, str], None], on_open_event: Callable[[int], None],
                       is_visible: Callable[[], bool] = lambda: True,
                       show: Callable[[], None] = lambda: None) -> dict:
    """Returns ``{"on_shown", "remind", "check_version"}``. ``show()`` brings this tab to the front."""
    ui.add_head_html(CSS)
    use_tw = tw.is_configured()
    state: dict = {"tile": None, "busy": False, "stale": True}
    refresh_all = build_refresh_all(refreshers)

    with ui.card().classes("w-full shadow-sm gap-3"):
        with ui.row().classes("items-center gap-3"):
            ui.icon("insights", size="22px").style("color:var(--tp-secondary)")
            ui.label("Collection").classes("section-label")
        figures = ui.element("div").classes("ov-figs")

    with ui.card().classes("w-full shadow-sm gap-3"):
        with ui.row().classes("items-center w-full gap-3"):
            ui.icon("health_and_safety", size="22px").style("color:var(--tp-secondary)")
            ui.label("Taxonomic health checks").classes("section-label")
            ui.space()
            when = ui.label().classes("text-sm").style(_SOFT)
            if use_tw:
                button = ui.button("Compare with TaxonWorks", icon="cloud_sync",
                                   on_click=lambda: run_compare()) \
                    .props("no-caps unelevated").classes("btn-save")
        tiles = ui.element("div").classes("hc-tiles")
        listing = ui.column().classes("w-full gap-0")

    with ui.card().classes("w-full shadow-sm gap-3").props("data-card=orphans") as orphan_card:
        with ui.row().classes("items-center gap-3"):
            ui.icon("link_off", size="22px").style("color:var(--tp-secondary)")
            ui.label("Orphaned records").classes("section-label")
        orphan_list = ui.element("div").classes("ce-form")

    version = build_version_card()

    def load() -> dict:
        with session_factory() as s:
            last = last_here(s) if use_tw else None
            found = compare.open_findings(s) if last else []
            data = {
                "figures": collection_figures(s),
                "orphans": orphans(s), "media": media_svc.unused(s),
                "invalid": health.specimens_under_invalid_names(s),
                "as_identified": health.specimens_under_invalid_names(s, kept=True),
                "issues": taxa_svc.verify_taxon_consistency(s),
                "last": (last.compared_at, last.name_count) if last else None,
                "synonymy": [f for f in found if f.kind == "synonymy"],
                "classification": [f for f in found if f.kind == "classification"],
                "unknown": [f for f in found if f.kind == "unknown"],
                "kept": compare.open_findings(s, kept=True) if last else []}
        return data

    def figure(number: str, title: str, *, below: str = "", bar: tuple[int, int] | None = None,
               show: list[tuple] = (), rest: str = "") -> None:
        """``show``: (text, specimen ids, name of the filter, view of Explore), one link each when there
        are any. ``rest``: what is missing too, but cannot be listed."""
        with ui.element("div").classes("ov-fig"):
            ui.html(number).classes("hc-n")
            ui.html(title).classes("hc-t")
            if bar and bar[1]:
                ui.html(f'<div class="ov-bar"><i style="width:{100 * bar[0] / bar[1]:.1f}%"></i></div>')
                with ui.row().classes("items-baseline gap-x-2 gap-y-0"):
                    ui.label(below).classes("hc-d")
                    for text, co_ids, label, view in show:
                        if co_ids:
                            with ui.element("button").classes("ov-show").props("type=button") \
                                    .on("click", lambda _e, c=co_ids, n=label, v=view: open_in_explore(c, n, v)):
                                ui.label(text)
                    if rest:
                        ui.label(rest).classes("hc-d")

    def render_figures(f: Figures) -> None:
        specimens, events = mark("MaterialEntity", "collection objects"), mark("Event", "collecting events")
        named, placed = f.specimens - len(f.not_to_species), \
            f.specimens - len(f.no_coordinates) - len(f.no_event)
        empty = f.events - f.events_with_coordinates - f.events_to_place
        figures.clear()
        with figures:
            figure(str(f.specimens), mark("MaterialEntity", "Collection objects"))
            figure(str(f.species), "Species")
            figure(percent(named, f.specimens), "Identified to species", bar=(named, f.specimens),
                   below=f"{named} of {f.specimens} collection objects", show=[
                       (f"show {len(f.not_to_species)}", f.not_to_species, "Not identified to species", "specimens")])
            figure(f"{percent(placed, f.specimens)} <small>{specimens}</small>"
                   f"{percent(f.events_with_coordinates, f.events)} <small>{events}</small>",
                   "With coordinates", bar=(placed, f.specimens),
                   below=f"{placed} of {f.specimens} collection objects, "
                         f"{f.events_with_coordinates} of {f.events} collecting events",
                   show=[
                       # The coordinates are entered once per event, so the events are what is to do.
                       (f"show {_n(f.events_to_place, 'event')}", f.no_coordinates, "Without coordinates", "events"),
                       (f"show {_n(len(f.no_event), 'collection object')} without an event", f.no_event,
                        "Without a collecting event", "specimens")],
                   rest=f"{_n(empty, 'event')} without collection objects" if empty else "")

    def render_orphans(found: Orphans, media: list[tuple[str, str, int]]) -> None:
        """Only there if there are any. A collection object without an event is refused by the database (0091)."""
        orphan_card.set_visibility(bool(found.events or found.objects or media))
        orphan_list.clear()
        with orphan_list:
            for rows, title, icon, text, go in (
                    (found.objects, "Collection objects without a collecting event", "bug_report",
                     "Something is wrong here: the app does not let this happen.", on_open_specimen),
                    (found.events, "Collecting events without records", "place",
                     "No collection object and no field occurrence belongs to them. Open one to add records or to delete it.",
                     on_open_event)):
                if not rows:
                    continue
                with orphan_section(title, icon, text, len(rows)):
                    for i, says in rows[:_SHOWN]:
                        with ui.element("div").classes("hc-item"):
                            ui.label(says).classes("text-sm")
                            boxed_button("Open", "open_in_new", lambda _e, i=i, go=go: go(i))
                    more(len(rows))
            if media:
                with orphan_section("Pictures and files without records", "image",
                                    "No record, permit or loan uses them. A click on one opens it.", len(media)):
                    for path, name, size in media[:_SHOWN]:
                        with ui.element("div").classes("hc-item"):
                            with ui.link(target=f"/media/{path}", new_tab=True).classes("ov-file"):
                                file_thumb(path)
                                ui.label(name).classes("text-sm truncate min-w-0")
                                ui.label(f"{size / 1e6:.1f} MB").classes("text-xs shrink-0").style(_SOFT)
                            boxed_button("Delete", "delete", lambda _e, p=path, n=name: delete_media(p, n))
                    more(len(media))

    def orphan_section(title: str, icon: str, text: str, n: int):
        header, body = form_section(title, icon, help=text)
        with header:
            ui.label(str(n)).classes("text-sm font-medium").style("color:var(--tp-warning)")
        return body.classes("ov-list")

    def file_thumb(path: str) -> None:
        """The picture, or an icon: also for a picture the browser cannot show (TIFF, HEIC)."""
        with ui.element("span").classes("ov-thumb"):
            if media_svc.is_picture(path):
                ui.element("img").props(f'src="/media/{path}" loading=lazy alt="" onerror="this.remove()"')
            ui.icon("image" if media_svc.is_picture(path) else "description", size="24px")

    async def delete_media(path: str, name: str) -> None:
        if not await confirm(title="Delete this file?", action_label="Delete",
                             body=f"{name} is deleted from the data folder. This cannot be undone."):
            return
        try:
            left = media_svc.delete_unused(session_factory, path)
            for wait in (0.1, 0.3, 0.8):
                if not left:
                    break
                # Windows deletes no open file, and a thumbnail the browser stopped loading keeps it open until its
                # response is collected. Each try asks again whether something uses the file by now.
                gc.collect()
                await asyncio.sleep(wait)
                left = media_svc.delete_unused_files(session_factory, left)
        except ValueError as exc:
            ui.notify(str(exc), type="warning")
        else:
            ui.notify("The file could not be deleted, perhaps another program has it open." if left else "File deleted.",
                      type="warning" if left else "positive")
        with orphan_card:
            render()

    def render() -> None:
        state["stale"] = False
        d = state["data"] = load()
        render_figures(d["figures"])
        render_orphans(d["orphans"], d["media"])
        if use_tw:
            if d["last"]:
                stamp, count = d["last"]
                when.set_text(f"last compared {when_text(days_ago(stamp))}")
                when.tooltip(f"{stamp[:16].replace('T', ' ')}: {count - len(d['unknown'])} of {count} "
                             "names are in TaxonWorks")
            else:
                when.set_text("not compared yet")
        n_spec = sum(len(ids) for _, ids in d["invalid"])
        checks = [("invalid", "Identifications", n_spec,
                   f"specimen{'s' * (n_spec != 1)} under an invalid name", "old identifications kept" if d["as_identified"] and not n_spec else "all under valid names")]
        if use_tw:
            checks += [("synonymy", "Synonymy", len(d["synonymy"]), "different in TaxonWorks", "as in TaxonWorks"),
                       ("classification", "Classification", len(d["classification"]),
                        "other parent in TaxonWorks", "as in TaxonWorks")]
        checks.append(("issues", "Consistency", len(d["issues"]),
                       "broken links between names", "no broken links between names"))
        unasked = {"synonymy", "classification"} if not d["last"] else set()
        if state["tile"] is None:
            state["tile"] = next((k for k, _, n, *_ in checks if n and k not in unasked), None)
        tiles.clear()
        with tiles:
            for key, title, n, todo, fine in checks:
                kind = "none" if key in unasked else "todo" if n else "ok"
                with ui.element("button").classes(
                        "hc-tile" + (" on" if state["tile"] == key else "")) \
                        .props(f'type=button data-check="{key}"') \
                        .on("click", lambda _e, k=key: choose(k)):
                    with ui.row().classes("items-center gap-2 no-wrap"):
                        ui.icon({"none": "remove_circle_outline", "todo": "error_outline",
                                 "ok": "check_circle"}[kind], size="26px").classes(f"hc-{kind}")
                        ui.label({"none": "–", "todo": str(n), "ok": "OK"}[kind]).classes(f"hc-n hc-{kind}")
                    ui.label(title).classes("hc-t")
                    ui.label({"none": "not compared yet", "todo": todo, "ok": fine}[kind]).classes("hc-d")
        listing.clear()
        with listing:
            {"invalid": list_invalid, "issues": list_issues, "synonymy": list_findings,
             "classification": list_findings}.get(state["tile"], lambda: None)()

    def choose(key: str) -> None:
        state["tile"] = None if state["tile"] == key else key
        if state["tile"] is None:
            state["tile"] = ""      # closed by the user: do not open another one
        render()

    def more(n: int) -> None:
        if n > _SHOWN:
            ui.label(f"and {n - _SHOWN} more").classes("text-sm pt-2").style(_SOFT)

    # ── lists ─────────────────────────────────────────────────────────────────

    def list_invalid() -> None:
        groups, kept = state["data"]["invalid"], state["data"]["as_identified"]
        invalid_groups(groups)
        if kept:
            n = sum(len(ids) for _, ids in kept)
            with ui.expansion(f"{n} old identification{'s' * (n != 1)} kept").props("dense").classes("w-full text-sm"):
                invalid_groups(kept, kept=True)

    def set_kept(taxon_id: int, co_ids: list[int], keep: bool) -> None:
        with session_factory() as s, s.begin():
            if keep:
                health.keep_as_identified(s, taxon_id, co_ids)
            else:
                health.list_again(s, co_ids)
        render()

    def new_identification(valid_id: int, co_ids: list[int]) -> None:
        def saved() -> None:
            render()
            refresh_all()
        open_new_identification(session_factory, co_ids, taxon_id=valid_id, on_saved=saved)

    def invalid_groups(groups: list, *, kept: bool = False) -> None:
        with session_factory() as s:
            shown = groups[:_SHOWN]
            ids = tuple(i for _, co_ids in shown for i in co_ids)
            rows = {r.co_id: r for r in explore.query_specimens(
                s, [{"op": "and", "facets": [{"kind": "co_ids", "key": ids}]}])} if ids else {}
            for tid, co_ids in shown:
                t = s.get(Taxon, tid)
                valid = s.get(Taxon, t.accepted_name_usage_id)
                good, bad = _words(t.nomenclatural_code)
                with ui.element("div").classes("hc-item"):
                    ui.html(_pair([(bad, taxa_svc.render_full_name_of(t), False),
                                   (good, taxa_svc.render_full_name_of(valid), True)]))
                    with ui.row().classes("items-center gap-2 justify-end"):
                        if len(co_ids) > _SHOWN:        # otherwise all of them are listed right here
                            explore_button(co_ids, t.scientific_name)
                        if not kept:
                            add_button_help(boxed_button(
                                ADD, "playlist_add_check",
                                lambda _e, v=valid.id, c=co_ids: new_identification(v, c)),
                                f"The {good} name is filled in already.")
                        title, icon, text = (
                            "List again", "undo", "Lists these collection objects above again, to look at them later.") \
                            if kept else (KEEP, "done", KEEP_HELP)
                        explain(boxed_button(title, icon,
                                             lambda _e, i=tid, c=co_ids: set_kept(i, c, not kept)), title, text)
                    with ui.column().classes("hc-rows gap-0"):
                        for co in co_ids[:_SHOWN]:
                            if co in rows:
                                ui.html(rs.explore_row_html(rows[co])).classes("ex-spec-row w-full") \
                                    .on("click", lambda _e, i=co: on_open_specimen(i))
                        more(len(co_ids))
        more(len(groups))

    def explore_button(co_ids: list[int], label: str) -> None:
        n = len(co_ids)
        boxed_button(f"Show {n} collection object{'s' * (n != 1)}", "travel_explore",
                     lambda: open_in_explore(co_ids, label))

    def open_in_explore(co_ids: list[int], label: str, view: str = "specimens") -> None:
        on_open_explore([{"op": "and", "facets": [
            {"kind": "co_ids", "key": tuple(co_ids), "tag": "Overview", "label": label}]}], view)

    def list_issues() -> None:
        issues = state["data"]["issues"]
        with session_factory() as s:
            for it in issues[:_SHOWN]:
                t = s.get(Taxon, it["taxon_id"])
                with ui.element("div").classes("hc-item"):
                    ui.html(taxa_svc.render_full_name_of(t) + f' <span class="hc-rel">'
                            f'{html.escape(_ISSUES.get(it["issue"], it["detail"]))}</span>')
                    boxed_button("Edit", "edit", lambda _e, i=t.id: open_taxon_window(
                        session_factory, taxon_id=i, on_saved=lambda _i: refresh_all()))
        more(len(issues))

    def finding_html(s, f) -> str:
        t = s.get(Taxon, f.taxon_id)
        ours = taxa_svc.render_full_name_of(t)
        if f.kind == "classification":
            parent = s.get(Taxon, t.parent_name_usage_id)
            return ours + _pair([(f"{parent.taxon_rank} here", taxa_svc.render_full_name_of(parent), False),
                                 ("TaxonWorks", _brief_html(f.payload["parent"]), True)])
        good, bad = _words(t.nomenclatural_code)
        if f.payload["valid"] is None:
            old = s.get(Taxon, t.accepted_name_usage_id)
            return _pair([(f"{good} again", ours, True),
                          ("here", "synonym of " + taxa_svc.render_full_name_of(old), False)])
        rel = f' <span class="hc-rel">{html.escape(f.payload["relation"])}</span>'
        return _pair([(bad, ours + rel, False), (good, _brief_html(f.payload["valid"]), True)])

    def list_findings() -> None:
        d = state["data"]
        found = d[state["tile"]]
        kept = [f for f in d["kept"] if f.kind == state["tile"]]
        with session_factory() as s:
            for f in found[:_SHOWN]:
                finding_item(s, f)
            more(len(found))
            if kept:
                with ui.expansion(f"{len(kept)} kept as you have it").props("dense").classes("w-full text-sm"):
                    for f in kept:
                        finding_item(s, f)
            unknown = d["unknown"] if state["tile"] == "synonymy" else []
            for sig, text in (("missing", "not in TaxonWorks, so not compared"),
                              ("ambiguous", "several times in TaxonWorks, so not compared"),
                              ("no_valid_name", "invalid in TaxonWorks, without a valid name")):
                rows = [f for f in unknown if f.signature == sig]
                if rows:
                    with ui.expansion(f"{len(rows)} name{'s' * (len(rows) != 1)} {text}") \
                            .props("dense").classes("w-full text-sm"):
                        ui.html(", ".join(taxa_svc.render_full_name_of(s.get(Taxon, f.taxon_id))
                                          for f in rows))

    def finding_item(s, f) -> None:
        with ui.element("div").classes("hc-item"):
            ui.html(finding_html(s, f))
            boxed_button("Review", "rate_review", lambda _e, x=f: review(x))

    # ── one finding ───────────────────────────────────────────────────────────

    def review(f) -> None:
        with session_factory() as s:
            t = s.get(Taxon, f.taxon_id)
            if t is None:
                render()
                return
            ours, code = taxa_svc.render_full_name_of(t), t.nomenclatural_code
            short = taxa_svc.render_full_name(t.scientific_name, taxon_rank=t.taxon_rank)
            good, bad = _words(code)
            co_ids = [i for (i,) in s.query(CollectionObject.id).join(TaxonDetermination).filter(
                TaxonDetermination.taxon_id == t.id, TaxonDetermination.is_current == 1)]
            brief = f.payload.get("valid") or f.payload.get("parent")
            fetch_first = False
            steps: list[tuple[str, str]] = []
            sources = f.payload.get("sources", [])
            warning = ""
            if brief:
                new = taxa_svc.render_full_name(brief["name"], taxon_rank=brief["rank"])
                try:
                    known = compare.local_name_for(s, brief)
                except ValueError as exc:
                    ui.notify(str(exc), type="warning", multi_line=True)
                    return
                fetch_first = known is None
            n = len(co_ids)
            keep = ("lock_outline", f"{n} collection object{'s' * (n != 1)} keep{'s' * (n == 1)} the name on "
                    f"{'its' if n == 1 else 'their'} identification and labels")
            if f.kind == "classification":
                title = action = "Update classification"
                old = s.get(Taxon, t.parent_name_usage_id)
                pair = _pair([("here", taxa_svc.render_full_name_of(old), False),
                              ("TaxonWorks", _brief_html(brief), True)])
                if fetch_first:
                    steps.append(("add", f"{new} is added to your taxonomy"))
                steps.append(("account_tree", f"The parent of {short} changes from {old.taxon_rank} "
                              f"{taxa_svc.render_full_name(old.scientific_name, taxon_rank=old.taxon_rank)} "
                              f"to {brief['rank']} {new}"))
            elif brief is None:
                title, action = f"Make {good} again", f"Make {good}"
                old = s.get(Taxon, t.accepted_name_usage_id)
                old_short = taxa_svc.render_full_name(old.scientific_name, taxon_rank=old.taxon_rank)
                pair = _pair([(good, ours, True),
                              ("here", "synonym of " + taxa_svc.render_full_name_of(old), False)])
                steps.append(("link_off", f"{short} is no longer a synonym of {old_short}"))
                warning = f"Collection objects identified as {old_short} may belong to {short}. Look at them again."
                co_ids = [i for (i,) in s.query(CollectionObject.id).join(TaxonDetermination).filter(
                    TaxonDetermination.taxon_id == old.id, TaxonDetermination.is_current == 1)]
            else:
                title = action = "Add synonymy"
                pair = _pair([(bad, ours, False), ("", '<span class="hc-rel">'
                              + html.escape(f.payload["relation"]) + "</span>", False),
                              (good, _brief_html(brief), True)])
                if fetch_first:
                    steps.append(("add", f"{new} is added to your taxonomy, as {good}"))
                elif known.accepted_name_usage_id is not None:
                    steps.append(("check", f"{new} becomes {good}"))
                steps.append(("link", f"{short} becomes {'invalid, as its' if bad == 'invalid' else 'its'} synonym"))
                if not f.payload.get("same_name"):
                    warning = ("Check first that both names mean the same taxon (the same taxon "
                               "concept), in the source and on your collection objects.")
            if n:
                steps.append(keep)
            below = compare.valid_names_below(s, t.id) if f.kind == "synonymy" and brief else []
            if below:
                names = ", ".join(taxa_svc.render_full_name(x.scientific_name, taxon_rank=x.taxon_rank)
                                  for x in below[:5]) + (f" and {len(below) - 5} more" if len(below) > 5 else "")
                warning = (f"Not possible yet: {short} still has valid names below it ({names}). Give them "
                           "another parent first, or make them synonyms.")

        with ui.dialog() as dialog, ui.card().classes("w-[580px] max-w-full gap-2 hc-window"):
            ui.label(title).classes("section-label")
            with ui.element("div").classes("ce-form"):
                _, body = form_section("TaxonWorks says", "compare_arrows")
                with body:
                    if f.kind == "classification":
                        ui.html(ours).classes("text-base")
                    ui.html(pair).classes("text-base")
                if f.kind == "synonymy" and brief and not f.payload.get("same_name"):
                    _, body = form_section("Source of the synonymy", "menu_book")
                    with body:
                        for text in sources:
                            ui.html(_source_html(text)).classes("text-sm")
                        if not sources:
                            ui.label("TaxonWorks gives no source.").classes("text-sm").style(_SOFT)
                _, body = form_section("What happens", "checklist")
                with body:
                    for icon, text in steps:
                        _step(icon, text)
            if warning:
                with ui.element("div").classes("hc-warn"):
                    ui.icon("warning_amber", size="20px")
                    ui.html(warning)
            with ui.row().classes("w-full items-center gap-2 mt-1"):
                if co_ids:
                    explore_button(co_ids, title)
                ui.space()
                if f.kept:
                    other = ui.button("Cancel", on_click=dialog.close).props("flat no-caps")
                else:
                    other = ui.button("Keep mine", on_click=lambda: keep_mine(f, dialog)).props("flat no-caps")
                # No Enter: a real either/or question.
                go = ui.button(action, icon="check", on_click=lambda: follow(f, brief if fetch_first else None,
                                                                             dialog, go, other)) \
                    .props("no-caps unelevated").classes("btn-save")
                go.set_enabled(not below)
        dialog.on_value_change(lambda e: dialog.delete() if not e.value else None)
        dialog.open()

    def keep_mine(f, dialog) -> None:
        try:
            with session_factory() as s, s.begin():
                compare.keep_mine(s, f)
        except ValueError as exc:
            ui.notify(str(exc), type="warning")
        dialog.close()
        render()

    async def follow(f, fetch: dict | None, dialog, go, other) -> None:
        if state["busy"]:
            return
        state["busy"] = True
        go.props("loading")
        other.disable()             # from here on it happens; no half way out
        dialog.props("persistent")
        try:
            target = await compare.fetch_target(fetch) if fetch else None
            apply = compare.apply_classification if f.kind == "classification" else compare.apply_synonymy
            with session_factory() as s, s.begin():
                apply(s, f, target, otu_ids_trusted=tw_sync.otu_instance_state()[2])
        except Exception as exc:
            go.props(remove="loading")
            other.enable()
            dialog.props(remove="persistent")
            ui.notify(f"Not changed: {exc}", type="negative", multi_line=True)
            return
        finally:
            state["busy"] = False
        ui.notify("Taxonomy updated.", type="positive")
        dialog.close()
        render()
        refresh_all()

    # ── comparing ─────────────────────────────────────────────────────────────

    async def run_compare() -> None:
        if state["busy"]:
            return
        state["busy"] = True
        button.props("loading")
        try:
            with session_factory() as s:
                names = compare.names_to_compare(s)
            if not names:
                ui.notify("There are no names in use yet.", type="info")
                return
            host = tw.configured_host()
            got = await compare.fetch(names, otu_ids_trusted=tw_sync.otu_instance_state()[2])
            with session_factory() as s, s.begin():
                compare.save_result(s, compare.compare(names, got), host=host, name_count=len(names))
        except Exception as exc:
            ui.notify(f"Not compared: {exc}", type="negative", multi_line=True, timeout=10000)
            return
        finally:
            state["busy"] = False
            button.props(remove="loading")
        state["tile"] = None
        render()
        d = state["data"]
        n = len(d["synonymy"]) + len(d["classification"])
        ui.notify(f"Compared: {n} difference{'s' * (n != 1)}." if n else "Compared: no differences.",
                  type="info" if n else "positive")

    async def remind() -> None:
        """Ask for a new comparison if the last one is older than a month. Once a day at most."""
        if not use_tw:
            return
        with session_factory() as s:
            last = last_here(s)
            days = days_ago(last.compared_at) if last else None
            if (days is not None and days <= REMIND_AFTER_DAYS) or not compare.names_to_compare(s):
                return
        today = datetime.now().date().isoformat()
        if await ui.run_javascript(f"localStorage.getItem('{_LATER}')", timeout=10) == today:
            return
        with ui.dialog() as dialog, ui.card().classes("w-[560px] max-w-full gap-3"):
            with ui.row().classes("items-center gap-3 no-wrap"):
                ui.icon("cloud_sync", size="22px").style("color:var(--tp-secondary)")
                ui.label("Compare taxonomy with TaxonWorks?").classes("section-label")
            ui.label(f"The last comparison was on {last.compared_at[:10]}, {days} days ago. There may be "
                     "new synonymies or classifications since then." if last else
                     "Your taxonomy has not been compared with TaxonWorks yet. There may be new "
                     "synonymies or classifications.").classes("text-sm")
            ui.label("Nothing in your taxonomy changes without your review.").classes("text-sm").style(_SOFT)
            with ui.row().classes("w-full items-center gap-2 mt-1"):
                ui.space()
                ui.button("Later", on_click=dialog.close).props("flat no-caps")
                ui.button("Compare now", icon="cloud_sync", on_click=lambda: dialog.submit(True)) \
                    .props("no-caps unelevated").classes("btn-save " + dialog_keys.ENTER)
        now = await dialog
        dialog.delete()
        if now:
            show()              # the app may have opened on another tab
            await run_compare()
        else:
            ui.run_javascript(f"localStorage.setItem('{_LATER}', '{today}')")

    def refresh() -> None:
        """Another tab has saved something. Drawn when the page is looked at."""
        state["stale"] = True
        if is_visible():
            render()

    def on_shown() -> None:
        if state["stale"]:
            render()

    refreshers["overview"] = refresh
    render()
    return {"on_shown": on_shown, "remind": remind, "check_version": version["check_if_due"]}
