"""Loans: what is open, overdue or returned, and which specimens a loan can hold."""
import time
from datetime import date, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.models import CollectionObject, Loan, LoanSpecimen, Repository
from app.services import loans, media, permits, persons, repositories
from app.services.loans import IN, OPEN, OUT, OVERDUE, RETURNED, LoanInput

NOW = "2026-01-01T00:00:00"
TODAY = date.today()


@pytest.fixture
def world(session):
    """Two foreign collections, five specimens: 1-3 mine, 4 of Museum, 5 of Other."""
    own = repositories.get_default(session)
    if own is None:
        own = Repository(collection_full_name="Mine", collection_code="LN", is_default=1,
                         created_at=NOW, updated_at=NOW)
        session.add(own)
        session.flush()
    repo = {"own": own.id}
    for name in ("Museum", "Other"):
        repo[name] = repositories.get_or_create_by_name(session, name).id
    cos = []
    for i, r in enumerate(("own", "own", "own", "Museum", "Other"), start=1):
        co = CollectionObject(catalog_number=f"LN-{i}", repository_id=repo[r], individual_count=i,
                              basis_of_record="PreservedSpecimen", created_at=NOW, updated_at=NOW)
        session.add(co)
        session.flush()
        cos.append(co.id)
    repo["person"] = persons.get_or_create_person(session, full_name="Bea Borrower").id
    return repo, cos


def _out(session, world, **more):
    return loans.save_loan(session, None, LoanInput(OUT, person_id=world[0]["person"], **more)).id


def _in(session, world, **more):
    return loans.save_loan(session, None, LoanInput(IN, repository_id=world[0]["Museum"], **more)).id


def test_outgoing_comes_back_one_by_one(session, world):
    cos = world[1]
    due = (TODAY - timedelta(days=1)).isoformat()
    loan = _out(session, world, date_start="2024-01-01", date_due=due, reference_number="7")
    assert loans.view(session, loan).status == OVERDUE
    assert loans.add_specimens(session, loan, cos[:2]) == (2, [])
    v = loans.view(session, loan)
    assert (v.name, v.title, v.entered, v.back, v.away) == ("Bea Borrower", "Bea Borrower, 7", 3, 0, 3)
    loans.set_returned(session, loan, cos[0], "2024-02-01")
    assert (loans.view(session, loan).back, loans.view(session, loan).status) == (1, OVERDUE)
    time.sleep(0.05)                                     # the clock of Windows ticks every 15 ms
    loans.return_all(session, loan, "2024-03-01")
    v = loans.view(session, loan)
    assert (v.status, v.returned_on, v.away) == (RETURNED, "2024-03-01", 0)
    with pytest.raises(ValueError, match="already returned"):
        loans.add_specimens(session, loan, [cos[2]])
    loans.reopen(session, loan)                          # only the last day is taken back
    assert loans.specimens(session, loan) == [(cos[0], 1, "2024-02-01"), (cos[1], 2, None)]
    with pytest.raises(ValueError, match="only began"):
        loans.set_returned(session, loan, cos[1], "2023-12-31")


def test_a_specimen_is_lent_once_at_a_time(session, world):
    cos = world[1]
    first, second = _out(session, world), _out(session, world)
    loans.add_specimens(session, first, cos[:1])
    added, problems = loans.add_specimens(session, second, cos[:2])
    assert added == 1 and problems == [
        "LN-1 is still out to Bea Borrower, so it cannot be lent again"]
    with pytest.raises(IntegrityError, match="still out"), session.begin_nested():
        session.add(LoanSpecimen(loan_id=second, collection_object_id=cos[0], created_at=NOW,
                                 updated_at=NOW))
        session.flush()
    loans.return_all(session, first, "2024-02-01")
    assert loans.add_specimens(session, second, cos[:1])[0] == 1
    with pytest.raises(ValueError, match="still out"):          # it is with somebody else now
        loans.set_returned(session, first, cos[0], None)
    with pytest.raises(ValueError, match="still out"):
        loans.reopen(session, first)
    with pytest.raises(IntegrityError, match="still out"), session.begin_nested():
        session.execute(text("UPDATE loan_specimen SET date_returned = NULL WHERE loan_id = :l"),
                        {"l": first})
    assert [(v.id, back) for v, back in loans.loans_of(session, cos[0])] == [
        (second, None), (first, "2024-02-01")]


