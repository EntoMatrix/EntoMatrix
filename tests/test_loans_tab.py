"""Loans through the real forms: the tab, digitizing the contents of a loan, Records, Batch."""
import re
from datetime import date

import pytest
from playwright.sync_api import expect
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.models import CollectionObject, Loan, Repository
from app.services import field_occurrence, loans, persons, repositories
from app.services.loans import IN, OUT, LoanInput
from tests.test_digitize_next import _button, _locked, _pick_taxon, open_page, server  # noqa: F401
from tests.test_permits_tab import world  # noqa: F401



def today() -> str:
    """Asked anew each time: a long run can go past midnight."""
    return date.today().isoformat()


def _reload(page):
    page.reload()
    page.wait_for_function("window.did_handshake")


def test_an_outgoing_loan_from_new_to_returned(world):  # noqa: F811
    page, engine, _ = world
    page.get_by_role("button", name="New", exact=True).click()
    page.get_by_role("button", name="Loan", exact=True).click()
    form = page.locator(".loan-form")
    expect(form).to_be_hidden()                              # nothing preselected
    page.get_by_role("button", name="Outgoing", exact=True).click()
    expect(form).to_be_visible()
    expect(page.locator(".pm-choice:visible")).to_have_count(0)     # chosen: room for the form
    expect(page.get_by_text("New outgoing loan", exact=True)).to_be_visible()
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page.get_by_text("Person or collection is missing").first).to_be_visible()
    page.get_by_label("person", exact=True).fill("Bea Borrower")
    page.locator(".pf-item:visible").filter(has_text="Bea Borrower").click()
    page.get_by_label("loan no.").fill("2026-1")
    page.get_by_label("due back").fill("2020-01")           # a month is not a day
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page.get_by_text("“due back” needs a full date").first).to_be_visible()
    expect(page.get_by_label("due back")).to_be_focused()
    page.get_by_label("due back").fill("2020-01-01")
    number = page.get_by_label("Search collection objects to add")
    number.fill("TST-1")
    page.locator(".tw-dropdown-item:visible").first.click()
    expect(form.locator(".q-chip")).to_have_count(1)
    number.fill("TST-99")                                   # not added yet, and wrong
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page.get_by_text("TST-99").first).to_be_visible()
    expect(form).to_be_visible()
    number.fill("TST-2")                                    # not added yet: Save adds it
    page.get_by_label("collection", exact=True).fill("Nobody")  # typed, not chosen
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page.get_by_text("Choose “Nobody” from the list")).to_be_visible()
    expect(page.get_by_label("collection", exact=True)).to_have_value("")
    page.get_by_role("button", name="Save", exact=True).click()

    with Session(engine) as s, s.begin():
        field_occurrence.create_field_occurrence(s, collecting_event_id=1, taxon_id=5)
    page.get_by_role("button", name="filter Explore").click()
    page.get_by_role("button", name="Add from Explore").click()
    expect(page.get_by_role("dialog")).to_contain_text("1 field occurrence found there cannot be lent.")
    page.get_by_role("dialog").get_by_role("button", name="Add", exact=True).click()
    expect(page.get_by_text("Already added.")).to_be_visible()
    item = page.locator(".pm-item--on")
    expect(item).to_contain_text(re.compile("Bea Borrower.*overdue.*5 collection objects still out", re.S))
    seg = page.locator(".pm-seg")
    expect(seg).to_have_text(["Still out 5", "Returned 0", "All 5"])
    page.locator(".pm-row").first.get_by_role("button", name="Returned").click()
    expect(seg).to_have_text(["Still out 3", "Returned 2", "All 5"])
    page.get_by_role("button", name="All returned").click()
    page.get_by_role("dialog").get_by_role("button", name="All returned").click()
    expect(item).to_contain_text("returned " + today())
    expect(page.get_by_text("undo that first")).to_be_visible()
    page.get_by_role("button", name="Undo return").click()
    expect(item).to_contain_text("overdue")
    page.get_by_role("button", name="Export", exact=True).click()
    expect(page.locator("#opened")).to_have_text("export loan:1")

    # Records says where it is; a second loan refuses it.
    with Session(engine) as s, s.begin():
        other = loans.save_loan(s, None, LoanInput(OUT, person_id=persons.get_or_create_person(
            s, full_name="Cid Curator").id)).id
        assert loans.add_specimens(s, other, [2])[0] == 0
    _reload(page)
    page.locator(".pm-item").filter(has_text="Cid Curator").click()
    page.get_by_label("Search collection objects to add").fill("TST-2")
    page.keyboard.press("Enter")
    expect(page.get_by_text("TST-2 is still out to Bea Borrower")).to_be_visible()


