"""The points of issue #201, each as it was reported."""
import pytest

from app.models import CollectingEvent, CollectionObject, ImportDataset, ImportDatasetRecord, Media, Person, Taxon
from app.models.base import _utcnow
from app.services import bulk_import, events, file_names, persons, specimens, taxa
from app.services.identifiers import reserve_sequential_codes
from app.services.vocabularies import preparation_vocab
from tests.test_bulk_import_occurrence import _mk, _repo

HEAD = "catalogNumber,scientificName,taxonRank,eventDate,country,decimalLatitude,decimalLongitude,individualCount\n"


def _rows(bad: dict[int, str], n: int = 12) -> str:
    return HEAD + "".join(bad.get(i) or f"JJPC-{i:05d},Curculio nucum,species,2024-05-20,Austria,47.5,15.1,{i}\n" for i in range(1, n + 1))


@pytest.mark.parametrize("at_once", [500, 5, 1])
def test_a_bad_row_takes_nothing_else_back(session, at_once):
    _repo(session, "JJPC", "Home", default=True)
    ds = _mk(session, content=_rows({8: "JJPC-00008,Curculio glandium,species,2024-05-20,Austria,47;5,15.1,1\n"}))
    left, rounds = bulk_import.progress(session, ds.id)["remaining"], 0
    while left:
        now = bulk_import.import_ready(session, ds.id, max_records=at_once)["remaining"]
        assert now < left
        left, rounds = now, rounds + 1
    counts = bulk_import.progress(session, ds.id)
    assert (counts["imported"], counts["errored"], counts["ready"]) == (11, 1, 0)
    assert session.query(CollectionObject).count() == 11
    assert session.query(Taxon).filter(Taxon.scientific_name.like("%glandium")).count() == 0       # nothing of the bad row stays
    bad = session.query(ImportDatasetRecord).filter_by(import_dataset_id=ds.id, status="errored").one()
    assert "decimal latitude must be a number" in bad.error_message
    assert bulk_import.retry_errored(session, ds.id)["ready"] == 1
    assert bulk_import.import_ready(session, ds.id)["errored"] == 1


def test_an_import_that_got_stuck_goes_on(session):
    """0.2.0 left rows behind the cursor that were ready."""
    _repo(session, "JJPC", "Home", default=True)
    ds = _mk(session, content=_rows({}))
    session.get(ImportDataset, ds.id).import_cursor = 10
    assert bulk_import.import_ready(session, ds.id)["imported"] == 12


@pytest.mark.parametrize("cell, said", [("3 males", "not a whole number"), ("0", "at least 1"), ("-2", "at least 1")])
def test_a_count_that_is_none_is_told(session, cell, said):
    _repo(session, "JJPC", "Home", default=True)
    ds = _mk(session, content=_rows({1: f"JJPC-00001,Curculio nucum,species,2024-05-20,Austria,47.5,15.1,{cell}\n"}, 1))
    assert said in session.query(ImportDatasetRecord).filter_by(import_dataset_id=ds.id, status="errored").one().error_message


def test_a_collection_object_is_at_least_one(session):
    repo = _repo(session, "JJPC", "Home", default=True)
    event = events.create_collecting_event(session)
    one = specimens.create_collection_object(session, collecting_event_id=event.id, repository_id=repo.id, catalog_number="JJPC-1")
    assert one.individual_count == 1
    for value, kept in ((3, 3), (None, 1), ("", 1)):
        assert specimens.update_collection_object(session, one.id, individual_count=value).individual_count == kept
    for value in (0, "0", -1, "F"):
        with pytest.raises(ValueError, match="individualCount"):
            specimens.update_collection_object(session, one.id, individual_count=value)


@pytest.mark.parametrize("hidden_is_kept", [True, False])
def test_merged_people_stay_confidential(session, hidden_is_kept):
    hidden = persons.create_person(session, full_name="Hidden One", confidential=True)
    known = persons.create_person(session, full_name="Known One", consent_approved=True)
    keep, absorb = (hidden, known) if hidden_is_kept else (known, hidden)
    note = persons.merge_preview(session, keep.id, absorb.id).note
    assert note == ("" if hidden_is_kept else "Hidden One is confidential, so Known One becomes confidential, too, "
                                              "and the consent to be named is taken back.")
    keep_id = keep.id
    persons.merge_persons(session, keep_id, absorb.id)
    kept = session.get(Person, keep_id)
    assert (kept.confidential, kept.consent_approved) == (1, 0)


def test_pictures_follow_the_name_of_the_photographer(session):
    who = persons.create_person(session, full_name="Old Name", confidential=True)
    other = persons.create_person(session, full_name="Other")
    now = _utcnow()
    picture = Media(sha256="201", relative_path="20/201.jpg", category="Image", creator="Old Name", created_at=now, updated_at=now)
    session.add(picture)
    session.flush()
    persons.update_person(session, who.id, full_name="New Name", confidential=True)
    session.refresh(picture)
    assert picture.creator == "New Name"
    persons.merge_persons(session, other.id, who.id)
    session.refresh(picture)
    assert picture.creator == "Other"


