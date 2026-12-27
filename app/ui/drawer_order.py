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

# The ticks live in the browser: a tick needs no answer from the server, which would send the whole
# list again. Only what is ticked AND seen is ever moved.
HEAD_HTML = """<style>
  .checklist-tree .q-tree__node-header { scroll-margin:180px 0 40px; }
  .tax-box { display:none; width:16px; height:16px; flex:none; align-self:center; position:relative;
             border:2px solid var(--tp-base-soft); border-radius:3px; }
  .tax-box.none { border-color:transparent; }        /* keeps the names in line */
  .tax-box.grey { opacity:.35; }
  .checklist-tree.ordering .tax-box { display:block; }
  .tax-box[aria-checked=true] { background:var(--tp-secondary); border-color:var(--tp-secondary); }
  .tax-box[aria-checked=true]::after { content:""; position:absolute; left:4px; top:0; width:3px; height:8px;
             border:solid var(--tp-on-fill); border-width:0 2px 2px 0; transform:rotate(45deg); }
  .checklist-tree.ordering .q-tree__node-header:has(.tax-box[aria-checked=true]) {
    background:var(--tp-tint); }
</style><script>
  window._tpTicked = new Set();
  window._tpTick = (key, box) => {
    const on = !_tpTicked.has(key);
    on ? _tpTicked.add(key) : _tpTicked.delete(key);
    box.setAttribute('aria-checked', on);
    _tpEmit('drawer_order_ticks', _tpTicked.size);
  };
  window._tpUntick = () => {
    _tpTicked.clear();
    document.querySelectorAll('.tax-box[aria-checked=true]').forEach(b => b.setAttribute('aria-checked', false));
    _tpEmit('drawer_order_ticks', 0);
  };
  window._tpSeen = () => [...document.querySelectorAll('.checklist-tree.ordering .tax-box[aria-checked=true]')]
    .filter(b => b.offsetParent).map(b => b.dataset.key);
  window._tpMove = by => _tpEmit('drawer_order_move', {by, keys: _tpSeen()});
  window.addEventListener('keydown', e => {
    if ((e.key !== 'ArrowUp' && e.key !== 'ArrowDown') || document.querySelector('.q-dialog') ||
        e.target.closest('input,textarea,.q-menu') || !_tpSeen().length) return;
    e.preventDefault();
    _tpMove(e.key === 'ArrowUp' ? -1 : 1);
  }, true);
</script>"""

# In the row of the tree; `node.box` comes from `taxonomy.build_taxonomy_tree`.
BOX_HTML = """<span v-if="props.node.box" class="tax-box" role="checkbox" tabindex="0" :data-key="props.node.id"
      :aria-label="props.node.name" :aria-checked="_tpTicked.has(props.node.id)"
      @click.stop="_tpTick(props.node.id, $event.currentTarget)" @keypress.stop
      @keydown.space.prevent.stop="_tpTick(props.node.id, $event.currentTarget)"></span>
<span v-else class="tax-box" :class="props.node.box === false ? 'grey' : 'none'" @click.stop></span>"""

_SHOW_TICKED = ("setTimeout(() => document.querySelector('.tax-box[aria-checked=true]')"
                "?.closest('.q-tree__node-header').scrollIntoView({block:'nearest'}), 50)")


def build_order_buttons(session_factory, *, code, on_moved, on_done) -> dict:
    """``code()``: the nomenclatural code shown, None = all. Returns
    {box, start}; ``start()`` unticks everything."""
    ticks = {"n": 0}
    ui.add_head_html(HEAD_HTML)
    with ui.row().classes("items-center gap-1") as box:
        up = ui.button("Move up", icon="keyboard_arrow_up").on("click", js_handler="() => _tpMove(-1)")
        down = ui.button("Move down", icon="keyboard_arrow_down").on("click", js_handler="() => _tpMove(1)")
        reset = ui.button("Back to alphabetical", icon="sort_by_alpha", on_click=lambda: _reset())
        for button in (up, down, reset):
            button.props("flat dense no-caps")
        ui.button("Done", on_click=on_done).props("dense no-caps").classes("btn-save px-3")

    def sync() -> None:
        for button in (up, down):
            button.set_enabled(ticks["n"] > 0)
        with session_factory() as s:
            reset.set_enabled(tax_svc.is_arranged(s, code()))

    def _ticked(n: int) -> None:
        ticks["n"] = n
        sync()

    def _move(by: int, keys: list[str]) -> None:
        if not box.visible:
            return
        if not keys:
            ui.notify("The ticked group is folded away. Open the row above it to move it.", type="info")
            return
        with session_factory() as s, s.begin():
            moved = tax_svc.move_taxa(s, [int(k.rpartition("-")[2]) for k in keys], by)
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

    ui.on("drawer_order_ticks", lambda e: _ticked(int(e.args)))
    ui.on("drawer_order_move", lambda e: _move(int(e.args["by"]), e.args["keys"]))

    def start() -> None:
        ui.run_javascript("_tpUntick()")
        sync()
    return {"box": box, "start": start}
