"""Collection app — main UI.

Two tabs:
  • Overview — taxonomic health checks, the page the app opens on
  • Specimen Digitization — entry form + recent-specimens table
  • Taxonomy             — checklist tree with species / specimen counts

All DB access goes through app.services — no ORM queries in this file.
"""
from __future__ import annotations

import logging
import os
import sys

from app.ui import dwc_help, error_notice, form_section, ready_button, specimen_map, step_keys
from app.ui import dialog_keys, icons
from nicegui import ui, app, run
from fastapi.responses import HTMLResponse

from app.database import get_engine, get_session_factory
from app import config as app_config
from app.config import get_config, save_theme, start_names_path, start_times_path, media_dir
from app.services.taxa import genera_in_collection
from app.services.session_resume import RECONNECT_SECONDS

# Serve the managed media store so attached images/files render in the browser
# (range-request aware → also handles audio/video). Registered once at import.
app.add_media_files("/media", media_dir())
import app.services.db_safety as db_safety
import app.services.launcher as launcher
from app.ui.import_assign import build_import_assign_tab
from app.ui.controlled_vocab_tab import build_controlled_vocab_tab
from app.ui.batch_tab import build_batch_tab
from app.ui.settings_page import SCOPE as SETTINGS_SCOPE, build_settings_page
from app.ui.overview_tab import build_overview_tab
from app.ui.permits_tab import SCOPE as PERMITS_SCOPE, build_permits_tab
from app.ui.bulk_import_tab import build_bulk_import_tab
from app.ui.tw_sync_tab import build_tw_sync_tab
from app.ui.map_picker import add_map_assets
from app.ui.digitize_tab import build_digitize_tab
from app.ui.taxonomy_tab import build_taxonomy_tab
from app.ui.header_title import build_header_title
from app.ui.mode_row import build_mode_row
from app.ui.labels_tab import build_labels_tab
from app.ui.records_tab import build_records_tab
from app.ui.explore import build_explore_panel
import app.ui.record_summary as _record_summary
import app.ui.boot_screen as _boot_screen
import app.services.auto_shutdown as _auto_shutdown
import app.ui.theme_tokens as _theme_tokens
from app.ui.confirm_dialog import confirm as confirm_dialog

# ---------------------------------------------------------------------------
# Engine (module-level, created once)
# ---------------------------------------------------------------------------

error_notice.install()

_engine = get_engine()
_sf     = get_session_factory(_engine)


# Backfill parent-rank rows (family/subfamily/tribe/subtribe/genus/subgenus)
# for any species imported before this logic existed.  Idempotent.
with _sf() as _s:
    with _s.begin():
        from app.services.taxa import ensure_higher_taxa as _eht, seed_root_taxa as _srt
        _eht(_s)
        _srt(_s)


# ---------------------------------------------------------------------------
# Page
# ---------------------------------------------------------------------------

@app.get(_boot_screen.START_PATH, include_in_schema=False)
def start_page() -> HTMLResponse:
    """What the start-up splash switches to; it fetches index() and puts it under its rain."""
    _auto_shutdown.page_requested()
    return HTMLResponse(_boot_screen.start_document(_boot_screen.read_names(start_names_path())),
                        headers={"Cache-Control": "no-store"})


