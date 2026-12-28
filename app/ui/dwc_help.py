"""Help mode: the "?" in the header marks every Darwin Core field, every panel that stands for
a Darwin Core class, and the tabs and modes. Pointing at a tab says what it is for (``TABS``);
pointing at a field or panel shows the standard's own definition, examples and a
link to its entry in the official list of terms.

All of it runs in the browser, on the labels the fields carry, so a form needs nothing
extra. It works like the help of TaxonWorks (app/assets/javascripts/workbench/help.js and
stylesheets/base/help.scss @ 897f385): shaded page, bright fields with a bubble each, one
text at a time, a click beside the fields or Alt+Shift+/ ends it. ``LABELS`` maps a field's
label to its term, ``SHEET_LABELS`` a row of the read-only Records pages, ``CLASSES`` a panel
heading to its class; a value shown without a label carries its term itself (``mark``).
``explain`` gives any other element a text of its own.
``app/static/dwc_terms.json`` holds the official texts (rebuild it with
``scripts/build_dwc_terms.py`` after adding a term here).
"""
from __future__ import annotations

import json
from pathlib import Path

from app.services.table_export import FIELDS, MEDIA_FIELD, is_darwin_core

# Labels that are not the term's own name.
_LABELS = {
    "latitude": "decimalLatitude",
    "longitude": "decimalLongitude",
    "uncertainty m": "coordinateUncertaintyInMeters",
    "elev min m": "minimumElevationInMeters",
    "elev max m": "maximumElevationInMeters",
    "identifier *": "catalogNumber",
    "individuals": "individualCount",
    "qualifier": "identificationQualifier",
    "Qualifier": "identificationQualifier",
    "remarks": "identificationRemarks",
    "Relationship": "relationshipOfResource",
}
# Fields labelled with the term itself.
_TERMS = """
basisOfRecord catalogNumber collectionCode country county dateIdentified disposition
eventDate fieldNumber habitat identifiedBy individualCount institutionCode island lifeStage
locality materialEntityRemarks municipality occurrenceRemarks otherCatalogNumbers preparations recordedBy
samplingProtocol sex stateProvince typeStatus verbatimEventDate verbatimIdentification
verbatimLabel verbatimLocality
""".split()

LABELS = {**_LABELS, **{t: t for t in _TERMS}}

