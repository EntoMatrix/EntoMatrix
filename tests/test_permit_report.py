"""The Excel report of a permit: what is in it, and that nothing is left out silently."""
from datetime import datetime
from io import BytesIO

import pytest
from openpyxl import load_workbook
from sqlalchemy import inspect

from app.models import (
    BiologicalAssociation, BiologicalRelationship, CollectingEvent, CollectionObject, Taxon,
)
from app.services import permit_report, permits, persons
from app.services.permits import ADDED, EXCLUDED, PermitInput, TaxonRow
from tests.test_permits import AREA, names, world  # noqa: F401


@pytest.fixture
def permit(session, names, world):  # noqa: F811
    a = world("PTC-1", "Carabusa auronitens", 3, people="Ann Holder | Bob Two", locality="=1+1")
    world("PTC-2", "Curculioa oldname", 2)
    world("PTC-3", "Otiora armadillo", 1)
    world("PTC-4", "Carabusa auronitens", 7, coordinate_uncertainty_in_meters=None)
    b = world("PTC-5", "Carabusa auronitens", 5, people="Con Fidential")
    c = world("PTC-6", "Carabusa auronitens", 11)
    persons.get_or_create_person(session, full_name="Con Fidential").confidential = 1
    p = permits.save_permit(session, None, PermitInput(
        title="Alps: 2024/a", kind="permit", area_wkt=AREA, area_name="alps.gpkg", type="collecting permit",
        include=[TaxonRow(names["Carabidaea"], 4), TaxonRow(names["Curculionidaea"])]))
    permits.decide(session, p.id, [a], ADDED)
    permits.decide(session, p.id, [b], ADDED)
    permits.decide(session, p.id, [c], EXCLUDED)
    return p


def _sheets(session, permit, **kw):
    wb = load_workbook(BytesIO(permit_report.build(session, permit.id, **kw)))
    return wb, {ws.title: [list(r) for r in ws.iter_rows(values_only=True)] for ws in wb}


def _by_number(rows):
    head = rows[0]
    return {dict(zip(head, r))["dwc:catalogNumber"]: dict(zip(head, r)) for r in rows[1:]}


def test_sheets(session, permit):
    wb, s = _sheets(session, permit)
    assert list(s) == ["Overview", "Specimens", "Totals", "Limits", "To check"]
    rows = _by_number(s["Specimens"])
    assert list(rows) == ["PTC-1", "PTC-2", "PTC-3"]                  # not 4 (check), 5, 6
    one, syn = rows["PTC-1"], rows["PTC-2"]
    assert one["dwc:recordedBy"] == "Ann Holder | Bob Two" and one["dwc:individualCount"] == 3
    assert one["dwc:locality"] == "=1+1" and one["dwc:order"] == "Coleopteraa"
    assert one["belongs because"] == "added by hand"
    assert (syn["dwc:scientificName"], syn["dwc:acceptedNameUsage"], syn["dwc:family"]) == \
        ("Curculioa oldname", "Otiora armadillo", "Curculionidaea")
    cell = next(c for r in wb["Specimens"].iter_rows() for c in r if c.value == "=1+1")
    assert cell.data_type == "s"                                      # text, not a formula

    assert [r[1:2] + r[4:] for r in s["Totals"][1:]] == [
        ["Carabusa auronitens", 1, 3], ["Otiora armadillo", 2, 3], [None, 3, 6]]
    assert s["Limits"][1] == ["Carabidaea", 4, 3, 7, None]
    check = _by_number(s["To check"])
    assert list(check) == ["PTC-4"] and "No uncertainty" in check["PTC-4"]["to check because"]


def test_confidential_is_left_out_and_said_so(session, permit):
    assert permit_report.confidential_count(session, permit.id) == 1
    over = dict(r[:2] for r in _sheets(session, permit)[1]["Overview"])
    assert over["confidential"] == \
        "left out of every sheet and total: 5 in 1 row"
    s = _sheets(session, permit, include_confidential=True)[1]
    assert "PTC-5" in _by_number(s["Specimens"]) and s["Limits"][1][2:] == [8, 7, 4]
    assert dict(r[:2] for r in s["Overview"])["confidential"].startswith("INCLUDED")


