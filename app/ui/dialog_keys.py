"""Enter = the main button, Esc = close, in every dialog and in the map overlay.

The main button is marked explicitly with the class ``ENTER``; a dialog without a marked
button has no Enter. That is deliberate for anything that deletes, merges, overrides a
warning or asks a real either/or question: a stray keypress must not answer it.

Esc is Quasar's own for ordinary dialogs. ``ESC`` marks the button it presses where Quasar
does not close: `persistent` dialogs (which stay safe from a click outside) and the map.

Enter keeps its usual meaning where it has one: a new line in multi-line text, the
highlighted entry of an open list, the search in a search field, and a button or checkbox
reached with Tab. After a mouse click on a button it means "done", not "that button again".
"""
from __future__ import annotations

ENTER = "dlg-enter"
ESC = "dlg-esc"

HEAD_HTML = """<script>
(function () {
  var CTRL = 'button, a[href], [role=button], .q-btn, .q-checkbox, .q-toggle, .q-radio';
  var tabbed = false;              // was the last key/click before this one a Tab?
  var seen = new WeakMap();        // dialog -> when it appeared
  function shown(el) { return !!el && getComputedStyle(el).display !== 'none'
                              && getComputedStyle(el).visibility !== 'hidden'; }
  function topModal() {
    var maps = Array.from(document.querySelectorAll('.mp-overlay')).filter(shown);
    if (maps.length) return maps[maps.length - 1];
    var d = document.querySelectorAll('.q-dialog');
    return d.length ? d[d.length - 1] : null;
  }
  new MutationObserver(function () {
    document.querySelectorAll('.q-dialog').forEach(function (d) {
      if (!seen.has(d)) seen.set(d, performance.now());
    });
  }).observe(document.documentElement, {childList: true, subtree: true});

  function press(modal, cls) {
    var b = Array.from(modal.querySelectorAll('.' + cls)).filter(shown).pop();
    if (!b) return false;
    var now = performance.now();
    // Not a dialog that only just appeared (the Enter was meant for what was there before),
    // and not twice while it is closing (the map closes at once and can be reopened).
    var again = modal.matches('.mp-overlay') ? 0 : 800;
    if (now - (seen.get(modal) || -1e9) < 350 || now - (b._dlgPressed || -1e9) < again
        || b.disabled || b.classList.contains('disabled')) return true;
    b._dlgPressed = now;
    // Leave the field first, as a mouse click would: some fields tidy their value then.
    // Quasar reports the blur from a timeout, so the click has to wait for it.
    if (document.activeElement && document.activeElement.blur) document.activeElement.blur();
    setTimeout(function () { b.click(); }, 60);
    return true;
  }
  function listOpen(t) {
    var f = t.closest('.custom-dropdown-field, .tw-search-wrap');
    return !!f && Array.from(f.querySelectorAll('.pf-dropdown, .tw-dropdown')).some(shown);
  }
  // The map's place search has the cursor from the start: it counts only once it has text.
  function searching(t) {
    return !!t.closest('.leaflet-control-geocoder') && !!(t.value || '').trim();
  }
  function menuOpen() {
    return Array.from(document.querySelectorAll('.q-menu')).some(shown);
  }
  // Text typed into a pick-from-list field but not picked would be lost by saving now.
  function unpicked(t) {
    return (t.value || '').trim() && !!t.closest('.custom-dropdown-field');
  }
  function sayUnpicked(t) {        // later: the list may still be on its way
    var text = t.value.trim();
    setTimeout(function () {
      if (t.value.trim() !== text || !shown(t) || listOpen(t) || !window.Quasar) return;
      Quasar.Notify.create({type: 'warning', position: 'bottom',
        message: '“' + text + '” is not in the list. Pick an entry or empty the field.'});
    }, 500);
  }
  function stop(e) { e.preventDefault(); e.stopImmediatePropagation(); }

  document.addEventListener('pointerdown', function () { tabbed = false; }, true);
  document.addEventListener('keydown', function (e) {
    var wasTabbed = tabbed;
    // A button reached with Tab stays reached with Tab while it is pressed, also twice.
    var again = wasTabbed && (e.key === 'Enter' || e.key === ' ') && e.target.closest && e.target.closest(CTRL);
    if (e.key !== 'Shift' && !again) tabbed = e.key === 'Tab';
    if (e.key !== 'Enter' && e.key !== 'Escape') return;
    var m = topModal(), t = e.target;
    if (!m || !t.closest) return;
    if (e.key === 'Escape') {
      if (searching(t)) { t.blur(); stop(e); return; }
      if (listOpen(t)) { t.blur(); stop(e); return; }    // first only the list
      if (!m.querySelector('.""" + ESC + """') || menuOpen()) return;
      stop(e); press(m, '""" + ESC + """');
      return;
    }
    // These take Enter themselves, before the listener below: the place search, even an
    // empty one, and a focused button or checkbox.
    var c = t.closest(CTRL) || (!searching(t) && t.closest('.leaflet-control-geocoder'));
    if (!c || t.closest('.q-menu') || (wasTabbed && m.contains(c))) return;
    if (!m.querySelector('.""" + ENTER + """')) return;
    stop(e);
    if (!e.repeat) press(m, '""" + ENTER + """');
  }, true);

  // Bubbling: everything that has its own use for Enter has already had it.
  document.addEventListener('keydown', function (e) {
    if (e.key !== 'Enter' || e.repeat || e.isComposing || e.defaultPrevented) return;
    var m = topModal(), t = e.target;
    if (!m || !t.closest) return;
    if (t.closest(CTRL) || t.closest('textarea, .q-select, .q-menu') || searching(t)
        || t.isContentEditable) return;
    if ((t.value || '').trim() && t.closest('.tw-search-wrap')) return;
    if (unpicked(t)) { sayUnpicked(t); return; }
    if (press(m, '""" + ENTER + """')) e.preventDefault();
  });
})();
</script>"""