# Rows of the read-only specimen and event pages in Records (record_sheet.py).
SHEET_LABELS = {
    "Preparation": "preparations",
    "Life stage": "lifeStage",
    "Disposition": "disposition",
    "Basis of record": "basisOfRecord",
    "Other catalog #s": "otherCatalogNumbers",
    "Remarks": "materialEntityRemarks",
    "Individuals": "individualCount",
    "Occurrence remarks": "occurrenceRemarks",
    "Country": "country",
    "State / province": "stateProvince",
    "County": "county",
    "Municipality": "municipality",
    "Island": "island",
    "Elevation": "minimumElevationInMeters",
    "Verbatim elevation": "verbatimElevation",
    "Verbatim locality": "verbatimLocality",
    "Verbatim date": "verbatimEventDate",
    "Original label": "verbatimLabel",
    "Field number": "fieldNumber",
    "Date": "eventDate",
    "Collected by": "recordedBy",
    "Habitat": "habitat",
    "Sampling protocol": "samplingProtocol",
    "Life stages": "lifeStage",
    "Identified by": "identifiedBy",
    "Identified as": "verbatimIdentification",
    "Identification remarks": "identificationRemarks",
}
# Panel headings, in lower case and without a count → the class whose terms the panel holds.
CLASSES = {
    "collection object": "MaterialEntity",
    "collection objects": "MaterialEntity",
    "collection objects to be labeled": "MaterialEntity",
    "in the collection": "MaterialEntity",
    "field occurrence": "Occurrence",
    "identifications": "Identification",
    "set identification": "Identification",
    "name": "Taxon",
    "collecting event": "Event",
    "place": "Location",
    "location": "Location",
    "biological associations": "ResourceRelationship",
}
# What each tab and Digitize mode is for, by its label.
TABS = {
    "Overview": "Your collection in figures, and health checks of your names: identifications under invalid "
        "names, and broken links between names.",
    "Digitization": "Enter new collection objects with their identification, collecting event "
        "and biological associations.",
    "Standard": "For collection objects with no digital record, no identifier, but otherwise all labels. "
        "Nothing is added to the print queue. Use pre-printed identifier labels",
    "Mounting Session": "For collection objects without labels and no digital record. "
        "Everything is added to the print queue.",
    "Digitize other Collection": "For collection objects without a digital record and either no identifier "
        "or a numbering system distinct from yours. Use for material in other collections.",
    "Field occurrence": "For what you saw but did not collect. It gets an identification and a "
        "collecting event like a collection object, but no catalog number and no labels. The host of a "
        "collection object is entered with the collection object, under Biological Associations.",
    "Records": "Look up, correct or reprint one collection object or collecting event that is already "
        "saved.",
    "Explore": "Search and filter the whole database: as a checklist, as events, on a map or "
        "as statistics.",
    "Import / Export": "Import from a CSV file, in two ways, or write records into a table of your own.",
    "Import & Assign": "For collection objects with digital record outside of this system, but no "
        "identifier. Import records from a CSV file while assigning physical identifier labels.",
    "Bulk import": "Import a whole file at once. Every row is checked first and problems are "
        "listed; nothing is saved until you start the import. Collection objects need a catalog number.",
    "Export": "Write records into an Excel or CSV file, with the columns, headings and order you "
        "choose. Nothing in the database is changed.",
    "Batch tools": "Change many collection objects at once: give them an updated identification, set their "
        "disposition, mark them as confidential, or move them to another collection. Put them together from Explore, from a permit, project or loan, or one by one.",
    "Taxonomy": "View & manage the taxon names in your database.",
    "Labels": "The print queue, new identifier labels, and other print services.",
    "Permits/Projects/Loans": "Collection objects collected or sent under a permit, or belonging to a project: "
        "what is covered, how full the limits are, and a report. And loans: what is still out, "
        "and what others lent to you.",
    "TaxonWorks": "Export to TaxonWorks and track divergence between both databases.",
    "Controlled Vocabularies": "The lists behind the choice fields: people, collections, "
        "places, preparations and more. Correct entries or merge duplicates.",
}
# Terms given to ``mark`` or found by a placeholder, beyond those above.
_UNLABELLED = {"scientificName", *(f for f in (*FIELDS, MEDIA_FIELD) if is_darwin_core(f))}
USED = {*LABELS.values(), *SHEET_LABELS.values(), *CLASSES.values(), *_UNLABELLED}


def explain(element, title: str, *paragraphs: str):
    """Give an element of the page its own text behind the "?", for what is no Darwin Core term."""
    element._props["data-help"] = title
    element._props["data-help-text"] = "\n".join(paragraphs)
    element.update()
    return element


def mark(term: str, html: str) -> str:
    """``html`` — a value shown without a label — carrying its term; nothing stays nothing."""
    if term not in USED:
        raise ValueError(f"{term} has no text in dwc_terms.json")
    return f'<span data-dwc-term="{term}">{html}</span>' if html else ""


TERMS = json.loads(
    (Path(__file__).parents[1] / "static" / "dwc_terms.json").read_text("utf-8"))["terms"]

