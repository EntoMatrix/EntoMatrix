"""The "Field occurrence" mode of Digitize, in a real browser (#193)."""
import re

import pytest
from playwright.sync_api import expect
from sqlalchemy.orm import Session

from app.models import CollectingEvent, CollectionObject, ExternalIdentifier, FieldOccurrence, MediaAttachment, Person
from app.services import persons
from tests.test_digitize_next import _button, _pick_taxon, open_page, server  # noqa: F401


def _last(engine):
    s = Session(engine)
    return s, s.query(FieldOccurrence).order_by(FieldOccurrence.id.desc()).first()


@pytest.mark.parametrize("layout", ["normal", "single_card"])
def test_an_observation_is_saved(open_page, server, layout):  # noqa: F811
    page, engine = open_page(layout), server[1]
    steps = layout == "single_card"
    with Session(engine) as s:
        specimens = s.query(CollectionObject).count()
    page.get_by_role("button", name="To observation").click()
    expect(page.get_by_text("Field occurrence", exact=True).filter(visible=True).first).to_be_visible()
    expect(page.get_by_text("Biological Associations").filter(visible=True)).to_have_count(0)
    page.get_by_label("individualCount").filter(visible=True).fill("4")
    page.get_by_label("occurrenceRemarks").filter(visible=True).fill("on a leaf")
    page.locator(".q-btn:visible").filter(has=page.locator("i", has_text=re.compile("^link$"))).first.click()
    link = page.locator(".q-dialog input").first
    link.fill("https://www.inaturalist.org/observations/77")
    page.locator(".q-dialog").get_by_role("button", name="Save & close").click()
    expect(page.locator(".q-dialog")).to_have_count(0)
    if steps:
        _button(page, "Next").click()
    expect(page.get_by_text("typeStatus").filter(visible=True)).to_have_count(0)
    _pick_taxon(page, "Enter genus")
    if steps:
        _button(page, "Next").click()
    page.get_by_label("locality", exact=True).filter(visible=True).fill("Meadow")
    _button(page, "Save field occurrence").click()
    page.locator(".q-dialog .q-btn").last.click()          # the event is incomplete: save anyway
    expect(page.get_by_text("Saved — field occurrence")).to_be_visible()
    expect(page.locator(".rc-list .rs-row").first).to_contain_text("field occurrence")
    s, fo = _last(engine)
    with s:
        assert (fo.individual_count, fo.life_stage, fo.occurrence_remarks) == (4, None, "on a leaf")
        assert [d.taxon.scientific_name for d in fo.determinations] == ["Otiorhynchus"]
        assert fo.collecting_event.locality == "Meadow"
        assert [x.value for x in s.query(ExternalIdentifier).filter_by(field_occurrence_id=fo.id)] == ["https://www.inaturalist.org/observations/77"]
        assert s.query(CollectionObject).count() == specimens
    expect(page.get_by_label("individualCount").filter(visible=True)).to_have_value("1")


def test_back_to_specimens_nothing_is_left(open_page):  # noqa: F811
    page = open_page("normal")
    page.get_by_role("button", name="To observation").click()
    page.get_by_label("occurrenceRemarks").filter(visible=True).fill("on a leaf")
    page.get_by_role("button", name="To standard").click()
    expect(_button(page, "Save collection object")).to_be_visible()
    expect(page.get_by_text("Biological Associations").filter(visible=True).first).to_be_visible()
    expect(page.get_by_text("Sex and type").filter(visible=True)).to_be_visible()
    page.get_by_role("button", name="To observation").click()
    expect(page.get_by_label("occurrenceRemarks").filter(visible=True)).to_have_value("")


def test_what_is_missing_is_said(open_page):  # noqa: F811
    page = open_page("normal")
    page.get_by_role("button", name="To observation").click()
    page.get_by_label("individualCount").filter(visible=True).fill("")
    expect(page.get_by_text("individualCount is missing").filter(visible=True).first).to_be_visible()
    _button(page, "Save field occurrence").click()
    expect(page.locator(".q-dialog")).to_have_count(0)


def _field(page, label):
    return page.get_by_label(label, exact=True).filter(visible=True).first


def _look_up(page, number):
    _field(page, "iNaturalist link").fill(f"https://www.inaturalist.org/observations/{number}")
    _button(page, "Look up").click()


