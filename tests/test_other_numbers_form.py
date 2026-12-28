"""Catalog numbers and their namespaces in Records, by the real page."""
from playwright.sync_api import expect
from sqlalchemy.orm import Session

from app.models import CollectionObject, LabelCode
from app.services import catalog_numbers, deleting, repositories, specimens
from app.services.vocabularies import namespace_vocab
from tests.test_delete_record import _open
from tests.test_permits_tab import world  # noqa: F401


def _numbers(engine) -> tuple:
    with Session(engine) as s:
        co = s.get(CollectionObject, 1)
        return co.catalog_number, *catalog_numbers.exported(co), [(r.number, r.namespace.name) for r in co.catalog_numbers]


def _edit(page):
    page.get_by_role("button", name="Edit", exact=True).click()
    win = page.locator(".part-window")
    expect(win).to_be_visible()
    return win


def _save(page) -> None:
    page.locator(".part-window .dlg-enter").click()
    expect(page.locator(".part-window")).to_have_count(0)


def _choose(page, field, typed, row):
    field.click()
    field.fill(typed)
    page.locator(".pf-item:visible", has_text=row).first.click()


def test_a_moved_object_gets_a_number_there_and_an_older_one_by_hand(world):  # noqa: F811
    page, engine, _ = world
    with Session(engine) as s, s.begin():
        museum = repositories.create_repository(s, collection_full_name="City Museum", collection_code="CMU",
                                                catalog_number_prefix="CMU-")
        specimens.update_collection_object(s, 1, repository_id=museum.id)
        own_name = catalog_numbers.of(s, 2)[0].namespace.name
        whose = s.get(CollectionObject, 2).repository.collection_full_name
    page.goto(page.url + "records")
    _open(page, "Collection objects", "TST-1")
    win = _edit(page)
    number = win.get_by_label("catalogNumber", exact=True).filter(visible=True)
    expect(number).to_have_value("")                                         # it has none of the museum
    expect(win.locator(".number-prefix").filter(visible=True)).to_have_text("CMU-")
    pills = win.locator(".added", has=page.locator("[data-dwc-term=otherCatalogNumbers]"))
    expect(pills).to_have_count(1)
    expect(pills).to_contain_text(f"{own_name} · {whose}")                   # a namespace with its collection
    number.press_sequentially("7")
    expect(win.get_by_text("Can’t be changed after saving.")).to_be_visible()
    win.get_by_role("button", name="Add catalog number").click()
    other = win.get_by_label("otherCatalogNumbers", exact=True)
    other.fill("old 12")
    page.locator(".part-window .dlg-enter").click()
    expect(page.locator(".q-notification", has_text="Choose the namespace of old 12")).to_be_visible()     # nothing by halves
    assert _numbers(engine)[0] == "TST-1"
    _choose(page, win.get_by_label("Namespace", exact=True), "Old ledger", "Old ledger")
    _save(page)
    assert _numbers(engine) == ("CMU-7", "CMU-7", "TST-1 | old 12",
                                [("TST-1", own_name), ("CMU-7", "CMU"), ("old 12", "Old ledger")])
    expect(page.get_by_text("CMU-7").first).to_be_visible()
    expect(page.get_by_text(f"TST-1 ({own_name}) | old 12 (Old ledger)")).to_be_visible()

    win = _edit(page)
    given = win.get_by_label("catalogNumber", exact=True).filter(visible=True)
    expect(given).to_have_value("CMU-7")                                     # it has one now, with a lock
    expect(given).to_have_attribute("readonly", "")
    expect(pills).to_have_count(2)
    remove = pills.get_by_role("button")
    expect(remove).to_have_count(1)                                          # TST-1 was given here and stays
    _choose(page, _cleared(win), whose, whose)                               # back: its first number again
    expect(given).to_have_value("TST-1")
    expect(pills.first).to_contain_text("CMU-7")
    _choose(page, _cleared(win), "City", "City Museum")
    remove.click()
    _save(page)
    assert _numbers(engine)[2] == "TST-1"


def _cleared(win):
    win.locator(".lock-in .pf-clear-btn").click()
    return win.get_by_label("Collection *")


