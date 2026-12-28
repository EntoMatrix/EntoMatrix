"""The windows of Records in which one part of a record is edited, in a real browser."""

import pytest
from sqlalchemy.orm import Session

from app.models import (Annotation, AnnotationTerm, BiologicalAssociation, CollectingEvent, CollectionObject, FieldOccurrence, MediaAttachment)
from app.services import events, specimens
from tests.test_records_observations import _panel, world  # noqa: F401

pytest.importorskip("playwright.sync_api")
from playwright.sync_api import expect  # noqa: E402


def _open(page, panel, button):
    _panel(page, panel).get_by_role("button", name=button, exact=True).click()
    win = page.locator(".part-window")
    expect(win).to_be_visible()
    return win


def _specimen(page):
    row = page.locator(".tp-recent-row", has_text="EXC-1")
    old = row.element_handle(timeout=300) if row.count() else None
    page.get_by_role("button", name="Collection objects").click()
    if old:                                     # the button draws the list anew: a click on the old row is lost
        page.wait_for_function("row => !row.isConnected", arg=old)
    row.click()
    expect(page.locator(".rsheet-hero")).to_contain_text("Aus bus")


def _save(page):
    page.locator(".part-window .dlg-enter").click()
    expect(page.locator(".part-window")).to_have_count(0)


def _pick_event(page, win, text):
    win.get_by_label("Event of this").click()
    page.keyboard.type(text)
    page.locator(".q-menu .q-item", has_text=text).click()


def _another_event(engine, locality="Lake"):
    with Session(engine) as s, s.begin():
        return events.create_collecting_event(s, country="Germany", locality=locality, event_date="2024-07-01").id


def test_another_event_is_chosen_and_the_host_moves_along(world):  # noqa: F811
    page, engine = world[0](""), world[1]
    lake = _another_event(engine)
    _specimen(page)
    win = _open(page, "Collecting event", "change")
    expect(win).to_contain_text("edited at the event itself, for 1 collection object and 1 field occurrence at once")
    expect(page.locator("#changed")).to_have_text("clean")
    _pick_event(page, win, "Lake")
    expect(win).to_contain_text("No other record has this event. 1 associated field occurrence moves along.")
    expect(win).to_contain_text("Before: ")
    expect(page.locator("#changed")).to_have_text("changed")
    expect(win.get_by_role("button", name="Detach and copy")).to_be_hidden()
    win.get_by_role("button", name="Undo").click()
    expect(win.get_by_role("button", name="Undo")).to_be_hidden()
    _pick_event(page, win, "Lake")
    win.get_by_role("button", name="Cancel").click()                        # asks, there is a change
    page.locator(".q-dialog", has_text="Drop the changes?").get_by_role("button", name="Cancel").click()
    expect(win).to_be_visible()
    _save(page)
    expect(_panel(page, "Collecting event")).to_contain_text("Lake")
    expect(page.locator("#changed")).to_have_text("clean")
    with Session(engine) as s:
        assert [s.get(CollectionObject, 1).collecting_event_id, s.get(FieldOccurrence, 1).collecting_event_id,
                s.get(FieldOccurrence, 2).collecting_event_id] == [lake, lake, 1]


def test_edit_event_and_detach_lead_to_its_form_and_back(world):  # noqa: F811
    page, engine = world[0](""), world[1]
    _specimen(page)
    _open(page, "Collecting event", "change").get_by_role("button", name="Edit event").click()
    expect(page.get_by_text("Event #1 — shared by")).to_be_visible()
    page.get_by_role("button", name="back to the record").first.click()
    expect(page.locator(".rsheet-hero")).to_contain_text("Aus bus")
    _open(page, "Collecting event", "change").get_by_role("button", name="Detach and copy").click()
    expect(page.get_by_text("Event #2", exact=True)).to_be_visible()
    page.get_by_label("locality", exact=True).fill("Isar bank, south")
    page.get_by_role("button", name="Save event").click()
    expect(page.locator(".rsheet-hero")).to_contain_text("Aus bus")
    expect(_panel(page, "Collecting event")).to_contain_text("Isar bank, south")
    with Session(engine) as s:
        assert s.get(CollectingEvent, 1).locality == "Isar bank" and s.get(CollectionObject, 1).collecting_event_id == 2


