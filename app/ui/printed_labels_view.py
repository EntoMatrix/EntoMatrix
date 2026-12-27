"""The labels on the Records sheets: a small picture of each, whether it was printed or is in the
print queue, and the button to print it again. What is known of them: `services/printed_labels`."""
from __future__ import annotations

import html as _html

from nicegui import ui

import app.services.labels as lbl
import app.services.printed_labels as svc
from app.ui.event_locality_labels import open_event_locality_dialog

CSS = """<style>
.plab       { display: flex; gap: 12px; align-items: center; width: 100%; padding: 7px 0;
              border-top: 1px solid var(--tp-base-border); }
.plab-paper { flex: none; width: 118px; min-height: 42px; padding: 3px 5px; overflow: hidden;
              background: #fff; color: #000; border: 1px solid var(--tp-base-border);
              font: 8px/1.25 Arial, Helvetica, sans-serif; overflow-wrap: anywhere; }
.plab-paper b.num { font-size: 13px; }
.plab-name  { font-size: .88rem; font-weight: 500; }
.plab-state { display: flex; gap: 4px; align-items: center; font-size: .8rem; color: var(--tp-base-soft); }
.plab-state .material-icons { font-size: 15px; }
.plab-state--queued  { color: var(--q-primary); }
.plab-state--changed { color: var(--tp-warning); font-weight: 500; }
</style>"""
_NAMES = {"data": "Locality label", "determination": "Identification label",
          "identifier": "Identifier label"}
_SHOWN = 6      # an event may have been printed for often; the rest is one click away


def _paper(x: svc.LabelState) -> str:
    if x.kind != "identifier":
        return x.html           # escaped or sanitised where it was composed
    prefix, number = lbl._split_identifier_code(x.html)
    return f'<div>{_html.escape(prefix)}</div><b class="num">{_html.escape(number)}</b>'


def _state(icon: str, text: str, kind: str = "") -> str:
    return (f'<div class="plab-state{f" plab-state--{kind}" if kind else ""}">'
            f'<span class="material-icons" aria-hidden="true">{icon}</span>{_html.escape(text)}</div>')


def _row(x: svc.LabelState, name: str):
    """One label; returns the place for its button."""
    with ui.element("div").classes("plab"):
        ui.html(f'<div class="plab-paper">{_paper(x)}</div>')
        by_hand = ", text edited by hand" if x.edited else ""
        lines = f'<div class="plab-name">{_html.escape(name)}</div>'
        if x.state == svc.QUEUED:
            lines += _state("schedule", f"in the print queue{by_hand}", "queued")
        elif x.state == svc.UNKNOWN:
            lines += _state("remove", "no print recorded")
        else:
            lines += _state("check", f"printed {x.printed_at[:10]}{by_hand}")
            if x.state == svc.CHANGED:
                lines += _state("warning", x.note, "changed")
        text = ui.html(lines).classes("flex-1 min-w-0")
        if x.pdf_name:
            text.tooltip(f"Printed {x.printed_at}, saved as {x.pdf_name}")
        return ui.row().classes("shrink-0 gap-0")


def _button(x: svc.LabelState, on_click):
    text = {svc.UNKNOWN: "Print", svc.CHANGED: "Print updated"}.get(x.state, "Print again")
    return ui.button(text, icon="print", on_click=on_click).props("flat dense no-caps size=sm")


def _live(session_factory, draw) -> None:
    """Draw now, and again whenever the print queue or the history changed."""
    ui.add_head_html(CSS)
    box = ui.column().classes("w-full gap-0")
    seen: dict = {}

    def refresh(force: bool = False) -> None:
        with session_factory() as s:
            now = svc.signature(s)
        if seen.get("signature") == now and not force:
            return
        seen["signature"] = now
        box.clear()
        with box:
            draw(refresh)

    refresh()
    ui.timer(2.0, refresh)


def build_specimen_labels(session_factory, co_id: int, *, on_drawn=None) -> None:
    """The specimen's labels. ``on_drawn`` is called with each change of the print queue."""
    def draw(refresh) -> None:
        with session_factory() as s:
            labels = svc.specimen_labels(s, co_id)
        for x in labels:
            def act(fn, kind=x.kind) -> None:
                try:
                    with session_factory() as s, s.begin():
                        fn(s, co_id, kind)
                except Exception as exc:
                    ui.notify(f"Failed: {exc}", type="negative")
                    return
                refresh()

            with _row(x, _NAMES[x.kind]):
                if x.state == svc.QUEUED:
                    ui.button(icon="close", on_click=lambda act=act: act(svc.unqueue_label)) \
                        .props(f'flat dense round size=sm aria-label="Take the {_NAMES[x.kind].lower()} '
                               'out of the print queue"').tooltip("Take out of the print queue")
                else:
                    _button(x, lambda act=act: act(svc.print_label)).tooltip("Add to the print queue")
        if on_drawn:
            on_drawn()

    _live(session_factory, draw)


def build_event_labels(session_factory, event_id: int, body, *, card) -> None:
    """The event's locality labels in ``body`` of a panel ``card``, hidden while there are none."""
    every = {"on": False}

    def draw(refresh) -> None:
        with session_factory() as s:
            labels = svc.event_labels(s, event_id)
        card.set_visibility(bool(labels))

        def print_for_specimens(x) -> None:
            """Through the specimens: only their labels name the host."""
            try:
                with session_factory() as s, s.begin():
                    n = sum(svc.print_label(s, co_id, "data") for co_id in x.co_ids)
            except Exception as exc:
                ui.notify(f"Failed: {exc}", type="negative")
                return
            ui.notify(f"{n} label{'s' * (n != 1)} added to the print queue." if n
                      else "These labels are in the print queue already.", type="info")
            refresh()

        for x in labels if every["on"] else labels[:_SHOWN]:
            name = f"{x.count} label{'s' * (x.count != 1)}, " + (
                "with specimens" if x.with_specimens else "without a specimen")
            with _row(x, name):
                if x.with_specimens and x.state != svc.QUEUED:
                    _button(x, lambda x=x: print_for_specimens(x)) \
                        .tooltip("Add one label for each of these specimens to the print queue")
                elif x.state != svc.QUEUED:
                    _button(x, lambda x=x: open_event_locality_dialog(
                        session_factory, event_id, count=x.count, text_override=x.override,
                        on_queued=refresh)).tooltip("Choose how many to add to the print queue")
        if len(labels) > _SHOWN and not every["on"]:
            def show_all() -> None:
                every["on"] = True
                refresh(force=True)
            ui.button(f"Show {len(labels) - _SHOWN} earlier", on_click=show_all) \
                .props("flat dense no-caps size=sm")

    with body:
        _live(session_factory, draw)
