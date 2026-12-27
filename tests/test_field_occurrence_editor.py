"""The window of an observation, in a real browser (#184)."""
import re

import pytest
from playwright.sync_api import expect
from sqlalchemy.orm import Session

from app.models import CollectionObject, FieldOccurrence, Taxon
from app.services import field_occurrence as fo_svc
from tests import test_permits_tab as host
from tests.test_permits_tab import world  # noqa: F401  (the fixture)

PAGE = """
@ui.page('/observation')
def observation(dark: bool = False):
    ui.dark_mode(dark)
    ui.add_head_html(f'<style>{theme_tokens.CSS}</style>')
    from app.ui import dwc_help
    for css in (form_section.CSS, ready_button.CSS, dialog_keys.HEAD_HTML, dwc_help.HEAD_HTML):
        ui.add_head_html(css)
    ui.query('body').classes('dark' if dark else '')
    from app.ui.field_occurrence_editor import open_field_occurrence_editor
    told = ui.label().props('id=told')
    ui.button('open', on_click=lambda: open_field_occurrence_editor(
        factory, 1, on_saved=lambda: told.set_text('saved')))

ui.run("""


@pytest.fixture
def window(request, monkeypatch):
    real = host._fill

    def fill(s):
        real(s)
        co = s.query(CollectionObject).first()
        taxon = s.query(Taxon).filter_by(scientific_name="Otiora armadillo").one()
        fo_svc.create_field_occurrence(s, collecting_event_id=co.collecting_event_id, taxon_id=taxon.id)
    monkeypatch.setattr(host, "_fill", fill)
    monkeypatch.setattr(host, "_SERVER", host._SERVER.replace("\nui.run(", PAGE, 1))
    page, engine, _ = request.getfixturevalue("world")      # after the two changes above
    page.set_default_timeout(8000)
    page.goto(re.sub(r"/$", "/observation", page.url))
    page.wait_for_function("window.did_handshake")
    page.get_by_role("button", name="open").click()
    return page, engine


def test_all_fields_are_saved(window):
    page, engine = window
    page.get_by_role("button", name="Edit identification").click()
    edit = page.locator(".added-edit")
    edit.get_by_label("dateIdentified").fill("15.6.2024")
    edit.get_by_label("dateIdentified").blur()
    expect(edit.get_by_label("dateIdentified")).to_have_value("2024-06-15")
    edit.get_by_role("button", name="Save").click()
    page.get_by_label("lifeStage").fill("larva")
    page.get_by_label("individualCount").fill("4")
    page.get_by_label("occurrenceRemarks").fill("on the bark")
    page.locator(".btn-save").click()
    expect(page.locator("#told")).to_have_text("saved")
    expect(page.locator(".q-dialog")).to_have_count(0)
    with Session(engine) as s:
        fo = s.get(FieldOccurrence, 1)
        det = fo_svc.current_determination(s, fo)
        assert (fo.individual_count, fo.life_stage, fo.occurrence_remarks) == (4, "larva", "on the bark")
        assert (det.date_identified, det.taxon.scientific_name) == ("2024-06-15", "Otiora armadillo")


def test_an_emptied_field_is_said_and_not_guessed(window):
    page, engine = window
    save = page.locator(".btn-save")
    page.get_by_label("individualCount").fill("")
    expect(page.get_by_text("individualCount is missing")).to_be_visible()
    save.click()
    page.wait_for_timeout(300)
    expect(page.locator(".q-dialog")).to_have_count(1)
    page.get_by_label("individualCount").fill("2")
    page.get_by_role("button", name="Remove identification").click()
    expect(page.get_by_text("Taxon is missing").first).to_be_visible()
    save.click()
    page.wait_for_timeout(300)
    expect(page.locator(".q-dialog")).to_have_count(1)
    with Session(engine) as s:
        assert s.get(FieldOccurrence, 1).individual_count == 1


def test_basis_of_record_is_fixed_and_explained(window):
    page, _ = window
    basis = page.get_by_label("basisOfRecord")
    expect(basis).to_have_value("HumanObservation")
    expect(basis).not_to_be_editable()
    page.keyboard.press("Alt+Shift+Slash")
    for term in ("individualCount", "lifeStage", "occurrenceRemarks", "Occurrence"):
        expect(page.locator(f".dwc-bubble[data-dwc={term}]").first).to_be_visible()
    expect(page.locator(".dwc-bubble[data-dwc=basisOfRecord]")).to_have_count(0)     # one, not two
    page.locator(".dwc-bubble[data-dwc='help:']").hover()
    for text in ("dwc:basisOfRecord", "The specific nature of the data record.", "Always HumanObservation"):
        expect(page.locator("#dwc-pop")).to_contain_text(text)