@pytest.fixture
def importing(open_page, server):  # noqa: F811
    with Session(server[1]) as s, s.begin():
        persons.get_or_create_person(s, full_name="Ann Example")
    page = open_page("normal")
    page.get_by_role("button", name="To observation").click()
    return page, server[1], page.locator(".inat-said")


def test_import_from_inaturalist(importing):
    page, engine, said = importing
    expect(page.locator(".ce-title:visible", has_text="Or import from iNaturalist")).to_be_visible()
    titles = page.locator(".ce-title:visible").all_text_contents()
    assert titles.index("Or import from iNaturalist") == titles.index("Field occurrence") + 1
    _look_up(page, 1)
    expect(said).to_have_text("iNaturalist 1 · filled in: name, date, coordinates, observer")
    for label, value in (("eventDate", "2026-05-17"), ("latitude", "47.46213"), ("longitude", "11.25087"),
                         ("uncertainty m", "12")):
        expect(_field(page, label)).to_have_value(value)
    expect(page.get_by_role("button", name="Detect location").filter(visible=True)).to_be_enabled()
    _button(page, "Save field occurrence").click()
    page.locator(".q-dialog .q-btn").last.click()          # country and so on are recommended
    expect(page.get_by_text("Saved — field occurrence")).to_be_visible()
    expect(_field(page, "iNaturalist link")).to_have_value("")
    expect(said).to_have_text("")
    s, fo = _last(engine)
    with s:
        ev = fo.collecting_event
        assert [d.taxon.scientific_name for d in fo.determinations] == ["Otiorhynchus"]
        assert (ev.event_date, ev.decimal_latitude, ev.decimal_longitude, ev.coordinate_uncertainty_in_meters) \
            == ("2026-05-17", 47.46213, 11.25087, 12)
        assert [p.full_name for p in ev.collectors] == ["Ann Example"]
        assert [x.value for x in s.query(ExternalIdentifier).filter_by(field_occurrence_id=fo.id)] \
            == ["https://www.inaturalist.org/observations/1"]
    _look_up(page, 1)
    expect(page.get_by_text("iNaturalist 1 is already recorded on a field occurrence.")).to_be_visible()
    expect(_field(page, "eventDate")).to_have_value("")
    _field(page, "eventDate").fill("2026-05-02")            # the next observation: nothing to start over
    _look_up(page, 2)
    expect(said).to_contain_text("Date there: 2026-05-18")
    expect(page.locator(".q-dialog")).to_have_count(0)
    with Session(engine) as s, s.begin():                   # as the other tests expect it
        s.query(ExternalIdentifier).delete()