def test_unlisted_specimens_to_check_are_mentioned(session, permit):
    s = _sheets(session, permit, specimens=False, totals=False, to_check=False)[1]
    assert list(s) == ["Overview"]
    assert dict(r[:2] for r in s["Overview"])["to check, not counted"] == \
        "7 in 1 row, not listed in this file"


def test_every_column_of_specimen_and_event_is_in_the_report():
    """A field added to the database later must not be missing here unnoticed."""
    not_reported = {"habitatEnriched"}
    for model in (CollectionObject, CollectingEvent):
        for column in inspect(model).columns:
            if column.name.startswith("dwc:"):
                term = column.name.removeprefix("dwc:")
                assert term in permit_report.COLUMNS or term in not_reported, term


def test_the_file_name_is_safe_and_never_reused(tmp_path):
    now = datetime(2026, 12, 25)
    one = permit_report.write(b"x", "Alps: 2024/a", folder=tmp_path / "new", now=now)
    two = permit_report.write(b"y", "Alps: 2024/a", folder=tmp_path / "new", now=now)
    assert (one.name, two.name) == ("Alps 2024 a 2026-12-25.xlsx", "Alps 2024 a 2026-12-25 (2).xlsx")
    assert one.read_bytes() == b"x"


def test_confidential_people_are_not_named(session, permit):
    permits.save_permit(session, permit.id, PermitInput(title="P", kind="permit", people=[
        persons.get_or_create_person(session, full_name=n).id for n in ("Ann Holder", "Con Fidential")]))
    session.expire_all()

    def people(**kw):
        return dict(r[:2] for r in _sheets(session, permit, **kw)[1]["Overview"])["people"]
    assert people() == "Ann Holder | (1 confidential, not named)"
    assert permit_report.confidential_people(session, permit.id) == 1
    assert people(include_confidential=True) == "Ann Holder | Con Fidential"


def test_confidential_taxa_are_not_named_anywhere(session, permit, names):  # noqa: F811
    co = session.query(CollectionObject).filter_by(catalog_number="PTC-1").one()
    rel = BiologicalRelationship(name="feeds on x", created_at="2026-01-01", updated_at="2026-01-01")
    session.add(rel)
    session.flush()
    session.add(BiologicalAssociation(
        subject_collection_object_id=co.id, object_taxon_id=names["Curculioa oldname"],
        biological_relationship_id=rel.id, created_at="2026-01-01", updated_at="2026-01-01"))
    session.get(Taxon, names["Curculionidaea"]).confidential = 1
    session.flush()
    session.expire_all()

    def text(**kw):
        return str(_sheets(session, permit, **kw)[1])
    assert permit_report.confidential_taxa_named(session, permit.id) == 2      # a condition and a host
    hidden = text()
    assert "Curculio" not in hidden and "Otiora" not in hidden
    assert "feeds on x: (a confidential taxon, not named)" in hidden
    assert "feeds on x: Curculioa oldname" in text(include_confidential=True)
    from app.services import loan_report, loans
    loan = loans.save_loan(session, None, loans.LoanInput(direction=loans.OUT, person_id=persons.get_or_create_person(session, full_name="Ann Holder").id,
                                                      date_start="2026-01-02"))
    loans.add_specimens(session, loan.id, [co.id])
    session.flush()
    assert loan_report.confidential_hosts(session, loan.id) == 1

    def listed(**kw):
        wb = load_workbook(BytesIO(loan_report.build(session, loan.id, **kw)))
        return str([list(ws.iter_rows(values_only=True)) for ws in wb])
    assert "Curculioa" not in listed() and "not named" in listed()
    assert "Curculioa oldname" in listed(include_confidential=True)


def test_what_the_dialog_says():
    say = permit_report.confidential_text
    assert say(False, 0) == "Nothing confidential here."
    assert say(False, 2, people=1, taxa=2) == ("2 confidential records left out. 1 confidential person and "
                                               "2 confidential taxa not named. The file says so.")
    assert say(True, 0, taxa=1) == "1 confidential taxon will be named."
