"""Identifications edited in Records, through the real form."""
from playwright.sync_api import expect
from sqlalchemy import text

from tests.test_permits_tab import world  # noqa: F401  (fixture)


def _names(engine):
    with engine.connect() as c:
        return c.execute(text(
            'SELECT d."dwc:verbatimIdentification", d.is_current FROM taxon_determination d '
            "JOIN collection_object o ON o.id = d.collection_object_id "
            "WHERE o.\"dwc:catalogNumber\" = 'TST-5' ORDER BY d.id")).all()


def test_a_typed_name_is_stored_and_a_removed_current_one_replaced(world):  # noqa: F811
    page, engine, _ = world
    before = _names(engine)
    assert len(before) == 1
    page.goto(page.url + "records")
    page.get_by_role("button", name="open 5").click()
    page.get_by_role("button", name="Edit", exact=True).click()
    page.get_by_role("button", name="Edit identification").click()
    expect(page.get_by_text("Edit identification", exact=True)).to_be_visible()
    page.get_by_label("verbatimIdentification").filter(visible=True).last.fill("Old name L., 1758")
    page.get_by_role("button", name="Save", exact=True).click()
    page.get_by_role("button", name="Save changes").click()
    expect(page.get_by_role("button", name="Save changes")).to_have_count(0)
    assert _names(engine) == [("Old name L., 1758", 1)]

    page.get_by_role("button", name="Edit", exact=True).click()
    page.get_by_placeholder("Enter genus").filter(visible=True).fill("Otiora")
    page.locator(".tw-dropdown-item:visible").first.click()
    page.get_by_label("verbatimIdentification").filter(visible=True).fill("New name L., 1758")
    page.get_by_label("dateIdentified", exact=True).filter(visible=True).fill("2020-05-01")
    page.get_by_role("button", name="Add identification").click()
    rows = page.locator(".added:visible").filter(has_text="name")
    expect(rows).to_contain_text(["New name", "Old name"])
    rows.first.get_by_role("button", name="Remove identification").click()
    expect(rows).to_have_count(1)
    page.get_by_role("button", name="Save changes").click()
    expect(page.get_by_role("button", name="Save changes")).to_have_count(0)
    assert _names(engine) == [("Old name L., 1758", 1)]


def _edit_first(page):
    page.goto(page.url.split("records")[0] + "records")
    page.get_by_role("button", name="open 5").click()
    page.get_by_role("button", name="Edit", exact=True).click()


def _saved(page):
    page.get_by_role("button", name="Save changes").click()
    expect(page.get_by_role("button", name="Save changes")).to_have_count(0)


def test_a_corrected_taxon_brings_its_own_name(world):  # noqa: F811
    page, engine, _ = world
    _edit_first(page)
    page.get_by_role("button", name="Edit identification").click()
    form = page.locator(".added-edit")
    expect(form).to_be_visible()
    form.locator(".tw-clear-btn").click()
    form.get_by_placeholder("Correct the taxon").fill("Carabusa auronitens")
    page.locator(".tw-dropdown-item:visible").first.click()
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page.locator(".added:visible").first).to_contain_text("Carabusa auronitens")
    _saved(page)
    assert _names(engine) == [("Carabusa auronitens Fabricius, 1792", 1)]


def test_what_is_entered_but_not_added_is_saved_too(world):  # noqa: F811
    page, engine, _ = world
    _edit_first(page)
    new = page.get_by_placeholder("Enter genus").filter(visible=True)
    page.get_by_label("remarks").filter(visible=True).first.fill("half")
    page.get_by_role("button", name="Save changes").click()
    expect(page.get_by_text("Choose a taxon for the identification you started")).to_be_visible()
    new.fill("Carabusa auronitens")
    page.locator(".tw-dropdown-item:visible").first.click()
    _saved(page)
    # Neither has a date: the one just entered is the newer one.
    assert _names(engine)[1:] == [("Carabusa auronitens Fabricius, 1792", 1)]
    assert [current for _, current in _names(engine)] == [0, 1]
