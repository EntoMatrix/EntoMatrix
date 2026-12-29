"""Identifications edited in Records, through the real form."""
import pytest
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
    page.locator(".q-card", has=page.locator(".rsheet-hd", has_text="Identifications")).get_by_role("button", name="edit").click()
    page.get_by_role("button", name="Edit identification").click()
    expect(page.get_by_text("Edit identification", exact=True)).to_be_visible()
    page.get_by_label("verbatimIdentification").filter(visible=True).last.fill("Old name L., 1758")
    page.locator(".added-edit").get_by_role("button", name="Save identification").click()
    page.locator(".part-window .dlg-enter").click()
    expect(page.locator(".part-window")).to_have_count(0)
    assert _names(engine) == [("Old name L., 1758", 1)]

    page.locator(".q-card", has=page.locator(".rsheet-hd", has_text="Identifications")).get_by_role("button", name="edit").click()
    page.get_by_placeholder("Enter genus").filter(visible=True).fill("Otiora")
    page.locator(".tw-dropdown-item:visible").first.click()
    page.get_by_label("verbatimIdentification").filter(visible=True).fill("New name L., 1758")
    page.get_by_label("dateIdentified", exact=True).filter(visible=True).fill("2020-05-01")
    page.get_by_role("button", name="Add identification").click()
    rows = page.locator(".added:visible").filter(has_text="name")
    expect(rows).to_contain_text(["New name", "Old name"])
    rows.first.get_by_role("button", name="Remove identification").click()
    expect(rows).to_have_count(1)
    page.locator(".part-window .dlg-enter").click()
    expect(page.locator(".part-window")).to_have_count(0)
    assert _names(engine) == [("Old name L., 1758", 1)]


def _edit_first(page):
    page.goto(page.url.split("records")[0] + "records")
    page.get_by_role("button", name="open 5").click()
    page.locator(".q-card", has=page.locator(".rsheet-hd", has_text="Identifications")).get_by_role("button", name="edit").click()


def _saved(page):
    page.locator(".part-window .dlg-enter").click()
    expect(page.locator(".part-window")).to_have_count(0)


def test_a_corrected_taxon_brings_its_own_name(world):  # noqa: F811
    page, engine, _ = world
    _edit_first(page)
    page.get_by_role("button", name="Edit identification").click()
    form = page.locator(".added-edit")
    expect(form).to_be_visible()
    form.locator(".tw-clear-btn").click()
    form.get_by_placeholder("Correct the taxon").fill("Carabusa auronitens")
    page.locator(".tw-dropdown-item:visible").first.click()
    page.locator(".added-edit").get_by_role("button", name="Save identification").click()
    expect(page.locator(".added:visible").first).to_contain_text("Carabusa auronitens")
    _saved(page)
    assert _names(engine) == [("Carabusa auronitens Fabricius, 1792", 1)]


def test_what_is_entered_but_not_added_is_saved_too(world):  # noqa: F811
    page, engine, _ = world
    _edit_first(page)
    new = page.get_by_placeholder("Enter genus").filter(visible=True)
    page.get_by_label("remarks").filter(visible=True).first.fill("half")
    page.locator(".part-window .dlg-enter").click()
    expect(page.locator(".q-notification", has_text="Choose a taxon for the identification you started")).to_be_visible()
    new.fill("Carabusa auronitens")
    page.locator(".tw-dropdown-item:visible").first.click()
    _saved(page)
    # Neither has a date: the one just entered is the newer one.
    assert _names(engine)[1:] == [("Carabusa auronitens Fabricius, 1792", 1)]
    assert [current for _, current in _names(engine)] == [0, 1]


def _enter(page, name, date=""):
    page.get_by_placeholder("Enter genus").filter(visible=True).fill(name)
    page.locator(".tw-dropdown-item:visible").first.click()
    page.get_by_label("dateIdentified", exact=True).filter(visible=True).first.fill(date)


def test_a_failed_save_can_be_repeated(world):  # noqa: F811
    page, engine, _ = world
    _edit_first(page)
    page.get_by_role("button", name="Remove identification").click()
    _enter(page, "Carabusa auronitens")
    with engine.begin() as c:                    # refused by the database, whatever the form thinks
        c.execute(text("CREATE TRIGGER no BEFORE INSERT ON taxon_determination BEGIN SELECT RAISE(ABORT, 'not now'); END"))
    page.locator(".part-window .dlg-enter").click()
    expect(page.get_by_text("Save failed")).to_be_visible()
    assert len(_names(engine)) == 1              # nor is the removed one gone
    with engine.begin() as c:
        c.execute(text("DROP TRIGGER no"))
    _saved(page)
    assert _names(engine) == [("Carabusa auronitens Fabricius, 1792", 1)]


