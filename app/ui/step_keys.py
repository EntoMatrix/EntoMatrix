"""← / → press the Back / Next buttons of the steps in view.

Rule: wherever there is a Back/Next pair, the arrow keys do the same. They click the real
buttons, so they cannot drift from what the buttons do. ``mark`` declares a pair; a hidden
one (another tab, another layout) is ignored.

The arrows are left alone in a field or an open list (the cursor needs them), with a
modifier key (Alt+← is the browser's Back), and behind an open dialog or map: only the steps in
it answer then.
"""
from __future__ import annotations

HEAD_HTML = """<script>
(function () {
  var tabbed = false;
  function inView(el) { return el.getClientRects().length > 0
                               && getComputedStyle(el).visibility !== 'hidden'; }
  document.addEventListener('pointerdown', function () { tabbed = false; }, true);
  document.addEventListener('keydown', function (e) {
    if (e.key === 'Tab') tabbed = true;
    if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
    if (e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) return;
    var a = document.activeElement;
    if (a && (a.isContentEditable || a.closest('input, textarea, select, .q-field, '
        + '.q-menu, .q-slider, .leaflet-container'))) return;
    if (a && tabbed && a.closest('.q-tab')) return;     // moving along the tabs by keyboard
    var over = Array.from(document.querySelectorAll('.q-dialog, .mp-overlay')).filter(inView).pop();
    var bar = Array.from((over || document).querySelectorAll('[data-steps]')).filter(inView)[0];
    if (!bar) return;
    var b = document.querySelector('[data-steps-' + (e.key === 'ArrowRight' ? 'next' : 'prev')
                                   + '="' + bar.dataset.steps + '"]');
    if (!b) return;
    e.preventDefault(); e.stopPropagation();
    b.click();
  }, true);
})();
</script>"""


def mark(name: str, bar, prev_btn, next_btn) -> None:
    """Tie the arrow keys to `prev_btn` / `next_btn` while `bar` is in view."""
    bar.props(f'data-steps="{name}"')
    prev_btn.props(f'data-steps-prev="{name}"')
    next_btn.props(f'data-steps-next="{name}"')
