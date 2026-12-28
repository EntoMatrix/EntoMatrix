"""The map picker must start without internet, and say so when it cannot start.

Leaflet used to come from a CDN once per page load. A page opened before the network
was up (laptop just woken) had no Leaflet, and the picker stayed an empty box for good.
These tests drive the real picker in Chromium with every non-local request blocked.
"""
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
from app.ui.map_picker import add_map_assets, build_map_picker

ng_app.add_static_files('/static', 'app/static')

@ui.page('/')
def page():
    add_map_assets()
    said = ui.label('unmoved').props('data-testid=said')
    picker = build_map_picker(lambda *_: said.set_text('moved'))
    ui.button('lock', on_click=lambda: picker['set_readonly'](True))
    ui.button('unlock', on_click=lambda: picker['set_readonly'](False))
    ui.button('open-map', on_click=picker['open'])
    ui.button('fly-vague', on_click=lambda: picker['fly_to'](48.1, 11.5, 71000))
    ui.button('fly-to', on_click=lambda: picker['fly_to'](48.1, 11.5, 100))

ui.run(host='127.0.0.1', port=int(sys.argv[1]), show=False, reload=False)
"""


@pytest.fixture(scope="module")
def picker_url(tmp_path_factory):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    log_path = tmp_path_factory.mktemp("picker") / "server.log"
    with log_path.open("w") as log:
        proc = subprocess.Popen([sys.executable, "-c", _SERVER, str(port)],
                                cwd=REPO, stdout=log, stderr=subprocess.STDOUT)
        try:
            deadline = time.monotonic() + 120
            while True:
                with socket.socket() as s:
                    if s.connect_ex(("127.0.0.1", port)) == 0:
                        break
                if proc.poll() is not None or time.monotonic() > deadline:
                    pytest.fail("picker server did not start:\n" + log_path.read_text())
                time.sleep(0.1)
            yield f"http://127.0.0.1:{port}/"
        finally:
            proc.terminate()
            proc.wait(timeout=10)


@pytest.fixture
def offline_page(picker_url):
    """A browser page that can reach the app's own server and nothing else."""
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chromium")  # the full build the app installs
        page = browser.new_page()
        page.route("**/*", lambda r: r.continue_()
                   if r.request.url.startswith(picker_url) else r.abort())
        yield page
        browser.close()


@pytest.mark.parametrize("button", ["open-map", "fly-to"])
def test_map_starts_without_internet(offline_page, picker_url, button):
    offline_page.goto(picker_url)
    offline_page.get_by_role("button", name=button).click()
    expect(offline_page.locator(".leaflet-control-zoom")).to_be_visible()
    expect(offline_page.locator(".leaflet-control-geocoder")).to_be_visible()
    offline_page.wait_for_timeout(4000)      # past the "could not start" delay
    expect(offline_page.get_by_text("The map could not start")).to_be_hidden()


@pytest.mark.parametrize("button", ["open-map", "fly-to"])
def test_message_when_the_map_cannot_start(offline_page, picker_url, button):
    offline_page.route("**/leaflet.js", lambda r: r.abort())
    offline_page.goto(picker_url)
    offline_page.get_by_role("button", name=button).click()
    expect(offline_page.get_by_text("The map could not start")).to_be_visible(timeout=8000)


def test_a_locked_map_is_locked_from_its_first_opening(offline_page, picker_url):
    """The lock comes before the map has started. It was lost then, and the point of a reused event could be moved."""
    page = offline_page
    page.goto(picker_url)
    said, dots = page.get_by_test_id("said"), page.locator(".leaflet-marker-icon:visible")

    def try_to_move():
        page.wait_for_timeout(800)                                  # the zoom has ended
        where = [d.bounding_box() for d in dots.all()]
        for box in where:                                           # the point and the handle of its circle
            page.mouse.move(box["x"] + 7, box["y"] + 7)
            page.mouse.down()
            page.mouse.move(box["x"] + 90, box["y"] + 60, steps=6)
            page.mouse.up()
        return where

    for button, expected in (("lock", "unmoved"), ("unlock", "moved")):
        page.get_by_role("button", name=button, exact=True).click()
        page.get_by_role("button", name="fly-vague").click()
        expect(dots).to_have_count(2)
        locked = button == "lock"
        expect(page.get_by_text("Location", exact=True) if locked else page.get_by_text("Pick location")).to_be_visible()
        assert page.locator("input[type=range]").is_visible() != locked
        assert len(try_to_move()) == 2
        if locked:
            page.locator(".leaflet-container").click(position={"x": 60, "y": 300})
        page.wait_for_timeout(300)
        expect(said).to_have_text(expected)
        page.get_by_role("button", name="Done").click()


def test_failed_map_can_be_closed(offline_page, picker_url):
    offline_page.route("**/leaflet.js", lambda r: r.abort())
    offline_page.goto(picker_url)
    offline_page.get_by_role("button", name="fly-to").click()
    done = offline_page.get_by_role("button", name="Done")
    expect(done).to_be_visible()
    done.click()
    offline_page.wait_for_timeout(500)       # the retry loop runs every 100 ms
    expect(done).to_be_hidden()


