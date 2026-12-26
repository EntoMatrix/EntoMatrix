"""Arranging the checklist in drawer order (#40): families and everything above them.

Takes the place of the checklist while it is open. Tick groups, then move them with the arrow keys
or the buttons; each move is saved at once.
"""
from __future__ import annotations

import html

from nicegui import ui

import app.services.taxonomy as tax_svc
from app.services.taxa import render_full_name
from app.ui.confirm_dialog import confirm
from app.ui.dwc_help import explain

HELP = (
    "The checklist is alphabetical unless you change it. Some collections are not kept in alphabetical "
    "order: arrange the families and the groups above them here, so that the list matches your drawers.",
    "Explore uses the same order. Genera and species always stay alphabetical. A family added later comes "
    "after the ones you arranged.",
)

HEAD_HTML = """<style>
  .order-list { width:100%; }
  .order-row { display:flex; align-items:center; border-radius:4px; }
  .order-row:hover { background:rgba(127,127,127,.12); }
  .order-row:has([aria-checked=true]) { background:rgba(14,165,233,.16); }
  .order-row .q-checkbox { flex:1; }
  .order-row .q-checkbox__label { font-size:1rem; }
  .order-rank { font-size:.62rem; font-weight:600; letter-spacing:.07em; text-transform:uppercase;
                color:var(--tp-base-faint); padding-right:8px; }
</style><script>
  window.addEventListener('keydown', e => {
    const list = document.querySelector('.order-list');
    if ((e.key !== 'ArrowUp' && e.key !== 'ArrowDown') || !list || !list.offsetParent ||
        document.querySelector('.q-dialog') || e.target.closest('input[type=text],textarea') ||
        !list.querySelector('[aria-checked=true]')) return;
    e.preventDefault();
    _tpEmit('drawer_order_move', e.key === 'ArrowUp' ? -1 : 1);
  });
</script>"""


def build_drawer_order(session_factory, *, code, on_moved, on_done) -> dict:
    """``code()``: the nomenclatural code to show, None = all. Returns {box, refresh}."""
    ticked: set[int] = set()
    ui.add_head_html(HEAD_HTML)

    with ui.card().classes("w-full shadow-sm gap-2") as box:
        with ui.row().classes("items-center gap-2 w-full"):
            explain(ui.label("Drawer order").classes("section-label"), "Drawer order", *HELP)
            ui.space()
            up = ui.button("Move up", icon="keyboard_arrow_up", on_click=lambda: _move(-1))
            down = ui.button("Move down", icon="keyboard_arrow_down", on_click=lambda: _move(1))
            reset = ui.button("Back to alphabetical", icon="sort_by_alpha", on_click=lambda: _reset())
            for button in (up, down, reset):
                button.props("flat dense no-caps")
            ui.button("Done", on_click=on_done).props("dense no-caps").classes("btn-save px-3")
        ui.label("Tick a group, then move it with the ↑ and ↓ keys or the buttons. Everything in it "
                 "comes along. A grey box has no neighbour to change places with.").classes("text-sm").style("color:var(--tp-base-soft)")
        rows = ui.column().classes("order-list gap-0")

    def _buttons() -> None:
        for button in (up, down):
            button.set_enabled(bool(ticked))

    def _tick(taxon_id: int, on: bool) -> None:
        (ticked.add if on else ticked.discard)(taxon_id)
        _buttons()

    def refresh() -> None:
        with session_factory() as s:
            groups = tax_svc.orderable_groups(s, code())
        ticked.intersection_update(g.taxon_id for g in groups)
        rows.clear()
        with rows:
            for g in groups:
                with ui.element("div").classes("order-row w-full").style(f"padding-left:{g.depth * 26}px"):
                    with ui.checkbox(value=g.taxon_id in ticked,
                                     on_change=lambda e, i=g.taxon_id: _tick(i, e.value)).props("dense") as box_:
                        ui.html(render_full_name(g.name, authorship=g.authorship, taxon_rank=g.rank))
                    box_.set_enabled(g.movable)
                    ui.html(f'<span class="order-rank">{html.escape(g.rank)}</span>')
        reset.set_enabled(any(g.arranged for g in groups))
        _buttons()

    def _move(direction: int) -> None:
        if not ticked or not box.visible:
            return
        with session_factory() as s, s.begin():
            moved = tax_svc.move_taxa(s, ticked, direction)
        if moved:
            refresh()
            on_moved()

    async def _reset() -> None:
        if not await confirm(title="Back to alphabetical?", action_label="Back to alphabetical",
                             body="The order you arranged is given up."):
            return
        with session_factory() as s, s.begin():
            tax_svc.reset_order(s, code())
        refresh()
        on_moved()

    ui.on("drawer_order_move", lambda e: _move(int(e.args)))
    return {"box": box, "refresh": refresh}