def test_saving_keeps_the_chosen_current_one_and_open_edits(world):  # noqa: F811
    page, engine, _ = world
    with engine.begin() as c:                    # an older one, chosen as current by hand
        c.execute(text(
            'INSERT INTO taxon_determination (collection_object_id, taxon_id, is_current, '
            '"dwc:dateIdentified", "dwc:verbatimIdentification", created_at, updated_at) '
            "SELECT collection_object_id, taxon_id, 0, '2021', 'Newer L., 1758', created_at, "
            "updated_at FROM taxon_determination WHERE collection_object_id = 5"))
    _edit_first(page)
    page.get_by_role("button", name="Edit identification").first.click()
    form = page.locator(".added-edit").filter(visible=True)
    expect(form).to_be_visible()
    form.get_by_label("remarks").fill("seen")
    page.locator(".part-window .dlg-enter").click()
    still = page.locator(".q-notification", has_text="An identification is still being edited")
    expect(still).to_be_visible()
    expect(form.get_by_label("remarks")).to_have_value("seen")
    form.get_by_role("button", name="Save identification").click()
    expect(form).to_have_count(0)                # closing, it moves the button below it
    _enter(page, "Carabusa auronitens", "1990")          # a second, older one: the current stays
    _saved(page)
    assert [current for _, current in _names(engine)] == [1, 0, 0]
    remarks = text('SELECT "dwc:identificationRemarks" FROM taxon_determination '
                   "WHERE collection_object_id = 5 ORDER BY id")
    with engine.connect() as c:
        assert c.execute(remarks).scalars().first() == "seen"

    # The pencil does not drop an edit; cancelled, it is dropped and stops nothing.
    page.locator(".q-card", has=page.locator(".rsheet-hd", has_text="Identifications")).get_by_role("button", name="edit").click()
    page.get_by_role("button", name="Edit identification").first.click()
    form.get_by_label("remarks").fill("dropped")
    page.get_by_role("button", name="Edit identification").first.click()
    expect(page.locator(".q-notification", has_text="still editing an identification")).to_be_visible()
    expect(form.get_by_label("remarks")).to_have_value("dropped")
    page.get_by_role("button", name="Cancel editing").click()
    expect(form).to_have_count(0)
    _saved(page)
    with engine.connect() as c:
        assert c.execute(remarks).scalars().first() == "seen"


def test_editing_takes_the_place_of_the_new_form(world):  # noqa: F811
    page, engine, _ = world
    with engine.begin() as c:
        c.execute(text(
            'INSERT INTO taxon_determination (collection_object_id, taxon_id, is_current, '
            '"dwc:dateIdentified", "dwc:verbatimIdentification", created_at, updated_at) '
            "SELECT collection_object_id, taxon_id, 0, '1987', 'Older L., 1758', created_at, "
            "updated_at FROM taxon_determination WHERE collection_object_id = 5"))
    _edit_first(page)
    window = page.locator(".part-window")
    remarks = window.get_by_label("remarks").filter(visible=True)
    date = window.get_by_label("dateIdentified", exact=True).filter(visible=True)
    pencils = window.get_by_role("button", name="Edit identification")
    new, edit = (window.get_by_text(t, exact=True).filter(visible=True) for t in ("New identification", "Edit identification"))
    warning = window.locator(".head-warning")
    clear = window.get_by_role("button", name="Clear entry")
    expect(clear).to_have_count(0)
    remarks.fill("half")                                   # begun: it is not hidden by an edit
    pencils.last.click()
    expect(page.locator(".q-notification", has_text="You have started a new identification")).to_be_visible()
    expect(new).to_be_visible()
    expect(remarks).to_have_value("half")
    clear.click()
    expect(remarks).to_have_value("")
    expect(clear).to_have_count(0)

    pencils.last.click()
    expect(edit).to_be_visible()
    expect(new).to_have_count(0)
    expect(remarks).to_have_count(1)                       # one form, not two
    expect(date).to_have_value("1987")
    expect(warning).to_contain_text("usually not advisable")
    verbatim = window.get_by_label("verbatimIdentification").filter(visible=True)
    expect(verbatim).to_have_value("Older L., 1758")       # says something else than the taxon
    assert edit.bounding_box()["y"] < window.locator(".added").first.bounding_box()["y"]
    expect(window.locator(".added--editing")).to_contain_text("Older")
    pencils.first.click()                                  # nothing changed: goes over to the other one
    expect(window.locator(".added--editing")).not_to_contain_text("Older")
    expect(date).not_to_have_value("1987")
    expect(verbatim).to_have_value("")                     # only repeats it
    expect(remarks).to_have_count(1)

    remarks.fill("changed")
    pencils.last.click()                                   # refused, and the change stays
    expect(page.locator(".q-notification", has_text="still editing an identification")).to_be_visible()
    expect(remarks).to_have_value("changed")
    window.get_by_role("button", name="Cancel editing").click()
    expect(new).to_be_visible()
    expect(edit).to_have_count(0)
    expect(remarks).to_have_value("")
    expect(warning).to_have_count(0)

    pencils.first.click()                                  # saved without a word in the field: the same name
    expect(edit).to_be_visible()
    remarks.fill("seen")
    window.get_by_role("button", name="Save identification").click()
    before = _names(engine)
    _saved(page)
    assert _names(engine) == before



