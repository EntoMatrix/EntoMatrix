"""How the checklist is shown: flat or indented, and down to which rank. The choice is remembered
(`config.json`), so the page opens the way it was left."""
from __future__ import annotations

import json

from nicegui import ui

import app.services.taxonomy as tax_svc
from app.config import get_config, save_config
from app.ui.mode_row import build_segments

HEAD_HTML = """<style>
  .cl-bar .seg-btn { padding:3px 11px; font-size:.8rem; }
  .cl-bar .seg-btn .seg-ico { font-size:1.05rem; }
  .cl-label { font-size:.8rem; color:var(--tp-base-soft); }
  .checklist-tree .q-tree__node--child { padding-left:21px; }      /* the place of the arrow */
  .tax-indent { display:none; flex:none; }
  .checklist-tree.indented .tax-indent { display:block; }
  /* Indented, the ranks would push the names around: they go to the right edge. */
  .checklist-tree.indented .tax-rank { order:9; margin-left:auto; margin-right:4px; width:auto; }
</style>"""

_COLOUR = "var(--mode-standard)"
_VIEWS = {"flat": ("Flat", "format_align_left"), "indented": ("Indented", "format_indent_increase")}


def _remembered(name: str, allowed) -> str:
    value = getattr(get_config(), name)
    return value if value in allowed else next(iter(allowed))


def _remember(name: str, value: str) -> None:
    cfg = get_config()
    if getattr(cfg, name) == value:
        return
    setattr(cfg, name, value)
    try:
        save_config(cfg)
    except OSError as exc:
        ui.notify(f"The view could not be remembered: {exc}", type="negative")


def build_checklist_view(tree: ui.tree) -> dict:
    """The bar above ``tree``. ``unfold(all_open=False)`` opens the tree down to the chosen rank,
    after its nodes were rebuilt; ``all_open`` for a filtered tree, without touching the choice."""
    ui.add_head_html(HEAD_HTML)

    def _show_view() -> None:
        on = _remembered("checklist_view", _VIEWS) == "indented"
        tree.classes(add="indented") if on else tree.classes(remove="indented")

    def _pick_view(value: str) -> None:
        _remember("checklist_view", value)
        mark_view(value)
        _show_view()

    def _pick_rank(value: str) -> None:
        _remember("checklist_rank", value)
        unfold()

    with ui.row().classes("cl-bar items-center gap-2 w-full"):
        ui.label("Show down to").classes("cl-label")
        mark_rank = build_segments([(r, r.capitalize(), "", _COLOUR) for r in reversed(tax_svc.SHOW_DOWN_TO)],
                                   "", _pick_rank)
        ui.space()
        mark_view = build_segments([(v, label, icon, _COLOUR) for v, (label, icon) in _VIEWS.items()],
                                   _remembered("checklist_view", _VIEWS), _pick_view)
    _show_view()

    def unfold(all_open: bool = False) -> None:
        rank = tax_svc.SHOW_DOWN_TO[0] if all_open else _remembered("checklist_rank", tax_svc.SHOW_DOWN_TO)
        mark_rank("" if all_open else rank)
        keys = tax_svc.open_down_to(tree._props["nodes"], rank)
        # The tree keeps its own state, so that folding a row does not send all of it again. It
        # may not be on the page yet when the tab is just opening.
        ui.run_javascript(f"""(() => {{
          const keys = {json.dumps(keys)}; let left = 40;
          const go = () => {{
            const t = getElement({tree.id});
            if (!t || !t.collapseAll) {{ if (left--) setTimeout(go, 50); return; }}
            if (keys === null) return t.expandAll();
            t.collapseAll(); keys.forEach(k => t.setExpanded(k, true));
          }};
          setTimeout(go, 0);
        }})()""")
    return {"unfold": unfold}