def test_what_is_entered_stays_and_a_second_link_starts_over(importing):
    page, _, said = importing
    _field(page, "eventDate").fill("2026-05-01")
    _look_up(page, 1)
    expect(said).to_contain_text("filled in: name, coordinates, observer")
    expect(said).to_contain_text("Date there: 2026-05-17")
    _field(page, "locality").fill("Meadow")
    link = _field(page, "iNaturalist link")
    link.fill("https://www.inaturalist.org/observations/2")
    link.press("Enter")
    page.locator(".q-dialog").get_by_role("button", name="Cancel").click()
    expect(link).to_have_value("https://www.inaturalist.org/observations/1")
    expect(_field(page, "latitude")).to_have_value("47.46213")
    # The same when the field was emptied in between: the first link is attached again.
    badge = page.locator(".q-card", has_text="seen, not collected").locator(".q-badge", has_text="1")
    link.fill("")
    expect(badge).to_have_count(0)
    _look_up(page, 2)
    page.locator(".q-dialog").get_by_role("button", name="Cancel").click()
    expect(link).to_have_value("https://www.inaturalist.org/observations/1")
    expect(badge).to_have_count(1)
    expect(said).to_contain_text("Date there: 2026-05-17")
    # And not twice, if it was added by hand meanwhile.
    link.fill("")
    expect(badge).to_have_count(0)
    page.locator(".q-card", has_text="seen, not collected").locator("button:has(i:text-is('link'))").click()
    page.get_by_label("Resource identifier (URI)").fill("https://www.inaturalist.org/observations/1")
    _button(page, "Save & close").click()
    expect(badge).to_have_count(1)
    _look_up(page, 2)
    page.locator(".q-dialog").get_by_role("button", name="Cancel").click()
    expect(link).to_have_value("https://www.inaturalist.org/observations/1")
    expect(badge).to_have_count(1)                          # it counts the links
    _look_up(page, 2)
    page.locator(".q-dialog").get_by_role("button", name="Start over").click()
    expect(said).to_contain_text("Coordinates left empty: the place is hidden on iNaturalist")
    expect(said).to_contain_text("Choose the name for Novus novus (complex)")
    expect(said).to_contain_text("filled in: date, observer")
    expect(page.locator(".pf-selected-content:visible", has_text="Max Beispiel")).to_have_text(re.compile("add Max Beispiel"))
    for label, value in (("latitude", ""), ("locality", ""), ("eventDate", "2026-05-18"),
                         ("iNaturalist link", "https://www.inaturalist.org/observations/2")):
        expect(_field(page, label)).to_have_value(value)
    expect(page.get_by_placeholder("Enter genus").filter(visible=True)).to_have_value("Novus novus")
    card = page.locator(".q-card", has_text="seen, not collected")
    expect(card.locator(".q-badge", has_text="1")).to_have_count(1)
    # The same link again fills what is empty.
    _field(page, "eventDate").fill("")
    _button(page, "Look up").click()
    expect(_field(page, "eventDate")).to_have_value("2026-05-18")
    expect(card.locator(".q-badge", has_text="1")).to_have_count(1)
    # Cleared, the other cards still hold it: another link asks as well.
    card.get_by_role("button", name="Clear").click()
    expect(link).to_have_value("")
    expect(_field(page, "eventDate")).to_have_value("2026-05-18")
    _look_up(page, 1)
    page.locator(".q-dialog").get_by_role("button", name="Start over").click()
    expect(said).to_have_text("iNaturalist 1 · filled in: name, date, coordinates, observer")
    # With all three cards cleared nothing of it is left, and nothing is asked.
    for title in ("seen, not collected", "New identification", "Reuse existing event"):
        page.locator(".q-card", has_text=title).last.get_by_role("button", name="Clear").first.click()
    expect(_field(page, "latitude")).to_have_value("")
    _field(page, "locality").fill("Meadow")
    _look_up(page, 2)
    expect(said).to_contain_text("filled in: date")
    expect(_field(page, "locality")).to_have_value("Meadow")
    expect(card.locator(".q-badge", has_text="1")).to_have_count(1)


def test_an_observer_who_is_not_in_people_is_added_by_the_save(importing):
    """#199"""
    page, engine, said = importing
    _look_up(page, 2)
    expect(page.locator(".pf-new-badge:visible")).to_have_text("✚ add")
    page.get_by_placeholder("Enter genus").filter(visible=True).fill("Otiorhynchus")
    page.locator(".tw-dropdown-item:visible", has_text="Otiorhynchus").first.click()
    with Session(engine) as s:
        assert persons.spellings(s, "Max Beispiel") == []                    # not before the save
    _button(page, "Save field occurrence").click()
    page.locator(".q-dialog .q-btn").last.click()
    expect(page.get_by_text("Saved — field occurrence")).to_be_visible()
    s, fo = _last(engine)
    with s:
        assert [p.full_name for p in fo.collecting_event.collectors] == ["Max Beispiel"]
        assert persons.spellings(s, "max  beispiel") == ["Max Beispiel"]
    with Session(engine) as s, s.begin():                   # as the other tests expect it
        s.query(ExternalIdentifier).delete()
        max_ = s.query(Person).filter_by(full_name="Max Beispiel").one()
        for ev in s.query(CollectingEvent).filter_by(recorded_by_id=max_.id):
            ev.recorded_by_id = None
        s.flush()
        s.delete(max_)


@pytest.mark.parametrize("there, noted, filled", [
    (["max beispiel"], None, "max beispiel"),
    (["max beispiel", "MAX BEISPIEL"], "Choose recordedBy yourself: Max Beispiel is in People as max beispiel and MAX BEISPIEL", None)])
def test_an_observer_whom_people_write_otherwise(importing, there, noted, filled):
    page, engine, said = importing
    with Session(engine) as s, s.begin():
        s.add_all(Person(full_name=n, confidential=0, consent_approved=0, created_at="2026-01-01T00:00:00", updated_at="2026-01-01T00:00:00")
                  for n in there)
    try:
        _look_up(page, 2)
        expect(said).to_contain_text(noted or "filled in: date, observer")
        expect(page.locator(".pf-new-badge:visible")).to_have_count(0)
        if filled:
            expect(page.locator(".pf-selected-content:visible", has_text=filled)).to_have_text(filled)
    finally:
        with Session(engine) as s, s.begin():
            s.query(Person).filter(Person.full_name.in_(there)).delete()


