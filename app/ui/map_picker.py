"""
Leaflet map picker — injected as raw HTML outside the Vue/Quasar app.

Why ui.add_body_html() instead of NiceGUI elements:
  NiceGUI's page template renders {{ body_html }} BEFORE <div id="app">,
  so ui.add_body_html() produces a DOM node that is a sibling of the Vue
  mount point — completely outside Quasar's layout, q-expansion-item
  transitions, and any CSS stacking context they create.  Elements created
  inside @ui.page() (even outside any `with` block) still end up inside
  the Vue app, which puts them under Quasar's q-layout and its children,
  whose transition/overflow CSS interferes with position:fixed.

Interaction model (after iNaturalist):
  - Click map   → place / move marker; initial radius from zoom level, a round step
  - Drag marker → move point, circle + handle follow
  - Drag handle → resize uncertainty circle, in round steps (so does the slider);
                  the number field takes any exact value
  - Geocoder    → Nominatim search, flies to result
  - Country / Region / Site → fixed zoom levels, centred on the point, but never closer than
    the whole uncertainty circle fits
  - Layer ctrl  → Street map | Satellite | Satellite + labels

Satellite + labels: Esri WorldImagery + WorldBoundariesAndPlaces overlay.
  Geocoder: Photon (photon.komoot.io) — OSM data, better address coverage
  than raw Nominatim, no API key required.

NiceGUI 2.x event bridge (verified against nicegui.js 2.24.2):
  JS → Python:  window.socket.emit("event", {id, client_id, listener_id,
                    args: [JSON.stringify(payload)]})
  Python unwraps single-element list → e.args is the plain dict.
"""
from __future__ import annotations

from typing import Callable

from app.ui import dialog_keys
from nicegui import ui


# The radii (m) the map offers by slider, handle and first click; 0 = no uncertainty. Each
# prints short on a label (at most one decimal in km). Nothing below 5 m: GPS is not that
# good, so such a point is given without an uncertainty instead.
# Larger than the last step: type it.
UNCERTAINTY_STEPS = (0, 5, 10, 25, 50, 100, 250, 500, 1000, 1500, 2000, 3000, 5000, 10000)

# Header buttons: label, icon, Leaflet zoom level, tooltip.
ZOOM_BUTTONS = (
    ("Country", "public", 5, "Zoom out to the country"),
    ("Region", "terrain", 10, "Zoom to the region around the point"),
    ("Site", "place", 15, "Zoom in to the collecting site"),
)
DEFAULT_ZOOM = ZOOM_BUTTONS[0][2]        # a map of one place opens at Country


# The base maps, shared by the picker and `specimen_map`. A layer belongs to one map, so each
# call makes new ones.
_TILE_LAYERS_JS = """<script>
window.tpTileLayers = function () {
    var esri = 'https://server.arcgisonline.com/ArcGIS/rest/services/';
    var img = esri + 'World_Imagery/MapServer/tile/{z}/{y}/{x}';
    var ref = esri + 'Reference/World_Boundaries_and_Places/MapServer/tile/{z}/{y}/{x}';
    var att = 'Tiles © Esri — Esri, i-cubed, USDA, USGS, AEX, GeoEye, IGN';
    return {
        street: L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
            attribution: '© <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap</a>',
            maxZoom: 19, className: 'tp-street-tiles'}),
        satellite: L.tileLayer(img, {attribution: att, maxZoom: 18}),
        satellite_labels: L.layerGroup([L.tileLayer(img, {attribution: att, maxZoom: 18}),
                                        L.tileLayer(ref, {maxZoom: 18})])
    };
};
// Go to a point, but never closer than its whole uncertainty circle (metres) fits: a closer
// view would show a vague point as an exact one.
// `group`: the element with the zoom buttons ([data-zoom] = level). The pressed one is marked
// until the map is zoomed some other way.
window.tpZoomTo = function (map, latlng, level, radius, group) {
    var pressed = level;
    function mark(on) {
        group.querySelectorAll('[data-zoom]').forEach(function (b) {
            b.setAttribute('aria-pressed', String(on && Number(b.dataset.zoom) === pressed));
        });
    }
    if (map.getContainer().clientWidth) map.invalidateSize({pan: false});
    latlng = L.latLng(latlng);
    if (radius > 0) {
        level = Math.max(0, Math.min(level,
            map.getBoundsZoom(latlng.toBounds(2 * radius), false, L.point(40, 40))));
    }
    if (group) {
        if (map._tpUnmark) map.off('zoomend', map._tpUnmark);
        map._tpUnmark = function () { if (map.getZoom() !== level) mark(false); };
        map.on('zoomend', map._tpUnmark);
        mark(true);
    }
    map.setView(latlng, level);
};
</script>"""


