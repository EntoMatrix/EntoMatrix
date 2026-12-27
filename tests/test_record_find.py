"""The search behind "add" in permits, projects and loans; field occurrences in a permit."""
from io import BytesIO

import pytest
from openpyxl import load_workbook

from app.models import CollectionObject, PermitFieldOccurrence, Repository, Taxon, TaxonDetermination
from app.services import biological, events, identifiers, field_occurrence, permit_report, permits, persons, record_find
from app.services.permits import MANUAL, PermitInput

NOW = "2026-01-01T00:00:00"


@pytest.fixture
def world(session):
    def taxon(name, code="ICZN", author=None):
        t = Taxon(scientific_name=name, name_element=name.split()[-1], taxon_rank="species", nomenclatural_code=code,
                  scientific_name_authorship=author, created_at=NOW, updated_at=NOW)
        session.add(t)
        session.flush()
        return t
    weevil, oak = taxon("Otiora armadillo", author="(Rossi, 1792)"), taxon("Quercusa robur", "ICN")
    for r in session.query(Repository):
        r.is_default = 0
    session.flush()
    own = Repository(collection_full_name="Own", collection_code="OWN", is_default=1, created_at=NOW, updated_at=NOW)
    other = Repository(collection_full_name="Other", created_at=NOW, updated_at=NOW)
    session.add_all([own, other])
    session.flush()
    ids = {}
    for number, repo, locality, person, day in (("RF-1", own, "Österberg", "Ada Finder", "2024-05-01"),
                                                ("RF-12", own, "Mill pond", "Bob Finder | Ada Finder", "2023-05-01"),
                                                ("RF-1", other, "Mill pond", "Cid Other", "2022-05-01")):
        ev = events.create_collecting_event(session, locality=locality, event_date=day,
                                            **persons.recorded_by_ids(session, person))
        co = CollectionObject(catalog_number=number, repository_id=repo.id, individual_count=1,
                              basis_of_record="PreservedSpecimen", collecting_event_id=ev.id, created_at=NOW, updated_at=NOW)
        session.add(co)
        session.flush()
        session.add(TaxonDetermination(collection_object_id=co.id, taxon_id=weevil.id, is_current=1,
                                       created_at=NOW, updated_at=NOW))
        ids[number, repo.collection_full_name] = co.id
    rel = biological.create_biological_relationship(session, name="sits on") \
        if hasattr(biological, "create_biological_relationship") else None
    session.flush()
    fo = field_occurrence.create_field_occurrence(session, collecting_event_id=ev.id, taxon_id=oak.id).id
    return ids, fo, other.id, rel


def _found(session, text, **kw):
    return [r.co_id or -r.fo_id for r in record_find.find(session, text, **kw)]


