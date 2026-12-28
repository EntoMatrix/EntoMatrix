"""Deleting in Records, by the real page."""
import asyncio
import re

from playwright.sync_api import expect
from sqlalchemy.orm import Session

from app.models import CollectingEvent, CollectionObject
from app.services import field_occurrence
from app.ui import delete_record
from tests.test_permits_tab import world  # noqa: F401


def _open(page, kind: str, text: str) -> None:
    page.get_by_role("button", name=kind, exact=True).click()
    field = page.get_by_label(re.compile(f"^Search .*{kind.split()[-1]}")).filter(visible=True)     # not the one that is just leaving
    field.click()
    field.fill(text)
    page.locator(".q-menu .q-item", has_text=text).first.click()


def test_an_object_and_its_event_are_deleted(world):  # noqa: F811
    page, engine, _ = world
    with Session(engine) as s:
        ev_id = s.get(CollectionObject, 1).collecting_event_id
    page.goto(page.url + "records")
    _open(page, "Collection objects", "TST-1")
    delete, dialog = page.locator(".q-btn--outline", has_text="Delete"), page.get_by_role("dialog")
    delete.click()
    expect(dialog).to_contain_text("Delete TST-1?")
    expect(dialog).to_contain_text("Deleted with it: 1 identification.")
    expect(dialog).to_contain_text("The number TST-1 stays used")
    expect(dialog).to_contain_text(delete_record.ADVICE)
    expect(dialog.get_by_text("TaxonWorks")).to_be_hidden()                  # not set up here
    page.wait_for_timeout(500)
    page.keyboard.press("Enter")                                             # never by Enter
    dialog.get_by_role("button", name="Cancel").click()
    with Session(engine) as s:
        assert s.get(CollectionObject, 1) is not None
    delete.click()
    dialog.get_by_text("Also delete its collecting event").click()
    dialog.get_by_role("button", name="Delete", exact=True).click()
    expect(page.get_by_text("Collection object and its collecting event deleted.")).to_be_visible()
    with Session(engine) as s:
        assert s.get(CollectionObject, 1) is None and s.get(CollectingEvent, ev_id) is None


def test_an_event_only_without_records(world):  # noqa: F811
    page, engine, _ = world
    with Session(engine) as s, s.begin():
        fo = field_occurrence.create_field_occurrence(s, collecting_event_id=s.get(CollectionObject, 2).collecting_event_id, taxon_id=5)
        ev_id = fo.collecting_event_id
    page.goto(page.url + "records")
    _open(page, "Collecting events", "Place 2")
    delete, dialog = page.locator(".q-btn--outline", has_text="Delete"), page.get_by_role("dialog")
    delete.click()
    expect(dialog).to_contain_text("This collecting event cannot be deleted")
    expect(dialog).to_contain_text("It is used by 1 collection object and 1 field occurrence.")
    dialog.get_by_role("button", name="Close").click()
    with Session(engine) as s, s.begin():
        from app.services import deleting
        deleting.delete(s, deleting.OBJECT, 2)
        deleting.delete(s, deleting.OCCURRENCE, s.query(type(fo)).one().id)
    expect(dialog).to_have_count(0)
    delete.click()
    dialog.get_by_role("button", name="Delete", exact=True).click()
    expect(page.get_by_text("Collecting event deleted.")).to_be_visible()
    with Session(engine) as s:
        assert s.get(CollectingEvent, ev_id) is None


def test_taxonworks_is_asked_at_that_moment(monkeypatch):
    class Index:
        def has(self, number):
            return number == "A-1"

    async def there():
        return Index()

    async def silent():
        raise OSError("no internet")
    monkeypatch.setattr(delete_record.tw_compare, "fetch_catalog_index", there)
    assert asyncio.run(delete_record.on_taxonworks(("A-0", "A-1"))) == (
        "It is on TaxonWorks, too. The app cannot delete it there: do that on the TaxonWorks website.", True)
    assert asyncio.run(delete_record.on_taxonworks(("A-2",))) == ("It is not on TaxonWorks.", False)
    monkeypatch.setattr(delete_record.tw_compare, "fetch_catalog_index", silent)
    text, warning = asyncio.run(delete_record.on_taxonworks(("A-1",)))
    assert warning and "did not answer" in text


def test_what_was_added_while_the_question_was_open_is_not_deleted_unsaid(world):  # noqa: F811
    from app.models import ExternalIdentifier
    page, engine, _ = world
    page.goto(page.url + "records")
    _open(page, "Collection objects", "TST-1")
    delete, dialog = page.locator(".q-btn--outline", has_text="Delete"), page.get_by_role("dialog")
    delete.click()
    expect(dialog).to_contain_text("Deleted with it: 1 identification.")
    with Session(engine) as s, s.begin():                                        # in a second window
        s.add(ExternalIdentifier(collection_object_id=1, value="https://example.org/1", created_at="2026", updated_at="2026"))
    dialog.get_by_role("button", name="Delete", exact=True).click()
    expect(page.get_by_text("Not deleted: the record was changed meanwhile.")).to_be_visible()
    with Session(engine) as s:
        assert s.get(CollectionObject, 1) is not None
    delete.click()
    expect(dialog).to_contain_text("1 identification, 1 link")
    dialog.get_by_role("button", name="Delete", exact=True).click()
    expect(page.get_by_text("Collection object deleted.")).to_be_visible()