def add_map_assets() -> None:
    """Inject Leaflet + geocoder CSS/JS into the page <head> (once per page).

    Served from app/static/vendor, never a CDN: the page loads these once, so a page
    opened before the network is up would have no map until it is reloaded."""
    ui.add_head_html(
        '<link rel="stylesheet" '
        'href="/static/vendor/leaflet-1.9.4/leaflet.css">'
    )
    ui.add_head_html(
        '<link rel="stylesheet" '
        'href="/static/vendor/leaflet-control-geocoder-2.4.0/Control.Geocoder.css">'
    )
    ui.add_head_html(
        '<script src="/static/vendor/leaflet-1.9.4/leaflet.js"></script>'
    )
    ui.add_head_html(
        '<script src="/static/vendor/leaflet-control-geocoder-2.4.0/Control.Geocoder.js"></script>'
    )
    ui.add_head_html(
        '<link rel="stylesheet" '
        'href="/static/vendor/leaflet.markercluster-1.5.3/MarkerCluster.css">'
    )
    ui.add_head_html(
        '<script src="/static/vendor/leaflet.markercluster-1.5.3/leaflet.markercluster.js"></script>'
    )
    ui.add_head_html(_TILE_LAYERS_JS)
    ui.add_head_html("""
    <style>
      /* Geocoder control — always light-themed regardless of app dark mode */
      .leaflet-control-geocoder {
        font-family: inherit;
        background: #fff !important;
        border-radius: 4px;
        box-shadow: 0 1px 5px rgba(0,0,0,.3);
      }
      .leaflet-control-geocoder-form input {
        font-family: inherit;
        font-size: .85rem;
        min-width: 220px;
        color: #111 !important;
        background: #fff !important;
        caret-color: #111 !important;
        cursor: text !important;
        border: none;
        outline: none;
        padding: 4px 8px;
      }
      .leaflet-control-geocoder-form input::placeholder {
        color: #999 !important;
      }
      .leaflet-control-geocoder-alternatives {
        background: #fff;
        color: #111;
      }
      .leaflet-control-geocoder-alternatives li:hover {
        background: #f0f4f8;
      }
      .leaflet-control-attribution {
        font-size: .65rem;
        background: rgba(255,255,255,.75) !important;
      }
      ._mp-btn {
        display: inline-flex; align-items: center; gap: 4px;
        background: none; border: none; border-radius: 4px;
        cursor: pointer; padding: 4px 8px;
        font-size: .75rem; font-weight: 500; letter-spacing: .04em;
        color: var(--tp-secondary, #0369a1);
      }
      /* the active zoom button, filled like the active view in Explore; on every map */
      [data-zoom][aria-pressed="true"] { background: var(--q-primary) !important;
                                         color: #fff !important; }
      ._mp-btn:hover { background: rgba(3,105,161,.08); }
    </style>
    """)


