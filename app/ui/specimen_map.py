"""Specimens on a map, in the page: Explore's Map view and the Records sheets (#40).

Modelled on the TaxonPages map: one dot per specimen, dots closer than 14 px grouped into a
numbered circle, a small popup on click. A circle zooms in when clicked; specimens on exactly
the same point fan out instead, since no zoom would ever separate them. A clicked dot also
shows its uncertainty circle, so that a vague point does not pass for an exact one.

``build_specimen_map`` is the only entry point. The popup's html is asked from the server on
click, so a large result set sends only ids and coordinates. For *picking* a point see
``map_picker``; both use the same tile layers (``tpTileLayers`` there).
"""
from __future__ import annotations

import json
from collections.abc import Callable

from nicegui import ui

from app.config import get_config
from app.ui.map_picker import DEFAULT_ZOOM, ZOOM_BUTTONS

HEAD_HTML = """<style>
.sp-map { position: relative; z-index: 0; isolation: isolate; width: 100%;
          border-radius: 6px; overflow: hidden; background: var(--tp-base-background); }
.sp-map > div { position: absolute; inset: 0; }
/* TaxonPages' dark map: only the street tiles are recoloured, never the satellite image. */
.dark .sp-map .tp-street-tiles { filter: brightness(.6) invert(1) contrast(3)
                                         hue-rotate(200deg) saturate(.3) brightness(.7); }
/* Blue like everything clickable (and the location picker); the ring keeps a dot visible on
   water and on the satellite image. */
.sp-dot { background: var(--tp-secondary); border: 1.5px solid #fff; border-radius: 50%;
          box-shadow: 0 0 2px rgba(0,0,0,.6); }
.sp-dot:hover { transform-origin: center; filter: brightness(1.25); }
/* No `position` on .sp-dot / .sp-group: Leaflet places them absolutely. */
.sp-group i { position: absolute; border-radius: 11px; background: var(--tp-secondary); }
.sp-group i:nth-child(1) { inset: 0; opacity: .5; }
.sp-group i:nth-child(2) { inset: 2px; }
.sp-group b { position: absolute; inset: 0; display: flex; align-items: center;
              justify-content: center; color: #fff; font-size: 10px; font-weight: 600; line-height: 1; }
.sp-map .leaflet-popup-content-wrapper, .sp-map .leaflet-popup-tip {
  background: var(--tp-base-foreground); color: var(--tp-base-content); }
.sp-map .leaflet-popup-content { margin: 12px 16px; font: inherit; }
.sp-map .leaflet-popup-content .rs-top { flex-wrap: wrap; }
.sp-map .leaflet-popup-content .rs-spacer { display: none; }
/* Permits: dots by group (the class comes with the point), and the area. */
.sp-dot--check { background: var(--tp-warning); }
.sp-dot--added { background: #7c5cd6; }
.sp-dot--excluded { background: #8a8a8a; }
.sp-area { stroke: var(--tp-secondary); fill: var(--tp-secondary); fill-opacity: .1; }
.sp-radius { stroke: var(--tp-secondary); fill: var(--tp-secondary); fill-opacity: .12; }
.sp-open { margin-top: 8px; padding: 0; border: 0; background: none; cursor: pointer;
           color: var(--q-primary); font-weight: 500; font-size: .8rem; }
.sp-open:hover { text-decoration: underline; }
</style>
<script>
window.spMap = (function () {
  var maps = {}, views = {};       // element id -> map; key -> last view of the same points
  var pending = {}, timer = null;  // maps whose page part is not there yet
  function emit(el, name, detail) { el.dispatchEvent(new CustomEvent(name, {detail: detail})); }

  function draw(id, o) {
    Object.keys(maps).forEach(function (k) {        // maps whose page part was replaced
      if (!maps[k].getContainer().isConnected) { maps[k].remove(); delete maps[k]; }
    });
    pending[id] = {o: o, since: 0};
    var ids = Object.keys(pending);                 // the newest 20; older ones are replaced
    while (ids.length > 20) delete pending[ids.shift()];
    start();
  }

  // A hidden main tab is not in the document at all, so its map can wait here for long.
  function start() {
    clearTimeout(timer);
    Object.keys(pending).forEach(function (id) {
      var el = document.getElementById(id), p = pending[id];
      if (!el) return;
      p.since = p.since || Date.now();
      if (window.L && L.MarkerClusterGroup && window.tpTileLayers) watch(el, id, p.o);
      else if (Date.now() - p.since < 5000) return;
      else el.textContent = 'The map could not start. Reload the page (F5).';
      delete pending[id];
    });
    if (Object.keys(pending).length) timer = setTimeout(start, 100);
  }

  // Leaflet needs a size: a map in a hidden tab is built when it is first shown.
  function watch(el, id, o) {
    if (el._spWatched) return;
    el._spWatched = true;
    new ResizeObserver(function () {
      if (!el.clientWidth || !el.clientHeight) return;
      if (maps[id]) maps[id].invalidateSize(); else build(el, id, o);
    }).observe(el);
    // On `el`, once: the map in it is built anew when a hidden tab comes back.
    el.addEventListener('mouseleave', function () {
      if (!o.wheel && maps[id]) maps[id].scrollWheelZoom.disable();
    });
    el.addEventListener('click', function (e) {
      var b = e.target.closest && e.target.closest('.sp-open');
      if (b) emit(el, 'spopen', Number(b.dataset.id));
    });
  }

  function build(el, id, o) {
    el.replaceChildren();
    var box = el.appendChild(document.createElement('div'));
    var map = maps[id] = L.map(box, {worldCopyJump: true, maxZoom: 18, scrollWheelZoom: o.wheel});
    map.attributionControl.setPrefix(false);
    if (!o.wheel) {      // a small map in a long page must not catch the scrolling
      map.on('click', function () { map.scrollWheelZoom.enable(); });
    }
    var layers = tpTileLayers();
    (layers[o.layer] || layers.street).addTo(map);
    L.control.layers({'Street map': layers.street, 'Satellite': layers.satellite,
                      'Satellite + labels': layers.satellite_labels},
                     {}, {position: 'topright'}).addTo(map);

    function dot(kind) {
      return L.divIcon({className: 'sp-dot' + (kind ? ' sp-dot--' + kind : ''), iconSize: [12, 12]});
    }
    var area = o.area && L.geoJSON(o.area, {interactive: false,
                                            style: {className: 'sp-area', weight: 2}}).addTo(map);
    var group = L.markerClusterGroup({
      maxClusterRadius: 14, showCoverageOnHover: false,
      zoomToBoundsOnClick: false, spiderfyOnMaxZoom: false,        // see clusterclick
      iconCreateFunction: function (c) {
        var n = String(c.getChildCount());               // wider from 100 on
        return L.divIcon({className: 'sp-group', iconSize: [22 + 7 * Math.max(0, n.length - 2), 22],
                          html: '<i></i><i></i><b>' + n + '</b>'});
      }});
    group.addLayers(o.points.map(function (p) {
      return L.marker([p[1], p[2]], {icon: dot(p[4]), spId: p[0], spRadius: p[3]});
    }));
    function withRadii(markers) {
      var b = L.latLngBounds([]);
      markers.forEach(function (m) {
        b.extend(m.options.spRadius > 0 ? truePoint(m).toBounds(2 * m.options.spRadius)
                                        : truePoint(m));
      });
      return b;
    }
    // A fanned-out dot is drawn beside its place.
    function truePoint(m) { return m._preSpiderfyLatlng || m.getLatLng(); }
    // How exact a dot is: always shown for one place, else for the dot that was clicked.
    var circle = null;
    function showCircle(latlng, radius) {
      if (circle) { circle.remove(); circle = null; }
      if (radius > 0) circle = L.circle(latlng, {radius: radius, weight: 1.5, interactive: false,
                                                 className: 'sp-radius'}).addTo(map);
      return circle;
    }
    var place, radius;
    if (o.zooms && o.points.length) {
      place = L.latLng(o.points[0][1], o.points[0][2]); radius = o.points[0][3];
    }
    group.on('click', function (e) {
      var spId = e.layer.options.spId;
      map._spPopup = L.popup({maxWidth: 440, minWidth: 220, offset: [0, -2]})
        .setLatLng(e.layer.getLatLng()).setContent('…');
      map._spPopup._spId = spId;
      if (!o.zooms) {
        var shown = showCircle(truePoint(e.layer), e.layer.options.spRadius);
        map._spPopup.on('remove', function () {
          if (shown && circle === shown) showCircle(null, 0);
        });
      }
      map._spPopup.openOn(map);
      emit(el, 'sppick', spId);
    });
    // A circle zooms in, but not closer than the uncertainty of its specimens fits
    // (docs/design.md). Where that shows nothing new, it fans out.
    group.on('clusterclick clusterkeypress', function (e) {
      if (e.type === 'clusterkeypress' && e.originalEvent.key !== 'Enter') return;
      var inside = e.layer.getAllChildMarkers(), b = e.layer.getBounds();
      var level = b.getNorthEast().equals(b.getSouthWest()) ? 0
        : map.getBoundsZoom(withRadii(inside), false, L.point(40, 40));
      if (level > map.getZoom()) map.setView(b.getCenter(), level); else e.layer.spiderfy();
    });

    // Redrawn with the same points (a save elsewhere in the app): stay where the user was.
    var sig = JSON.stringify([o.points, o.area]), last = o.key && views[o.key];
    if (last && last.sig === sig) map.setView(last.center, last.zoom);
    else if (place) tpZoomTo(map, place, o.zoom, radius, document.getElementById(o.zooms));
    else if (area) map.fitBounds(area.getBounds(), {padding: [20, 20]});
    else if (o.points.length) map.fitBounds(withRadii(group.getLayers()), {maxZoom: 8, padding: [30, 30]});
    else map.setView([48.5, 13.5], 4);
    map.addLayer(group);                                // after the view: both need one
    if (place) showCircle(place, radius);
    if (o.key) map.on('moveend', function () {
      views[o.key] = {sig: sig, center: map.getCenter(), zoom: map.getZoom()};
    });
  }

  function popup(id, spId, html) {
    var p = maps[id] && maps[id]._spPopup;
    if (p && p._spId === spId) p.setContent(html);      // not one opened in the meantime
  }
  function zoomTo(id, lat, lon, level, radius, groupId) {
    if (maps[id]) tpZoomTo(maps[id], [lat, lon], level, radius, document.getElementById(groupId));
  }
  return {draw: draw, popup: popup, zoomTo: zoomTo, maps: maps};
})();
</script>"""


