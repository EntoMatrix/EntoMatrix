"""Enter in a select with typed input (`ui.select(with_input=True)`): takes the highlighted row and
goes on to the next field, as in our own dropdowns (`person_field._NAV_SCRIPT`). Quasar alone
highlights nothing. Plain fixed lists are untouched."""
from __future__ import annotations

HEAD_HTML = """<script>
(function(){
  var FOCUS_CLS = 'q-manual-focusable--focused';
  function openMenu(){
    var menus = document.querySelectorAll('.q-menu');
    for (var i=0;i<menus.length;i++){
      var s = window.getComputedStyle(menus[i]);
      if (s.display!=='none' && s.visibility!=='hidden' && s.opacity!=='0') return menus[i];
    }
    return null;
  }
  function visibleItems(menu){
    var items = menu.querySelectorAll('.q-item--clickable');
    if (items.length===0) items = menu.querySelectorAll('.q-item');
    var out=[];
    for (var j=0;j<items.length;j++){
      var s=window.getComputedStyle(items[j]);
      if (s.display!=='none' && s.visibility!=='hidden') out.push(items[j]);
    }
    return out;
  }
  // The row Enter takes. With `exact-first` (taxon names, sorted by rank) the very name typed:
  // "Curculio" must not give Curculionidae.
  function best(qs, vis){
    var typed = ((qs.querySelector('input') || {}).value || '').trim().toLowerCase();
    return (qs.classList.contains('exact-first') && typed &&
            vis.find(function(it){ return (it.textContent.trim().toLowerCase() + ' ').startsWith(typed + ' '); })) || vis[0];
  }
  // Highlight the row Enter will take, so it is seen (Quasar leaves nothing highlighted until
  // ArrowDown). The list may be drawn, or drawn again, later than this: looked at for a second.
  var arrowed = false, typed = 0;
  function mark(qs){
    var m = openMenu(); if (!m) return;
    var vis = visibleItems(m); if (!vis.length) return;
    var on = vis.filter(function(it){ return it.classList.contains(FOCUS_CLS); });
    var row = best(qs, vis);
    if (qs.classList.contains('exact-first') ? arrowed || (on.length === 1 && on[0] === row) : on.length) return;
    on.forEach(function(it){ it.classList.remove(FOCUS_CLS); });
    row.classList.add(FOCUS_CLS);
    if (row !== vis[0]) row.scrollIntoView({block: 'nearest'});
  }
  document.addEventListener('input', function(e){
    var qs = e.target && e.target.closest && e.target.closest('.q-select--with-input');
    if (!qs) return;
    arrowed = false;
    var mine = ++typed;
    [60, 150, 300, 600, 1000].forEach(function(ms){
      setTimeout(function(){ if (mine === typed && qs.contains(document.activeElement)) mark(qs); }, ms); });
  }, true);
  document.addEventListener('keydown', function(e){
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') arrowed = true;
  }, true);
  // Enter: take the highlighted option (else the first visible), then advance
  // focus to the next field — the same "type → Enter → next" flow as the
  // custom dropdowns.
  document.addEventListener('keydown', function(e){
    if (e.key !== 'Enter') return;
    var active = document.activeElement;
    var qs = active && active.closest && active.closest('.q-select--with-input');
    if (!qs) return;
    var m = openMenu(); if (!m) return;
    var vis = visibleItems(m); if (!vis.length) return;
    var target = (!qs.classList.contains('exact-first') || arrowed) && vis.find(function(it){return it.classList.contains(FOCUS_CLS);}) || best(qs, vis);
    e.preventDefault(); e.stopPropagation();
    target.click();
    setTimeout(function(){
      var FOCUSABLE = 'a[href], button:not([disabled]), input:not([disabled]), ' +
        'select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';
      var all = Array.from(document.querySelectorAll(FOCUSABLE)).filter(function(el){
        var s = window.getComputedStyle(el);
        return el.tabIndex>=0 && el.getClientRects().length>0 && s.visibility!=='hidden';
      });
      var last=-1;
      for (var k=0;k<all.length;k++){ if (qs.contains(all[k])) last=k; }
      if (last>=0 && last+1<all.length) all[last+1].focus();
    }, 30);
  }, true);
})();
</script>"""