@ui.page("/", reconnect_timeout=RECONNECT_SECONDS)
def index(raining: bool = False):
    """The app. *raining*: fetched by the start page, which shows the start screen itself."""
    _auto_shutdown.page_requested()

    # ── dark mode (Quasar integration) ──────────────────────────────────
    dark_mode = ui.dark_mode()

    def _remember_theme(stored) -> None:
        # Copy the browser's choice into config.json for the start-up splash, a local
        # file that cannot read browser storage (boot_screen.py). No choice → "auto".
        # Called after the theme is applied: a file that cannot be written must not stop that.
        theme = stored if stored in ("dark", "light") else "auto"
        try:
            save_theme(theme)
        except OSError as exc:
            logging.getLogger(__name__).warning("Theme not saved: %s", exc)
            ui.notify(f"The theme could not be saved for the start-up screen: {exc}",
                      type="warning")

    async def _init_theme():
        is_dark, stored = await ui.run_javascript(
            "[document.documentElement.classList.contains('dark'),"
            " localStorage.getItem('tp-theme')]"
        )
        if is_dark:
            dark_mode.enable()
            theme_btn.props("icon=light_mode")
        else:
            dark_mode.disable()
            theme_btn.props("icon=dark_mode")
        _remember_theme(stored)

    async def _toggle_theme():
        is_dark = await ui.run_javascript("""
            const d = document.documentElement.classList.toggle('dark');
            localStorage.setItem('tp-theme', d ? 'dark' : 'light');
            return d;
        """)
        if is_dark:
            dark_mode.enable()
            theme_btn.props("icon=light_mode")
        else:
            dark_mode.disable()
            theme_btn.props("icon=dark_mode")
        _remember_theme("dark" if is_dark else "light")

    # ── Tab-to-complete on select dropdowns ─────────────────────────────
    # When a q-select is focused and the filtered dropdown has exactly one
    # visible item, Tab selects it instead of moving focus away.
    ui.add_head_html(dialog_keys.HEAD_HTML)
    ui.add_head_html(step_keys.HEAD_HTML)
    ui.add_head_html(form_section.CSS)
    ui.add_head_html(ready_button.CSS)
    ui.add_head_html(dwc_help.HEAD_HTML)
    ui.add_head_html(_record_summary.CSS)   # the shared record-summary styles
    ui.add_head_html("""
    <script>
    document.addEventListener('keydown', function(e) {
        if (e.key !== 'Tab') return;
        var active = document.activeElement;
        if (!active) return;
        var qSelect = active.closest('.q-select');
        if (!qSelect) return;
        // q-menu is position:fixed so offsetParent is always null — use computed style
        var menus = document.querySelectorAll('.q-menu');
        var openMenu = null;
        for (var i = 0; i < menus.length; i++) {
            var ms = window.getComputedStyle(menus[i]);
            if (ms.display !== 'none' && ms.visibility !== 'hidden' && ms.opacity !== '0') {
                openMenu = menus[i]; break;
            }
        }
        if (!openMenu) return;
        // Quasar renders only matched options as q-item--clickable in the open menu
        var items = openMenu.querySelectorAll('.q-item--clickable');
        if (items.length === 0) items = openMenu.querySelectorAll('.q-item');
        var visible = [];
        for (var j = 0; j < items.length; j++) {
            var s = window.getComputedStyle(items[j]);
            if (s.display !== 'none' && s.visibility !== 'hidden') visible.push(items[j]);
        }
        if (visible.length !== 1) return;
        e.preventDefault();
        e.stopPropagation();
        visible[0].click();
        // After Quasar processes the click (focus returns to q-select internals),
        // jump directly to the next focusable element after the entire q-select.
        setTimeout(function() {
            var FOCUSABLE = 'a[href], button:not([disabled]), input:not([disabled]), ' +
                'select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';
            var all = Array.from(document.querySelectorAll(FOCUSABLE)).filter(function(el) {
                var s = window.getComputedStyle(el);
                return el.tabIndex >= 0 && el.getClientRects().length > 0 && s.visibility !== 'hidden';
            });
            // Find the last focusable element that lives inside this q-select
            var lastInside = -1;
            for (var k = 0; k < all.length; k++) {
                if (qSelect.contains(all[k])) lastInside = k;
            }
            if (lastInside >= 0 && lastInside + 1 < all.length) {
                all[lastInside + 1].focus();
            }
        }, 30);
    }, true);
    </script>""")

    # ── Enter-to-select on filterable selects (identifier code field) ────
    # The custom person/vocab dropdowns auto-highlight their top match and let
    # Enter pick it + advance (person_field._NAV_SCRIPT). Native Quasar q-selects
    # with typed input (with_input=True — the identifier code picker) do NOT: no
    # option is highlighted and Enter does nothing. Mirror the custom behaviour so
    # the whole form is keyboard-drivable (type → Enter → next field). Scoped to
    # `.q-select--with-input` so plain fixed-list selects (sex, basisOfRecord,
    # lifeStage) are untouched.
    ui.add_head_html("""
    <script>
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
      // Highlight the first filtered option as the user types, so it is visibly the
      // one Enter will take (Quasar leaves nothing highlighted until ArrowDown).
      document.addEventListener('input', function(e){
        var qs = e.target && e.target.closest && e.target.closest('.q-select--with-input');
        if (!qs) return;
        setTimeout(function(){
          var m = openMenu(); if (!m) return;
          var vis = visibleItems(m); if (!vis.length) return;
          if (!vis.some(function(it){return it.classList.contains(FOCUS_CLS);}))
            vis[0].classList.add(FOCUS_CLS);
        }, 60);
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
        var target = vis.find(function(it){return it.classList.contains(FOCUS_CLS);}) || vis[0];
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
    </script>""")

    # ── Digitize single-card stepper: chip styling (arrow keys: step_keys) ───────
    # The stepper header (.tp-stepper-bar) is shown only in single-card mode.
    ui.add_head_html("""
    <style>
      .tp-step-chip {
        display:flex; align-items:center; gap:6px; cursor:pointer;
        padding:5px 12px; border-radius:999px; font-size:.85rem; font-weight:600;
        color:var(--tp-base-soft); background:var(--tp-base-foreground);
        border:1px solid var(--tp-base-border); user-select:none;
        transition:background .12s, color .12s, border-color .12s;
      }
      .tp-step-chip:hover { border-color:var(--tp-secondary);
                            color:var(--tp-base-content); }
      .tp-step-chip.active { background:var(--tp-secondary); color:#fff;
                             border-color:var(--tp-secondary); }
      .tp-step-num {
        display:inline-flex; align-items:center; justify-content:center;
        min-width:18px; height:18px; padding:0 2px; border-radius:50%;
        font-size:.72rem; background:rgba(0,0,0,.10);
      }
      .tp-step-chip.active .tp-step-num { background:rgba(255,255,255,.25); }
      .tp-step-chip.step-ok .tp-step-num { background:rgb(22,163,74); color:#fff; }
      .tp-step-chip.step-recommended .tp-step-num { box-shadow:0 0 0 2px var(--tp-warning); }
      .tp-step-chip.step-required .tp-step-num { box-shadow:0 0 0 2px var(--tp-danger); }
      .tp-step-sep { color:var(--tp-base-faint); opacity:.45; padding:0 2px; }
      /* Anchoring inside the Digitize tab. Quasar makes every tab panel a scroll
         container (.q-panel-parent overflow:hidden, .q-panel.scroll overflow:auto),
         and position:sticky then sticks to that never-scrolling box, i.e. not at all.
         `clip` still clips the slide transition but is NOT a scroll container; the
         panel's own overflow is lifted only for Digitize (:has), so no other tab
         changes behaviour. Measured on a bare NiceGUI page: without these two rules
         a sticky element scrolls away, with them it holds. */
      .tp-main-panels { overflow:clip !important; }
      /* One distance from the header to the first card, on every page. */
      .tp-main-panels > .q-panel > .q-tab-panel, .tp-sub-panel { padding-top:0 !important; }
      .tp-main-panels > .q-panel.scroll:has(.tp-dig-root) { overflow:visible !important; }
      /* Back/Next row and (single-card) Save bar: stay at the bottom of the window. */
      .tp-sticky-bar { position:sticky; bottom:0; z-index:5;
                       background:var(--tp-base-background);
                       border-top:1px solid var(--tp-base-border);
                       padding-top:.6rem; padding-bottom:.6rem; }
    </style>
    <script>
    // --tp-header-h: height of the fixed app header, for anything that sticks below it
    // (the Digitize check panel). The header grows/shrinks with the mode row.
    (function(){
      function bind(){
        var h = document.querySelector('.q-header');
        if (!h) { setTimeout(bind, 200); return; }
        var set = function(){ document.documentElement.style.setProperty(
          '--tp-header-h', h.offsetHeight + 'px'); };
        set();
        if (window.ResizeObserver) new ResizeObserver(set).observe(h);
      }
      bind();
    })();
    </script>""")

    # ── Favicons ─────────────────────────────────────────────────────────
    # One raster PNG for every surface — the browser tab AND the Chromium `--app`
    # window / taskbar icon. The SVG favicon was dropped deliberately: Chromium
    # prefers it when setting the Wayland window icon, and our vector silhouette
    # (beetle_blue.svg) sits ~41px left of centre, so the taskbar showed an
    # off-centre beetle. The PNG (the weevil of the loading screen: white woodcut weevil on a
    # black rounded square with a green rim) is centred — it is the icon we want
    # everywhere — and a sized PNG at a stable /static URL also gives Chromium
    # an unambiguous raster, so the app-window icon is deterministic (no monogram
    # placeholder while an SVG is rasterised). Cold-start icon determinism on
    # Wayland is additionally pinned via the window class → .desktop match; see
    # launcher.open_ui and desktop_entry.
    ui.add_head_html(
        '<link rel="icon" type="image/png" sizes="256x256" href="/static/collection_icon_green_rim.png">'
        '<link rel="apple-touch-icon" href="/static/collection_icon_green_rim.png">'
    )

    # ── Print-queue sheet preview (#37): styling + hover-highlight ───────
    # Hovering any data label highlights every data label with the same
    # identity (same collecting event AND biological associations — see
    # print_queue._data_identity), so identical labels are visible at a glance.
    ui.add_head_html("""
    <style>
      /* WYSIWYG print-queue preview: the REAL label sheet (labels.preview_html + the
         scoped label CSS injected separately), zoomed with transform:scale — a POST-
         layout paint, so labels lay out once at true physical size (wrapping == print)
         and lines never re-break. */
      .pq-sheet-wrap  { width:100%; overflow:auto; max-height:80vh; padding:12px;
                        background:#e9e9ec; border:1px solid var(--tp-base-border);
                        border-radius:8px; cursor:grab; }
      .pq-sheet-wrap:active { cursor:grabbing; }
      .dark .pq-sheet-wrap { background:#3a3a3f; }   /* neutral desk; page is white */
      .pq-sheet-scale { transform-origin: top left; transform: scale(var(--pq-zoom, 1.5));
                        width: max-content; }
      /* editable label affordances on the real .pq-edit boxes */
      .pq-sheet .pq-edit         { cursor:text; }
      .pq-sheet .pq-edit:hover   { outline:0.3mm solid var(--tp-secondary); outline-offset:0; }
      .pq-sheet .pq-edit:focus   { outline:0.3mm solid var(--tp-secondary); outline-offset:0; }
      .pq-sheet .pq-ident-hl     { background:rgba(3,105,161,.14) !important; }
      /* an edited (override) label gets a subtle amber tint so overrides are visible */
      .pq-sheet .pq-edited       { background:#fff7ed !important; }
      /* floating hover toolbar (edit / open-in-Records / remove), positioned by JS */
      .pq-tools   { position:fixed; z-index:9999; display:none; gap:1px;
                    background:var(--tp-base-foreground); border:1px solid var(--tp-base-border);
                    border-radius:6px; padding:2px; box-shadow:0 2px 10px rgba(0,0,0,.2); }
      .pq-tools button { border:none; background:none; cursor:pointer; font-size:14px;
                    line-height:1; padding:3px 6px; border-radius:4px; color:var(--tp-base); }
      .pq-tools button:hover { background:var(--tp-base-border); }
      /* remove-choice menu off the ✕ (this label vs. every label for the specimen) */
      .pq-remove-menu { position:fixed; z-index:10000; display:none; flex-direction:column;
                    background:var(--tp-base-foreground); border:1px solid var(--tp-base-border);
                    border-radius:6px; padding:3px; box-shadow:0 2px 10px rgba(0,0,0,.2); }
      .pq-remove-menu button { border:none; background:none; cursor:pointer; font-size:12px;
                    text-align:left; white-space:nowrap; padding:5px 9px; border-radius:4px;
                    color:var(--tp-base); }
      .pq-remove-menu button:hover { background:var(--tp-base-border); }
      .pq-zoombar { display:flex; align-items:center; gap:6px; }
      /* larger label editor dialog: a readable WYSIWYG area + raw-HTML source */
      .pq-dlg-editor  { min-height:120px; border:1px solid var(--tp-base-border);
                        border-radius:4px; padding:10px 12px; font-size:1rem;
                        line-height:1.5; background:var(--tp-base-foreground);
                        outline:none; overflow-wrap:anywhere; }
      .pq-dlg-editor:focus { outline:2px solid var(--tp-secondary); }
      .pq-dlg-editor em     { font-style:italic; }
      .pq-dlg-editor strong { font-weight:700; }
      .pq-dlg-editor div    { min-height:1.5em; }
      .pq-dlg-source .q-field__native { font-family:monospace; font-size:.85rem;
                        line-height:1.45; min-height:120px; }
      .pq-prev-empty  { font-size:.85rem; font-style:italic; color:var(--tp-base-faint); }
    </style>
    <script>
    (function(){
      if (window._pqPrevHover) return;
      window._pqPrevHover = true;
      // Hovering an editable label highlights every IDENTICAL label (same auto text).
      function hl(e, on){
        var el = e.target.closest && e.target.closest('.pq-edit[data-ident]');
        if(!el) return;
        var id = el.getAttribute('data-ident');
        document.querySelectorAll('.pq-edit[data-ident="'+CSS.escape(id)+'"]')
          .forEach(function(x){ x.classList.toggle('pq-ident-hl', on); });
      }
      document.addEventListener('mouseover', function(e){ hl(e, true); });
      document.addEventListener('mouseout',  function(e){ hl(e, false); });
      // Capture-phase blur: a contenteditable label box hands back its row id + innerHTML.
      document.addEventListener('blur', function(e){
        var el = e.target;
        if(el && el.matches && el.matches('.pq-edit[contenteditable][data-qid]')){
          emitEvent('pq_edit', { qid: el.getAttribute('data-qid'), html: el.innerHTML });
        }
      }, true);
      // Floating hover toolbar: edit (data/det only) / open-in-Records / remove (menu).
      var tools=null, hideT=null, rmenu=null;
      // The ✕ opens a small menu so the user chooses WHAT to remove — this one label,
      // or every label for the specimen — instead of one click nuking the whole stack.
      function mkMenu(){
        if(rmenu) return rmenu;
        rmenu=document.createElement('div'); rmenu.className='pq-remove-menu';
        rmenu.innerHTML='<button data-r="one">Remove this label</button>'+
                        '<button data-r="co">Remove all labels for this specimen</button>';
        document.body.appendChild(rmenu);
        rmenu.addEventListener('mousedown', function(ev){ ev.preventDefault(); });
        rmenu.addEventListener('mouseover', function(){ if(hideT){clearTimeout(hideT);hideT=null;} });
        rmenu.addEventListener('mouseout',  function(){ hideT=setTimeout(hideTools,250); });
        rmenu.addEventListener('click', function(ev){
          var b=ev.target.closest('button'); if(!b) return;
          _tpEmit('pq_tool', {action: b.getAttribute('data-r')==='co' ? 'remove_co' : 'remove_one',
                              qid: tools&&tools._qid||'', co: tools&&tools._co||''});
          hideTools();
        });
        return rmenu;
      }
      function showMenu(){
        var m=mkMenu(), rb=tools.querySelector('[data-a="remove"]');
        var r=rb.getBoundingClientRect();
        m.style.left=Math.max(4, r.left)+'px'; m.style.top=(r.bottom+2)+'px';
        // "Remove all for specimen" only applies when the label belongs to a specimen
        // (a reserved-code identifier standing alone has none).
        m.querySelector('[data-r="co"]').style.display = tools._co ? '' : 'none';
        m.style.display='flex';
      }
      function mkTools(){
        if(tools) return tools;
        tools=document.createElement('div'); tools.className='pq-tools';
        tools.innerHTML='<button data-a="edit" title="Larger editor (formatting)">&#x2922;</button>'+
                        '<button data-a="records" title="Open specimen in Records">&#x2197;</button>'+
                        '<button data-a="remove" title="Remove label…">&#x2715;</button>';
        document.body.appendChild(tools);
        tools.addEventListener('mousedown', function(ev){ ev.preventDefault(); });
        tools.addEventListener('mouseover', function(){ if(hideT){clearTimeout(hideT);hideT=null;} });
        tools.addEventListener('mouseout',  function(){ hideT=setTimeout(hideTools,250); });
        tools.addEventListener('click', function(ev){
          var b=ev.target.closest('button'); if(!b) return;
          var a=b.getAttribute('data-a');
          if(a==='remove'){ showMenu(); return; }   // choose one-vs-all in the menu
          _tpEmit('pq_tool', {action:a, qid:tools._qid||'', co:tools._co||''});
        });
        return tools;
      }
      function hideTools(){ if(tools) tools.style.display='none'; if(rmenu) rmenu.style.display='none'; }
      document.addEventListener('mouseover', function(e){
        var el=e.target.closest && e.target.closest('.pq-sheet [data-qid]');
        if(!el){ return; }
        var t=mkTools();
        t._qid=el.getAttribute('data-qid'); t._co=el.getAttribute('data-co')||'';
        t.querySelector('[data-a="edit"]').style.display = el.classList.contains('pq-edit') ? '' : 'none';
        t.querySelector('[data-a="records"]').style.display = t._co ? '' : 'none';
        var r=el.getBoundingClientRect();
        t.style.left=Math.max(4, r.right-2)+'px'; t.style.top=Math.max(4, r.top-2)+'px';
        t.style.display='flex';
        if(hideT){clearTimeout(hideT);hideT=null;}
      });
      document.addEventListener('mouseout', function(e){
        if(e.target.closest && e.target.closest('.pq-sheet [data-qid]')){
          hideT=setTimeout(hideTools, 250);
        }
      });
      // Zoom: set the CSS var on the scale container (post-layout, no re-wrap).
      window._pqZoom = function(z){
        document.querySelectorAll('.pq-sheet-scale').forEach(function(s){
          s.style.setProperty('--pq-zoom', z); });
      };
      // The slider: what you look at stays in the middle. That is the label the cursor is in,
      // or was in last, if it is in view; else the middle of the preview.
      var lastEdit = null;
      document.addEventListener('focusin', function(e){
        if(e.target.matches && e.target.matches('.pq-edit')) lastEdit = e.target; });
      window._pqZoomSlider = function(z){
        var wrap = document.querySelector('.pq-sheet-wrap'), page = document.querySelector('.pq-sheet-scale');
        if(!wrap || !page) return;
        var w = wrap.getBoundingClientRect(), x = w.left + wrap.clientWidth/2, y = w.top + wrap.clientHeight/2;
        var l = lastEdit && lastEdit.isConnected && lastEdit.getBoundingClientRect();
        var p = page.getBoundingClientRect(), ax = x, ay = y;
        if(l && l.right > w.left && l.left < w.right && l.bottom > w.top && l.top < w.bottom){
          ax = (l.left + l.right)/2; ay = (l.top + l.bottom)/2; }
        var fx = (ax - p.left)/p.width, fy = (ay - p.top)/p.height;
        window._pqZoom(z); window._pqCurZoom = z;
        p = page.getBoundingClientRect();
        wrap.scrollLeft += p.left + fx*p.width - x;
        wrap.scrollTop  += p.top + fy*p.height - y;
      };
      // Fit the A4 page to the preview width (210mm = 793.7 CSS px at 96dpi). Returns the
      // scale so Python can sync the slider.
      window._pqFit = function(){
        var wrap = document.querySelector('.pq-sheet-wrap');
        if(!wrap) return null;
        var z = Math.max(0.4, Math.min(6, (wrap.clientWidth - 28) / 793.7));
        z = Math.round(z*20)/20;
        window._pqZoom(z);
        return z;
      };
      // Drag-to-pan: press on the page background (NOT on an editable label / toolbar /
      // button) and drag to move around; the cursor shows a grab hand. Clicking a label
      // still edits it.
      var pan = null;
      document.addEventListener('mousedown', function(e){
        var wrap = e.target.closest && e.target.closest('.pq-sheet-wrap');
        if(!wrap || e.button !== 0) return;
        if(e.target.closest('.pq-edit') || e.target.closest('button') ||
           e.target.closest('.pq-tools')) return;   // let edits / controls through
        pan = {wrap:wrap, x:e.clientX, y:e.clientY, sl:wrap.scrollLeft, st:wrap.scrollTop};
        wrap.style.cursor = 'grabbing';
        e.preventDefault();
      });
      document.addEventListener('mousemove', function(e){
        if(!pan) return;
        pan.wrap.scrollLeft = pan.sl - (e.clientX - pan.x);
        pan.wrap.scrollTop  = pan.st - (e.clientY - pan.y);
      });
      document.addEventListener('mouseup', function(){
        if(pan){ pan.wrap.style.cursor = ''; pan = null; }
      });
      // Ctrl/⌘ + mouse-wheel zooms the page under the cursor (keeps the point under the
      // pointer stable). Plain wheel still scrolls the page normally.
      window._pqCurZoom = 1.5;
      document.addEventListener('wheel', function(e){
        if(!(e.ctrlKey || e.metaKey)) return;
        var wrap = e.target.closest && e.target.closest('.pq-sheet-wrap');
        if(!wrap) return;
        e.preventDefault();
        var scale = document.querySelector('.pq-sheet-scale');
        var cur = parseFloat(getComputedStyle(scale).transform.split(',')[3]) || window._pqCurZoom;
        // anchor: content point under the cursor before zoom
        var ratio = Math.exp(-e.deltaY * 0.0015);
        var next = Math.max(0.4, Math.min(8, cur * ratio));
        var rect = wrap.getBoundingClientRect();
        var cx = wrap.scrollLeft + (e.clientX - rect.left);
        var cy = wrap.scrollTop  + (e.clientY - rect.top);
        var k = next / cur;
        window._pqZoom(next); window._pqCurZoom = next;
        wrap.scrollLeft = cx * k - (e.clientX - rect.left);
        wrap.scrollTop  = cy * k - (e.clientY - rect.top);
      }, { passive: false });
    })();
    // Bridge for emitting a Python event from inside a Vue TEMPLATE (the checklist
    // tree's row actions, added via add_slot). Vue's runtime-compiled template proxy
    // resolves any identifier that is not on its small allow-list to `undefined` —
    // so neither `emitEvent(...)` nor `window.emitEvent(...)` works there (the latter
    // because `window` itself resolves to undefined). Names starting with '_' are the
    // documented escape: the proxy's has() trap returns false for them, so they fall
    // through to the real global scope. Hence the underscore.
    window._tpEmit = function(name, arg){ emitEvent(name, arg); };
    </script>""")

    # ── Unsaved-changes guard (beforeunload) ─────────────────────────────
    # Each data-entry tab pushes its dirty scope here from a Python ui.timer that
    # reads the form's real field VALUES (window.tpSetScope), and warns before a
    # real page close/reload while any scope is set. In-app tab switches keep the
    # SPA alive (form state survives them) so they never trigger this. Python also
    # clears a scope at every deliberate reset (save / mode switch) via
    # window.tpClearDirty().
    ui.add_head_html("""
    <style>
      /* Messages and banner keep the height of a taskbar (44 px on KDE) free below them: a
         window that is too tall has its lower edge behind it (measured 2026-12-26: Firefox,
         maximised, 1080 px high where 1036 were free). */
      body .q-notifications__list--bottom, body .q-notifications__list--bottom-left,
      body .q-notifications__list--bottom-right { margin-bottom:54px; }
      #tp-unsaved-banner {
        display:none; position:fixed; bottom:60px; left:50%;
        transform:translateX(-50%); z-index:6000;
        background:#b45309; color:#fff; padding:7px 18px; border-radius:9px;
        font-size:.82rem; font-weight:600; letter-spacing:.01em;
        box-shadow:0 2px 10px rgba(0,0,0,.28);
        transition:bottom .2s ease;
      }
    </style>
    <script>
    (function(){
      if (window._tpDirtyInit) return;
      window._tpDirtyInit = true;
      // Track WHICH areas have unsaved edits (each tab pushes its own scope label
      // via tpSetScope). The banner names them so the user knows where to go.
      var dirty = new Set();
      // The scope the user is looking at right now (pushed from Python on every tab
      // switch). Its own unsaved edits are in plain sight, so the banner lists only
      // the OTHER areas; the page starts on Overview, which has nothing to save.
      var active = null;
      window._tpDirty = false;
      function banner(){
        var b = document.getElementById('tp-unsaved-banner');
        if(!b){
          b = document.createElement('div');
          b.id = 'tp-unsaved-banner';
          (document.body || document.documentElement).appendChild(b);
        }
        return b;
      }
      function render(){
        var b = banner();
        // _tpDirty (the beforeunload guard) counts EVERY scope, the visible one too.
        window._tpDirty = dirty.size > 0;
        var shown = Array.from(dirty).filter(function(l){ return l !== active; });
        if(shown.length === 0){ b.style.display = 'none'; return; }
        // #172: each scope name is its own clickable span (text-only, several may be
        // listed) so the user can jump straight to the tab that holds the unsaved edit.
        var esc = function(s){
          var d = document.createElement('div'); d.textContent = s; return d.innerHTML;
        };
        var links = shown.map(function(l){
          return '<span class="tp-banner-nav" data-label="' + esc(l)
            + '" style="text-decoration:underline;cursor:pointer;">' + esc(l) + '</span>';
        });
        b.innerHTML = '\\u26A0  Unsaved changes in: ' + links.join(', ');
        b.style.display = 'block';
      }
      document.addEventListener('click', function(e){
        var el = e.target.closest && e.target.closest('.tp-banner-nav');
        if(!el) return;
        emitEvent('tp_banner_nav', el.getAttribute('data-label'));
      });
      // tpClearDirty(label) clears one area; tpClearDirty() clears all.
      window.tpClearDirty = function(label){
        if(label){ dirty.delete(label); } else { dirty.clear(); }
        render();
      };
      // Authoritative, state-based setter pushed from Python: every data-entry
      // tab (Digitize, Records, Import & Assign) runs a ui.timer that reads the
      // real field VALUES via has_content() and pushes the scope here, so
      // programmatic fills — map picker, Tier-2 push-pins, reverse-geocode — are
      // detected too, not just typed input (#41, #47). There is deliberately no
      // DOM input/change listener anymore.
      window.tpSetScope = function(label, on){
        if(on){ dirty.add(label); } else { dirty.delete(label); }
        render();
      };
      window.tpSetActiveScope = function(label){ active = label || null; render(); };
      window.addEventListener('beforeunload', function(e){
        if (window._tpDirty){ e.preventDefault(); e.returnValue = ''; return ''; }
      });
      // #55: notifications appear at the bottom too. Lift the banner to hover just
      // above any visible bottom notifications, and drop it back to its resting
      // place once they clear — so it never sits on top of a warning the user needs
      // to read.
      function adjustBannerPos(){
        var b = document.getElementById('tp-unsaved-banner');
        if(!b || b.style.display === 'none') return;
        var rest = 60, offset = rest;
        document.querySelectorAll(
          '.q-notifications__list--bottom, .q-notifications__list--bottom-right, '
          + '.q-notifications__list--bottom-left').forEach(function(list){
            if(list.querySelector('.q-notification')){
              offset = Math.max(offset, rest + list.getBoundingClientRect().height + 8);
            }
          });
        b.style.bottom = offset + 'px';
      }
      setInterval(adjustBannerPos, 250);
    })();
    </script>""")

    # ── Notification hover-pause ─────────────────────────────────────────
    # Global window.setTimeout wrapper: when a 1-30 s timer fires (notification
    # range), check document.querySelector('.q-notification:hover').  If a
    # notification is hovered, poll every 150 ms until it isn't, then fire
    # after an 800 ms grace period.  window.clearTimeout is also wrapped so
    # that Quasar's own early-dismiss path sets `cancelled = true` and stops
    # any in-progress poll loop.  Installed before Quasar loads — no timing
    # or DOM-body-null issue possible.
    ui.add_head_html("""
    <script>
    (function () {
      if (window._notifyHoverInit) return;
      window._notifyHoverInit = true;

      var _origST = window.setTimeout;
      var _origCT = window.clearTimeout;
      var _cancelMap = new Map();

      window.clearTimeout = function (id) {
        var cancel = _cancelMap.get(id);
        if (cancel) { cancel(); _cancelMap.delete(id); }
        return _origCT.call(window, id);
      };

      window.setTimeout = function (fn, delay) {
        if (typeof fn !== 'function' || !(delay >= 1000 && delay <= 30000)) {
          return _origST.apply(window, arguments);
        }
        var cancelled = false;
        function fire() { if (!cancelled) fn(); }
        function onFire(everHovered) {
          if (cancelled) return;
          var hovered = !!document.querySelector('.q-notification:hover');
          if (hovered) {
            _origST(function () { onFire(true); }, 150);
          } else if (everHovered) {
            _origST(fire, 800);
          } else {
            fire();
          }
        }
        var id = _origST(function () { onFire(false); }, delay);
        _cancelMap.set(id, function () { cancelled = true; });
        return id;
      };
    })();
    </script>""")

    # ── flash-prevention (runs before CSS paint) ─────────────────────────
    ui.add_head_html("""
    <script>
    (function(){
      var s = localStorage.getItem('tp-theme');
      var d = s === 'dark' || (s === null && window.matchMedia('(prefers-color-scheme: dark)').matches);
      if (d) document.documentElement.classList.add('dark');
      window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', function(e){
        if (!localStorage.getItem('tp-theme'))
          document.documentElement.classList.toggle('dark', e.matches);
      });
    })();
    </script>""")

    # ── loading screen while the browser sets up the page ("Entering Entomospace") ──
    # It rains the genera the file held when the splash was written, so both show the same
    # rain; what is in the collection now is kept for the next start.
    if not raining:
        ui.add_body_html(_boot_screen.overlay_html(_boot_screen.read_names(start_names_path())))
    with _sf() as session:
        genera = genera_in_collection(session)
    try:
        _boot_screen.write_names(start_names_path(), genera)
    except OSError as exc:
        logging.getLogger(__name__).warning("Start screen names not saved: %s", exc)

    def _remember_start(e) -> None:
        try:
            _boot_screen.remember_time(start_times_path(), int(e.args))
        except OSError as exc:
            logging.getLogger(__name__).warning("Start time not saved: %s", exc)
    ui.on("tp_boot_took", _remember_start)

    # ── Leaflet + geocoder assets ────────────────────────────────────────
    add_map_assets()
    ui.add_head_html(specimen_map.HEAD_HTML)

    # ── CSS variables + dark overrides (TaxonPages palette) ─────────────
    ui.add_head_html("""
    <style>
""" + _theme_tokens.CSS + """
      body              { background:var(--tp-base-background); color:var(--tp-base-content);
                          font-size:15px; }
      /* Header is LIGHT overall; only the TITLE row is a grey bar (#142), so the tab row
         and the Digitize mode row sit on light with no grey strip peeking between them.
         Dark mode keeps the near-black title bar. */
      .app-header       { background:var(--tp-base-foreground) !important;
                          color:var(--tp-base-content) !important; }
      .app-header-row   { padding:.35rem 1.5rem;
                          background:rgb(82,82,91); color:var(--tp-primary-content); }
      .dark .app-header-row { background:var(--tp-primary); }
      .app-mode-row     { padding:.45rem 1.5rem;
                          background:var(--tp-base-foreground);
                          border-bottom:1px solid var(--tp-base-border); }
      /* ── mode_row.py: Digitize modes, Import, Taxonomy ─────────────────────────────── */
      .seg-toggle       { display:inline-flex; align-items:stretch;
                          border:1px solid var(--tp-base-border);
                          border-radius:9px; overflow:hidden;
                          background:var(--tp-base-background); }
      .seg-btn          { display:inline-flex; align-items:center; gap:6px;
                          padding:5px 14px; font-size:.85rem; font-weight:500;
                          color:var(--tp-base-soft); cursor:pointer;
                          border-right:1px solid var(--tp-base-border);
                          transition:background .12s ease, color .12s ease;
                          user-select:none; white-space:nowrap; line-height:1.3; }
      .seg-btn:last-child { border-right:none; }
      .seg-btn:hover      { background:var(--tp-base-muted);
                            color:var(--tp-base-content); }
      .seg-btn .seg-ico   { font-size:1.15rem; }
      .seg-btn.active     { color:#fff; background:var(--seg-color); }
      .seg-btn.active:hover { color:#fff; background:var(--seg-color);
                              filter:brightness(1.05); }
      /* the active segment's left border should match its fill, not the grey */
      .seg-btn.active + .seg-btn { border-left:none; }
      .app-tabs         { background:var(--tp-base-foreground) !important;
                          border-bottom:1px solid var(--tp-base-border); }
      .app-tabs .q-tab  { color:var(--tp-base-soft) !important; font-size:.9rem; min-height:44px; }
      .app-tabs .q-tab--active      { color:var(--tp-secondary) !important; }
      .app-tabs .q-tabs__indicator  { background:var(--tp-secondary) !important; }
      /* The same space above the icon as between the text and the line below. */
      .app-tabs .q-tab__content     { position:relative; top:3px; }
      /* Eleven tabs: tighter in a narrow window, then in two lines, before any has to scroll. */
      @media (max-width:1360px) { .app-tabs .q-tab { padding:0 7px; font-size:.8rem; } }
      @media (max-width:1040px) {
        .app-tabs .q-tab { padding:0 3px; min-width:0; }
        .app-tabs .q-tab__content { top:-1px; }
        .app-tabs .q-tab__label { font-size:.7rem; line-height:1.15; white-space:normal; text-align:center; }
        .app-tabs .q-tab__icon { font-size:20px; width:20px; height:20px; }
      }
      .section-label    { font-size:.75rem; font-weight:700; letter-spacing:.1em;
                          text-transform:uppercase; color:var(--tp-base-soft); }
      /* Quasar dense input / select — make field text and labels readable */
      .q-field__native,
      .q-field__input   { font-size:15px !important; }
      .q-field--dense .q-field__label,
      .q-field--dense .q-field__marginal { font-size:.8rem !important; }
      .q-item__label    { font-size:.9375rem; }
      .q-card           { border:1px solid var(--tp-base-border) !important;
                          background:var(--tp-base-foreground) !important; }
      .q-table thead tr th       { color:var(--tp-base-lighter); font-size:.8rem; }
      .q-table tbody tr td       { border-bottom:1px solid var(--tp-base-muted);
                                   color:var(--tp-base-content); }
      .q-table tbody tr:hover td { background:var(--tp-base-background) !important; }
      .q-table__bottom           { color:var(--tp-base-soft); }
      .q-expansion-item__toggle-icon { color:var(--tp-secondary) !important; }
      /* dark: Quasar input / select */
      .dark .q-field__control   { background:var(--tp-base-foreground) !important; }
      .dark .q-field__label     { color:var(--tp-base-soft) !important; }
      .dark input[type=number]  { color-scheme:dark; }     /* the up / down arrows */
      .dark .q-field__native,
      .dark .q-field__input     { color:var(--tp-base-content) !important; }
      .dark .q-separator        { background:var(--tp-base-border); }
      .dark .q-item             { color:var(--tp-base-content); }
      .dark .q-menu             { background:var(--tp-base-foreground) !important; }
      .dark .q-checkbox__label  { color:var(--tp-base-content); }
      /* dark: tab panel background */
      .dark .q-tab-panels        { background:var(--tp-base-background) !important; }
      .dark .q-tab-panel         { background:var(--tp-base-background) !important; }
      /* ── taxonomy checklist ────────────────────────────────────────── */
      /* rank-based typography — mirrors published catalogues (e.g. CCPCC) */
      /* fixed-width, right-aligned rank column so the NAMES all start at the same
         offset regardless of the rank word's length (Superfamily vs Family etc.) */
      .tax-rank       { display:inline-block; width:5.6rem; text-align:right;
                        flex-shrink:0; font-size:.58rem; font-weight:600;
                        text-transform:uppercase; letter-spacing:.07em;
                        color:var(--tp-base-faint); margin-right:8px; align-self:center; }
      /* Flatten the tree's per-level indentation so every name lines up at the same
         column — hierarchy is carried by the rank label + type size (catalogue style),
         not by indentation. A click on a row collapses / expands it. */
      .checklist-tree .q-tree__children { padding-left:0; }
      /* An arrow only on a collapsed row: "there is more beneath". Quasar turns the arrow of
         an open one; without indentation both read as "open this". */
      .checklist-tree .q-tree__arrow { transition:none; transform:none; font-size:20px;
                                       color:var(--tp-secondary); }
      .checklist-tree .q-tree__arrow--rotate { opacity:0; }
      /* reorderable hint (family-and-above): faint, brightens on row hover.
         The actual reorder happens via row-select + the ↑/↓ toolbar buttons. */
      .tax-move-hint { opacity:0; transition:opacity .12s; margin-left:4px;
                       color:var(--tp-base-soft); cursor:default; }
      .checklist-tree.reorder-on .q-tree__node-header:hover .tax-move-hint { opacity:.45; }
      /* Per-row actions (edit, open in TaxonPages): hidden until the row is hovered, so
         the checklist stays clean to READ — it is a checklist first — while the actions
         are one hover away on the row they belong to. Both carry a q-tooltip: an icon
         that appears on hover must still say what it does. */
      .tax-row-action { opacity:0; transition:opacity .12s; margin-left:2px;
                        color:var(--tp-base-soft); cursor:pointer; }
      .checklist-tree .q-tree__node-header:hover .tax-row-action { opacity:.55; }
      .tax-row-action:hover { opacity:1 !important; color:var(--tp-secondary); }
      .tax-tw-link   { font-size:.72rem; text-decoration:none; line-height:1; }
      /* Every rank in TAXON_RANKS must have a style. A rank with none falls through to
         the default body size and reads as a different KIND of row rather than a higher
         one — which is exactly how a mis-ranked 'superorder' hid in plain sight. The
         ranks above order are the rarest, so they were the ones missing. */
      .rank-kingdom,
      .rank-phylum,
      .rank-subphylum,
      .rank-class,
      .rank-subclass,
      .rank-infraclass,
      .rank-superorder,
      .rank-order,
      .rank-suborder,
      .rank-infraorder,
      .rank-series,
      .rank-superfamily { font-size:1.45rem; font-weight:700;
                        text-transform:uppercase; letter-spacing:.05em; }
      .rank-family    { font-size:1.35rem; font-weight:800;
                        text-transform:uppercase; letter-spacing:.03em; }
      .rank-subfamily { font-size:1.12rem; font-weight:700; }
      .rank-supertribe { font-size:1.0rem; font-weight:600; }
      .rank-tribe     { font-size:1.0rem;  font-weight:600; }
      .rank-subtribe  { font-size:.92rem; font-weight:600; }
      .rank-genus     { font-size:1.05rem; font-weight:700; font-style:italic; }
      .rank-subgenus  { font-size:.875rem; font-style:italic; }
      .rank-section    { font-size:.875rem; font-style:italic; }
      .rank-subsection { font-size:.875rem; font-style:italic; }
      .rank-species     { font-size:.875rem; font-style:italic; }
      .rank-subspecies  { font-size:.875rem; font-style:italic; }
      .rank-variety     { font-size:.875rem; font-style:italic; }
      .rank-subvariety  { font-size:.875rem; font-style:italic; }
      .rank-form        { font-size:.875rem; font-style:italic; }
      .rank-subform     { font-size:.875rem; font-style:italic; }
      .rank-synonym   { font-size:.85rem; font-style:italic;
                        color:var(--tp-base-soft); }
      /* count chips */
      .tax-stat-chip  { display:inline-block; font-size:.7rem; font-weight:600;
                        padding:1px 6px; border-radius:10px; vertical-align:middle; }
      .tax-stat-spp   { background:rgba(3,105,161,.1);  color:var(--tp-secondary); }
      .tax-stat-spec  { background:var(--tp-base-muted); color:var(--tp-base-lighter); }
      .dark .tax-stat-spp  { background:rgba(14,165,233,.15); }
      .dark .tax-stat-spec { background:var(--tp-base-muted); color:var(--tp-base-soft); }
      /* tighten tree row spacing for dense checklist feel */
      .q-tree > .q-tree__node { padding-top:0; padding-bottom:0; }
      .q-tree .q-tree__node-header { padding:2px 4px; min-height:0; }
      /* ── recent-specimens list (Digitize) — the shared record-summary row
         (record_summary.specimen_html); only the separators are local ─ */
      .rc-list  { display:flex; flex-direction:column; }
      .rc-list > .rs-row { padding:5px 2px; border-bottom:1px solid var(--tp-base-border); }
      .rc-list > .rs-row:last-child { border-bottom:none; }
      .rc-empty { font-size:.82rem; color:var(--tp-base-faint); padding:8px 2px; }
      /* scrollbar */
      ::-webkit-scrollbar       { width:5px; height:5px; }
      ::-webkit-scrollbar-track { background:var(--tp-base-muted); }
      ::-webkit-scrollbar-thumb { background:var(--tp-base-faint); border-radius:3px; }
            /* ── Beetle (ICZN) icon — from Scan230308213350-0001.svg via potrace */
      /* Reusable inline beetle — <span class="beetle-icon"></span> */
      .beetle-icon {
        display: inline-block;
        width: 1.65em; height: 1.65em;
        background-image: url('/static/beetle_blue.svg');
        background-size: contain;
        background-repeat: no-repeat;
        background-position: center;
        vertical-align: middle;
      }
      .dark .beetle-icon {
        background-image: url('/static/beetle_blue_dark.svg');
      }
      /* The app icon and, beside it, the collection's name as on the start screen */
      .header-title { font:600 1.25rem/1.25 system-ui, -apple-system, "Segoe UI", "Noto Sans", Helvetica, Arial, sans-serif; letter-spacing:.02em; }
      .header-beetle {
        display: inline-block;
        width: 2.4rem; height: 2.4rem;
        background-image: url('/static/collection_icon_green_rim.png');
        background-size: contain;
        background-repeat: no-repeat;
        background-position: center;
        vertical-align: middle;
        flex-shrink: 0;
      }
      @keyframes lookup-fade { from { opacity:1; } to { opacity:0; } }
      .lookup-ok-fade { animation: lookup-fade 1s ease-in 0.3s forwards; }
    </style>""")

    # ── Mutable list — bio-object search reads this on each keystroke ────
    # Mutated in-place by the "Show animals" toggle and the Settings page.
    bio_codes: list[str] = list(get_config().bio_assoc_default_codes)

    _before_settings = ["overview"]     # where the Settings page's Close leads back to

    def _toggle_settings():
        if main_tabs.value == "settings":
            main_tabs.set_value(_before_settings[0])
            return
        _before_settings[0] = main_tabs.value
        _settings_handle["open"]()
        main_tabs.set_value("settings")

    # ── header (two rows: title + tabs — both fixed via q-header) ──────────
    with ui.header().classes("app-header q-pa-none gap-0"):
        # Row 1: title + controls
        with ui.row().classes("app-header-row items-center gap-4 w-full no-wrap"):
            ui.html('<span class="header-beetle"></span>')
            build_header_title(_sf)
            ui.space()
            (
                ui.button(icon="help_outline")
                .props("flat round dense").classes("dwc-help-btn")
                .style("color:rgb(156,163,175)")
                .tooltip("Explain this page: tabs, panels and Darwin Core fields (Alt+Shift+/)")
                .on("click", js_handler="() => window.dwcHelp.toggle()")
            )
            (
                ui.button(icon="settings", on_click=_toggle_settings)
                .props("flat round dense")
                .style("color:rgb(156,163,175)")
                .tooltip("Settings")
            )
            (
                # Re-exec the same process. Force --no-browser so the restart does NOT
                # open a second window in app mode — the current window reconnects to
                # the new server on its own once it is back up.
                ui.button(icon="restart_alt", on_click=lambda: os.execv(
                    sys.executable,
                    [sys.executable, *sys.argv]
                    + ([] if "--no-browser" in sys.argv else ["--no-browser"]),
                ))
                .props("flat round dense")
                .style("color:rgb(156,163,175)")
                .tooltip("Restart server")
            )
            theme_btn = (
                ui.button(icon="dark_mode", on_click=_toggle_theme)
                .props("flat round dense")
                .style("color:rgb(156,163,175)")
                .tooltip("Toggle dark / light mode")
            )
        # Row 2: tab bar (light background, always visible via q-header fixed)
        with ui.element("div").classes("app-tabs w-full"):
            with ui.row().classes("w-full px-4"):
                main_tabs = (
                    ui.tabs(value="overview")
                    .props("dense indicator-color=secondary align=justify no-caps")
                    .classes("app-tabs w-full")
                )
                with main_tabs:
                    ui.tab("overview", label="Overview",              icon="health_and_safety")
                    ui.tab("digitize", label="Specimen Digitization", icon=icons.DIGITIZE)
                    ui.tab("records",  label="Records",               icon="edit_note")
                    ui.tab("explore",  label="Explore",               icon="travel_explore")
                    ui.tab("import",   label="Import",                icon="upload_file")
                    ui.tab("batch",    label="Batch tools",           icon="checklist")
                    ui.tab("taxonomy", label="Taxonomy",              icon="account_tree")
                    ui.tab("labels",   label="Labels",                icon="label")
                    ui.tab("permits",  label="Permits/Projects/Loans", icon="gavel")
                    # Only when a TaxonWorks connection is configured (#149): with no token
                    # every action in the tab would fail at the first request, so the tab
                    # itself is the honest place to say "not set up" — by not being there.
                    # Read once per page build, so saving a token in Settings surfaces it on
                    # the next page load (the tab tree is built once per client).
                    if get_config().taxonworks_enabled:
                        ui.tab("twsync", label="TaxonWorks",           icon="cloud_sync")
                    ui.tab("vocab",    label="Controlled Vocabularies", icon="manage_accounts")
        # Row 3: the ways of working of the open tab (Digitize, Import).
        _mode_defs = [
            ("standard", "Standard",                  icons.DIGITIZE, "var(--mode-standard)"),
            ("mounting", "Mounting Session",          "grid_view", "var(--mode-mounting)"),
            ("visiting", "Digitize other Collection", "museum",    "var(--mode-visiting)"),
        ]
        # has_content: aggregate "does the Digitize form hold unsaved data?",
        # set after the tab content is built (see _mode_state["has_content"] = …).
        _mode_state = {"value": "standard", "handler": None, "has_content": None}

        def _set_mode(val: str) -> None:
            if val == _mode_state["value"]:
                return
            _mode_state["value"] = val
            _mark_mode(val)
            if _mode_state["handler"]:
                _mode_state["handler"](val)

        async def _request_mode(val: str) -> None:
            """Switch Digitize mode, confirming first if the form holds unsaved
            data. A mode switch wipes every card (see _on_mode_toggle), so the
            discard must be explicit — but only when there is something to lose."""
            if val == _mode_state["value"]:
                return
            hc = _mode_state["has_content"]
            if hc and hc():
                proceed = await confirm_dialog(
                    title="Discard unsaved data?",
                    body="Switching mode clears the current form. Anything you have "
                         "entered and not saved will be lost.",
                    action_label="Discard & switch",
                )
                if not proceed:
                    return
            _set_mode(val)

        _mode_row, _mark_mode = build_mode_row(_mode_defs, "standard", _request_mode)
        _mode_row.bind_visibility_from(main_tabs, "value", lambda v: v == "digitize")
        _import_row, _mark_import = build_mode_row([
            ("assign", "Import & Assign", "upload_file", "var(--mode-standard)"),
            ("bulk",   "Bulk import",     "library_add", "var(--mode-visiting)"),
        ], "assign", lambda v: _import_sub.set_value(v))
        _import_row.bind_visibility_from(main_tabs, "value", lambda v: v == "import")

        def _pick_code(code: str):
            _mark_code(code)
            return _taxonomy_handle["show_code"](code)      # returned, so that NiceGUI awaits it

        _code_row, _mark_code = build_mode_row([
            ("ICZN", "ICZN",      "pest_control", "var(--mode-standard)"),
            ("ICN",  "🌿 ICN",    "",             "var(--mode-visiting)"),
            ("ALL",  "All codes", "account_tree", "var(--mode-standard)"),
        ], "ICZN", _pick_code)
        _code_row.bind_visibility_from(main_tabs, "value", lambda v: v == "taxonomy")

    # ── DB integrity banner ──────────────────────────────────────────────
    # Surfaced loudly when the startup PRAGMA integrity_check (run in run.py
    # before serving) reported a damaged file. Refuse to let the user keep
    # working quietly on a corrupt DB (CLAUDE.md §2: loud failure > silent
    # wrong value). Committed data is otherwise WAL-durable; this is the rare
    # file-corruption case the launch snapshot exists to recover from.
    _dbsafe = db_safety.LAST_RESULT
    if not _dbsafe.ok:
        with ui.element("div").classes("w-full").style(
            "background:#7f1d1d; color:#fff; padding:.6rem 1.5rem;"
        ):
            with ui.row().classes("items-center gap-3 w-full max-w-5xl mx-auto"):
                ui.icon("error", size="sm")
                _snap = (
                    f" A snapshot from before this launch is in data/snapshots/"
                    f" ({_dbsafe.snapshot_path.name})." if _dbsafe.snapshot_path else ""
                )
                ui.label(
                    "Database integrity check FAILED — do not keep working on this "
                    "file. Restore from a backup snapshot before continuing."
                    + _snap
                ).classes("text-sm font-medium")

    ui.timer(0.1, _init_theme, once=True)

    # ── Unreadable settings file ─────────────────────────────────────────
    if app_config.load_problem:
        ui.timer(0.6, lambda m=app_config.load_problem: ui.notify(
            f"data/config.json cannot be read, so the default settings are in use: {m}. "
            "Correct the file and restart the app. Saving in Settings writes a new file; "
            "the old one is kept beside it.",
            type="negative", multi_line=True, timeout=0, close_button="OK"), once=True)

    # ── App-mode fallback notice ─────────────────────────────────────────
    # The launcher (in this same process) sets launcher.app_mode_fallback when
    # "App window" was chosen but no Chromium-class browser was available, so it
    # opened a plain tab instead. A system notification already fired; surface it
    # in the app too, once (clear the flag so a reload doesn't repeat it).
    _app_fb = launcher.app_mode_fallback
    if _app_fb:
        launcher.app_mode_fallback = None
        ui.timer(0.6, lambda m=_app_fb: ui.notify(
            m, type="warning", multi_line=True, timeout=12000, close_button="OK"),
            once=True)

    # Cross-tab refresh registry — populated as tabs build, called by earlier tabs.
    _refreshers: dict[str, callable] = {}

    # Geo mirror (QGIS): rebuild data/geo/collection.gpkg after saves. Registered as a
    # refresher (every save path iterates _refreshers) and coalesced — a burst of saves
    # triggers one rebuild — and kicked once on load so the mirror + starter .qgz exist
    # immediately. The rebuild is guarded (geo_mirror.refresh never raises into a save).
    _geo_pending: dict = {"timer": None}

    def _run_geo_refresh():
        _geo_pending["timer"] = None
        import logging
        try:
            import app.services.geo_mirror as _geo
            _geo.refresh(_sf)
        except Exception:                                    # noqa: BLE001
            logging.getLogger(__name__).exception("geo mirror refresh failed")

    def _schedule_geo_refresh():
        if _geo_pending["timer"] is None:
            _geo_pending["timer"] = ui.timer(0.8, _run_geo_refresh, once=True)

    _refreshers["geo_mirror"] = _schedule_geo_refresh
    _schedule_geo_refresh()   # initial build on page load (existing data + starter .qgz)

    import json as _json

    def _mark_form_clean(scope: str | None = None):
        """Clear the client-side unsaved-changes flag for one area (or all when
        scope is None). Called after every deliberate reset — successful save,
        mode switch — so the banner / close-warning only flag genuinely unsaved
        edits. `scope` must match a panel's data-dirty-label."""
        arg = _json.dumps(scope) if scope else ""
        ui.run_javascript(f"window.tpClearDirty && window.tpClearDirty({arg})")

    # ── tab panels ───────────────────────────────────────────────────────
    with ui.tab_panels(main_tabs, value="overview").classes("w-full tp-main-panels"):

        # ================================================================
        # TAB: OVERVIEW  (#185): health checks. The page the app opens on.
        # ================================================================
        # Its callbacks run on a click, long after the tabs below are built.
        with ui.tab_panel("overview"):
            with ui.column().classes("w-full max-w-5xl mx-auto px-4 pt-2 pb-16 gap-4"):
                def _overview_open_explore(groups):
                    _explore_handle["open_groups"](groups)
                    main_tabs.set_value("explore")

                _overview_handle = build_overview_tab(
                    _sf, _refreshers, on_open_specimen=lambda i: _explore_open_spec(i),
                    on_open_explore=_overview_open_explore,
                    is_visible=lambda: main_tabs.value == "overview")

        # ================================================================
        # TAB: SPECIMEN DIGITIZATION
        # ================================================================
        # Digitize's unsaved-state is detected from the actual field VALUES via
        # _has_any_content() pushed by a ui.timer (see below), so programmatic fills
        # (map picker, push-pins, geocode) count — event-based detection would miss
        # them. Records & Import use the same value-based pattern (#47).
        with ui.tab_panel("digitize"):
            # _mode_state and bio_codes are passed as the same objects the header's mode
            # switch and Settings mutate in place.
            # _records_handle is created by the Records tab below; the callback runs
            # only on a click, long after the page is built.
            def _digitize_open_event(ev_id):
                # Opening an event replaces whatever Records has loaded — never over
                # an unsaved edit there.
                if _records_handle["has_content"]():
                    ui.notify("Records has unsaved changes — save or drop them "
                              "before examining another event there.", type="warning")
                    return
                _records_handle["open_event"](ev_id)
                main_tabs.set_value("records")

            _digitize_handle = build_digitize_tab(
                _sf, refreshers=_refreshers, mode_state=_mode_state,
                mark_form_clean=_mark_form_clean, bio_codes=bio_codes,
                on_open_event=_digitize_open_event)


        # ================================================================
        # TAB: RECORDS
        # ================================================================
        with ui.tab_panel("records"):
            # Wide like Explore (#137): the condensed record sheet lays out map + media +
            # details across the reclaimed wide-screen space.
            with ui.column().classes("w-full max-w-[88rem] mx-auto px-4 pt-2 pb-16 gap-4"):
                def _records_saved():
                    _mark_form_clean("Records")
                    for fn in _refreshers.values():
                        fn()
                _records_handle = build_records_tab(_sf, on_saved=_records_saved)

                # State-based unsaved-changes detection (#47): poll the loaded form's
                # real field values (not DOM events) so map/geocode fills are seen.
                _rec_dirty = [False]

                def _sync_rec_dirty():
                    cur = _records_handle["has_content"]()
                    if cur != _rec_dirty[0]:
                        _rec_dirty[0] = cur
                        ui.run_javascript(
                            "window.tpSetScope && window.tpSetScope("
                            f"'Records', {'true' if cur else 'false'})"
                        )

                ui.timer(1.0, _sync_rec_dirty)

        # ================================================================
        # TAB: EXPLORE  (#40 — faceted browse over the dataset; drills into Records)
        # ================================================================
        with ui.tab_panel("explore"):
            # Wider than the other tabs (#137): Explore has a favorites rail on the left
            # and data/charts on the right that both benefit from reclaimed wide-screen space.
            with ui.column().classes("w-full max-w-[88rem] mx-auto px-4 pt-2 pb-16 gap-2"):
                def _records_busy() -> bool:
                    """Opening a record replaces what Records shows, never an unsaved edit."""
                    if not _records_handle["has_content"]():
                        return False
                    ui.notify("Records has unsaved changes — save or drop them before "
                              "opening another record.", type="warning")
                    return True

                def _explore_open_spec(co_id):
                    if _records_busy():
                        return
                    _records_handle["open_specimen"](co_id)
                    main_tabs.set_value("records")

                def _explore_open_event(ev_id):
                    if _records_busy():
                        return
                    _records_handle["open_event"](ev_id)
                    main_tabs.set_value("records")

                _explore_handle = build_explore_panel(
                    _sf,
                    on_open_specimen=_explore_open_spec,
                    on_open_event=_explore_open_event,
                    refreshers=_refreshers,
                )
                _refreshers["explore"] = _explore_handle["refresh"]

        # ================================================================
        # TAB: IMPORT — row-by-row (Import & Assign) + wholesale (Bulk import)
        # ================================================================
        with ui.tab_panel("import"):
            # Two ways to import share one tab: Import & Assign stamps one specimen at
            # a time (retroactive digitisation); Bulk import stages a whole name
            # checklist (#39). The buttons in the header pick between them.
            with ui.tab_panels(value="assign").classes("w-full") as _import_sub:
                _import_sub.on_value_change(lambda e: _mark_import(e.value))
                with ui.tab_panel("assign").classes("tp-sub-panel"):
                    _import_handle = build_import_assign_tab(
                        _sf, _refreshers,
                        on_saved=lambda: _mark_form_clean("Import & Assign"),
                    )

                    # State-based unsaved-changes detection (#47): dirty while an assign
                    # card is open (a row staged for assignment, not yet saved).
                    _imp_dirty = [False]

                    def _sync_imp_dirty():
                        cur = _import_handle["has_content"]()
                        if cur != _imp_dirty[0]:
                            _imp_dirty[0] = cur
                            ui.run_javascript(
                                "window.tpSetScope && window.tpSetScope("
                                f"'Import & Assign', {'true' if cur else 'false'})"
                            )

                    ui.timer(1.0, _sync_imp_dirty)

                with ui.tab_panel("bulk").classes("tp-sub-panel"):
                    with ui.column().classes("w-full max-w-[88rem] mx-auto pt-2 pb-16 gap-4"):
                        build_bulk_import_tab(_sf, _refreshers)

        # ================================================================
        # TAB: BATCH TOOLS
        # ================================================================
        with ui.tab_panel("batch"):
            with ui.column().classes("w-full px-4 pt-2 pb-16"):
                build_batch_tab(_sf, _refreshers)

        # ================================================================
        # TAB: TAXONOMY
        # ================================================================
        with ui.tab_panel("taxonomy"):
            _taxonomy_handle = build_taxonomy_tab(
                _sf, refreshers=_refreshers)

        # ================================================================
        # TAB: TAXONWORKS SYNC  (#149)
        # ================================================================
        # Built only when a connection is configured — same condition as the tab itself,
        # or the panel would exist with no tab able to reach it.
        _twsync_handle = None
        if get_config().taxonworks_enabled:
            with ui.tab_panel("twsync"):
                with ui.column().classes("w-full max-w-5xl mx-auto px-4 pt-2 pb-16 gap-4"):
                    # Hand a subset of specimens (e.g. "Diverged" for one collection)
                    # straight to Explore's own views — same "drill into another tab"
                    # pattern as _explore_open_spec/_explore_open_event above, just in
                    # the other direction (#149 follow-up).
                    def _twsync_open_explore(groups):
                        _explore_handle["open_groups"](groups)
                        main_tabs.set_value("explore")

                    _twsync_handle = build_tw_sync_tab(
                        _sf, _refreshers, open_explore=_twsync_open_explore,
                        open_specimen=lambda i: _explore_open_spec(i),
                        open_terms=lambda: main_tabs.set_value("vocab"))

        # ================================================================
        # TAB: CONTROLLED VOCABULARIES
        # ================================================================
        with ui.tab_panel("vocab"):
            with ui.column().classes("w-full max-w-[88rem] mx-auto px-4 pt-2 pb-16 gap-4"):
                build_controlled_vocab_tab(
                    _sf,
                    on_person_changed=lambda: _refreshers.get("person_opts") and _refreshers["person_opts"](),
                )

        # ================================================================
        # TAB: LABELS
        # ================================================================
        with ui.tab_panel("labels"):
            build_labels_tab(_sf, refreshers=_refreshers,
                             records_handle=_records_handle, main_tabs=main_tabs)

        # ================================================================
        # TAB: PERMITS, PROJECTS, LOANS  (#180, #186)
        # ================================================================
        async def _digitize_loan(loan_id: int) -> None:
            """Open Digitize for another collection, with the loan and its collection locked."""
            if _mode_state["has_content"]() and not await confirm_dialog(
                    title="Discard unsaved data?",
                    body="Digitizing the loan starts with an empty form. Anything you have "
                         "entered in Digitize and not saved will be lost.",
                    action_label="Discard & start"):
                return
            if _mode_state["value"] == "visiting":
                _mode_state["handler"]("visiting")          # empties the form
            else:
                _set_mode("visiting")
            if _digitize_handle["start_loan"](loan_id):
                main_tabs.set_value("digitize")
            else:
                ui.notify("This loan is no longer open.", type="warning")

        with ui.tab_panel("permits"):
            with ui.column().classes("w-full max-w-[88rem] mx-auto px-4 pt-2 pb-16"):
                _permits_handle = build_permits_tab(
                    _sf, _refreshers, on_open_specimen=_explore_open_spec,
                    on_digitize_loan=_digitize_loan)
                _permits_dirty = [False]

                def _sync_permits_dirty():
                    cur = _permits_handle["has_content"]()
                    if cur != _permits_dirty[0]:
                        _permits_dirty[0] = cur
                        ui.run_javascript("window.tpSetScope && window.tpSetScope("
                                          f"{PERMITS_SCOPE!r}, {'true' if cur else 'false'})")

                ui.timer(1.0, _sync_permits_dirty)

        # ================================================================
        # SETTINGS  (#181): a panel without a tab, opened by the gear
        # ================================================================
        with ui.tab_panel("settings"):
            with ui.column().classes("w-full max-w-4xl mx-auto px-4 pt-2 pb-16"):
                _tw_shown = get_config().taxonworks_enabled

                def _reload_now() -> None:
                    _mark_form_clean(SETTINGS_SCOPE)    # just saved; the timer would be too late
                    ui.navigate.reload()

                with ui.dialog() as _reload_dlg, ui.card().classes("w-[440px]"):
                    ui.label(("Hide" if _tw_shown else "Show") + " TaxonWorks everywhere?") \
                        .classes("section-label")
                    ui.label("The setting is saved. The page has to be reloaded for it. Entries "
                             "you have not saved and a table loaded in Import & Assign or Batch "
                             "tools are lost then; a running download shows no progress any more.") \
                        .classes("text-sm")
                    with ui.row().classes("w-full justify-end gap-2"):
                        ui.button("Later", on_click=_reload_dlg.close).props("flat no-caps")
                        ui.button("Reload now", icon="refresh", on_click=_reload_now) \
                            .props("no-caps color=secondary")

                def _on_settings_saved(changed: set) -> None:
                    # Every tab was built with or without TaxonWorks (#182). Never reload
                    # unasked: a loaded table counts as no unsaved entry, but would be gone.
                    if get_config().taxonworks_enabled != _tw_shown:
                        _reload_dlg.open()
                    bio_codes[:] = get_config().bio_assoc_default_codes
                    if "digitize_layout" in changed:
                        # Live, no page reload: an unsaved entry survives it.
                        _digitize_handle["reset_layout"]()
                    if "overview" in _refreshers:   # another server: what the old one said goes
                        _refreshers["overview"]()
                    if "twsync" in _refreshers:     # its report reads the consent setting
                        _refreshers["twsync"]()

                _settings_handle = build_settings_page(
                    _sf, refreshers=_refreshers, on_saved=_on_settings_saved,
                    on_close=lambda: main_tabs.set_value(_before_settings[0]))
                _settings_dirty = [False]

                def _sync_settings_dirty():
                    cur = _settings_handle["has_content"]()
                    if cur != _settings_dirty[0]:
                        _settings_dirty[0] = cur
                        ui.run_javascript("window.tpSetScope && window.tpSetScope("
                                          f"{SETTINGS_SCOPE!r}, {'true' if cur else 'false'})")

                ui.timer(1.0, _sync_settings_dirty)

    # Rebuild + expand the taxonomy tree whenever the user switches to that tab.
    async def _on_tab_change(e):
        if e.value == "overview":
            _overview_handle["on_shown"]()
        elif e.value == "taxonomy":
            await _taxonomy_handle["on_shown"]()
        elif e.value == "permits":
            _permits_handle["on_shown"]()
        elif e.value == "digitize":
            _refreshers["digitize_checks"]()        # names, events, permits changed elsewhere
            refresh_persons = _refreshers.get("person_opts")
            if refresh_persons:
                refresh_persons()
        elif e.value == "twsync" and _twsync_handle is not None:
            # Coming back to a checked TaxonWorks page checks again.
            await _twsync_handle["on_shown"]()
        elif e.value == "labels":
            # Rebuild the print-queue preview now that the panel is visible, so the
            # autogrow label editors size to their content (they can't measure
            # while the tab is hidden — they render collapsed until interacted).
            refresh_queue = _refreshers.get("queue")
            if refresh_queue:
                refresh_queue()

    main_tabs.on_value_change(_on_tab_change)

    # The unsaved-changes banner hides the scope the user is currently looking at —
    # it is a reminder about edits left behind in ANOTHER tab. Import & Assign is a
    # sub-tab, so it is "in view" only while that sub-tab is the open one.
    def _push_active_scope(_=None):
        tab = main_tabs.value
        if tab == "import":
            label = "Import & Assign" if _import_sub.value == "assign" else None
        else:
            label = {v: k for k, v in _banner_scope_tabs.items()}.get(tab)
        arg = "null" if label is None else repr(label)
        ui.run_javascript(
            f"window.tpSetActiveScope && window.tpSetActiveScope({arg})")

    main_tabs.on_value_change(_push_active_scope)
    # Out here, not beside the tab panels: Quasar draws only panels there, no window.
    ui.timer(1.5, _overview_handle["remind"], once=True)
    _import_sub.on_value_change(_push_active_scope)

    # #172: clicking a scope name in the unsaved-changes banner jumps to that tab.
    # Import & Assign additionally needs the Import tab's own sub-tab switched.
    _banner_scope_tabs = {"Specimen Digitization": "digitize", "Records": "records",
                          PERMITS_SCOPE: "permits", SETTINGS_SCOPE: "settings"}

    def _on_banner_nav(e):
        label = e.args
        if label == "Import & Assign":
            main_tabs.set_value("import")
            _import_sub.set_value("assign")
        elif label in _banner_scope_tabs:
            main_tabs.set_value(_banner_scope_tabs[label])

    ui.on("tp_banner_nav", _on_banner_nav)
