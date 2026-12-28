"""Digitize → Field observation: "Or import from iNaturalist" (#193).

One link, looked up on a click, proposes the name, the date, the coordinates and the observer, and
is attached to the observation with its photos and sounds (`inat_files`). Only empty fields are filled; what differs from an entered value is
said below the link. Nothing is saved here. Several at once: `add_observations`.
"""
from __future__ import annotations

import html
from collections.abc import Callable

from nicegui import ui

import app.services.inaturalist as inat
from app.models import CollectingEvent
from app.services import persons
from app.ui.confirm_dialog import confirm
from app.ui.dwc_help import explain
from app.ui.form_section import boxed_button, form_section, text_field
from app.ui.inat_files import build_inat_files

FIELD = "iNaturalist link"
CSS = """<style>
.inat-said { font-size: .86rem; line-height: 1.5; color: var(--tp-base-soft); overflow-wrap: anywhere; }
.inat-said:empty { display: none; }
.inat-warn { color: var(--tp-warning); font-weight: 600; }
</style>"""


def _is_attached(links: dict, url: str) -> bool:
    """Whatever the spelling of the link."""
    return any(inat.read_links(x["value"])[0] == inat.read_links(url)[0] for x in links["staged_items"])


def build_inaturalist_import(session_factory, *, parts: Callable[[], dict]) -> dict:
    """The section, in the current context. ``parts()``: the cards it fills, as they are now:
    ``dets`` (`identification_list`), ``event`` (`collecting_event_form`), ``event_id`` (a linked
    event, which is never changed, or None), ``links`` (`external_id_panel`, staged) and
    ``start_over()``, which empties the whole form.

    Returns ``commit(session, fo_id)`` (the photos and sounds), ``blockers()``, ``has_content()``, ``reset()`` (this section only), ``settle()``: to
    call after another card was emptied, and ``forget()``: the whole form is emptied."""
    # ``link``: the text that was looked up; ``url``: attached by it; ``name``, ``event``: did it fill
    # these cards? ``id``: the import of which the form still holds something (`settle`).
    # ``emptied``: the link that was emptied by hand, which Cancel brings back.
    done = {"link": "", "url": "", "name": False, "event": False, "id": None, "emptied": None,
            "seen": None}
    files: dict = {}                        # `inat_files` of the observation that was looked up
    turn = [0]                              # tells an answer to a form that was emptied meanwhile
    ui.add_head_html(CSS)
    _, body = form_section("Or import from iNaturalist", "link")
    with body:
        with ui.row().classes("w-full items-center no-wrap gap-2"):
            link_in = text_field(FIELD).classes("flex-1 min-w-0")
            explain(link_in, "Import from iNaturalist",
                    "Paste the link of one observation and press \"Look up\". It proposes the name, the date, "
                    "the coordinates and the observer, and the link and the photos are attached. Fields you have filled in "
                    "stay as they are, and nothing is saved before you save the field occurrence.",
                    "The observer is entered with the name given on iNaturalist, or with the user name if there is none. "
                    "Marked “add”, they are not in People yet and are added when you save.",
                    "Photos under an open licence are ticked, with their photographer and licence. Those with all "
                    "rights reserved are ticked only if you are the observer: the person set in Settings as "
                    "default recordedBy.",
                    "Only public data are read. The coordinates stay empty if the place is hidden on iNaturalist.",
                    "Several observations of one event: Records → Collecting events → Add field occurrences.")
            look_up = boxed_button("Look up", "travel_explore", lambda: _look_up())
        said = ui.html("").classes("inat-said")
        pictures = ui.column().classes("w-full gap-2")
    link_in.on("keydown.enter", lambda: _look_up())
    # Emptied by hand after a look-up: the link is not wanted, so it is not saved either.
    link_in.on_value_change(lambda e: _emptied() if done["link"] and not (e.value or "").strip() else None)

    def _show_files(o: inat.Observation | None) -> None:
        if files:
            files["close"]()
            files.clear()
        done["seen"] = o
        pictures.clear()
        pictures.set_visibility(bool(o and o.files))
        if o:
            with pictures:
                files.update(build_inat_files(session_factory, o))

    def _fill(o: inat.Observation) -> None:
        p, filled, notes = parts(), [], []
        with session_factory() as s:
            taxon = inat.local_taxon(s, o)
            taxon_id = taxon and taxon.id
            linked = s.get(CollectingEvent, p["event_id"]) if p["event_id"] else None
            off = linked and inat.offset(o, linked)
            people = persons.spellings(s, o.observer) if o.observer else []
        name = f"<i>{html.escape(o.name)}</i>{html.escape(o.rank_note)}"
        # ── the name ──
        if not o.name:
            notes.append("Not identified on iNaturalist")
        elif p["dets"]["has_name"]():
            if not taxon_id or taxon_id not in p["dets"]["taxon_ids"]():
                notes.append(f"Name there: {name}")
        elif taxon_id:
            p["dets"]["propose_taxon"](taxon_id)
            done["name"] = True
            filled.append("name")
        else:
            p["dets"]["search_taxon"](o.name)
            done["name"] = True
            notes.append(f"Choose the name for {name} under Identifications")
        # ── the event ──
        if off:
            notes.append(f"The linked event stays as it is. The field occurrence: {html.escape(off.place)} · "
                         f"{html.escape(off.time)}")
        elif p["event_id"] is None:
            now = p["event"]["collect_fields"]()
            put: dict = {}
            if not o.day:
                notes.append("No date on iNaturalist")
            elif not now["event_date"]:
                put["event_date"] = o.day
                filled.append("date")
            elif now["event_date"] != o.day:
                notes.append(f"Date there: {html.escape(o.day)}")
            here = [str(now[k] or "").strip() for k in ("decimal_latitude", "decimal_longitude")]
            if o.obscured:
                notes.append('<span class="inat-warn">'
                             + ("The place is hidden on iNaturalist" if any(here) else
                                "Coordinates left empty: the place is hidden on iNaturalist") + "</span>")
            elif o.lat is None or o.lon is None:
                notes.append("No coordinates on iNaturalist")
            elif not any(here) and not str(now["coordinate_uncertainty_in_meters"] or "").strip():
                put |= {"decimal_latitude": o.lat, "decimal_longitude": o.lon}
                if o.accuracy_m:
                    put["coordinate_uncertainty_in_meters"] = f"{o.accuracy_m:.0f}"
                filled.append("coordinates")
            elif here != [str(o.lat), str(o.lon)]:
                notes.append(f"Coordinates there: {o.lat}, {o.lon}")
            who = p["event"]["recby_get"]()
            observer = html.escape(o.observer)
            if o.observer and not who:
                if len(people) > 1:
                    notes.append(f"Choose recordedBy yourself: <b>{observer}</b> is in People as "
                                 + " and ".join(map(html.escape, people)))
                elif not people and "|" in o.observer:         # it would become several people
                    notes.append(f"Enter recordedBy yourself: the name there is <b>{observer}</b>")
                else:
                    put["recorded_by"] = (people or [o.observer])[0]    # a new one is marked "add" in the field (#199)
                    filled.append("observer")
            elif o.observer and who != o.observer and who not in people:
                notes.append(f"Observer there: {observer}")
            p["event"]["fill"](put)
            done["event"] = done["event"] or bool(put)
        # ── the link ──
        items = p["links"]["staged_items"]
        if not _is_attached(p["links"], o.url):
            items.append({"value": o.url})
            done["url"] = o.url
            p["links"]["refresh"]()
        first = f'<a href="{o.url}" target="_blank" rel="noopener">iNaturalist {o.id}</a>' \
            + (f" · filled in: {', '.join(filled)}" if filled else " · link attached")
        said.set_content("<br>".join([first, *notes]))
        _show_files(o)

    async def _look_up() -> None:
        ids, wrong = inat.read_links(link_in.value or "")
        if wrong or not ids:
            ui.notify(f"Not a link to an iNaturalist observation: {wrong[0]}" if wrong
                      else "Paste a link to an iNaturalist observation.", type="negative")
            return
        if len(ids) > 1:
            ui.notify("One link at a time. Several observations of one event: Records → Collecting events → "
                      "Add field occurrences.", type="negative", multi_line=True)
            return
        with session_factory() as s:
            what = inat.recorded_as(s, ids[0])
        if what:
            ui.notify(f"iNaturalist {ids[0]} is already recorded on {what}.", type="negative")
            return
        turn[0] += 1
        mine = turn[0]
        look_up.props(add="loading")
        link_in.disable()                       # what is typed now would not be what was asked
        try:
            found, _ = await inat.fetch(ids)
        except inat.LookupFailed as exc:
            if turn[0] == mine:
                ui.notify(str(exc), type="negative", multi_line=True)
            return                              # the link stays, to try again
        finally:
            if not look_up.is_deleted:
                look_up.props(remove="loading")
                link_in.enable()
        if look_up.is_deleted or turn[0] != mine:
            return                              # closed, cleared or saved meanwhile
        if not found:
            ui.notify(f"iNaturalist has no public observation {ids[0]}.", type="negative")
            return
        text, p = (link_in.value or "").strip(), parts()
        if done["id"] not in (None, ids[0]):
            # Two observations must not be mixed: taking back single fields would miss what was
            # derived from them, e.g. the country found from the coordinates.
            if not await confirm(
                    title="Start over with this link?", action_label="Start over",
                    body=f"The form was filled in from iNaturalist {done['id']}. All its cards are emptied, "
                         f"also what you entered yourself, and filled in from iNaturalist {ids[0]}."):
                if turn[0] == mine:
                    _keep()
                return
            if turn[0] != mine:
                return
            p["start_over"]()
            link_in.value = text
        _fill(found[0])
        done.update(link=text, id=ids[0], emptied=None)

    def blockers() -> list[dict]:
        text = (link_in.value or "").strip()
        return [{"what": FIELD, "field": FIELD, "text": "The iNaturalist link is not looked up yet"}] \
            if text and text != done["link"] else files["blockers"]() if files else []

    def reset() -> None:
        """This section and the link it attached; the other cards have their own Clear."""
        turn[0] += 1
        link_in.value = ""
        _detach()
        done["emptied"] = None

    def _emptied() -> None:
        was = {"link": done["link"], "url": done["url"], "said": said.content, "seen": done["seen"]}
        _detach()
        done["emptied"] = was if done["id"] else None

    def _keep() -> None:
        """Not started over: the first link is there again, also if it was emptied before."""
        was, done["emptied"] = done["emptied"], None
        if was:
            links = parts()["links"]
            if was["url"] and not _is_attached(links, was["url"]):       # added again by hand
                links["staged_items"].append({"value": was["url"]})
                links["refresh"]()
            done.update(link=was["link"], url=was["url"])
            said.set_content(was["said"])
            _show_files(was["seen"])
        link_in.value = done["link"]

    def _detach() -> None:
        links = parts()["links"]
        links["staged_items"][:] = [x for x in links["staged_items"] if x["value"] != done["url"]]
        links["refresh"]()
        done.update(link="", url="")
        said.set_content("")
        _show_files(None)
        settle()

    def settle() -> None:
        """After a card was emptied: forget the import once nothing of it is left. An event that is
        linked was not filled in by it."""
        p = parts()
        done["name"] = done["name"] and p["dets"]["has_name"]()
        done["event"] = done["event"] and not p["event_id"] and p["event"]["has_content"]()
        if not (done["url"] or done["name"] or done["event"]):
            done.update(id=None, emptied=None)

    pictures.set_visibility(False)
    return {"commit": lambda session, fo_id: files["commit"](session, fo_id) if files else None,
            "blockers": blockers, "reset": reset, "settle": settle,
            "forget": lambda: done.update(id=None, name=False, event=False, emptied=None),
            "has_content": lambda: bool((link_in.value or "").strip())}
