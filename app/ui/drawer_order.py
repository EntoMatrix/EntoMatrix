"""Arranging the checklist in drawer order (#40): families and everything above them.

"Reorder" adds a box to those rows of the checklist. Ticked groups move with the arrow keys or the
buttons built here; each move is saved at once.
"""
from __future__ import annotations

from nicegui import ui

import app.services.taxonomy as tax_svc
from app.ui.confirm_dialog import confirm

HELP = (
    "The checklist is alphabetical unless you change it. Some collections are not kept in alphabetical "
    "order: arrange the families and the groups above them, so that the list matches your drawers.",
    "Tick a group and move it with the ↑ and ↓ keys or the buttons. Everything in it comes along. A grey "
    "box has no neighbour to change places with.",
    "Explore uses the same order. Genera and species always stay alphabetical. A family added later comes "
    "after the ones you arranged.",
)

HEAD_HTML = """<style>
  .checklist-tree .q-tree__node-header { scroll-margin:180px 0 40px; }
  /* Rows without a box keep its place, so that all names start at the same offset. */
  .tax-no-box { display:none; width:16px; flex:none; }     /* + the gap of the row */
  .checklist-tree.ordering .tax-no-box { display:block; }
  .checklist-tree .q-tree__node-header:has(> .q-tree__tickbox[aria-checked=true]) {
    background:rgba(14,165,233,.16); }
</style><script>
  window.addEventListener('keydown', e => {
    if ((e.key !== 'ArrowUp' && e.key !== 'ArrowDown') || document.querySelector('.q-dialog') ||
        e.target.closest('input[type=text],input[role=combobox],textarea,.q-menu')) return;
    const tree = document.querySelector('.checklist-tree.ordering');
    if (!tree || !tree.offsetParent || !tree.querySelector('[aria-checked=true]')) return;
    e.preventDefault();
    _tpEmit('drawer_order_move', e.key === 'ArrowUp' ? -1 : 1);
  }, true);
</script>"""

_SHOW_TICKED = ("setTimeout(() => document.querySelector('.checklist-tree [aria-checked=true]')"
                "?.closest('.q-tree__node-header').scrollIntoView({block:'nearest'}), 50)")


def build_order_buttons(session_factory, *, code, ticked, on_moved, on_done) -> dict:
    """``code()``: the nomenclatural code shown, None = all. ``ticked()``: the taxon ids. Returns
    {box, sync}; ``sync()`` after a change of the ticks or the order."""
    ui.add_head_html(HEAD_HTML)
    with ui.row().classes("items-center gap-1") as box:
        up = ui.button("Move up", icon="keyboard_arrow_up", on_click=lambda: _move(-1))
        down = ui.button("Move down", icon="keyboard_arrow_down", on_click=lambda: _move(1))
        reset = ui.button("Back to alphabetical", icon="sort_by_alpha", on_click=lambda: _reset())
        for button in (up, down, reset):
            button.props("flat dense no-caps")
        ui.button("Done", on_click=on_done).props("dense no-caps").classes("btn-save px-3")

    def sync() -> None:
        for button in (up, down):
            button.set_enabled(bool(ticked()))
        with session_factory() as s:
            reset.set_enabled(tax_svc.is_arranged(s, code()))

    def _move(direction: int) -> None:
        if not ticked() or not box.visible:
            return
        with session_factory() as s, s.begin():
            moved = tax_svc.move_taxa(s, ticked(), direction)
        if moved:
            on_moved()
            sync()
            ui.run_javascript(_SHOW_TICKED)

    async def _reset() -> None:
        if not await confirm(title="Back to alphabetical?", action_label="Back to alphabetical",
                             body="The order you arranged is given up."):
            return
        with session_factory() as s, s.begin():
            tax_svc.reset_order(s, code())
        on_moved()
        sync()

    ui.on("drawer_order_move", lambda e: _move(int(e.args)))
    return {"box": box, "sync": sync}
