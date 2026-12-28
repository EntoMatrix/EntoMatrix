"""Catalog numbers and their namespaces in Records, by the real page."""
from playwright.sync_api import expect
from sqlalchemy.orm import Session

from app.models import CollectionObject
from app.services import catalog_numbers, repositories, specimens
from tests.test_delete_record import _open
from tests.test_permits_tab import world  # noqa: F401


def _numbers(engine) -> tuple:
    with Session(engine) as s:
        co = s.get(CollectionObject, 1)
        return co.catalog_number, *catalog_numbers.exported(co), [(r.number, r.namespace.name) for r in co.catalog_numbers]


def _save(page) -> None:
    page.get_by_role("button", name="Save changes").click()
    expect(page.get_by_text("Changes saved.").last).to_be_visible()
    expect(page.get_by_role("button", name="Edit", exact=True)).to_be_visible()


def test_a_moved_object_gets_a_number_there_and_an_older_one_by_hand(world):  # noqa: F811
    page, engine, _ = world
    with Session(engine) as s, s.begin():
        museum = repositories.create_repository(s, collection_full_name="City Museum", collection_code="CMU")
        specimens.update_collection_object(s, 1, repository_id=museum.id)
        own = s.get(CollectionObject, 2).repository.namespace_id
        own_name = catalog_numbers.of(s, 2)[0].namespace.name
        assert own
    page.goto(page.url + "records")
    _open(page, "Collection objects", "TST-1")
    page.get_by_role("button", name="Edit", exact=True).click()
    page.get_by_role("button", name="Details").click()
    number = page.get_by_label("catalogNumber", exact=True)
    expect(number).to_be_visible()                                           # it has none of the museum
    number.fill("CMU-7")
    page.get_by_label("otherCatalogNumbers", exact=True).fill("old 12")
    page.get_by_role("button", name="Save changes").click()
    expect(page.get_by_text("Choose the namespace of old 12").first).to_be_visible()      # nothing is saved by halves
    assert _numbers(engine)[0] == "TST-1"
    namespace = page.get_by_label("Namespace", exact=True)
    namespace.click()
    namespace.fill("Old ledger")
    page.locator(".pf-item:visible", has_text="Old ledger").first.click()
    _save(page)
    assert _numbers(engine) == ("CMU-7", "CMU-7", "TST-1 | old 12",
                                [("TST-1", own_name), ("CMU-7", "CMU"), ("old 12", "Old ledger")])
    expect(page.get_by_text("CMU-7").first).to_be_visible()
    expect(page.get_by_text(f"TST-1 ({own_name}) | old 12 (Old ledger)")).to_be_visible()

    page.get_by_role("button", name="Edit", exact=True).click()
    page.get_by_role("button", name="Details").click()
    expect(page.get_by_label("catalogNumber", exact=True)).to_be_hidden()    # it has one now
    pills = page.locator(".added", has=page.locator("[data-dwc-term=otherCatalogNumbers]"))
    expect(pills).to_have_count(2)
    remove = pills.get_by_role("button")
    expect(remove).to_have_count(1)                                          # TST-1 was given here and stays
    if __import__("os").environ.get("SHOT"): page.screenshot(path=__import__("os").environ["SHOT"], full_page=True)
    remove.click()
    _save(page)
    assert _numbers(engine)[2] == "TST-1"