def _zoom_buttons(zoom_to: Callable[[int], None]) -> None:
    for label, icon, level, tip in ZOOM_BUTTONS:
        ui.button(label, icon=icon, on_click=lambda _, z=level: zoom_to(z)) \
            .props(f"flat dense no-caps size=sm data-zoom={level}").tooltip(tip)


def build_specimen_map(
    points: list[tuple],
    popup_html: Callable[[int], str],
    *,
    height: str,
    on_open: Callable[[int], None] | None = None,
    zooms: ui.element | None = None,
    wheel_zoom: bool = True,
    key: str | None = None,
    area: dict | None = None,
) -> None:
    """Show ``points`` (specimen id, latitude, longitude, uncertainty in m), one dot each.
    A fifth value colours the dot (``check``, ``added``, ``excluded``). ``area``: a GeoJSON
    geometry drawn below the dots; the view then opens on it.

    ``popup_html(id)`` must return escaped html (``record_summary``). ``on_open`` adds an
    "Open record" button to the popup. ``key`` keeps the view when the same points are
    drawn again. The view opens on all points.

    ``zooms``: only when all points share one place. The element that gets the picker's
    Country / Region / Site buttons; the map then opens at Country, with the uncertainty
    circle."""
    box = ui.element("div").classes("sp-map").style(f"height:{height}")

    def _pick(e) -> None:
        sp_id = int(e.args["detail"])
        html = popup_html(sp_id)
        if on_open is not None:
            html += f'<button class="sp-open" data-id="{sp_id}">Open record</button>'
        ui.run_javascript(f"spMap.popup('c{box.id}', {sp_id}, {_js(html)})")

    box.on("sppick", _pick, args=["detail"])
    if on_open is not None:
        box.on("spopen", lambda e: on_open(int(e.args["detail"])), args=["detail"])
    options = {"points": points, "layer": get_config().map_default_layer,
               "zooms": f"c{zooms.id}" if zooms is not None else None, "zoom": DEFAULT_ZOOM,
               "wheel": wheel_zoom, "key": key, "area": area}
    ui.run_javascript(f"spMap.draw('c{box.id}', {_js(options)})")

    if zooms is not None:
        _, lat, lon, radius = points[0]
        with zooms:
            _zoom_buttons(lambda level: ui.run_javascript(
                f"spMap.zoomTo('c{box.id}', {lat}, {lon}, {level}, "
                f"{radius or 0}, 'c{zooms.id}')"))


def _js(value) -> str:
    return json.dumps(value).replace("</", "<\\/")
