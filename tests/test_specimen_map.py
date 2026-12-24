"""The specimen map in a real browser: dots, groups, popup, and where they are drawn."""
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest
from playwright.sync_api import expect, sync_playwright

REPO = Path(__file__).resolve().parents[1]

_SERVER = """
import sys
from nicegui import app as ng_app, ui
from app.ui.map_picker import add_map_assets
from app.ui.specimen_map import HEAD_HTML, build_specimen_map

ng_app.add_static_files('/static', 'app/static')
FAR = [(1, 38.25, -8.66, 70000.0), (2, 55.0, 10.0, None), (3, 45.0, 25.0, 5.0)]
SAME = [(i, 45.8, 16.0, 100.0) for i in range(10, 14)]

@ui.page('/')
def page():
    add_map_assets()
    ui.add_head_html(HEAD_HTML)
    log = ui.label('').props('id=log')
    box = ui.column().classes('w-full')
    def show(points, **kw):
        box.clear()
        with box:
            build_specimen_map(points, lambda i: f'<b>species {i} &lt;x&gt;</b>', height='500px',
                               on_open=lambda i: log.set_text(f'open {i}'), **kw)
    ui.button('all', on_click=lambda: show(FAR + SAME, key='k'))
    ui.button('many', on_click=lambda: show([(i, 45.8, 16.0, None) for i in range(1234)]))
    def event(unc):
        box.clear()
        with box:
            zooms = ui.row().props('role=group')
            build_specimen_map([(7, 44.4, 11.8, unc)], lambda i: '', height='500px',
                               zooms=zooms, wheel_zoom=False)
    ui.button('event', on_click=lambda: event(2500.0))
    ui.button('exact', on_click=lambda: event(5.0))
    ui.button('vague', on_click=lambda: event(71000.0))

ui.run(host='127.0.0.1', port=int(sys.argv[1]), show=False, reload=False)
"""


@pytest.fixture(scope="module")
def url(tmp_path_factory):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    log_path = tmp_path_factory.mktemp("specimen_map") / "server.log"
    with log_path.open("w") as log:
        proc = subprocess.Popen([sys.executable, "-c", _SERVER, str(port)],
                                cwd=REPO, stdout=log, stderr=subprocess.STDOUT)
        try:
            deadline = time.monotonic() + 30
            while True:
                with socket.socket() as s:
                    if s.connect_ex(("127.0.0.1", port)) == 0:
                        break
                if proc.poll() is not None or time.monotonic() > deadline:
                    pytest.fail("server did not start:\n" + log_path.read_text())
                time.sleep(0.1)
            yield f"http://127.0.0.1:{port}/"
        finally:
            proc.terminate()
            proc.wait(timeout=10)


@pytest.fixture
def page(url):
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chromium")
        page = browser.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.route("**/*", lambda r: r.continue_()
                   if r.request.url.startswith(url) else r.abort())    # no map tiles
        page.goto(url)
        page.wait_for_function("window.did_handshake")
        yield page
        browser.close()
        assert errors == []


# Every marker on screen: how far (px) it is drawn from where its coordinates belong.
_OFFSETS = """() => {
  const map = Object.values(spMap.maps).pop(), box = map.getContainer().getBoundingClientRect();
  const out = [];
  map.eachLayer(l => {
    if (!l._icon) return;
    const r = l._icon.getBoundingClientRect(), p = map.latLngToContainerPoint(l.getLatLng());
    out.push(Math.hypot(r.x + r.width / 2 - box.x - p.x, r.y + r.height / 2 - box.y - p.y));
  });
  return out;
}"""


