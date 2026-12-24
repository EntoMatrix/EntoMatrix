"""Help mode: the "?" in the header marks every Darwin Core field; pointing at one shows the
standard's own definition, examples and a link to its entry in the Darwin Core reference.

All of it runs in the browser, on the labels the fields carry, so a form needs nothing
extra. It works like the help of TaxonWorks (app/assets/javascripts/workbench/help.js and
stylesheets/base/help.scss @ 897f385): shaded page, bright fields with a bubble each, one
text at a time, a click beside the fields or Alt+Shift+/ ends it. ``LABELS`` maps a label to its term; ``app/static/dwc_terms.json`` holds the official
texts (rebuild it with ``scripts/build_dwc_terms.py`` after adding a term here).
"""
from __future__ import annotations

import json
from pathlib import Path

# Labels that are not the term's own name.
_LABELS = {
    "latitude": "decimalLatitude",
    "longitude": "decimalLongitude",
    "uncertainty m": "coordinateUncertaintyInMeters",
    "elev min m": "minimumElevationInMeters",
    "elev max m": "maximumElevationInMeters",
    "identifier *": "catalogNumber",
    "specimens": "individualCount",
    "qualifier": "identificationQualifier",
    "Qualifier": "identificationQualifier",
    "remarks": "identificationRemarks",
    "Relationship": "relationshipOfResource",
}
# Fields labelled with the term itself.
_TERMS = """
basisOfRecord catalogNumber collectionCode country county dateIdentified disposition
eventDate fieldNumber habitat identifiedBy individualCount institutionCode island lifeStage
locality materialEntityRemarks municipality otherCatalogNumbers preparations recordedBy
samplingProtocol sex stateProvince typeStatus verbatimEventDate verbatimIdentification
verbatimLabel verbatimLocality
""".split()

LABELS = {**_LABELS, **{t: t for t in _TERMS}}
TERMS = json.loads(
    (Path(__file__).parents[1] / "static" / "dwc_terms.json").read_text("utf-8"))["terms"]

