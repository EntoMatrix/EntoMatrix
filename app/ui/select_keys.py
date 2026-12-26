"""Enter in a select with typed input (`ui.select(with_input=True)`): takes the highlighted row and
goes on to the next field, as in our own dropdowns (`person_field._NAV_SCRIPT`). Quasar alone
highlights nothing. Plain fixed lists are untouched.

The highlight is Quasar's own, set through the component and never painted on, so there is always
one, and the arrow keys and the mouse go on from it."""
from __future__ import annotations

HEAD_HTML = """<script>
(function(){
  // chose: since the last typing, the user went to a row by key or mouse. A highlight alone does
  // not say so: Quasar goes to the row of the old value by itself, sometimes late.
  var chose = false, typed = 0, wheeled = 0, scrolled = false;      // scrolled: by hand, so we do not
  function list(el){
    var qs = el && el.closest && el.closest('.q-select--with-input');
    // Quasar gives the element no id, so the component is found by its element.
    var comp = qs && Object.values(mounted_app.$refs).find(function(c){ return c && c.$el === qs; });
    var q = comp && comp.$refs && comp.$refs.qRef;
    return q && q.setOptionIndex ? {qs: qs, comp: comp, q: q, exact: qs.classList.contains('exact-first')} : null;
  }
  function isOpen(l){ return !!l.qs.querySelector('[aria-expanded=true]'); }
  // The first row, or with `exact-first` (taxon names, sorted by rank) the very name typed:
  // "Curculio" must not give Curculionidae.
  function textOf(l){ return ((l.qs.querySelector('input') || {}).value || '').trim().toLowerCase(); }
  function best(l, options){
    var text = textOf(l);
    if (!l.exact || !text) return 0;
    return Math.max(0, options.findIndex(function(o){
      return (String(o.label).trim().toLowerCase() + ' ').startsWith(text + ' '); }));
  }
  function light(l){
    l.q.setOptionIndex(0);
    if (!scrolled) l.q.scrollTo(0);     // Quasar shows the old value's row
  }
  // Quasar drops a scroll that meets another one, so later looks ask again.
  function inSight(l){
    var row = document.getElementById(l.qs.getAttribute('for') + '_0'), menu = row && row.closest('.q-menu');
    if (!menu) return false;
    var r = row.getBoundingClientRect(), m = menu.getBoundingClientRect();
    return r.top >= m.top - 1 && r.bottom <= m.bottom + 1;
  }
  function mark(l){
    var options = l.comp.filteredOptions, now = l.q.getOptionIndex();
    if (!options.length || chose || (now >= 0 && !(l.exact && textOf(l)))) return;
    var row = best(l, options);
    if (row && scrolled) {              // no row moves away under the hand
      if (now !== row) l.q.setOptionIndex(row);
    } else if (row) {                   // the very name goes to the top, however long the list
      l.comp.filteredOptions = [options[row]].concat(options.filter(function(o, i){ return i !== row; }));
      l.comp.$nextTick(function(){ if (!chose && !scrolled && isOpen(l)) light(l); });
    } else if (now !== 0 || !(scrolled || inSight(l))) light(l);
  }
  // Highlight the row Enter will take. The list may be drawn, or drawn again, later than the
  // first look, which takes the highlight away: looked at for a second.
  document.addEventListener('input', function(e){
    var l = list(e.target); if (!l) return;
    chose = scrolled = false; clearTimeout(wheeled);
    var mine = ++typed;
    [60, 150, 300, 600, 1000].forEach(function(ms){ setTimeout(function(){
      if (mine === typed && l.qs.contains(document.activeElement) && isOpen(l)) mark(l);
    }, ms); });
  }, true);
  document.addEventListener('keydown', function(e){
    clearTimeout(wheeled);
    var l = list(document.activeElement);
    if (['ArrowDown', 'ArrowUp', 'PageDown', 'PageUp'].includes(e.key) ||
        (l && !textOf(l) && ['Home', 'End'].includes(e.key))) chose = true;
    // Quasar's Tab takes the highlighted row. Ours is no choice: Tab only completes when one row is
    // left (main.py).
    if (l && e.key === 'Tab' && !chose) l.q.setOptionIndex(-1);
  }, true);
  // The wheel brings another row under the resting mouse: that one is meant, not the one gone by.
  // Not every browser sends a mousemove for it.
  document.addEventListener('wheel', function(e){
    if (!e.target.closest || !e.target.closest('.q-menu')) return;
    scrolled = true;
    clearTimeout(wheeled);
    var look = function(again){
      var l = list(document.activeElement), row = document.elementFromPoint(e.clientX, e.clientY);
      if (!l || !isOpen(l)) return;                   // chosen or closed meanwhile
      row = row && row.closest('.q-menu .q-item');
      var mine = l.qs.getAttribute('for') + '_';      // a row of this list, not of one fading out
      var at = row && row.id.startsWith(mine) ? parseInt(row.id.slice(mine.length), 10) : -1;
      if (at >= 0) { chose = true; l.q.setOptionIndex(at); }
      if (again) wheeled = setTimeout(look, 60, again - 1);      // it may glide on
    };
    wheeled = setTimeout(look, 30, 8);
  }, {capture: true, passive: true});
  document.addEventListener('touchmove', function(e){
    if (e.target.closest && e.target.closest('.q-menu')) scrolled = true;
  }, {capture: true, passive: true});
  document.addEventListener('mousedown', function(e){
    clearTimeout(wheeled);
    if (!e.target.closest || !e.target.closest('.q-menu')) return;
    scrolled = true;                    // the scroll bar
    if (e.target.closest('.q-item')) chose = true;
  }, true);
  document.addEventListener('mousemove', function(e){       // not when only the list moves under the mouse
    if (!e.target.closest || !e.target.closest('.q-menu .q-item')) return;
    if (e.movementX || e.movementY) { chose = true; clearTimeout(wheeled); }
    else if (list(document.activeElement)) e.stopPropagation();       // else Quasar goes to that row
  }, true);
  // Enter: take the highlighted row (else the best), then go on to the next field, the same
  // "type → Enter → next" as in the custom dropdowns.
  document.addEventListener('keydown', function(e){
    if (e.key !== 'Enter') return;
    var l = list(document.activeElement);
    if (!l || !isOpen(l)) return;
    var now = l.q.getOptionIndex(), options = l.comp.filteredOptions;
    if (now < 0 || (l.exact && !chose && textOf(l))) {      // by the text as it is now
      options = l.comp.findFilteredOptions();
      now = best(l, options);
    }
    if (!options[now]) return;
    e.preventDefault(); e.stopPropagation();
    var mine = ++typed;
    chose = false;
    l.q.toggleOption(options[now]);
    setTimeout(function(){
      if (mine !== typed) return;         // typing again already
      var FOCUSABLE = 'a[href], button:not([disabled]), input:not([disabled]), ' +
        'select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';
      var all = Array.from(document.querySelectorAll(FOCUSABLE)).filter(function(el){
        var s = window.getComputedStyle(el);
        return el.tabIndex>=0 && el.getClientRects().length>0 && s.visibility!=='hidden';
      });
      var last=-1;
      for (var k=0;k<all.length;k++){ if (l.qs.contains(all[k])) last=k; }
      if (last>=0 && last+1<all.length) all[last+1].focus();
    }, 30);
  }, true);
})();
</script>"""