def test_new_numbers_go_on_after_those_in_the_collection(session):
    repo = _repo(session, "HUNT", "Home", default=True)
    event = events.create_collecting_event(session)
    for number in ("HUNT-00041", "HUNT-7b", "HUNT 99", "OTHER-00500"):
        specimens.create_collection_object(session, collecting_event_id=event.id, repository_id=repo.id, catalog_number=number)
    assert reserve_sequential_codes(session, "HUNT", 2)[1] == ["HUNT-00042", "HUNT-00043"]
    assert reserve_sequential_codes(session, "HUNT", 1)[1] == ["HUNT-00044"]
    # a date or a mistake does not move all others up, and no number is given twice
    for number in ("HUNT-20190512", "HUNT-99999999999999999999", "HUNT-1000000"):
        specimens.create_collection_object(session, collecting_event_id=event.id, repository_id=repo.id, catalog_number=number)
    assert reserve_sequential_codes(session, "HUNT", 1)[1] == ["HUNT-00045"]
    specimens.create_collection_object(session, collecting_event_id=event.id, repository_id=repo.id, catalog_number="HUNT-999999")
    assert reserve_sequential_codes(session, "HUNT", 2)[1] == ["HUNT-1000001", "HUNT-1000002"]


LONG = [f"LONG-{n}" for n in (1000001, 1000002, 1003999, 1004000)]


@pytest.mark.parametrize("numbers, labels, following", [
    ([], 0, "LONG-00001"),
    (LONG, 0, "LONG-1004001"),
    ([*LONG, "LONG-00007"], 0, "LONG-1004001"),
    ([*LONG, "LONG-20190512"], 0, "LONG-1004001"),                      # a date among long ones
    (["LONG-20190512"], 0, "LONG-00001"),                               # nothing but one date
    (["LONG-20190512", "LONG-00007"], 0, "LONG-00008"),
    ([f"LONG-{n:07d}" for n in (1, 2, 4000)], 0, "LONG-04001"),
    (LONG, 3, "LONG-1004001"),                                          # labels that were used count once
    (LONG, 5, "LONG-00006"),
    (LONG[::3], 0, "LONG-1004001"),                                     # only two, but nothing else
    ([*(f"LONG-{n:05d}" for n in range(1, 9)), "LONG-0005200"], 0, "LONG-05201")])      # the zeros say nothing
def test_long_numbers_can_be_the_rule(session, numbers, labels, following):
    repo = _repo(session, "LONG", "Home", default=True)
    event = events.create_collecting_event(session)
    for number in [*(reserve_sequential_codes(session, "LONG", labels)[1] if labels else []), *numbers]:
        specimens.create_collection_object(session, collecting_event_id=event.id, repository_id=repo.id, catalog_number=number)
    assert reserve_sequential_codes(session, "LONG", 1)[1] == [following]


def test_the_numbers_go_on_after_the_labels_given_out(session):
    repo = _repo(session, "LONG", "Home", default=True)
    event = events.create_collecting_event(session)
    for number in LONG:
        specimens.create_collection_object(session, collecting_event_id=event.id, repository_id=repo.id, catalog_number=number)
    assert reserve_sequential_codes(session, "LONG", 2)[1] == ["LONG-1004001", "LONG-1004002"]
    for n in range(1, 21):                  # old records come later
        specimens.create_collection_object(session, collecting_event_id=event.id, repository_id=repo.id, catalog_number=f"LONG-{n:05d}")
    assert reserve_sequential_codes(session, "LONG", 1)[1] == ["LONG-1004003"]


def test_the_default_preparation_stays_one_when_merged(session):
    keep, absorb = (preparation_vocab.get_or_create(session, n) for n in ("on a pin", "pinned, old"))
    preparation_vocab.set_default(session, absorb.id)
    keep_id = keep.id
    preparation_vocab.merge(session, keep_id, absorb.id)
    assert preparation_vocab.get_default(session).id == keep_id


@pytest.mark.parametrize("fields", [{"country_iso": "XX"}, {"decimal_latitude": "nan"}, {"decimal_latitude": "inf"},
                                    {"decimal_longitude": float("nan")}])
def test_what_cannot_be_stored_is_refused(session, fields):
    with pytest.raises(ValueError, match="countryCode|must be a number"):
        events.create_collecting_event(session, **fields)
    event = events.create_collecting_event(session)
    with pytest.raises(ValueError, match="countryCode|must be a number"):
        events.update_collecting_event(session, event.id, **fields)
    assert session.get(CollectingEvent, event.id).decimal_latitude is None


def test_a_taxon_is_not_placed_under_its_own(session):
    now = _utcnow()

    def taxon(name: str, rank: str, parent=None) -> Taxon:
        t = Taxon(name_element=name, scientific_name=name, taxon_rank=rank, nomenclatural_code="ICZN",
                  parent_name_usage_id=parent, created_at=now, updated_at=now)
        session.add(t)
        session.flush()
        return t
    family = taxon("Curculionidae", "family")
    genus = taxon("Curculio", "genus", family.id)
    for parent in (genus.id, family.id):
        with pytest.raises(ValueError, match="cannot be placed under itself"):
            taxa.reparent(session, taxon_id=family.id, new_parent_id=parent)
    assert family.parent_name_usage_id is None


@pytest.mark.parametrize("name, allowed", [("a.p:f", "a.p-f"), ("scan.pdf", "scan.pdf"), ("scan", "scan"), ("a.?", "a.-")])
def test_an_ending_is_allowed_too(name, allowed):
    assert file_names.file_name(name) == allowed