def test_incoming_needs_a_collection_and_holds_only_its_specimens(session, world):
    repo, cos = world
    with pytest.raises(ValueError, match="collection"):
        loans.save_loan(session, None, LoanInput(IN, person_id=repo["person"]))
    with pytest.raises(ValueError, match="own collection"):
        loans.save_loan(session, None, LoanInput(IN, repository_id=repo["own"]))
    loan = _in(session, world, contents=[(39, " 1 box "), (1, "")])
    assert loans.add_specimens(session, loan, [cos[3], cos[4]]) == (
        1, ["LN-5 belongs to Other, not to Museum"])
    v = loans.view(session, loan)
    assert (v.expected, v.entered, v.status) == (40, 4, OPEN)
    with pytest.raises(IntegrityError, match="own collection only"), session.begin_nested():
        session.add(LoanSpecimen(loan_id=loan, collection_object_id=cos[4], created_at=NOW,
                                 updated_at=NOW))
        session.flush()
    with pytest.raises(ValueError, match="cannot change"):
        loans.save_loan(session, loan, LoanInput(IN, repository_id=repo["Other"]))
    # Every digitized specimen went back, but 36 are not in the database: still open.
    loans.set_returned(session, loan, cos[3], "2024-02-01")
    assert loans.view(session, loan).status == OPEN
    assert [x.id for x in loans.open_incoming(session)] == [loan]
    loans.return_all(session, loan, "2024-02-02")
    assert loans.view(session, loan).returned_on == "2024-02-02"
    assert loans.open_incoming(session) == []
    with pytest.raises(ValueError, match="whole loan"):
        loans.set_returned(session, loan, cos[3], None)
    # Later given to me: the past loan stays.
    session.get(CollectionObject, cos[3]).repository_id = repo["own"]
    session.flush()
    assert loans.specimens(session, loan) == [(cos[3], 4, "2024-02-01")]
    loans.reopen(session, loan)
    loans.set_returned(session, loan, cos[3], None)
    assert loans.view(session, loan).status == OPEN
    assert loans.specimens(session, loan) == [(cos[3], 4, None)]
    with pytest.raises(ValueError, match="1 loan"):
        repositories.delete_repository(session, repo["Museum"])


def test_the_total_of_a_loan_is_the_sum_of_its_lines(session, world):
    loan = _in(session, world, contents=[(86, " beetles "), ("", " "), ("1", "Pachycerus echii")])
    assert loans.view(session, loan).expected == 87
    assert loans.contents(session, loan) == [(86, "beetles"), (1, "Pachycerus echii")]
    loans.save_loan(session, loan, LoanInput(IN, repository_id=world[0]["Museum"]))
    assert (loans.view(session, loan).expected, loans.contents(session, loan)) == (None, [])
    out = _out(session, world, contents=[(3, "box")])
    assert loans.contents(session, out) == []


@pytest.mark.parametrize("line, why", [
    ((None, "beetles"), "“beetles” has no number"), ((0, ""), "at least 1"), ((-1, "x"), "at least 1"),
    ((1.5, "x"), "whole number"),
    (("4o", ""), "“4o” is not a number"), (("nan", "x"), "not a number")])
def test_a_line_that_cannot_be_counted_is_refused(session, world, line, why):
    with pytest.raises(ValueError, match=why):
        _in(session, world, contents=[(2, "fine"), line])


@pytest.mark.parametrize("data, why", [
    (dict(direction="out"), "To whom"), (dict(direction="x"), "Outgoing or incoming"),
    (dict(direction="out", person=1, date_due="2024"), "due back: a full date"),
    (dict(direction="out", person=1, date_start="2024-02-01", date_due="2024-01-01"), "before it begins")])
def test_bad_input_is_refused(session, world, data, why):
    if data.pop("person", None):
        data["person_id"] = world[0]["person"]
    with pytest.raises(ValueError, match=why):
        loans.save_loan(session, None, LoanInput(**data))


@pytest.mark.parametrize("sql", [
    "INSERT INTO loan (direction, created_at, updated_at) VALUES ('out', 'x', 'x')",
    "INSERT INTO loan (direction, person_id, created_at, updated_at) VALUES ('in', :p, 'x', 'x')",
    "INSERT INTO loan_content (loan_id, specimen_count, created_at, updated_at) VALUES (999999, 1, 'x', 'x')",
    "INSERT INTO loan (direction, person_id, date_due, created_at, updated_at) VALUES ('out', :p, '2024', 'x', 'x')"])
def test_the_database_refuses_it_too(session, world, sql):
    with pytest.raises(IntegrityError), session.begin_nested():
        session.execute(text(sql), {"p": world[0]["person"]})


def test_the_direction_is_fixed(session, world):
    loan = _out(session, world)
    with pytest.raises(ValueError, match="direction"):
        loans.save_loan(session, loan, LoanInput(IN, repository_id=world[0]["Museum"]))
    with pytest.raises(IntegrityError, match="direction"), session.begin_nested():
        session.execute(text("UPDATE loan SET direction = 'in', repository_id = :r"),
                        {"r": world[0]["Museum"]})


