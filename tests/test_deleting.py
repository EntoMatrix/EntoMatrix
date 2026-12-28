"""Deleting collection objects and events, and that a catalog number is never used twice (migration 0091)."""
import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.models import (BiologicalRelationship, CollectingEvent, CollectionObject, FieldOccurrence, LabelCode, Repository, Taxon,
                        TaxonDetermination)
from app.services import biological, bulk_import, deleting, events, identifiers, loans, persons, specimens
from app.services.loans import LoanInput

NOW = "2026-01-01T00:00:00Z"


@pytest.fixture
def own(session):
    session.query(Repository).update({"is_default": 0})
    own, museum = (Repository(collection_full_name=name, collection_code=code, is_default=d, created_at=NOW, updated_at=NOW)
                   for name, code, d in (("Delete Own", "DEL", 1), ("Delete Museum", "DMU", 0)))
    session.add(own)
    session.flush()
    session.add(museum)
    session.flush()
    return own, museum


def _object(session, repo, number, event=None):
    event = event or events.create_collecting_event(session, event_date="2024-06-15", locality=f"Place of {number}")
    return specimens.create_collection_object(session, collecting_event_id=event.id, catalog_number=number, repository_id=repo.id)


def test_a_deleted_number_is_never_used_again(session, own):
    repo, museum = own
    co = _object(session, repo, "DEL-00007")
    co_id = co.id
    assert deleting.delete(session, deleting.OBJECT, co_id) == []
    assert session.get(CollectionObject, co_id) is None
    with pytest.raises(ValueError, match="DEL-00007 belonged to a collection object that was deleted"):
        _object(session, repo, "DEL-00007")
    assert identifiers.reserve_sequential_codes(session, "DEL", 1)[1] == ["DEL-00008"]       # it never was a label
    assert _object(session, museum, "DEL-00007")                                             # another museum may have it
    ev = events.create_collecting_event(session, event_date="2024")
    with pytest.raises(IntegrityError, match="UNIQUE constraint failed: catalog_number"), session.begin_nested():           # nor past the app
        session.execute(text('INSERT INTO collection_object (collecting_event_id, repository_id, "dwc:catalogNumber", '
                             f"created_at, updated_at) VALUES ({ev.id}, {repo.id}, 'DEL-00007', '{NOW}', '{NOW}')"))


def test_an_import_says_that_a_number_was_used(session, own):
    repo, _ = own
    deleting.delete(session, deleting.OBJECT, _object(session, repo, "DEL-00003").id)
    session.add(Taxon(scientific_name="Deletia", name_element="Deletia", taxon_rank="genus", nomenclatural_code="ICZN",
                      created_at=NOW, updated_at=NOW))
    session.flush()
    row = {"catalogNumber": "DEL-00003", "scientificName": "Deletia prima", "collectionCode": "DEL", "nomenclaturalCode": "ICZN"}
    staged = bulk_import.stage_occurrence_row(session, row, "ICZN")
    assert staged.status == "errored" and "was deleted. A number is never used twice" in staged.error_message


def test_everything_of_an_object_goes_and_its_event_only_if_asked(session, own):
    repo, _ = own
    taxon = Taxon(scientific_name="Quercus deleta", name_element="deleta", taxon_rank="species", nomenclatural_code="ICN",
                  created_at=NOW, updated_at=NOW)
    relation = BiologicalRelationship(name="deleted from", created_at=NOW, updated_at=NOW)
    session.add_all([taxon, relation])
    session.flush()
    co = _object(session, repo, "DEL-00004")
    ev_id = co.collecting_event_id
    session.add(TaxonDetermination(collection_object_id=co.id, taxon_id=taxon.id, is_current=1, created_at=NOW, updated_at=NOW))
    biological.save_association_as_field_occurrence(session, collection_object_id=co.id,
                                                    biological_relationship_id=relation.id, taxon_id=taxon.id)
    plan = deleting.plan(session, deleting.OBJECT, co.id)
    assert plan.goes == ("1 association with its host", "1 identification", "1 identification of the host") and not plan.refused
    assert plan.event_id == ev_id                                                # the host is its own
    with pytest.raises(ValueError, match="used by 1 collection object and 1 field occurrence"):
        deleting.delete(session, deleting.EVENT, ev_id)
    deleting.delete(session, deleting.OBJECT, co.id)
    assert session.query(FieldOccurrence).filter_by(collecting_event_id=ev_id).count() == 0
    assert ev_id in [i for i, _ in deleting.orphans(session).events]
    deleting.delete(session, deleting.EVENT, ev_id)
    assert session.get(CollectingEvent, ev_id) is None

    one, two = _object(session, repo, "DEL-00005"), None
    two = _object(session, repo, "DEL-00006", one.collecting_event)
    shared = one.collecting_event_id
    assert deleting.plan(session, deleting.OBJECT, one.id).event_id is None                      # the other one needs it
    deleting.delete(session, deleting.OBJECT, one.id, with_event=True)
    assert session.get(CollectingEvent, shared) is not None
    deleting.delete(session, deleting.OBJECT, two.id, with_event=True)
    assert session.get(CollectingEvent, shared) is None


def test_not_while_it_is_lent(session, own):
    repo, _ = own
    co = _object(session, repo, "DEL-00009")
    loan = loans.save_loan(session, None, LoanInput(
        loans.OUT, person_id=persons.get_or_create_person(session, full_name="Bea Deleter").id))
    loans.add_specimens(session, loan.id, [co.id])
    with pytest.raises(ValueError, match="not returned yet"):
        deleting.delete(session, deleting.OBJECT, co.id)
    loans.set_returned(session, loan.id, co.id, "2026-01-02")
    assert deleting.plan(session, deleting.OBJECT, co.id).goes == ("1 entry in a returned loan",)
    deleting.delete(session, deleting.OBJECT, co.id)