def test_a_number_somebody_has_is_said_while_one_types(world):  # noqa: F811
    page, engine, _ = world
    with Session(engine) as s, s.begin():
        museum = repositories.create_repository(s, collection_full_name="City Museum", collection_code="CMU",
                                                catalog_number_prefix="CMU-")
        ev = s.get(CollectionObject, 1).collecting_event_id
        has = specimens.create_collection_object(s, collecting_event_id=ev, catalog_number="CMU-5", repository_id=museum.id).id
        gone = specimens.create_collection_object(s, collecting_event_id=ev, catalog_number="CMU-6", repository_id=museum.id).id
        deleting.delete(s, deleting.OBJECT, gone)

        catalog_numbers.add_other(s, 2, namespace_vocab.get_or_create(s, "Old ledger").id, "12")
    page.goto(page.url + "records")
    _open(page, "Collection objects", "TST-1")
    win = _edit(page)
    win.get_by_role("button", name="Add catalog number").click()
    _choose(page, win.get_by_label("Namespace", exact=True), "City", "CMU")  # found by the name of its collection
    expect(win.locator(".pf-note", has_text="City Museum").filter(visible=True)).to_have_count(1)
    other = win.get_by_label("otherCatalogNumbers", exact=True)
    why = win.locator(".count-taken-note").filter(visible=True)
    other.press_sequentially("5")
    expect(why).to_have_text(f"CMU-5 is used in the namespace CMU already, by collection object #{has}")
    win.get_by_role("button", name="Add catalog number").filter(visible=True).click()
    page.locator(".part-window .dlg-enter").click()
    expect(win).to_be_visible()                                              # neither added nor saved
    other.fill("cmu-6")                                                      # pasted, in another case
    expect(why).to_contain_text("CMU-6 is used in the namespace CMU already, by a collection object that was deleted")
    other.press("Tab")
    expect(other).to_have_value("6")
    other.fill("8")
    expect(why).to_have_count(0)
    win.get_by_role("button", name="Add catalog number").filter(visible=True).click()
    expect(win.locator(".added", has_text="CMU-8")).to_be_visible()
    _choose(page, win.get_by_label("Namespace", exact=True), "City", "CMU")
    other.fill("8")
    expect(why).to_have_text("CMU-8 is in the list already")
    other.fill("")
    win.locator(".pf-clear-btn:visible").last.click()
    _save(page)
    assert _numbers(engine)[1:3] == ("TST-1", "CMU-8")


def test_a_number_from_a_merged_namespace_can_be_chosen_without_the_prefix(world):  # noqa: F811
    page, engine, _ = world
    with Session(engine) as s, s.begin():
        museum = repositories.create_repository(s, collection_full_name="City Museum", collection_code="CMU",
                                                catalog_number_prefix="CMU-")
        specimens.update_collection_object(s, 1, repository_id=museum.id)
        ledger = namespace_vocab.get_or_create(s, "Old ledger").id
        catalog_numbers.add_other(s, 1, ledger, "L 9")
        namespace_vocab.merge(s, museum.namespace_id, ledger)
    page.goto(page.url + "records")
    _open(page, "Collection objects", "TST-1")
    win = _edit(page)
    expect(win.get_by_text("It has L 9 from there already.")).to_be_visible()
    expect(win.locator(".number-prefix").filter(visible=True)).to_have_count(0)
    win.get_by_label("catalogNumber", exact=True).filter(visible=True).fill("L 9")
    _save(page)
    assert _numbers(engine)[0] == "L 9"


def test_an_identifier_reserved_before_the_prefix_changed_is_taken_as_it_is(world):  # noqa: F811
    page, engine, _ = world
    with Session(engine) as s, s.begin():
        museum = repositories.create_repository(s, collection_full_name="City Museum", collection_code="CMU")
        own = repositories.get_default(s)
        name = own.collection_full_name
        ev = s.get(CollectionObject, 1).collecting_event_id
        co = specimens.create_collection_object(s, collecting_event_id=ev, catalog_number="M 5", repository_id=museum.id).id
        s.add_all([LabelCode(code="TST-00900"), LabelCode(code="TST-00901")])
        repositories.update_repository(s, own.id, collection_full_name=name, collection_code=own.collection_code,
                                       catalog_number_prefix="tst-")
    page.goto(page.url + "records")
    _open(page, "Collection objects", "M 5")
    win = _edit(page)
    _choose(page, _cleared(win), name, name)
    number = win.get_by_label("catalogNumber", exact=True).filter(visible=True)
    prefix = win.locator(".number-prefix").filter(visible=True)
    expect(prefix).to_have_text("tst-")
    number.fill("TST-00900")                                                 # on a printed label
    expect(prefix).to_have_count(0)
    number.press("Tab")
    expect(number).to_have_value("TST-00900")                                # not cut on leaving the field
    _save(page)
    with Session(engine) as s:
        assert s.get(CollectionObject, co).catalog_number == "TST-00900"