def test_an_incoming_loan_needs_a_collection(world):  # noqa: F811
    page, engine, _ = world
    page.get_by_role("button", name="New", exact=True).click()
    page.get_by_role("button", name="Loan", exact=True).click()
    page.get_by_role("button", name="Outgoing", exact=True).click()
    page.get_by_label("Search collection objects to add").fill("TST-1")
    page.keyboard.press("Enter")
    expect(page.locator(".loan-form .q-chip")).to_have_count(1)     # not for an incoming one
    page.get_by_role("button", name="Change", exact=True).click()
    page.get_by_role("button", name="Incoming", exact=True).click()
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page.get_by_text("Collection is missing").first).to_be_visible()
    page.get_by_label("collection *").fill("Coll. Private")
    page.locator(".pf-item:visible").filter(has_text="Coll. Private").click()
    count = page.get_by_label("number of collection objects")
    what = page.get_by_label("description, e.g. unidentified beetles")
    what.fill("beetles")                                    # without a number: not dropped
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page.get_by_text("“beetles” has no number").first).to_be_visible()
    count.fill("39")
    page.get_by_role("button", name="Add line").click()
    count.nth(1).fill("1")
    what.nth(1).fill("Pachycerus echii")
    page.get_by_role("button", name="Add line").click()     # stays empty: left out
    expect(page.locator(".loan-form").get_by_text("40 collection objects", exact=True)).to_be_visible()
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page.get_by_text("0 of 40 collection objects digitized, 40 to go")).to_be_visible()
    with Session(engine) as s:
        loan = s.query(Loan).one()
        assert (loan.direction, loan.repository.collection_full_name) == ("in", "Coll. Private")
        assert loans.contents(s, loan.id) == [(39, "beetles"), (1, "Pachycerus echii")]
        loan_id = loan.id
    expect(page.get_by_text("Pachycerus echii", exact=True)).to_be_visible()
    page.get_by_role("button", name="Edit", exact=True).click()
    expect(count).to_have_count(2)
    expect(what.nth(1)).to_have_value("Pachycerus echii")
    page.get_by_role("button", name="Remove line").nth(1).click()
    expect(count).to_have_count(1)
    count.fill("40")
    page.get_by_role("button", name="Save", exact=True).click()
    page.get_by_role("button", name="Digitize this loan").click()
    expect(page.locator("#opened")).to_have_text(f"digitize {loan_id}")
    # Everything can go back undigitized; the page says what is missing.
    page.get_by_role("button", name="All returned").click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_contain_text("40 of its 40 collection objects are not digitized")
    dialog.get_by_role("button", name="All returned").click()
    expect(page.locator(".pm-item--on")).to_contain_text("returned")
    # A new entry can still become a permit, and nothing typed is lost unasked.
    page.get_by_role("button", name="New", exact=True).click()
    page.get_by_role("button", name="Loan", exact=True).click()
    page.get_by_role("button", name="Permit", exact=True).click()
    expect(page.get_by_label("title *")).to_be_visible()


def test_documents_are_named_and_listed(world):  # noqa: F811
    page, engine, _ = world
    page.get_by_role("button", name="New", exact=True).click()
    page.get_by_role("button", name="Loan", exact=True).click()
    page.get_by_role("button", name="Incoming", exact=True).click()
    page.get_by_label("collection *").fill("Coll. Private")
    page.locator(".pf-item:visible").filter(has_text="Coll. Private").click()
    page.locator(".loan-form input[type=file]").set_input_files([
        {"name": "scan1.pdf", "mimeType": "application/pdf", "buffer": b"%PDF one"},
        {"name": "scan2.pdf", "mimeType": "application/pdf", "buffer": b"%PDF two"}])
    names = page.get_by_label("name", exact=True)
    expect(names).to_have_count(2)
    names.nth(0).fill("Loan form")
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page.locator(".pm-kv .pm-doc")).to_have_text([re.compile("Loan form"), re.compile("scan2.pdf")])
    page.get_by_role("button", name="Edit", exact=True).click()
    expect(names.nth(0)).to_have_value("Loan form")
    names.nth(1).fill("Extension")
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page.locator(".pm-kv .pm-doc")).to_have_text([re.compile("Loan form"), re.compile("Extension")])