@pytest.mark.parametrize("button", ["Edit identification", "Save identification", "window"])
def test_typed_but_not_chosen_is_never_lost_unsaid(world, button):  # noqa: F811
    """The click comes while the cursor is still in the field, which takes the text back only after it."""
    page, engine, _ = world
    before = _names(engine)
    _edit_first(page)
    page.get_by_role("button", name="Edit identification").click()
    form = page.locator(".added-edit")
    expect(form).to_be_visible()
    target = (page.locator(".part-window .dlg-enter") if button == "window"
              else page.locator(".part-window").get_by_role("button", name=button))
    for field, typed in (("identifiedBy", "New Person"), ("qualifier", "cf"), ("typeStatus", "Holo")):
        if (field, button) == ("typeStatus", "Save identification"):
            continue                                   # its open list lies over that button
        form.get_by_label(field, exact=True).first.click()
        page.keyboard.type(typed)
        page.wait_for_timeout(400)
        box = target.bounding_box()
        page.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
        expect(page.locator(".q-notification", has_text=f"“{typed}” was not taken over")).to_be_visible()
        expect(form).to_be_visible()
        expect(form.get_by_label(field, exact=True).first).to_have_value("")
    assert _names(engine) == before


def test_the_name_in_use_is_kept_as_typed_and_as_stored(world):  # noqa: F811
    page, engine, _ = world
    old = "Otiora armadillo (Rossi, 1792)"
    with engine.begin() as c:
        c.execute(text('UPDATE taxon_determination SET "dwc:verbatimIdentification" = :n WHERE collection_object_id = 5'), {"n": old})
    window, form = page.locator(".part-window"), page.locator(".added-edit")
    _edit_first(page)
    page.get_by_role("button", name="Edit identification").click()
    expect(form.get_by_label("verbatimIdentification")).to_have_value("")
    with engine.begin() as c:                              # renamed elsewhere while the form is open
        c.execute(text("UPDATE taxon SET \"dwc:scientificNameAuthorship\" = 'Renamed, 1999' WHERE id = "
                       "(SELECT taxon_id FROM taxon_determination WHERE collection_object_id = 5)"))
    form.get_by_label("remarks").fill("seen")
    window.get_by_role("button", name="Save identification").click()
    expect(form.filter(visible=True)).to_have_count(0)
    _saved(page)
    assert _names(engine) == [(old, 1)]

    with engine.begin() as c:                              # back: the stored name is the taxon's again
        c.execute(text("UPDATE taxon SET \"dwc:scientificNameAuthorship\" = :a WHERE id = "
                       "(SELECT taxon_id FROM taxon_determination WHERE collection_object_id = 5)"),
                  {"a": old[old.index("("):]})
    _edit_first(page)
    page.get_by_role("button", name="Edit identification").click()
    expect(form.get_by_label("verbatimIdentification")).to_have_value("")
    form.locator(".tw-clear-btn").click()
    form.get_by_placeholder("Correct the taxon").fill("Carabusa auronitens")
    page.locator(".tw-dropdown-item:visible").first.click()
    form.get_by_label("verbatimIdentification").fill(old)
    window.get_by_role("button", name="Save identification").click()
    expect(form.filter(visible=True)).to_have_count(0)
    _saved(page)
    assert _names(engine) == [(old, 1)]
    with engine.connect() as c:
        assert c.execute(text('SELECT t."dwc:scientificName" FROM taxon t JOIN taxon_determination d ON d.taxon_id = t.id '
                              "WHERE d.collection_object_id = 5")).scalar() == "Carabusa auronitens"