def _with_photo(engine):
    from app.models import Media
    with Session(engine) as s, s.begin():
        m = Media(relative_path="aa/photo.jpg", sha256="0" * 64, category="Image", format="image/jpeg",
                  created_at="x", updated_at="x")
        s.add(m)
        s.flush()
        s.add(MediaAttachment(media_id=m.id, biological_association_id=1, created_at="x", updated_at="x"))


@pytest.mark.parametrize("answer", ["Keep it", "Delete it"])
def test_removing_an_association_asks_about_its_field_occurrence(world, answer):  # noqa: F811
    page, engine = world[0](""), world[1]
    _with_photo(engine)
    _specimen(page)
    win = _open(page, "Life & ecology", "edit")
    pill = win.locator(".added", has_text="Petasites")
    remove = pill.get_by_role("button", name="Remove association")
    remove.click()
    ask = page.locator(".q-dialog", has_text="Delete the field occurrence as well?")
    expect(ask).to_contain_text("1 picture or file")
    expect(ask).not_to_contain_text("1 identification")
    page.keyboard.press("Enter")                                            # a real choice: no key answers it
    expect(ask).to_be_visible()
    ask.get_by_role("button", name="Cancel").click()
    expect(pill).to_have_count(1)
    remove.click()
    ask.get_by_role("button", name=answer).click()
    expect(pill).to_have_count(0)
    with Session(engine) as s:
        assert s.query(BiologicalAssociation).count() == 1                  # with Save, not before
    _save(page)
    expect(_panel(page, "Life & ecology").get_by_role("button", name="Add biological association")).to_be_visible()
    with Session(engine) as s:
        assert s.query(BiologicalAssociation).count() == 0
        assert [f.id for f in s.query(FieldOccurrence)] == ([1, 2] if answer == "Keep it" else [2])
        assert [a.field_occurrence_id for a in s.query(MediaAttachment)] == ([1] if answer == "Keep it" else [])


def test_what_a_button_saved_at_once_is_shown_after_cancel_and_tags_go_in_any_case(world):  # noqa: F811
    page, engine = world[0](""), world[1]
    with Session(engine) as s, s.begin():
        s.add(term := AnnotationTerm(name="to verify", kind="tag", created_at="x", updated_at="x"))
        s.flush()
        s.add(Annotation(term_id=term.id, term_kind=term.kind, biological_association_id=1, created_at="x", updated_at="x"))
    _specimen(page)
    win = _open(page, "Life & ecology", "edit")
    win.get_by_role("button", name="Remove association").click()
    ask = page.locator(".q-dialog", has_text="Delete the field occurrence as well?")
    expect(ask).to_contain_text("Deleted in any case: 1 tag or attribute of the association.")
    ask.get_by_role("button", name="Cancel").click()
    win.locator(".added button").first.click()                              # the whole field occurrence
    host = page.locator(".fo-window")
    host.get_by_label("occurrenceRemarks").fill("in flower")
    host.get_by_role("button", name="Save").click()
    expect(host).to_have_count(0)
    win.get_by_role("button", name="Cancel").click()                        # nothing else changed: no question
    expect(win).to_have_count(0)
    expect(_panel(page, "Life & ecology")).to_contain_text("in flower")


def test_an_association_is_added_from_the_empty_card(world):  # noqa: F811
    page, engine = world[0](""), world[1]
    with Session(engine) as s, s.begin():
        co = specimens.create_collection_object(s, collecting_event_id=1, catalog_number="EXC-9", repository_id=s.get(
            CollectionObject, 1).repository_id)
        assert co.id == 2
    page.reload()
    page.locator(".tp-recent-row", has_text="EXC-9").click()
    win = _open(page, "Life & ecology", "Add biological association")
    win.get_by_label("Relationship").click()
    page.locator(".pf-item:visible", has_text="feeds upon").click()
    page.locator(".part-window .dlg-enter").click()                         # half entered: refused, not dropped
    expect(page.locator(".q-notification", has_text="Associated taxon is missing")).to_be_visible()
    win.get_by_placeholder("Type plant").fill("Petasites hybridus")
    win.locator(".tw-dropdown-item:visible").first.click()
    _save(page)                                                             # not added by its button: Save takes it along
    expect(_panel(page, "Life & ecology")).to_contain_text("Petasites hybridus")
    win = _open(page, "Identifications", "Add identification")
    win.get_by_placeholder("Enter genus").fill("Aus cus")
    win.locator(".tw-dropdown-item:visible").first.click()
    _save(page)
    expect(page.locator(".rsheet-hero")).to_contain_text("Aus cus")