HEAD_HTML = """<style>
#dwc-shade { position: fixed; inset: 0; z-index: 9400; background: #222; opacity: .6; }
.dwc-help .dwc-help-btn { background: var(--tp-secondary) !important; color: #fff !important; }
.dwc-bubble { position: fixed; z-index: 9410; width: 20px; height: 20px; border-radius: 50%;
              font: 700 12px/20px sans-serif; text-align: center; cursor: help;
              background: var(--tp-secondary); color: #fff; transition: opacity .1s; }
.dwc-pop-open .dwc-bubble:not(.dwc-bubble-on) { opacity: 0; }
.dwc-pop-open .q-tooltip { display: none; }
#dwc-pop { position: fixed; z-index: 9500; display: none; width: 340px; padding: 10px 14px;
           border-radius: 8px; border: 1px solid var(--tp-base-border);
           border-left: 3px solid var(--tp-secondary); background: var(--tp-base-foreground);
           color: var(--tp-base-content); font-size: 13px; line-height: 1.45;
           box-shadow: 0 6px 24px rgba(0,0,0,.35); }
#dwc-pop b { font-size: 14px; }
#dwc-pop p { margin: 4px 0; }
#dwc-pop .ex { color: var(--tp-base-soft); overflow-wrap: anywhere; }
#dwc-pop a { color: var(--tp-secondary); font-weight: 500; }
</style>
<script>
window.dwcHelp = (function(){
  const DATA = __DATA__, root = document.documentElement;
  const PLACEHOLDERS = ['Enter genus', 'Type plant', 'Correct the taxon']
    .map(t => `input[placeholder^="${t}"]`).join(', ');
  let shade, pop, timer, hideTimer, current, bubbles = new Map();

  function fields(){
    const found = new Map();
    const put = (el, term) => found.set(
      el.closest('.custom-dropdown-field, .tw-search-wrap') || el.closest('.q-field'), term);
    document.querySelectorAll('.q-field__label, .pf-selected-label').forEach(l => {
      const t = l.textContent.trim();
      if (Object.hasOwn(DATA.labels, t)) put(l, DATA.labels[t]); });
    document.querySelectorAll(PLACEHOLDERS).forEach(i => put(i, 'scientificName'));
    found.delete(null);
    return found;
  }
  // Not behind the header, a sticky bar or a dialog, nor scrolled out of the window.
  function inSight(f, r){
    if (!r.width || !r.height) return false;
    const top = document.elementsFromPoint(r.left + r.width / 2, r.top + r.height / 2)
      .find(e => e !== shade && e !== pop && !e.classList.contains('dwc-bubble')
                 && !(pop && pop.contains(e)));
    return !!top && (f.contains(top) || top.contains(f) && !top.matches('.q-dialog__backdrop'));
  }
  // The shade has a hole over each explained field (and the ? button), so they stay bright
  // and usable whatever stacking context they sit in.
  function draw(){
    if (!timer) return;
    const holes = [], seen = new Set();
    const hole = r => holes.push(`M${r.left} ${r.top}H${r.right}V${r.bottom}H${r.left}Z`);
    for (const [f, term] of fields()) {
      const r = f.getBoundingClientRect();
      if (!inSight(f, r)) continue;
      seen.add(f); hole(r);
      let b = bubbles.get(f);
      if (!b) {
        b = document.createElement('div'); b.className = 'dwc-bubble'; b.textContent = '?';
        b.addEventListener('mouseenter', () => { clearTimeout(hideTimer); show(f); });
        b.addEventListener('mouseleave', leave);
        document.body.append(b); bubbles.set(f, b);
      }
      b.dataset.dwc = term;
      b.style.left = (r.left - 9) + 'px'; b.style.top = (r.top - 9) + 'px';
    }
    for (const [f, b] of bubbles) if (!seen.has(f)) {
      b.remove(); bubbles.delete(f); if (f === current) hide(); }
    document.querySelectorAll('.dwc-help-btn').forEach(b => hole(b.getBoundingClientRect()));
    shade.style.clipPath =
      `path(evenodd, "M0 0H${innerWidth}V${innerHeight}H0Z${holes.join('')}")`;
    if (current) place();
  }
  function hide(){
    clearTimeout(hideTimer);
    if (pop) pop.style.display = 'none';
    current = null; root.classList.remove('dwc-pop-open');
    bubbles.forEach(b => b.classList.remove('dwc-bubble-on'));
  }
  // Late enough to reach the link in the box.
  function leave(){ clearTimeout(hideTimer); hideTimer = setTimeout(hide, 250); }
  function show(f){
    const b = bubbles.get(f), term = b.dataset.dwc, d = DATA.terms[term];
    hide();
    if (!pop) {
      pop = document.createElement('div'); pop.id = 'dwc-pop'; document.body.append(pop);
      pop.addEventListener('mouseenter', () => clearTimeout(hideTimer));
      pop.addEventListener('mouseleave', leave);
    }
    const line = (tag, text, cls) => { const e = document.createElement(tag);
      e.textContent = text; if (cls) e.className = cls; pop.append(e); return e; };
    pop.replaceChildren();
    line('b', 'dwc:' + term);
    line('p', d.definition);
    if (d.examples) {
      const all = d.examples.split(/; (?=`)/);
      line('p', 'Examples: ' + all.slice(0, 4).join('; ').replaceAll('`', '')
                + (all.length > 4 ? ' …' : ''), 'ex');
    }
    const a = line('a', 'Darwin Core reference ↗');
    a.href = 'https://dwc.tdwg.org/terms/#dwc:' + term; a.target = '_blank'; a.rel = 'noopener';
    pop.style.display = 'block'; current = f;
    b.classList.add('dwc-bubble-on'); root.classList.add('dwc-pop-open');
    place();
  }
  function place(){
    const r = current.getBoundingClientRect(), h = pop.offsetHeight;
    pop.style.left = Math.max(8, Math.min(r.left, innerWidth - pop.offsetWidth - 8)) + 'px';
    pop.style.top = (r.bottom + 6 + h < innerHeight ? r.bottom + 6 : Math.max(8, r.top - h - 6)) + 'px';
  }
  function toggle(){
    if (timer) {
      clearInterval(timer); timer = null; hide(); shade.remove();
      bubbles.forEach(b => b.remove()); bubbles.clear(); root.classList.remove('dwc-help');
      return;
    }
    shade = document.createElement('div'); shade.id = 'dwc-shade';
    shade.addEventListener('click', toggle);
    document.body.append(shade); root.classList.add('dwc-help');
    timer = setInterval(draw, 400); draw();
  }
  document.addEventListener('scroll', () => requestAnimationFrame(draw), true);
  addEventListener('resize', draw);
  addEventListener('keydown', e => {
    if (e.altKey && e.shiftKey && (e.code === 'Slash' || e.key === '?')) {
      e.preventDefault(); toggle();
    } else if (timer && e.key === 'Escape') { e.stopImmediatePropagation(); toggle(); }
  }, true);
  return { toggle };
})();
</script>""".replace("__DATA__", json.dumps(
    {"labels": LABELS, "terms": TERMS}, ensure_ascii=False).replace("</", "<\\/"))