def test_records_know_the_loan(world):  # noqa: F811
    page, engine, _ = world
    with Session(engine) as s, s.begin():
        loan = loans.save_loan(s, None, LoanInput(OUT, date_due="2999-01-01",
            person_id=persons.get_or_create_person(s, full_name="Bea Borrower").id)).id
        loans.add_specimens(s, loan, [5])
    page.goto(page.url + "records")
    page.get_by_role("button", name="open 5").click()
    expect(page.get_by_text("Lent to Bea Borrower")).to_contain_text("still out · due back 2999-01-01")


@pytest.fixture
def loan(server):  # noqa: F811
    with Session(server[1]) as s, s.begin():
        museum = s.query(Repository).filter_by(collection_full_name="Example Museum").one()
        loan_id = loans.save_loan(s, None, LoanInput(
            IN, repository_id=museum.id, reference_number="L-7", contents=[(3, None)])).id
        repositories.get_or_create_by_name(s, "Another Museum")
    yield loan_id
    with Session(server[1]) as s, s.begin():
        loans.delete_loan(s, loan_id)


def test_digitizing_the_contents_of_a_loan(open_page, server, loan):  # noqa: F811
    page = open_page("normal")
    page.get_by_role("button", name="To visiting").click()
    field = page.get_by_label("loan", exact=True).filter(visible=True)
    field.click()
    page.locator(".q-menu .q-item").filter(has_text="Example Museum, L-7").click()
    expect(page.locator(".loan-done")).to_contain_text("0 of 3 digitized")
    page.get_by_role("button", name="Lock loan").click()
    expect(_button(page, "Unlock loan")).to_be_visible()
    expect(_button(page, "Unlock collection")).to_be_visible()       # it came with the loan
    for number in ("EXM-L1", "EXM-L2"):
        page.get_by_label("catalogNumber").filter(visible=True).press_sequentially(number[4:])
        _pick_taxon(page, "Enter genus")
        _button(page, "Save collection object").click()
        page.get_by_role("button", name="Save anyway").click()
        expect(page.get_by_text(re.compile("Last saved.*" + number, re.S)).first).to_be_attached()
    expect(page.locator(".loan-done")).to_contain_text("2 of 3 digitized")
    with Session(server[1]) as s:
        assert [s.get(CollectionObject, i).catalog_number for i, *_ in loans.specimens(s, loan)] == [
            "EXM-L1", "EXM-L2"]

    # Another collection: the loan does not stay with it.
    _button(page, "Unlock collection").click()
    expect(_button(page, "Lock loan")).to_be_visible()
    page.locator(".lock-in:visible .pf-clear-btn").first.click()
    expect(page.locator(".loan-done")).to_be_hidden()

    # Returned meanwhile: the field goes, and says so.
    field.click()
    page.locator(".q-menu .q-item").filter(has_text="L-7").click()
    with Session(server[1]) as s, s.begin():
        loans.return_all(s, loan, today())
    expect(page.get_by_text("is no longer open")).to_be_visible()
    expect(field).to_have_count(0)


def test_the_loan_stays_with_the_locked_collection(open_page, server, loan):  # noqa: F811
    with server[1].begin() as c:
        c.execute(text("UPDATE repository SET catalog_number_incremental = 1 "
                       "WHERE collection_full_name = 'Example Museum'"))
    page = open_page("normal")
    page.get_by_role("button", name="To visiting").click()
    page.get_by_label("loan", exact=True).filter(visible=True).click()
    page.locator(".q-menu .q-item").filter(has_text="L-7").click()
    page.locator(".count-btn:visible").click()
    expect(_button(page, "Unlock collection")).to_be_visible()
    expect(_button(page, "Unlock loan")).to_be_visible()


def test_starting_from_the_page_of_a_loan(open_page, loan):  # noqa: F811
    page = open_page("normal")
    assert loan == 1                                             # the one the button starts
    page.get_by_role("button", name="Start loan").click()
    expect(_button(page, "Unlock loan")).to_be_visible()
    expect(_button(page, "Unlock collection")).to_be_visible()
    expect(page.get_by_role("button", name="Locked: Loan Example Museum, L-7")).to_be_visible()


def test_no_loan_no_field(open_page):  # noqa: F811
    page = open_page("normal")
    page.get_by_role("button", name="To visiting").click()
    expect(page.get_by_label("Collection *").filter(visible=True)).to_be_visible()
    expect(page.get_by_label("loan", exact=True).filter(visible=True)).to_have_count(0)