def test_dots_groups_and_popup(page):
    page.get_by_role("button", name="all").click()
    dots, groups = page.locator(".sp-dot"), page.locator(".sp-group")
    expect(dots).to_have_count(3)
    expect(groups).to_have_count(1)
    expect(groups).to_have_text("4")
    offsets = page.evaluate(_OFFSETS)
    assert len(offsets) == 4 and max(offsets) < 2, offsets

    groups.click()                          # the same point: fans out instead of zooming
    expect(dots).to_have_count(7)
    page.wait_for_timeout(400)
    dots.last.click()
    popup = page.locator(".leaflet-popup-content")
    expect(popup).to_contain_text("species 1")
    expect(popup).to_contain_text("<x>")
    expect(page.locator(".sp-radius")).to_have_count(1)
    shown = popup.inner_text().split()[1]
    popup.get_by_role("button", name="Open record").click()
    expect(page.locator("#log")).to_have_text(f"open {shown}")
    page.locator(".leaflet-popup-close-button").click()
    expect(page.locator(".sp-radius")).to_have_count(0)


def test_redrawing_the_same_points_keeps_the_view(page):
    page.get_by_role("button", name="all").click()
    expect(page.locator(".sp-dot")).to_have_count(3)
    page.locator(".leaflet-control-zoom-in").click()
    page.wait_for_timeout(600)
    zoom = "Object.values(spMap.maps).map(m => m.getZoom())"
    before = page.evaluate(zoom)
    page.get_by_role("button", name="all").click()
    page.wait_for_timeout(600)
    assert page.evaluate(zoom) == before     # one map: the replaced one is gone


def test_one_place_shows_its_circle_from_the_start(page):
    page.get_by_role("button", name="event").click()
    expect(page.locator(".sp-dot")).to_have_count(1)
    expect(page.locator(".sp-radius")).to_have_count(1)
    assert max(page.evaluate(_OFFSETS)) < 2


def test_a_large_count_fits_into_its_circle(page):
    page.get_by_role("button", name="many").click()
    group = page.locator(".sp-group")
    expect(group).to_have_text("1234")
    circle, text = group.evaluate("""el => {
      const r = document.createRange(); r.selectNodeContents(el.querySelector('b'));
      return [el.getBoundingClientRect().width, r.getBoundingClientRect().width]; }""")
    assert text + 6 < circle
    assert max(page.evaluate(_OFFSETS)) < 2


def test_zoom_button_centres_on_the_point(page):
    page.get_by_role("button", name="exact").click()
    expect(page.locator(".sp-dot")).to_have_count(1)
    page.get_by_role("button", name="Site").click()
    page.wait_for_function("Object.values(spMap.maps).pop().getZoom() === 15")
    lat, lon = page.evaluate(
        "(c => [c.lat, c.lng])(Object.values(spMap.maps).pop().getCenter())")
    assert abs(lat - 44.4) < 0.001 and abs(lon - 11.8) < 0.001


@pytest.mark.parametrize("point, level", [("event", 13), ("vague", 8)])
def test_site_zoom_shows_the_whole_uncertainty_circle(page, point, level):
    page.get_by_role("button", name=point).click()
    expect(page.locator(".sp-dot")).to_have_count(1)
    page.get_by_role("button", name="Site").click()
    page.wait_for_timeout(900)
    zoom = page.evaluate("Object.values(spMap.maps).pop().getZoom()")
    c, m = page.locator(".sp-radius").bounding_box(), page.locator(".sp-map").bounding_box()
    assert zoom == level
    assert c["x"] >= m["x"] and c["x"] + c["width"] <= m["x"] + m["width"]
    assert c["y"] >= m["y"] and c["y"] + c["height"] <= m["y"] + m["height"]
    assert max(c["width"], c["height"]) > 200          # and no further out than needed


def test_the_pressed_zoom_button_is_marked_until_zoomed_otherwise(page):
    page.get_by_role("button", name="exact").click()
    expect(page.locator(".sp-dot")).to_have_count(1)
    on = page.locator('[data-zoom][aria-pressed="true"]')
    expect(on).to_contain_text("Country")                 # how it opens
    assert page.evaluate("Object.values(spMap.maps).pop().getZoom()") == 5
    for name in ("Site", "Country"):
        page.get_by_role("button", name=name).click()
        page.wait_for_timeout(700)
        expect(on).to_have_count(1)
        expect(on).to_contain_text(name)
    page.locator(".leaflet-control-zoom-in").click()
    expect(on).to_have_count(0)