def test_list_order(session, world):
    late = _out(session, world, date_due="2020-01-01")
    undated, dated = _out(session, world), _out(session, world, date_due="2999-01-01")
    done = _out(session, world)
    loans.add_specimens(session, done, world[1][:1])
    loans.return_all(session, done, "2024-01-01")
    incoming = _in(session, world, date_due="2020-01-01")
    assert [v.id for v in loans.views(session)] == [late, dated, undated, done, incoming]


def test_a_shared_scan_stays_until_its_last_use(session, world, tmp_path, monkeypatch):
    monkeypatch.setattr(media, "media_dir", lambda: tmp_path)
    loan = _out(session, world)
    permit = permits.save_permit(session, None, permits.PermitInput(title="P", kind="permit"))
    doc = loans.add_document(session, loan, b"%PDF-1.4 x", "form.pdf")
    assert loans.add_document(session, loan, b"%PDF-1.4 x", "form.pdf").id == doc.id
    permits.add_document(session, permit.id, b"%PDF-1.4 x", "form.pdf")
    assert loans.delete_loan(session, loan) == []
    assert len(permits.delete_permit(session, permit.id)) == 1
    assert session.get(Loan, loan) is None


def test_merging_people_and_removing_a_specimen(session, world):
    loan = _out(session, world)
    loans.add_specimens(session, loan, world[1][:2])
    keep = persons.get_or_create_person(session, full_name="B. Borrower").id
    persons.merge_persons(session, keep, world[0]["person"])
    assert loans.view(session, loan).person == "B. Borrower"
    loans.remove_specimen(session, loan, world[1][0])
    assert [r[0] for r in loans.specimens(session, loan)] == [world[1][1]]


def test_undo_takes_back_what_was_returned_last(session, world):
    cos = world[1]
    loan = _out(session, world)
    loans.add_specimens(session, loan, cos[:3])
    loans.set_returned(session, loan, cos[0], "2024-12-20")
    time.sleep(0.03)                                       # the Windows clock ticks every 16 ms
    loans.return_all(session, loan, "2024-12-15")          # an earlier day, entered later
    loans.reopen(session, loan)
    assert [back for *_, back in loans.specimens(session, loan)] == ["2024-12-20", None, None]
    with pytest.raises(ValueError, match="A return on 2024-12-20"):
        loans.save_loan(session, loan, LoanInput(OUT, person_id=world[0]["person"],
                                                 date_start="2025-01-01"))


def test_a_corrected_day_does_not_change_what_undo_takes_back(session, world):
    cos = world[1]
    loan = _out(session, world)
    loans.add_specimens(session, loan, cos[:3])
    loans.return_all(session, loan, "2024-12-15")
    loans.set_returned(session, loan, cos[1], "2024-12-14")
    loans.reopen(session, loan)
    assert loans.view(session, loan).back == 0


def test_loans_that_read_the_same_are_told_apart(session, world):
    first, second = _out(session, world), _out(session, world, date_start="2024-01-01")
    third = _out(session, world, reference_number="7")
    assert loans.option_names(loans.views(session)) == {
        first: "Bea Borrower", second: "Bea Borrower, from 2024-01-01", third: "Bea Borrower, 7"}
    fourth = _out(session, world)
    assert loans.option_names(loans.views(session))[fourth] == f"Bea Borrower, #{fourth}"


def test_an_incoming_loan_has_no_purpose(session, world):
    assert session.get(Loan, _in(session, world, purpose="identification")).purpose is None


def test_numbers_with_a_space(session, world):
    repo = world[0]["Museum"]
    for number in ("NM W 1", "NM W 2", "2"):
        session.add(CollectionObject(catalog_number=number, repository_id=repo, created_at=NOW,
                                     updated_at=NOW, basis_of_record="PreservedSpecimen"))
    session.flush()

    def _find(text_):
        found, problems = permits.find_catalog_numbers(session, text_, repository_id=repo)
        return [session.get(CollectionObject, i).catalog_number for i in found], problems
    assert _find("NM W 1, NM W 2") == (["NM W 1", "NM W 2"], [])
    assert _find("NM W 1 NM W 2") == (["NM W 1", "NM W 2"], [])
    # Never the plain "2" or "99" of a number that is not here.
    session.add(CollectionObject(catalog_number="99", repository_id=repo, created_at=NOW,
                                 updated_at=NOW, basis_of_record="PreservedSpecimen"))
    session.flush()
    assert _find("NM W 99") == ([], ["NM W 99 not found"])
    assert _find("LN-1 NHMW 2") == ([], ["LN-1 not found", "NHMW 2 not found"])
    assert _find("2 99") == (["2", "99"], [])
    assert permits.find_catalog_numbers(session, "LN-1 LN-2")[1] == []
