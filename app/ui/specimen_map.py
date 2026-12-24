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
from app.ui.map_picker import ZOOM_BUTTONS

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
.sp-radius { stroke: var(--tp-secondary); fill: var(--tp-secondary); fill-opacity: .12; }
.sp-open { margin-top: 8px; padding: 0; border: 0; background: none; cursor: pointer;
           color: var(--q-primary); font-weight: 500; font-size: .8rem; }
.sp-open:hover { text-decoration: underline; }
</style>
<script>
window.spMap = (function () {
  var maps = {}, views = {};       // element id -> map; key -> last view of the same points
  function emit(el, name, detail) { el.dispatchEvent(new CustomEvent(name, {detail: detail})); }

  function draw(id, o) {
    Object.keys(maps).forEach(function (k) {        // maps whose page part was replaced
      if (!maps[k].getContainer().isConnected) { maps[k].remove(); delete maps[k]; }
    });
    var tries = 0;
    (function start() {
      var el = document.getElementById(id);
      if (el && window.L && L.MarkerClusterGroup && window.tpTileLayers) { watch(el, id, o); return; }
      if (++tries < 100) { setTimeout(start, 50); return; }
      if (el) el.textContent = 'The map could not start. Reload the page (F5).';
    })();
  }

  // Leaflet needs a size: a map in a hidden tab is built when it is first shown.
  function watch(el, id, o) {
    if (el._spWatched) return;
    el._spWatched = true;
    new ResizeObserver(function () {
      if (!el.clientWidth || !el.clientHeight) return;
      if (maps[id]) maps[id].invalidateSize(); else build(el, id, o);
    }).observe(el);
  }

  function build(el, id, o) {
    var box = el.appendChild(document.createElement('div'));
    var map = maps[id] = L.map(box, {worldCopyJump: true, maxZoom: 18, scrollWheelZoom: o.wheel});
    map.attributionControl.setPrefix(false);
    if (!o.wheel) {      // a small map in a long page must not catch the scrolling
      map.on('click', function () { map.scrollWheelZoom.enable(); });
      el.addEventListener('mouseleave', function () { map.scrollWheelZoom.disable(); });
    }
    var layers = tpTileLayers();
    (layers[o.layer] || layers.street).addTo(map);
    L.control.layers({'Street map': layers.street, 'Satellite': layers.satellite,
                      'Satellite + labels': layers.satellite_labels},
                     {}, {position: 'topright'}).addTo(map);

    var dot = L.divIcon({className: 'sp-dot', iconSize: [12, 12]});
    var group = L.markerClusterGroup({
      maxClusterRadius: 14, showCoverageOnHover: false,
      iconCreateFunction: function (c) {
        var n = String(c.getChildCount());               // wider from 100 on
        return L.divIcon({className: 'sp-group', iconSize: [22 + 7 * Math.max(0, n.length - 2), 22],
                          html: '<i></i><i></i><b>' + n + '</b>'});
      }});
    group.addLayers(o.points.map(function (p) {
      return L.marker([p[1], p[2]], {icon: dot, spId: p[0], spRadius: p[3]});
    }));
    var bounds = group.getBounds();
    // How exact a dot is: always shown for one place, else for the dot that was clicked.
    var circle = null;
    function showCircle(latlng, radius) {
      if (circle) { circle.remove(); circle = null; }
      if (radius > 0) circle = L.circle(latlng, {radius: radius, weight: 1.5, interactive: false,
                                                 className: 'sp-radius'}).addTo(map);
      return circle;
    }
    var place, radius;
    if (o.onePlace && o.points.length) {
      place = L.latLng(o.points[0][1], o.points[0][2]); radius = o.points[0][3];
      if (radius > 0) bounds.extend(place.toBounds(2 * radius));
    }
    group.on('click', function (e) {
      var spId = e.layer.options.spId;
      map._spPopup = L.popup({maxWidth: 440, minWidth: 220, offset: [0, -2]})
        .setLatLng(e.layer.getLatLng()).setContent('…');
      map._spPopup._spId = spId;
      if (!o.onePlace) {
        var shown = showCircle(e.layer.getLatLng(), e.layer.options.spRadius);
        map._spPopup.on('remove', function () {
          if (shown && circle === shown) showCircle(null, 0);
        });
      }
      map._spPopup.openOn(map);
      emit(el, 'sppick', spId);
    });
    el.addEventListener('click', function (e) {
      var b = e.target.closest && e.target.closest('.sp-open');
      if (b) emit(el, 'spopen', Number(b.dataset.id));
    });

    // Redrawn with the same points (a save elsewhere in the app): stay where the user was.
    var sig = JSON.stringify(o.points), last = o.key && views[o.key];
    if (last && last.sig === sig) map.setView(last.center, last.zoom);
    else if (o.points.length) map.fitBounds(bounds, {maxZoom: o.maxZoom, padding: [30, 30]});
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


def zoom_buttons(zoom_to: Callable[[int, ui.element], None]) -> None:
    """The picker's Country / Region / Site buttons, for the map `zoom_to` belongs to."""
    with ui.row().classes("items-center gap-1").props('role=group aria-label="Zoom"') as group:
        for label, icon, level, tip in ZOOM_BUTTONS:
            ui.button(label, icon=icon, on_click=lambda _, z=level: zoom_to(z, group)) \
                .props(f"flat dense no-caps size=sm data-zoom={level}").tooltip(tip)


def build_specimen_map(
    points: list[tuple[int, float, float, float | None]],
    popup_html: Callable[[int], str],
    *,
    height: str,
    on_open: Callable[[int], None] | None = None,
    one_place: bool = False,
    max_zoom: int = 8,
    wheel_zoom: bool = True,
    key: str | None = None,
) -> Callable[[int, ui.element], None]:
    """Show ``points`` (specimen id, latitude, longitude, uncertainty in m), one dot each.

    ``popup_html(id)`` must return escaped html (``record_summary``). ``on_open`` adds an
    "Open record" button to the popup. ``one_place`` (all points share one event)
    shows the uncertainty circle from the start. ``max_zoom`` limits the opening view, not
    the user. ``key`` keeps the view when the same points are drawn again.

    Returns ``zoom_to(level, group)`` for ``zoom_buttons``, which centres on the first point and never goes closer than
    its whole uncertainty circle fits."""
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
               "onePlace": one_place, "maxZoom": max_zoom,
               "wheel": wheel_zoom, "key": key}
    ui.run_javascript(f"spMap.draw('c{box.id}', {_js(options)})")

    def _zoom_to(level: int, group: ui.element) -> None:
        _, lat, lon, radius = points[0]
        ui.run_javascript(f"spMap.zoomTo('c{box.id}', {lat}, {lon}, {level}, "
                          f"{radius or 0}, 'c{group.id}')")

    return _zoom_to


def _js(value) -> str:
    return json.dumps(value).replace("</", "<\\/")