def build_map_picker(
    on_change: Callable[[float, float, float | None], None],
    default_layer: str = "street",
    read_only: bool = False,
) -> dict:
    """
    Build the map-picker and return an API dict::

        {
          'open':            fn()               → show the overlay,
          'set_position':    fn(lat, lon, unc)  → place marker (no fly),
          'fly_to':          fn(lat, lon, unc)  → fly + place marker,
          'set_uncertainty': fn(unc)            → resize circle only,
          'clear':           fn()               → remove marker + circle,
          'set_readonly':    fn(bool)           → view-only: pan/zoom + view
                                                  only; marker/handle snap back,
                                                  clicks + slider inert,
        }

    ``on_change(lat, lon, uncertainty_m)`` fires on every marker move /
    circle resize (never while read-only). `set_readonly` is general-purpose —
    any caller can show an existing point without allowing edits.
    """
    # ── NiceGUI event sink (inside Vue app — only used as a socket relay) ─────
    sink    = ui.element("div").style("display:none")
    sink_id = sink.id

    # uid is the HTML id prefix for this instance's raw-HTML elements.
    # Derived from sink_id which is unique per NiceGUI client session.
    uid = f"mp{sink_id}"
    _RO_INIT = "true" if read_only else "false"   # initial value of the JS `ro` flag

    _zoom_buttons = "".join(
        f"""<button class="_mp-btn" title="{tip}" data-zoom="{level}" aria-pressed="false"
          onclick="var a=window['_mpapi_{uid}'];if(a)a.zoomTo({level}, this.parentNode);">
          <i class="material-icons" style="font-size:1.1rem;">{icon}</i>{label}</button>"""
        for label, icon, level, tip in ZOOM_BUTTONS)

    # ── overlay injected directly into <body> (before <div id="app">) ─────────
    # This ensures position:fixed is relative to the viewport with no
    # Quasar/Vue stacking-context parent anywhere in the ancestor chain.
    ui.add_body_html(f"""
<div id="{uid}ov" class="mp-overlay" style="
    display:none; position:fixed; inset:0; z-index:9999;
    background:rgba(0,0,0,.55);
    align-items:center; justify-content:center;">
  <div style="
      width:92vw; max-width:1500px; height:84vh;
      border-radius:8px; overflow:hidden;
      display:flex; flex-direction:column;
      background:var(--tp-base-foreground,#fff);
      box-shadow:0 24px 80px rgba(0,0,0,.4);">
    <!-- header -->
    <div style="
        display:flex; align-items:center; flex-shrink:0; flex-wrap:wrap;
        padding:6px 16px; gap:8px;
        border-bottom:1px solid var(--tp-base-border,#e2e8f0);">
      <span id="{uid}title" style="
          font-size:.8rem; font-weight:600; letter-spacing:.06em;
          text-transform:uppercase; color:var(--tp-base-content,#000);">
        Pick location
      </span>
      <!-- coordinate display (hidden until marker placed) -->
      <span id="{uid}coord" style="
          font-size:.82rem; color:var(--tp-base-soft,#9ca3af);">
        Click the map to set a point
      </span>
      <!-- editable uncertainty (hidden until marker placed) -->
      <span id="{uid}uncrow" style="
          display:none; align-items:center; gap:6px; flex:1; min-width:0;
          font-size:.82rem; color:var(--tp-base-soft,#9ca3af);">
        <span>&#xB1;</span>
        <!-- read-only: the radius as plain text (no input/slider) -->
        <span id="{uid}unctext" style="display:none; color:var(--tp-base-content,#111);">&#x2014;</span>
        <input id="{uid}uncinput" type="number" min="1" step="1"
          style="
            width:70px; font-size:.82rem; flex-shrink:0;
            color:#111; background:#fff; caret-color:#111;
            border:none; border-bottom:1px solid #aaa;
            outline:none; padding:1px 3px; text-align:right;
            -moz-appearance:textfield;"
          title="Uncertainty radius in metres">
        <span style="flex-shrink:0;">m</span>
        <input id="{uid}uncslider" type="range" min="0" max="{len(UNCERTAINTY_STEPS) - 1}" value="0" step="1"
          style="flex:1; min-width:0; accent-color:var(--tp-secondary,#0369a1); cursor:pointer;"
          title="Uncertainty radius in round steps (type an exact value in the field)">
      </span>
      <!-- Copy sits right after the coordinates so it is clear WHAT it copies. -->
      <button id="{uid}copy" class="_mp-btn" style="display:none;"
        title="Copy latitude, longitude and radius (tab-separated)">
        <i class="material-icons" style="font-size:1.1rem;">content_copy</i>Copy
      </button>
      <button id="{uid}recenter" class="_mp-btn" style="display:none;"
        onclick="var a=window['_mpapi_{uid}'];if(a)a.recenter();"
        title="Re-center the map on the point">
        <i class="material-icons" style="font-size:1.1rem;">my_location</i>Re-center
      </button>
      <span style="flex:1;"></span>
      <span role="group" aria-label="Zoom" style="display:inline-flex; flex-shrink:0; gap:4px; margin-right:12px;">
        {_zoom_buttons}
      </span>
      <button onclick="document.getElementById('{uid}ov').style.display='none'"
        style="background:none;border:none;cursor:pointer;
               font-size:20px;line-height:1;padding:4px 8px;
               color:var(--tp-base-faint,#9ca3af);">&#x2715;</button>
    </div>
    <!-- shown by _watch when the map has not started -->
    <div id="{uid}err" role="alert" style="
        display:none; flex-shrink:0; padding:12px 16px; font-size:.9rem;
        color:var(--tp-base-content,#000);">
      The map could not start. Save your work, then reload the page (F5).
    </div>
    <!-- map -->
    <div id="{uid}map" style="flex:1; overflow:hidden; min-height:0;"></div>
    <!-- footer -->
    <div style="
        display:flex; align-items:center; flex-shrink:0;
        padding:8px 16px; gap:12px;
        border-top:1px solid var(--tp-base-border,#e2e8f0);">
      <span style="flex:1;"></span>
      <button class="{dialog_keys.ENTER} {dialog_keys.ESC}"
        onclick="document.getElementById('{uid}ov').style.display='none'"
        style="background:var(--tp-secondary,#0369a1);color:#fff;
               border:none;cursor:pointer;font-size:.85rem;
               padding:6px 18px;border-radius:6px;">
        Done
      </button>
    </div>
  </div>
</div>
""")

    # ── Python event handler ──────────────────────────────────────────────────
    # Display updates happen client-side in updateDisplay(); Python only
    # needs to forward coords to the form fields via on_change.
    def _on_coords(e) -> None:
        d   = e.args or {}
        lat = d.get("lat")
        lng = d.get("lng")
        unc = d.get("uncertainty")
        if lat is None or lng is None:
            return
        on_change(float(lat), float(lng), float(unc) if unc else None)

    sink.on("map-coords", _on_coords)
    listener_id: str = next(iter(sink._event_listeners.values())).id

    # ── Leaflet init script ───────────────────────────────────────────────────
    # init() retries every 80 ms until the overlay is open (clientHeight > 0).
    # The api object is stored on window so open_map() / clear() can call it.
    _js = f"""
(function() {{
    var SINK        = {sink_id};
    var LISTENER_ID = "{listener_id}";
    var uid         = "{uid}";
    var _done = false;

    function emitCoords(lat, lng, unc) {{
        if (!window.socket || !window.did_handshake) return;
        window.socket.emit("event", {{
            id:          SINK,
            client_id:   window.clientId,
            listener_id: LISTENER_ID,
            args:        [JSON.stringify({{lat:lat, lng:lng, uncertainty:unc||null}})]
        }});
    }}

    function init() {{
        if (typeof L === 'undefined') {{ setTimeout(init, 80); return; }}
        var el = document.getElementById(uid + 'map');
        if (!el || el.clientWidth === 0 || el.clientHeight === 0) {{
            setTimeout(init, 80); return;
        }}
        if (_done) return;
        _done = true;

        var map = L.map(el, {{zoomControl:true}}).setView([48.5, 13.5], 5);

        /* ── Tile layers ─────────────────────────────────────────────────── */
        var layers = tpTileLayers();
        (layers['{default_layer}'] || layers.street).addTo(map);
        L.control.layers(
            {{'Street map':layers.street, 'Satellite':layers.satellite,
              'Satellite + labels':layers.satellite_labels}},
            {{}},
            {{position:'topright', collapsed:false}}
        ).addTo(map);

        /* ── Photon geocoder (OSM data, better address coverage than Nominatim) */
        if (L.Control && typeof L.Control.geocoder === 'function'
                && L.Control.Geocoder && L.Control.Geocoder.photon) {{
            L.Control.geocoder({{
                geocoder: L.Control.Geocoder.photon({{
                    nameProperties: ['name', 'street', 'city', 'country']
                }}),
                defaultMarkGeocode: false,
                placeholder: 'Search place or address…',
                errorMessage: 'Nothing found.'
            }})
            .on('markgeocode', function(ev) {{
                var g = ev.geocode;
                if (g.bbox) {{
                    map.fitBounds(g.bbox, {{maxZoom:16}});
                }} else {{
                    map.setView(g.center, 14);
                }}
            }})
            .addTo(map)
            ._expand();
        }}

        /* ── State ───────────────────────────────────────────────────────── */
        /* ro (read-only) is baked in at build time so a map that opens later (e.g. the
           read-only record sheet) is locked from init — toggling it around an async
           open() otherwise races init(), which resets ro here. */
        var marker = null, circle = null, handle = null, unc = 0, ro = {_RO_INIT};
        var savedMarkerLatLng = null;   // official position (snap-back when read-only)

        var coordEl   = document.getElementById(uid + 'coord');
        var uncRow    = document.getElementById(uid + 'uncrow');
        var uncInput  = document.getElementById(uid + 'uncinput');
        var uncSlider = document.getElementById(uid + 'uncslider');
        var uncText   = document.getElementById(uid + 'unctext');
        var copyBtn   = document.getElementById(uid + 'copy');
        var recenterBtn = document.getElementById(uid + 'recenter');
        var titleEl   = document.getElementById(uid + 'title');

        // Read-only mode: no slider / no editable radius field — the radius is plain text
        // beside the coordinates; expose a re-center button; relabel the header.
        if (ro) {{
            if (uncInput)    uncInput.style.display    = 'none';
            if (uncSlider)   uncSlider.style.display   = 'none';
            if (uncText)     uncText.style.display     = 'inline';
            if (recenterBtn) recenterBtn.style.display = 'inline-flex';
            if (titleEl)     titleEl.textContent       = 'Location';
            // With no slider to fill, size the uncertainty row to its content ('none' =
            // 0 0 auto). Plain flex:0 collapses its box to 0 width (min-width:0) so the
            // "± N m" text overflows onto the Copy button; 'none' keeps them apart.
            if (uncRow)      uncRow.style.flex         = 'none';
        }}

        /* Round radii only: an odd one (62500, 1923) says more than is known and takes
           space on the label. The slider's position is an index into STEPS. */
        var STEPS = {list(UNCERTAINTY_STEPS)};
        function stepIndex(u) {{            // the nearest step by ratio; 0 only for "none"
            if (!(u > 0)) return 0;
            var best = 1;
            for (var i = 2; i < STEPS.length; i++) {{
                if (Math.abs(Math.log(STEPS[i] / u)) < Math.abs(Math.log(STEPS[best] / u)))
                    best = i;
            }}
            return best;
        }}
        function snap(u) {{ return STEPS[stepIndex(Math.max(u, 1))]; }}
        /* Dragging the handle: the radius it started from counts as a step too, so a typed
           or loaded one beyond the last step does not collapse to it. */
        var dragFrom = 0;
        function snapDrag(u) {{
            var s = snap(u), far = function(r) {{ return Math.abs(Math.log(r / Math.max(u, 1))); }};
            return dragFrom > 0 && far(dragFrom) < far(s) ? dragFrom : s;
        }}

        function updateDisplay(lat, lng, u) {{
            if (coordEl)   coordEl.textContent    = lat.toFixed(6) + ', ' + lng.toFixed(6);
            if (uncRow)    uncRow.style.display   = 'flex';
            if (uncInput)  uncInput.value         = u ? Math.round(u) : '';
            if (uncSlider) uncSlider.value        = stepIndex(u);
            if (uncText)   uncText.textContent    = (u ? Math.round(u) : 0);
            if (copyBtn)   copyBtn.style.display  = 'inline-flex';
        }}

        function resetDisplay() {{
            if (coordEl)   coordEl.textContent  = 'Click the map to set a point';
            if (uncRow)    uncRow.style.display = 'none';
            if (uncInput)  uncInput.value       = '';
            if (uncSlider) uncSlider.value      = 0;
            if (copyBtn)   copyBtn.style.display = 'none';
        }}

        var mkIcon = L.divIcon({{
            className: '',
            html: '<div style="width:14px;height:14px;border-radius:50%;'
                + 'background:#0369a1;border:2.5px solid #fff;'
                + 'box-shadow:0 1px 5px rgba(0,0,0,.55);cursor:move;"></div>',
            iconSize:[14,14], iconAnchor:[7,7]
        }});
        var hdIcon = L.divIcon({{
            className: '',
            html: '<div style="width:14px;height:14px;border-radius:50%;'
                + 'background:#fff;border:2.5px solid #0369a1;'
                + 'box-shadow:0 1px 4px rgba(0,0,0,.4);cursor:ew-resize;"></div>',
            iconSize:[14,14], iconAnchor:[7,7]
        }});

        function eastOf(c, r) {{
            return L.latLng(c.lat,
                c.lng + r / (6378137 * Math.cos(Math.PI*c.lat/180)) * (180/Math.PI));
        }}

        function placeAt(latlng, newUnc) {{
            if (newUnc !== undefined) unc = newUnc;
            if (!marker) {{
                marker = L.marker(latlng,
                    {{icon:mkIcon, draggable:true, zIndexOffset:100}}).addTo(map);
                marker.on('drag', function(ev) {{
                    if (ro) {{ marker.setLatLng(savedMarkerLatLng); return; }}
                    var p = ev.target.getLatLng();
                    if (circle) circle.setLatLng(p);
                    if (handle && unc) handle.setLatLng(eastOf(p, unc));
                    updateDisplay(p.lat, p.lng, unc);
                }});
                marker.on('dragend', function(ev) {{
                    if (ro) {{ marker.setLatLng(savedMarkerLatLng); return; }}
                    var p = ev.target.getLatLng();
                    emitCoords(p.lat, p.lng, unc || null);
                }});
            }} else {{
                marker.setLatLng(latlng);
            }}

            if (unc > 0) {{
                if (!circle) {{
                    circle = L.circle(latlng, {{
                        radius:unc, color:'#0369a1', weight:2,
                        fillColor:'#0369a1', fillOpacity:0.12
                    }}).addTo(map);
                }} else {{
                    circle.setLatLng(latlng); circle.setRadius(unc);
                }}
                var east = eastOf(latlng, unc);
                if (!handle) {{
                    handle = L.marker(east,
                        {{icon:hdIcon, draggable:true, zIndexOffset:200}}).addTo(map);
                    handle.on('dragstart', function() {{ dragFrom = unc; }});
                    handle.on('drag', function(ev) {{
                        if (!marker) return;
                        if (ro) {{ handle.setLatLng(eastOf(marker.getLatLng(), unc)); return; }}
                        unc = snapDrag(map.distance(marker.getLatLng(), ev.target.getLatLng()));
                        if (circle) circle.setRadius(unc);
                        updateDisplay(marker.getLatLng().lat, marker.getLatLng().lng, unc);
                    }});
                    handle.on('dragend', function(ev) {{
                        if (!marker) return;
                        if (ro) {{ handle.setLatLng(eastOf(marker.getLatLng(), unc)); return; }}
                        var c = marker.getLatLng();
                        unc = snapDrag(map.distance(c, ev.target.getLatLng()));
                        if (circle) circle.setRadius(unc);
                        handle.setLatLng(eastOf(c, unc));
                        emitCoords(c.lat, c.lng, unc);
                    }});
                }} else {{
                    handle.setLatLng(east);
                }}
            }} else {{
                if (circle) {{ circle.remove(); circle = null; }}
                if (handle)  {{ handle.remove(); handle = null; }}
            }}

            updateDisplay(latlng.lat, latlng.lng, unc);
            if (marker) savedMarkerLatLng = marker.getLatLng();
        }}

        /* zoom-based default radius on first click (iNaturalist formula) */
        map.on('click', function(ev) {{
            if (ro) return;
            var r = unc > 0 ? unc
                  : snap((1 / Math.pow(2, map.getZoom())) * 2000000);
            placeAt(ev.latlng, r);
            emitCoords(ev.latlng.lat, ev.latlng.lng, r);
        }});

        /* ── Editable uncertainty input + slider ────────────────────────── */
        function applyUncInput() {{
            if (ro || !marker) return;
            var v = parseInt(uncInput.value, 10);
            if (isNaN(v) || v < 1) return;
            placeAt(marker.getLatLng(), v);
            emitCoords(marker.getLatLng().lat, marker.getLatLng().lng, v);
        }}
        if (uncInput) {{
            uncInput.addEventListener('change', applyUncInput);
            uncInput.addEventListener('keydown', function(e) {{
                if (e.key === 'Enter') {{ applyUncInput(); this.blur(); }}
            }});
        }}
        if (uncSlider) {{
            uncSlider.addEventListener('input', function() {{
                if (ro || !marker) return;
                var v = STEPS[parseInt(this.value, 10)];
                placeAt(marker.getLatLng(), v);
                emitCoords(marker.getLatLng().lat, marker.getLatLng().lng, v || null);
            }});
        }}

        /* ── API object ──────────────────────────────────────────────────── */
        window['_mpapi_' + uid] = {{
            open: function() {{
                document.getElementById(uid + 'ov').style.display = 'flex';
                setTimeout(function() {{ map.invalidateSize(); }}, 120);
            }},
            setPosition: function(lat, lng, u) {{
                placeAt(L.latLng(lat, lng), u != null ? u : unc);
                tpZoomTo(map, [lat, lng], {DEFAULT_ZOOM}, unc,
                         document.querySelector('#' + uid + 'ov [role="group"]'));
            }},
            setUncertainty: function(u) {{
                if (marker) placeAt(marker.getLatLng(), u || 0);
                else unc = u || 0;
            }},
            clear: function() {{
                if (marker) {{ marker.remove(); marker = null; }}
                if (circle) {{ circle.remove(); circle = null; }}
                if (handle) {{ handle.remove(); handle = null; }}
                unc = 0;
                resetDisplay();
            }},
            setReadonly: function(v) {{
                ro = v;
                if (uncInput)  uncInput.disabled  = v;
                if (uncSlider) uncSlider.disabled = v;
            }},
            zoomTo: function(level, group) {{     // on the point; without one, where the map is
                tpZoomTo(map, marker ? marker.getLatLng() : map.getCenter(), level,
                         marker ? unc : 0, group);
            }},
            recenter: function() {{
                if (marker) tpZoomTo(map, marker.getLatLng(), Math.max(map.getZoom(), 12), unc);
            }}
        }};

        document.getElementById(uid + 'err').style.display = 'none';

        /* "Copy" button — lat, lon, radius (tab-separated) to the clipboard */
        if (copyBtn) {{
            var flashCopied = function() {{
                var icon = copyBtn.querySelector('.material-icons');
                if (!icon) return;
                var prev = icon.textContent;
                icon.textContent = 'check';
                setTimeout(function() {{ icon.textContent = prev; }}, 1200);
            }};
            var execCopy = function(text) {{
                var ta = document.createElement('textarea');
                ta.value = text;
                ta.style.position = 'fixed';
                ta.style.top = '0'; ta.style.left = '0'; ta.style.opacity = '0';
                document.body.appendChild(ta);
                ta.focus(); ta.select();
                var ok = false;
                try {{ ok = document.execCommand('copy'); }} catch (e) {{}}
                document.body.removeChild(ta);
                if (ok) flashCopied();
            }};
            copyBtn.onclick = function() {{
                if (!marker) return;
                var c = marker.getLatLng();
                var text = c.lat.toFixed(6) + '\\t' + c.lng.toFixed(6)
                         + '\\t' + (unc ? Math.round(unc) : '');
                /* Clipboard API can reject (focus/permission) even where it
                   exists — always fall back to execCommand on failure. */
                if (navigator.clipboard && navigator.clipboard.writeText) {{
                    navigator.clipboard.writeText(text).then(
                        flashCopied,
                        function() {{ execCopy(text); }}
                    );
                }} else {{
                    execCopy(text);
                }}
            }};
        }}
    }}

    init();
}})();
"""

    ui.timer(0.25, lambda: ui.run_javascript(_js), once=True)

    # ── public API ────────────────────────────────────────────────────────────
    def _run(js: str) -> None:
        ui.run_javascript(js)

    # A map that never starts must say so instead of staying an empty box.
    _watch = (
        f"setTimeout(function(){{if(!window['_mpapi_{uid}'])"
        f"document.getElementById('{uid}err').style.display='block';}},3000);"
    )

    def open_map() -> None:
        # Show the overlay immediately; the init retry loop handles first-time
        # Leaflet startup, and the api.open() call handles invalidateSize.
        _run(
            f"var api=window['_mpapi_{uid}'];"
            f"if(api){{api.open();}}"
            f"else{{document.getElementById('{uid}ov').style.display='flex';"
            f"setTimeout(function(){{var a=window['_mpapi_{uid}'];if(a)a.open();}},300);"
            f"{_watch}}}"
        )

    def set_position(lat: float, lon: float, uncertainty_m: float | None = None) -> None:
        u = str(uncertainty_m) if uncertainty_m is not None else "null"
        _run(f"window['_mpapi_{uid}']?.setPosition({lat},{lon},{u});")

    def fly_to(lat: float, lon: float, uncertainty_m: float | None = None) -> None:
        """Open the overlay and set position, waiting for Leaflet init if needed."""
        u = str(uncertainty_m) if uncertainty_m is not None else "null"
        _run(
            f"var ov=document.getElementById('{uid}ov');ov.style.display='flex';"
            f"(function go(){{"
            f"  if(ov.style.display==='none')return;"   # closed while waiting
            f"  var api=window['_mpapi_{uid}'];"
            f"  if(api){{api.open();api.setPosition({lat},{lon},{u});return;}}"
            f"  setTimeout(go,100);"
            f"}})();"
            f"{_watch}"
        )

    def set_uncertainty(uncertainty_m: float | None) -> None:
        u = str(int(uncertainty_m)) if uncertainty_m is not None else "0"
        _run(f"window['_mpapi_{uid}']?.setUncertainty({u});")

    def clear() -> None:
        _run(f"window['_mpapi_{uid}']?.clear();")

    def set_readonly(read_only: bool) -> None:
        """View-only mode: marker/handle not draggable, map clicks and the
        uncertainty input/slider inert. The map stays viewable."""
        _run(f"window['_mpapi_{uid}']?.setReadonly({str(bool(read_only)).lower()});")

    return {
        "open":            open_map,
        "set_position":    set_position,
        "fly_to":          fly_to,
        "set_uncertainty": set_uncertainty,
        "clear":           clear,
        "set_readonly":    set_readonly,
    }
