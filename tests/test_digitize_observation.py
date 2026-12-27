"""The "Field observation" mode of Digitize, in a real browser (#193)."""
import re

import pytest
from playwright.sync_api import expect
from sqlalchemy.orm import Session

from app.models import CollectionObject, ExternalIdentifier, FieldOccurrence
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
    expect(page.get_by_text("Observation", exact=True).filter(visible=True).first).to_be_visible()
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
    _button(page, "Save observation").click()
    page.locator(".q-dialog .q-btn").last.click()          # the event is incomplete: save anyway
    expect(page.get_by_text("Saved — field observation")).to_be_visible()
    expect(page.locator(".rc-list .rs-row").first).to_contain_text("observation")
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
    expect(_button(page, "Save specimen")).to_be_visible()
    expect(page.get_by_text("Biological Associations").filter(visible=True).first).to_be_visible()
    expect(page.get_by_text("Sex and type").filter(visible=True)).to_be_visible()
    page.get_by_role("button", name="To observation").click()
    expect(page.get_by_label("occurrenceRemarks").filter(visible=True)).to_have_value("")


def test_what_is_missing_is_said(open_page):  # noqa: F811
    page = open_page("normal")
    page.get_by_role("button", name="To observation").click()
    page.get_by_label("individualCount").filter(visible=True).fill("")
    expect(page.get_by_text("individualCount is missing").filter(visible=True).first).to_be_visible()
    _button(page, "Save observation").click()
    expect(page.locator(".q-dialog")).to_have_count(0)