def test_a_link_that_cannot_be_used_is_said(importing):
    page, _, said = importing
    link = _field(page, "iNaturalist link")
    link.fill("https://www.inaturalist.org/taxa/5")
    expect(page.get_by_text("The iNaturalist link is not looked up yet").filter(visible=True).first).to_be_visible()
    _button(page, "Look up").click()
    expect(page.get_by_text("Not a link to an iNaturalist observation")).to_be_visible()
    for number, text in ((99, "iNaturalist has no public observation 99."), (500, "did not answer in time")):
        _look_up(page, number)
        expect(page.get_by_text(text)).to_be_visible()
    expect(link).to_be_editable()
    expect(said).to_have_text("")


def test_a_linked_event_is_not_changed(importing):
    page, _, said = importing
    _button(page, "Reuse existing event").click()
    page.locator(".q-menu .q-item").filter(has_text="Reused place").first.click()
    expect(page.locator(".ev-chip")).to_be_visible()
    _look_up(page, 1)
    expect(said).to_contain_text("filled in: name")
    expect(said).to_contain_text("The linked event stays as it is. The field occurrence: the event has no coordinates")
    expect(_field(page, "eventDate")).to_have_value("")
    # The wrong observation: with the name and the link gone, another one is taken without a question.
    page.locator(".q-card", has_text="New identification").last.get_by_role("button", name="Clear").first.click()
    _field(page, "iNaturalist link").fill("")
    expect(said).to_have_text("")
    expect(page.locator(".q-card", has_text="seen, not collected").locator(".q-badge", has_text="1")).to_be_hidden()
    _look_up(page, 2)
    expect(said).to_contain_text("The linked event stays as it is")
    expect(page.locator(".ev-chip")).to_be_visible()


def test_photos_come_with_the_observation(importing):
    page, engine, said = importing
    _look_up(page, 5)
    photos = page.locator(".if-file:visible")
    expect(photos).to_have_count(4)
    expect(page.get_by_text("3 of 4 photos are attached when you save · fetching")).to_be_visible()
    # one that cannot be fetched is never left out silently
    told = page.locator(".if-said").first
    expect(told).to_contain_text("iNaturalist did not send the file. Untick it, or tick it anew to try again.")
    _button(page, "Save field occurrence").click()
    expect(page.get_by_text("A photo from iNaturalist could not be fetched").filter(visible=True).first).to_be_visible()
    expect(page.locator(".q-dialog")).to_have_count(0)
    photos.nth(3).click()
    expect(told).to_contain_text("2 of 4 photos are attached when you save")
    expect(told).not_to_contain_text("did not send")
    assert [p.get_attribute("aria-checked") for p in photos.all()] == ["true", "true", "false", "false"]
    expect(page.get_by_text("All rights reserved: tick it only if")).to_be_visible()
    photos.nth(1).click()                                       # not this one
    photos.nth(2).focus()
    page.keyboard.press("Space")                                # allowed by the photographer
    expect(told).to_contain_text("2 of 4 photos are attached when you save · fetching 1")
    _button(page, "Save field occurrence").click()                   # Save waits for it
    expect(page.locator(".q-dialog")).to_have_count(0)
    expect(told).not_to_contain_text("fetching")
    _button(page, "Save field occurrence").click()
    page.locator(".q-dialog .q-btn").last.click()
    expect(page.get_by_text("Saved — field occurrence")).to_be_visible()
    expect(photos).to_have_count(0)
    s, fo = _last(engine)
    with s:
        files = s.query(MediaAttachment).filter_by(field_occurrence_id=fo.id).order_by(MediaAttachment.id).all()
        assert [(a.media.original_filename, a.media.creator, a.media.license, a.media.source, a.media.category)
                for a in files] == [
            ("iNaturalist 51.png", "Max Beispiel", "CC BY-NC", "https://www.inaturalist.org/photos/51", "Image"),
            ("iNaturalist 53.png", "Max Beispiel", "All rights reserved", "https://www.inaturalist.org/photos/53", "Image")]
        assert s.query(Person).filter_by(full_name="Max Beispiel").count() == 0         # nobody is added to People


def test_photos_go_with_their_link(importing):
    page, engine, said = importing
    _look_up(page, 6)
    expect(page.locator(".if-file:visible")).to_have_count(4)
    _field(page, "iNaturalist link").fill("")
    expect(page.locator(".if-file:visible")).to_have_count(0)
