"""Cells in a row that are dragged into order, with a field to type in, and the pills to add more from: the
columns of a table export (`export_tab`) and the parts of a file name (`export_media`), alike."""
from __future__ import annotations

from collections.abc import Callable, Iterable

from nicegui import ui

CSS = """<style>
.xt { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(190px, 100%), 1fr)); gap: 8px 0; width: 100%; }
.xt-c { position: relative; min-width: 0; margin-right: -1px; cursor: grab; background: var(--tp-base-foreground);
        border: 1px solid var(--tp-control-border); }
.xt-c:hover { background: var(--tp-hover); }
.xt-c.xt-drag { opacity: .35; }
.xt-c.xt-before::before, .xt-c.xt-after::after { content: ""; position: absolute; top: -3px; bottom: -3px; width: 4px;
        border-radius: 2px; background: var(--tp-secondary); z-index: 2; }
.xt-c.xt-before::before { left: -3px; } .xt-c.xt-after::after { right: -3px; }
.xt-f { display: flex; align-items: center; gap: 2px; padding: 3px 2px 3px 8px; font-size: .82rem; font-weight: 600;
        color: var(--tp-heading); border-bottom: 1px solid var(--tp-base-border); }
.xt-f > div:first-child { flex: 1; min-width: 0; overflow-wrap: anywhere; line-height: 1.25; }
.xt-a { padding: 6px; }
.xt-a .q-field__control, .xt-a .q-field__marginal { height: 30px !important; min-height: 30px !important;
        background: transparent !important; }
.xt-a .q-field__control { padding: 0 8px !important; }
.xt-a .q-field__native { padding: 0 !important; font-size: .86rem; cursor: text; }
.xt-plain .xt-a { opacity: .45; }
.xt-twice { box-shadow: inset 0 0 0 2px var(--tp-danger); }
.xt-e { padding: 3px 8px 4px; font-size: .78rem; color: var(--tp-base-soft); border-top: 1px solid var(--tp-base-border);
        white-space: nowrap; overflow: hidden; text-overflow: ellipsis; min-height: 25px; }
.xa-row { display: grid; grid-template-columns: 128px minmax(0, 1fr); gap: 6px 10px; align-items: baseline; width: 100%; }
.xa-g { font-size: .82rem; font-weight: 600; color: var(--tp-heading); }
.xa { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
.xa-f { border: 1px solid var(--tp-control-border); border-radius: 13px; padding: 2px 10px; font-size: .82rem;
        cursor: pointer; color: var(--tp-secondary); background: var(--tp-base-foreground); }
.xa-f:hover { background: var(--tp-hover); }
.xt-own { font-weight: 400; color: var(--tp-base-soft); }
.xt-find .q-field__control, .xt-find .q-field__marginal { height: 28px !important; min-height: 28px !important; }
.xt--name { display: flex; flex-wrap: wrap; }
.xt--name .xt-c { min-width: 92px; max-width: 260px; display: flex; flex-direction: column; }
.xt--name .xt-e { flex: 1; display: flex; align-items: center; }
.xt--name .xt-a .q-field { width: 108px; }
@media (max-width: 900px) { .xa-row { grid-template-columns: minmax(0, 1fr); } }
</style>
<script>
(function () {                       // dragging a column; in an alias the mouse selects text instead
  let from = null, row = null;
  const cell = e => e.target.closest && e.target.closest('.xt-c');
  const clear = () => document.querySelectorAll('.xt-before, .xt-after').forEach(
      c => c.classList.remove('xt-before', 'xt-after'));
  const over = e => { const c = cell(e); return from !== null && c && c.parentElement === row ? c : null; };
  document.addEventListener('mousedown', e => { const c = cell(e); if (c) c.draggable = e.target.tagName !== 'INPUT'; });
  document.addEventListener('dragstart', e => { const c = cell(e); if (!c) return;
    from = +c.dataset.at; row = c.parentElement; c.classList.add('xt-drag'); e.dataTransfer.effectAllowed = 'move';
    e.dataTransfer.setData('text/plain', ''); });
  document.addEventListener('dragend', () => { from = null; clear();
    document.querySelectorAll('.xt-drag').forEach(c => c.classList.remove('xt-drag')); });
  document.addEventListener('dragover', e => { const c = over(e); if (!c) return;
    e.preventDefault(); clear(); const r = c.getBoundingClientRect();
    c.classList.add(e.clientX > r.left + r.width / 2 ? 'xt-after' : 'xt-before'); });
  document.addEventListener('drop', e => { const c = over(e); if (!c) return;
    e.preventDefault(); let to = +c.dataset.at + (c.classList.contains('xt-after') ? 1 : 0);
    if (from < to) to--;
    if (to !== from) emitEvent('tp_move_cell', [row.dataset.row, from, to]); });
})();
</script>"""


def row(name: str, *, wrap: bool = False) -> ui.element:
    """Holds the cells. ``name`` tells the rows of a page apart, see `on_move`. ``wrap``: each as wide as it needs."""
    return ui.element("div").classes("xt" + (" xt--name" if wrap else "")).props(f"data-row={name}")


def cell(at: int) -> ui.element:
    return ui.element("div").classes("xt-c").props(f"draggable=true data-at={at}")


def on_move(name: str, move: Callable[[int, int], None]) -> None:
    """``move(at, to)`` for a cell dragged within the row ``name``."""
    ui.on("tp_move_cell", lambda e: move(*e.args[1:]) if e.args[0] == name else None)


def move_by_keys(field: ui.element, name: str, at: int, move: Callable[[int, int], None], keep: ui.element) -> None:
    """Alt+← and Alt+→ in the field of a cell. The field is drawn anew then, within ``keep``, and gets the focus again."""
    def go(to: int) -> None:
        move(at, to)
        with keep:
            ui.run_javascript(
                f"document.querySelector('.xt[data-row=\"{name}\"] .xt-c[data-at=\"{to}\"] input')?.focus()")
    for key, to in (("left", at - 1), ("right", at + 1)):
        field.on(f"keydown.alt.{key}.prevent", lambda _, to=to: go(to))


def pills(title: str, items: Iterable, draw: Callable[[object], None], add: Callable[[object], None]) -> ui.element:
    """One group of what can be added, each drawn by ``draw(item)``. Returns the place behind the last one."""
    with ui.element("div").classes("xa-row"):
        ui.label(title).classes("xa-g")
        with ui.element("div").classes("xa") as box:
            for item in items:
                with ui.element("div").classes("xa-f").props("tabindex=0 role=button") as pill:
                    draw(item)
                for event in ("click", "keydown.enter", "keydown.space.prevent"):
                    pill.on(event, lambda _, item=item: add(item))
    return box