def test_a_label_of_a_deleted_object_stays_given_out(session, own):
    repo, _ = own
    _, (code,) = identifiers.reserve_sequential_codes(session, "DEL", 1)
    co = _object(session, repo, code)
    identifiers.assign_code(session, code, co.id)
    deleting.delete(session, deleting.OBJECT, co.id)
    assert session.query(LabelCode).filter_by(code=code).one().status == "assigned"
    assert code not in identifiers.reserved_codes(session)


def test_no_object_without_an_event(session, own):
    repo, _ = own
    with pytest.raises(IntegrityError, match="needs a collecting event"), session.begin_nested():
        session.execute(text('INSERT INTO collection_object (repository_id, "dwc:catalogNumber", created_at, updated_at) '
                             f"VALUES ({repo.id}, 'DEL-1', '{NOW}', '{NOW}')"))
    co = _object(session, repo, "DEL-00010")
    with pytest.raises(IntegrityError, match="needs a collecting event"), session.begin_nested():
        session.execute(text(f"UPDATE collection_object SET collecting_event_id = NULL WHERE id = {co.id}"))


def test_a_new_record_never_gets_the_id_of_a_deleted_one(session, own):
    repo, _ = own
    co = _object(session, repo, "DEL-00020")
    old = co.id, co.collecting_event_id
    deleting.delete(session, deleting.OBJECT, co.id, with_event=True)
    new = [_object(session, repo, f"DEL-0002{i}") for i in (1, 2)]
    assert old[0] < new[0].id < new[1].id and old[1] < new[0].collecting_event_id < new[1].collecting_event_id


def test_the_number_label_in_the_print_queue_goes_too(session, own):
    from app.models import PrintQueue
    repo, _ = own
    _, (code,) = identifiers.reserve_sequential_codes(session, "DEL", 1)
    co = _object(session, repo, code)
    identifiers.assign_code(session, code, co.id)
    label = session.query(LabelCode).filter_by(code=code).one()
    session.add(PrintQueue(label_type="identifier", label_code_id=label.id, created_at=NOW, updated_at=NOW))
    session.flush()
    assert deleting.plan(session, deleting.OBJECT, co.id).goes == ("1 label in the print queue",)
    deleting.delete(session, deleting.OBJECT, co.id)
    assert session.query(PrintQueue).filter_by(label_code_id=label.id).count() == 0


def test_what_hangs_on_the_association_the_host_and_the_event_is_named_and_goes(session, own):
    from app.models import ExternalIdentifier, Media, MediaAttachment
    repo, _ = own
    taxon = Taxon(scientific_name="Salix deleta", name_element="deleta", taxon_rank="species", nomenclatural_code="ICN",
                  created_at=NOW, updated_at=NOW)
    relation = BiologicalRelationship(name="deleted with", created_at=NOW, updated_at=NOW)
    session.add_all([taxon, relation])
    session.flush()
    co = _object(session, repo, "DEL-00030")
    ba = biological.save_association_as_field_occurrence(session, collection_object_id=co.id,
                                                         biological_relationship_id=relation.id, taxon_id=taxon.id)
    pictures = [Media(sha256=c * 64, relative_path=f"{c}/{c}.jpg", original_filename=f"{c}.jpg", byte_size=1, category="Image",
                      created_at=NOW, updated_at=NOW) for c in "ab"]
    session.add_all(pictures)
    session.flush()
    session.add_all([MediaAttachment(media_id=pictures[0].id, biological_association_id=ba.id, created_at=NOW, updated_at=NOW),
                     MediaAttachment(media_id=pictures[1].id, collecting_event_id=co.collecting_event_id, created_at=NOW, updated_at=NOW),
                     ExternalIdentifier(field_occurrence_id=ba.object_field_occurrence_id, value="https://example.org/1",
                                        created_at=NOW, updated_at=NOW)])
    session.flush()
    plan = deleting.plan(session, deleting.OBJECT, co.id)
    assert plan.goes == ("1 association with its host", "1 picture or file", "1 identification of the host", "1 link of the host")
    assert plan.event_goes == ("1 picture or file",)
    assert sorted(deleting.delete(session, deleting.OBJECT, co.id, with_event=True)) == ["a/a.jpg", "b/b.jpg"]


def test_a_file_that_is_open_elsewhere_stays_and_is_named(monkeypatch, session):
    from contextlib import nullcontext
    from app.services import media

    def locked(path):
        raise PermissionError(path)
    monkeypatch.setattr(media, "delete_stored_file", locked)
    assert media.delete_unused_files(lambda: nullcontext(session), ["no/such.jpg", None]) == ["no/such.jpg"]


def test_a_file_that_is_open_for_a_moment_is_deleted(monkeypatch, tmp_path):
    from pathlib import Path
    from app.services import media
    (file := tmp_path / "aa" / "x.jpg").parent.mkdir()
    file.write_bytes(b"x")
    real, tries = Path.unlink, []

    def unlink(self, **kw):
        tries.append(self)
        if len(tries) < 3:
            raise PermissionError(self)             # Windows, while a program reads it
        real(self, **kw)
    monkeypatch.setattr(media, "abs_path", lambda _: file)
    monkeypatch.setattr(Path, "unlink", unlink)
    media.delete_stored_file("aa/x.jpg")
    assert len(tries) == 3 and not file.exists()
