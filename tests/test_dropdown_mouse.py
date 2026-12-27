"""Picking a name from the list with the mouse, however long the button is held.

Version 0.1.1 on Windows, 2026-12-27: the names came up and could not be chosen. The press takes the
cursor out of the field, and 0.2 s later the list was closed under the finger; so was it by its scroll bar.
"""
import pytest
from playwright.sync_api import expect

from tests.test_digitize_next import open_page, server  # noqa: F401


def _centre(box):
    return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2


@pytest.mark.parametrize("held", [0, 600])
def test_a_name_is_chosen_however_long_the_button_is_held(open_page, held):  # noqa: F811
    page = open_page("normal")
    field = page.get_by_placeholder("Enter genus").filter(visible=True)
    field.click()
    page.keyboard.type("Otio")
    row = page.locator(".tw-dropdown-item").filter(visible=True).first
    expect(row).to_be_visible()
    page.mouse.move(*_centre(row.bounding_box()))
    page.mouse.down()
    page.wait_for_timeout(held)
    page.mouse.up()
    expect(page.locator(".tw-selected-content").filter(visible=True).first).to_contain_text("Otiorhynchus")
    expect(field).to_be_hidden()


def test_a_person_too_and_a_click_beside_closes(open_page):  # noqa: F811
    page = open_page("normal")
    field = page.get_by_label("identifiedBy").filter(visible=True)
    field.click()
    page.keyboard.type("J")
    row = page.locator(".pf-item").filter(visible=True).first
    expect(row).to_be_visible()
    text = row.inner_text()
    page.mouse.move(*_centre(row.bounding_box()))
    page.mouse.down()
    page.wait_for_timeout(600)
    page.mouse.up()
    expect(page.locator(".pf-selected-content").filter(visible=True).filter(has_text=text.split()[-1])).to_have_count(1)
    genus = page.get_by_placeholder("Enter genus").filter(visible=True)
    genus.click()
    page.keyboard.type("Otio")
    expect(page.locator(".tw-dropdown-item:visible")).not_to_have_count(0)
    page.mouse.click(5, 500)
    expect(page.locator(".tw-dropdown-item:visible")).to_have_count(0)


def test_a_name_that_is_nowhere_is_told(open_page):  # noqa: F811
    page = open_page("normal")
    page.get_by_placeholder("Enter genus").filter(visible=True).click()
    page.keyboard.type("Zzyzx")
    expect(page.locator(".tw-dropdown:visible")).to_have_text("Nothing found.")