def test_a_host_has_no_event_to_choose(world):  # noqa: F811
    page = world[0]("?observation=1")
    expect(_panel(page, "Host of")).to_contain_text("EXC-1")
    expect(_panel(page, "Collecting event").get_by_role("button", name="open")).to_be_visible()
    expect(page.get_by_role("button", name="change", exact=True)).to_have_count(0)


def test_a_field_occurrence_is_edited_the_same_way(world):  # noqa: F811
    page, engine = world[0]("?observation=2"), world[1]
    lake = _another_event(engine)
    page.get_by_role("button", name="Edit", exact=True).click()
    win = page.locator(".part-window")
    expect(page.locator("#changed")).to_have_text("clean")
    win.get_by_label("individualCount").fill("5")
    expect(page.locator("#changed")).to_have_text("changed")
    _save(page)
    win = _open(page, "Identifications", "edit")
    expect(win.get_by_text("typeStatus").filter(visible=True)).to_have_count(0)
    win.get_by_role("button", name="Remove identification").click()
    page.locator(".part-window .dlg-enter").click()
    expect(page.locator(".q-notification", has_text="Taxon is missing")).to_be_visible()
    win.get_by_role("button", name="Cancel").click()
    page.get_by_role("button", name="Drop").click()
    expect(win).to_have_count(0)
    win = _open(page, "Collecting event", "change")
    _pick_event(page, win, "Lake")
    _save(page)
    with Session(engine) as s:
        fo = s.get(FieldOccurrence, 2)
        assert (fo.individual_count, fo.collecting_event_id, len(fo.determinations)) == (5, lake, 1)
        assert s.get(CollectionObject, 1).collecting_event_id == 1


def test_escape_cancels_and_asks_only_after_a_change(world):  # noqa: F811
    page = world[0]("")
    _specimen(page)
    page.get_by_role("button", name="Edit", exact=True).click()
    win = page.locator(".part-window")
    expect(win).to_be_visible()
    page.wait_for_timeout(500)
    page.keyboard.press("Escape")
    expect(win).to_have_count(0)
    page.get_by_role("button", name="Edit", exact=True).click()
    win.get_by_label("individuals").fill("4")
    page.wait_for_timeout(500)
    page.keyboard.press("Escape")
    expect(page.get_by_text("Drop the changes?")).to_be_visible()
    page.get_by_role("button", name="Drop").click()
    expect(win).to_have_count(0)
    expect(page.locator(".rsheet-hero")).not_to_contain_text("4×")


def test_the_folded_section_opens_by_its_whole_bar_and_by_the_keyboard(world):  # noqa: F811
    page = world[0]("")
    _specimen(page)
    page.get_by_role("button", name="Edit", exact=True).click()
    win, stage = page.locator(".part-window"), page.locator(".part-window").get_by_label("lifeStage")
    bar = win.locator(".ce-head--fold")
    expect(stage).to_be_hidden()
    bar.get_by_text("Details").click()
    expect(stage).to_be_visible()
    bar.click(position={"x": 300, "y": 10})
    expect(stage).to_be_hidden()
    bar.get_by_role("button").click()                                       # the arrow: once, not open and shut
    expect(stage).to_be_visible()
    win.get_by_label("Add catalog number").or_(win.get_by_role("button", name="Add catalog number")).focus()
    page.keyboard.press("Tab")
    expect(bar.get_by_role("button")).to_be_focused()
    for key, shown in (("Enter", False), ("Space", True), ("Enter", False)):
        page.keyboard.press(key)
        expect(stage).to_be_visible() if shown else expect(stage).to_be_hidden()
        page.wait_for_timeout(400)
    expect(win).to_be_visible()                                             # none of them was Save