def test_radius_comes_in_round_steps_but_typed_values_stay_exact(offline_page, picker_url):
    from app.ui.map_picker import UNCERTAINTY_STEPS as steps
    page = offline_page
    page.goto(picker_url)
    page.get_by_role("button", name="open-map").click()
    expect(page.locator(".leaflet-control-zoom")).to_be_visible()
    page.wait_for_timeout(500)
    field, slider = page.locator("[id$=uncinput]"), page.locator("[id$=uncslider]")
    box = page.locator(".leaflet-container").bounding_box()
    x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2

    def radius():
        return int(field.input_value())

    page.mouse.click(x, y)                  # all of Europe in view: the largest step
    assert radius() == steps[-1] == 10000
    slider.focus()
    page.keyboard.press("Home")             # no uncertainty at all ...
    assert field.input_value() == ""
    page.keyboard.press("ArrowRight")       # ... and the smallest one offered
    assert radius() == 5
    page.keyboard.press("Home")

    for _ in range(6):                      # close enough to grab the circle's handle
        page.locator(".leaflet-control-zoom-in").click()
        page.wait_for_timeout(400)
    page.mouse.click(x, y)
    first = radius()
    assert first in steps[1:-1]
    slider.focus()
    page.keyboard.press("ArrowLeft")
    assert radius() == steps[steps.index(first) - 1]

    page.keyboard.press("ArrowRight")
    before = radius()
    handle = page.locator(".leaflet-marker-icon").nth(1).bounding_box()
    hx, hy = handle["x"] + handle["width"] / 2, handle["y"] + handle["height"] / 2
    page.mouse.move(hx, hy)
    page.mouse.down()
    page.mouse.move(hx + 83, hy, steps=7)
    page.mouse.up()
    assert radius() in steps and radius() > before

    field.fill("62500")                     # beyond the slider's end
    field.press("Enter")
    assert radius() == 62500
    page.locator(".leaflet-control-zoom-out").click()
    page.wait_for_timeout(400)
    page.locator(".leaflet-control-zoom-out").click()
    page.wait_for_timeout(400)
    field.fill("22000")                     # beyond the last step: a small drag outwards ...
    field.press("Enter")
    handle = page.locator(".leaflet-marker-icon").nth(1).bounding_box()
    hx, hy = handle["x"] + handle["width"] / 2, handle["y"] + handle["height"] / 2
    page.mouse.move(hx, hy)
    page.mouse.down()
    page.mouse.move(hx + 12, hy, steps=4)
    page.mouse.up()
    assert radius() == 22000                # ... must not shrink it to 10 km
    field.fill("1923")
    field.press("Enter")
    assert radius() == 1923
    page.mouse.click(x - 60, y + 40)        # moving the point keeps the typed radius
    assert radius() == 1923
    slider.focus()
    page.keyboard.press("ArrowRight")       # from the nearest step (2000) to the next
    assert radius() == 3000


def test_every_step_prints_short():
    from app.services.label_text import format_coords
    from app.ui.map_picker import UNCERTAINTY_STEPS as steps
    assert list(steps) == sorted(set(steps))
    for m in steps[1:]:
        printed = format_coords(48.0, 11.0, m).split("±")[1]
        metres = (float(printed[:-2]) * 1000 if printed.endswith("km") else float(printed[:-1]))
        assert metres == m, (m, printed)


def test_zoom_buttons_go_to_the_point(offline_page, picker_url):
    page = offline_page
    levels = []
    page.on("request", lambda q: levels.append(int(q.url.split("/")[3]))
            if "tile.openstreetmap.org" in q.url else None)
    page.goto(picker_url)
    page.get_by_role("button", name="open-map").click()
    expect(page.locator(".leaflet-control-zoom")).to_be_visible()
    page.wait_for_timeout(500)
    box = page.locator(".leaflet-container").bounding_box()
    cx, cy = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2

    def zoom(name, level):
        page.get_by_role("button", name=name).click()
        page.wait_for_timeout(900)
        assert levels[-1] == level

    zoom("Region", 10)                      # works before a point is set
    zoom("Country", 5)
    page.mouse.click(cx - 150, cy + 90)
    radius = page.locator('input[type=number]').first       # exact enough for Site
    radius.fill('5')
    radius.press('Tab')
    on = page.locator('[data-zoom][aria-pressed="true"]')
    for name, level in (("Site", 15), ("Country", 5), ("Region", 10)):
        zoom(name, level)
        expect(on).to_have_count(1)
        expect(on).to_contain_text(name)
        m = page.locator(".leaflet-marker-icon").first.bounding_box()
        assert abs(m["x"] + m["width"] / 2 - cx) < 3 and abs(m["y"] + m["height"] / 2 - cy) < 3
    page.locator(".leaflet-control-zoom-in").click()
    expect(on).to_have_count(0)


def test_no_automatic_zoom_goes_into_the_uncertainty_circle(offline_page, picker_url):
    page = offline_page
    page.goto(picker_url)

    def whole_circle_visible(share):
        page.wait_for_timeout(1000)
        c = page.locator(".leaflet-overlay-pane path").first.bounding_box()
        m = page.locator(".leaflet-container").bounding_box()
        assert c["x"] >= m["x"] and c["x"] + c["width"] <= m["x"] + m["width"]
        assert c["y"] >= m["y"] and c["y"] + c["height"] <= m["y"] + m["height"]
        assert c["height"] > m["height"] * share

    page.get_by_role("button", name="fly-vague").click()
    expect(page.locator(".leaflet-control-zoom")).to_be_visible()
    whole_circle_visible(0.05)                      # opening on a saved point: at Country
    expect(page.locator('[data-zoom][aria-pressed="true"]')).to_contain_text("Country")
    page.get_by_role("button", name="Site").click()
    whole_circle_visible(0.25)