HEAD_HTML = """<style>
#dwc-shade { position: fixed; inset: 0; z-index: 9400; background: #222; opacity: .6; }
.dwc-help .dwc-help-btn { background: var(--tp-secondary) !important; color: var(--tp-on-fill) !important; }
.dwc-bubble { position: fixed; z-index: 9410; width: 16px; height: 16px; border-radius: 50%;
              font: 700 11px/16px sans-serif; text-align: center; cursor: help;
              background: var(--tp-secondary); color: var(--tp-on-fill); transition: opacity .1s; }
.dwc-pop-open .dwc-bubble:not(.dwc-bubble-on) { opacity: 0; }
.dwc-pop-open .q-tooltip { display: none; }
#dwc-pop { position: fixed; z-index: 9500; display: none; width: 340px; padding: 10px 14px;
           border-radius: 8px; border: 1px solid var(--tp-base-border);
           border-left: 3px solid var(--tp-secondary); background: var(--tp-base-foreground);
           color: var(--tp-base-content); font-size: 13px; line-height: 1.45;
           box-shadow: 0 6px 24px var(--tp-shadow); }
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
  const HEADINGS = '.section-label, .ce-title, .rsheet-hd';
  let shade, pop, timer, hideTimer, current, bubbles = new Map();

  function fields(){
    const found = new Map();
    const put = (el, term) => found.set(
      el.closest('.custom-dropdown-field, .tw-search-wrap') || el.closest('.q-field'), term);
    document.querySelectorAll('.q-field__label, .pf-selected-label').forEach(l => {
      const t = l.textContent.trim();
      if (Object.hasOwn(DATA.labels, t)) put(l, DATA.labels[t]); });
    document.querySelectorAll('.rsheet-grid dt').forEach(l => {
      const t = l.textContent.trim();
      if (Object.hasOwn(DATA.sheet, t)) found.set(l, DATA.sheet[t]); });
    document.querySelectorAll(HEADINGS).forEach(l => {
      const t = l.textContent.trim().toLowerCase().replace(/ \\(\\d+\\)$/, '');
      if (Object.hasOwn(DATA.classes, t)) found.set(l, DATA.classes[t]); });
    document.querySelectorAll('.q-tab, .seg-btn').forEach(e => {   // text = icon name + label
      if (e.closest('.no-tab-help')) return;      // Settings: categories named like tabs
      const t = Object.keys(DATA.tabs).find(k => e.textContent.trim().endsWith(k));
      if (t) found.set(e, 'tab:' + t); });
    document.querySelectorAll('[data-dwc-term]').forEach(e => found.set(e, e.dataset.dwcTerm));
    document.querySelectorAll('[data-help]').forEach(e =>     // Quasar gives it to the input
      found.set(e.matches('input, textarea') && e.closest('.q-field') || e, 'help:'));
    document.querySelectorAll(PLACEHOLDERS).forEach(i => put(i, 'scientificName'));
    found.delete(null);
    return found;
  }
  // What is lit: the text of a heading, label + value of a row, a plain value line by line.
  function boxes(f){
    if (f.matches(HEADINGS)) {
      const range = document.createRange(); range.selectNodeContents(f);
      return [range.getBoundingClientRect()];
    }
    if (f.matches('[data-dwc-term]')) return [...f.getClientRects()];
    const r = f.getBoundingClientRect();
    if (f.tagName !== 'DT') return [r];
    const v = f.nextElementSibling.getBoundingClientRect();
    return [new DOMRect(r.left, r.top, v.right - r.left, Math.max(r.bottom, v.bottom) - r.top)];
  }
  // Not behind the header, a sticky bar or a dialog, nor scrolled out of the window.
  function inSight(f, r){
    if (!r || !r.width || !r.height) return false;
    const top = document.elementsFromPoint(r.left + r.width / 2, r.top + r.height / 2)
      .find(e => e !== shade && e !== pop && !e.classList.contains('dwc-bubble')
                 && !(pop && pop.contains(e)));
    return !!top && (f.contains(top) || top.contains(f) && !top.matches('.q-dialog__backdrop'));
  }
  // The window minus the holes, as rectangles that do not overlap: one band per stretch
  // between two edges.
  function around(holes){
    const h = holes.map(r => [Math.floor(r.left), Math.floor(r.top), Math.ceil(r.right),
                              Math.ceil(r.bottom)]).sort((a, b) => a[0] - b[0]);
    const ys = [...new Set([0, innerHeight, ...h.flatMap(r => [r[1], r[3]])])]
      .filter(y => y >= 0 && y <= innerHeight).sort((a, b) => a - b);
    let path = '';
    for (let i = 0; i + 1 < ys.length; i++) {
      const rect = (a, b) => { if (b > a) path += `M${a} ${ys[i]}H${b}V${ys[i+1]}H${a}Z`; };
      let x = 0;
      for (const [l, t, r, b] of h) if (t <= ys[i] && b >= ys[i+1]) { rect(x, l); x = Math.max(x, r); }
      rect(x, innerWidth);
    }
    return path || 'M0 0Z';
  }
  // The shade has a hole over each explained field, open choice list and the ? button, so
  // they stay bright and usable whatever stacking context they sit in. Under a dialog the
  // button gets none: a click there would close the dialog.
  function draw(){
    if (!timer) return;
    const holes = [], seen = new Set();
    for (const [f, term] of fields()) {
      const rects = boxes(f), r = rects[0];
      if (!inSight(f, f.tagName === 'DT' ? f.getBoundingClientRect() : r)) continue;
      seen.add(f); holes.push(...rects);
      let b = bubbles.get(f);
      if (!b) {
        b = document.createElement('div'); b.className = 'dwc-bubble'; b.textContent = '?';
        b.addEventListener('mouseenter', () => { clearTimeout(hideTimer); show(f); });
        b.addEventListener('mouseleave', leave);
        document.body.append(b); bubbles.set(f, b);
      }
      b.dataset.dwc = term;
      const [x, y] = f.matches('.q-tab, .seg-btn') ? [r.right - 15, r.top - 5]
        : f.matches(HEADINGS) ? [r.right - 3, r.top - 11]
        : f.tagName === 'DT' ? [r.left - 17, (r.top + r.bottom) / 2 - 8]
        : f.matches('[data-dwc-term]') ? [r.left - 8, r.top - 12]     // plain text: stay off it
        : [r.left - 8, r.top - 8];
      b.style.left = x + 'px'; b.style.top = y + 'px';
    }
    for (const [f, b] of bubbles) if (!seen.has(f)) {
      b.remove(); bubbles.delete(f); if (f === current) hide(); }
    document.querySelectorAll('.dwc-help-btn').forEach(b => {
      const r = b.getBoundingClientRect(); if (inSight(b, r)) holes.push(r); });
    document.querySelectorAll('.q-menu, .pf-dropdown, .tw-dropdown').forEach(m => {
      if (m.getClientRects().length) holes.push(m.getBoundingClientRect()); });
    shade.style.clipPath = `path("${around(holes)}")`;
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
    const b = bubbles.get(f), term = b.dataset.dwc, d = DATA.terms[term],
          own = term === 'help:' && (f.dataset.help ? f : f.querySelector('[data-help]')).dataset,
          tab = own ? own.help : term.startsWith('tab:') && term.slice(4);
    hide();
    if (!pop) {
      pop = document.createElement('div'); pop.id = 'dwc-pop'; document.body.append(pop);
      pop.addEventListener('mouseenter', () => clearTimeout(hideTimer));
      pop.addEventListener('mouseleave', leave);
    }
    const line = (tag, text, cls) => { const e = document.createElement(tag);
      e.textContent = text; if (cls) e.className = cls; pop.append(e); return e; };
    pop.replaceChildren();
    line('b', tab || d.prefix + ':' + term + (/^[A-Z]/.test(term) ? ' (class)' : ''));
    if (own) own.helpText.split('\\n').forEach(t => line('p', t));
    else line('p', tab ? DATA.tabs[tab] : d.definition);
    pop.style.width = own ? '460px' : '';
    if (!tab && d.examples) {
      const all = d.examples.split(/; (?=`)/);
      line('p', 'Examples: ' + all.slice(0, 4).join('; ').replaceAll('`', '')
                + (all.length > 4 ? ' …' : ''), 'ex');
    }
    if (!tab) {
      const a = line('a', 'Darwin Core list of terms ↗');
      a.href = 'https://dwc.tdwg.org/list/#' + d.prefix + '_' + term;
      a.target = '_blank'; a.rel = 'noopener';
    }
    pop.style.display = 'block'; current = f;
    b.classList.add('dwc-bubble-on'); root.classList.add('dwc-pop-open');
    place();
  }
  function place(){
    const r = boxes(current)[0], h = pop.offsetHeight;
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
    shade.addEventListener('click', e => {
      draw();                                      // a list may have opened just now
      if (document.elementFromPoint(e.clientX, e.clientY) === shade) toggle();
    });
    document.body.append(shade); root.classList.add('dwc-help');
    timer = setInterval(draw, 400); draw();
  }
  document.addEventListener('scroll', () => requestAnimationFrame(draw), true);
  addEventListener('resize', draw);
  // A choice list opens on a click or a key: do not leave it dark until the next round.
  for (const event of ['click', 'keyup'])
    addEventListener(event, () => [50, 200].forEach(ms => setTimeout(draw, ms)), true);
  addEventListener('keydown', e => {
    if (e.altKey && e.shiftKey && (e.code === 'Slash' || e.key === '?')) {
      e.preventDefault(); toggle();
    } else if (timer && e.key === 'Escape') { e.stopImmediatePropagation(); toggle(); }
  }, true);
  return { toggle };
})();
</script>""".replace("__DATA__", json.dumps(
    {"labels": LABELS, "sheet": SHEET_LABELS, "classes": CLASSES, "tabs": TABS, "terms": TERMS}, ensure_ascii=False).replace("</", "<\\/"))