def test_every_word_is_found_somewhere(session, world):
    ids, fo, other, _ = world
    one, twelve, foreign = ids["RF-1", "Own"], ids["RF-12", "Own"], ids["RF-1", "Other"]
    own = session.get(CollectionObject, one).repository_id
    assert set(_found(session, "RF-1")[:2]) == {one, foreign} and _found(session, "RF-1")[2] == twelve
    assert _found(session, "own-rf-1")[0] in (one, twelve)              # as it is shown
    assert _found(session, "armadillo österberg") == [one]
    assert _found(session, "Österberg, 2024; ") == [one]
    assert _found(session, "ada 2023") == [twelve]                      # the second collector
    assert set(_found(session, "rossi mill")) == {twelve, foreign}
    assert _found(session, "mill", repository_id=other) == [foreign]
    assert "own-RF-1" not in record_find.numbers(session)            # typed by hand: as it is written
    assert record_find.numbers(session)["OWN-RF-1"] == record_find.numbers(session, repository_id=own)["RF-1"] == [one]
    assert record_find.numbers(session)["RF-1"] == [one, foreign]      # in two collections: not guessed
    assert permits.find_catalog_numbers(session, "RF-12; ") == ([twelve], [])
    assert _found(session, "RF-1", first=twelve)[0] == twelve
    assert permits.find_catalog_numbers(session, "OWN-RF-1, RF-12, OWN-RF-12, RF-1") == (
        [one, twelve], ["RF-1 can mean 2 collection objects; add it in Records"])
    shown = [identifiers.format_catalog_display("OWN", n) for n in ("RF-12", "RF-1")]
    assert permits.find_catalog_numbers(session, ", ".join(shown)) == ([twelve, one], []), shown
    session.get(CollectionObject, twelve).catalog_number = "2024 12"
    session.get(CollectionObject, foreign).catalog_number = "12"        # not meant by any of these
    assert permits.find_catalog_numbers(session, "OWN-2024 12") == ([twelve], [])
    assert permits.find_catalog_numbers(session, "OWN 2024 12, OWN RF-1") == ([twelve, one], [])
    session.get(CollectionObject, foreign).catalog_number = "OWN RF-1"  # shown like the other is
    assert permits.find_catalog_numbers(session, "OWN RF-1")[0] == []
    session.get(CollectionObject, foreign).catalog_number = "RF-12,RF-1"
    assert permits.find_catalog_numbers(session, " RF-12,RF-1 ") == ([foreign], [])
    session.get(CollectionObject, twelve).catalog_number = "RF-12,RF-1"          # in two collections
    assert permits.find_catalog_numbers(session, "RF-12,RF-1")[0] == []
    session.get(CollectionObject, twelve).catalog_number = "RF-12"
    session.get(CollectionObject, foreign).catalog_number = "RF-12 OWN-RF-1"
    assert permits.find_catalog_numbers(session, "RF-12 | OWN-RF-1") == ([twelve, one], [])
    session.get(CollectionObject, foreign).catalog_number = "RF-12  7"
    assert permits.find_catalog_numbers(session, "RF-12  7, OWN-RF-1") == ([foreign, one], [])
    session.get(CollectionObject, foreign).catalog_number = "RF-1"
    assert permits.find_catalog_numbers(session, "OWN\u00a0RF-1, RF-12\u00a0") == ([one, twelve], [])
    session.get(CollectionObject, twelve).catalog_number = "RF-12"
    assert _found(session, " ".join(f"RF-{n}" for n in range(300))) == []
    assert _found(session, "%") == _found(session, "  ") == []          # no wildcards
    assert _found(session, "robur") == [] and _found(session, "robur mill", observations=True) == [-fo]


def test_field_occurrences_of_a_permit(session, world):
    ids, fo, _, _ = world
    pid = permits.save_permit(session, None, PermitInput(title="Project", kind="project", mode=MANUAL)).id
    assert permits.add_field_occurrences(session, pid, [fo, fo]) == 1 == 1 + permits.add_field_occurrences(session, pid, [fo])
    permits.decide(session, pid, [ids["RF-1", "Own"]], permits.ADDED)
    view = permits.views(session)[0]
    assert view.field_occurrences == [fo] and view.individuals(permits.ADDED) == 1      # counted apart

    def sheets(**kw):
        return load_workbook(BytesIO(permit_report.build(session, pid, **kw)))
    rows = list(sheets()["Field occurrences"].iter_rows(values_only=True))
    assert len(rows) == 2 and "Quercusa robur" in rows[1] and "dwc:catalogNumber" not in rows[0]
    from app.models import FieldOccurrence
    session.get(FieldOccurrence, fo).confidential = 1
    session.flush()
    book = sheets()
    assert "Field occurrences" not in book.sheetnames and permit_report.confidential_count(session, pid) == 1
    assert any("field occurrences left out: 1" in str(r[1]) for r in book["Overview"].iter_rows(values_only=True))
    assert "Field occurrences" in sheets(include_confidential=True).sheetnames
    session.delete(session.get(FieldOccurrence, fo))
    session.flush()
    assert session.query(PermitFieldOccurrence).count() == 0
