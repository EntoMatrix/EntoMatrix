"""The area of a permit in a real browser: search a region, draw on the map (#188)."""
import shapely
from playwright.sync_api import expect
from sqlalchemy.orm import Session

from app.models import Permit
from tests.test_permits_tab import AREA, _open, world  # noqa: F401  (the fixture)


def _edit(page):
    _open(page, "Alps, beetles")
    page.get_by_role("button", name="Edit", exact=True).click()


def _saved(page, engine):
    page.get_by_role("button", name="Save").click()
    expect(page.locator(".text-xl")).to_have_text("Alps, beetles")
    with Session(engine) as s:
        p = s.query(Permit).filter_by(title="Alps, beetles").one()
        return p.area_wkt and shapely.from_wkt(p.area_wkt), p.area_name, p.area_source


def _search(page, text):
    field = page.get_by_label("Search a region")
    field.fill(text)
    field.press("Enter")


def test_a_region_is_searched_chosen_and_saved_with_its_source(world):  # noqa: F811
    page, engine, _ = world
    _edit(page)
    expect(page.get_by_text("5 collection objects inside")).to_be_visible()
    page.get_by_role("button", name="Remove area").click()
    page.get_by_label("Search a region").fill("Karw")
    page.wait_for_timeout(400)
    expect(page.locator(".ar-hit")).to_have_count(0)                  # not while typing
    page.get_by_role("button", name="Save").click()                   # typed, not chosen: refused
    expect(page.get_by_text("Choose the region “Karw” from the list").first).to_be_visible()
    _search(page, "nowhere")
    expect(page.get_by_text("No region found for “nowhere”")).to_be_visible()
    _search(page, "offline")
    expect(page.get_by_text("OpenStreetMap could not be searched: no connection.")).to_be_visible()
    _search(page, "Karwendel")
    expect(page.locator(".ar-hit").first).to_contain_text("Nature reserve · Austria · 1 polygon")
    page.get_by_text("Also search geoBoundaries for Austria").click()
    expect(page.locator(".ar-hit")).to_have_count(2)                  # loaded: no longer offered
    expect(page.locator(".ar-hit").first).to_contain_text("Tirol")
    page.locator(".ar-hit", has_text="Karwendel").click()
    expect(page.get_by_text("OpenStreetMap, a licence")).to_be_visible()
    expect(page.get_by_text("3 collection objects inside")).to_be_visible()
    expect(page.locator(".sp-area")).to_have_count(1)
    geom, name, source = _saved(page, engine)
    assert geom.bounds == (11, 47, 11.12, 47.1)
    assert (name, source) == ("Karwendel", "OpenStreetMap, a licence")
    expect(page.get_by_text("Karwendel · OpenStreetMap, a licence")).to_be_visible()


def _corner(page, x, y):
    box = page.locator(".q-dialog .sp-map").bounding_box()
    page.mouse.move(box["x"] + x * box["width"], box["y"] + y * box["height"])
    page.wait_for_timeout(40)
    page.mouse.click(box["x"] + x * box["width"], box["y"] + y * box["height"])
    page.wait_for_timeout(40)


def _window(page):
    expect(page.locator(".q-dialog .leaflet-container")).to_be_visible()
    page.wait_for_timeout(500)
    return page.locator(".q-dialog")


def test_draw_cut_undo_and_give_up(world):  # noqa: F811
    page, engine, _ = world
    _edit(page)
    page.get_by_role("button", name="Remove area").click()
    page.get_by_role("button", name="Draw on map").click()
    window = _window(page)
    use = window.get_by_role("button", name="Use this area")
    expect(page.get_by_text("Click the corners.")).to_be_visible()    # begins at once
    expect(use).to_be_disabled()
    for xy in ((.3, .2), (.7, .2), (.7, .8), (.9, .9)):
        _corner(page, *xy)
    page.keyboard.press("Backspace")
    _corner(page, .3, .8)
    _corner(page, .3, .2)                                             # the first corner closes it
    expect(window.get_by_text("1 polygon,")).to_be_visible()
    expect(use).to_be_enabled()
    whole = window.locator(".text-sm", has_text="1 polygon,").inner_text()
    window.get_by_role("button", name="Cut out").click()
    for xy in ((.5, .1), (.95, .1), (.95, .9)):
        _corner(page, *xy)
    _corner(page, .5, .9)
    page.keyboard.press("Enter")
    expect(window.get_by_text(whole)).to_have_count(0)
    window.get_by_role("button", name="Undo").click()
    expect(window.get_by_text(whole)).to_be_visible()
    window.get_by_role("button", name="Add a polygon").click()
    _corner(page, .1, .1)
    page.keyboard.press("Escape")                                     # stops drawing, not the window
    expect(window.get_by_role("button", name="Add a polygon")).to_be_enabled()
    expect(window.get_by_text(whole)).to_be_visible()
    window.get_by_role("button", name="Add a polygon").click()
    for xy in ((.1, .1), (.2, .3), (.2, .1), (.1, .3)):               # a bow tie
        _corner(page, *xy)
    page.keyboard.press("Enter")
    expect(page.get_by_text("The line crosses itself")).to_be_visible()
    expect(window.get_by_text(whole)).to_be_visible()
    use.click()
    expect(page.locator(".q-dialog")).to_have_count(0)
    geom, name, source = _saved(page, engine)
    assert (name, source) == ("Drawn on the map", "drawn on the map")
    assert len(geom.exterior.coords) == 5 and geom.is_valid


def test_cancel_changes_nothing_and_a_double_click_ends(world):  # noqa: F811
    page, engine, _ = world
    _edit(page)
    page.get_by_role("button", name="Edit on map").click()
    window = _window(page)
    window.get_by_role("button", name="Cut out").click()
    for xy in ((.5, .02), (.9, .02), (.9, .9)):
        _corner(page, *xy)
    box = window.locator(".sp-map").bounding_box()
    page.mouse.dblclick(box["x"] + .5 * box["width"], box["y"] + .9 * box["height"])
    expect(window.get_by_role("button", name="Undo")).to_be_enabled()
    page.keyboard.press("Escape")
    expect(page.locator(".q-dialog")).to_have_count(0)
    page.get_by_role("button", name="Edit on map").click()
    window = _window(page)
    window.get_by_role("button", name="Add a polygon").click()
    _corner(page, .5, .5)
    window.get_by_role("button", name="Cancel").click()               # in the middle of drawing
    expect(page.locator(".q-dialog")).to_have_count(0)
    geom, name, source = _saved(page, engine)
    assert (geom.wkt, name, source) == (shapely.from_wkt(AREA).wkt, "alps.gpkg", None)
