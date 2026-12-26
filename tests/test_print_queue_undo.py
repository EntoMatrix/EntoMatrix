"""Undo on the print queue (#146)."""
import pytest

import app.services.print_queue as pq
from app.models import PrintQueue
from tests.helpers import ensure_repo
from tests.test_print_queue import _enqueue_identifier_batch
from tests.test_services import _event, _taxon
from app.services.specimens import save_specimen_entry


@pytest.fixture
def queued(session):
    """Two specimens, a data and a determination label each."""
    out = []
    t, ce = _taxon(session), _event(session)
    for i in (1, 2):
        co = save_specimen_entry(
            session, taxon_id=t.id, event_id=ce.id, event_fields={},
            specimen_fields={"catalog_number": f"U-{i}", "repository_id": ensure_repo(session, "TEST")},
            determination_fields={})
        gid = pq.next_print_group_id(session)
        pq.enqueue_data(session, co.id, print_group_id=gid, source="A")
        pq.enqueue_determination(session, co.id, print_group_id=gid, source="A")
        out.append(co.id)
    session.flush()
    return out


def _state(session):
    session.expire_all()
    return sorted((r.id, r.label_type, r.collection_object_id, r.print_group_id, r.text_override)
                  for r in session.query(PrintQueue))


def test_step_by_step_back_to_the_start(session, queued):
    log, start = pq.UndoLog(), _state(session)
    assert log.last is None
    row = session.query(PrintQueue).filter_by(label_type="data").first()
    with log.step(session, "edited"):
        pq.edit_label(session, row.id, "Changed")
    edited = _state(session)
    with log.step(session, "removed"):
        pq.remove_specimen(session, queued[0])
    removed = _state(session)
    with log.step(session, "printed"):
        pq.clear_queue(session)
    assert log.last == "2 labels printed"
    assert log.undo(session) == ("2 labels printed", 0) and _state(session) == removed
    assert log.undo(session) == ("2 labels removed", 0) and _state(session) == edited
    log.undo(session)
    assert (_state(session), log.last) == (start, None)


def test_nothing_changed_is_no_step(session, queued):
    log = pq.UndoLog()
    with log.step(session, "edited"):
        pass
    assert log.last is None


def test_what_was_queued_meanwhile_stays_and_keeps_its_own_group(session, queued):
    log = pq.UndoLog()
    with log.step(session, "removed"):
        pq.clear_queue(session)
    _enqueue_identifier_batch(session, 1, group_id=pq.next_print_group_id(session), source="B")
    new = session.query(PrintQueue).one()
    new_id = new.id
    log.undo(session)
    assert session.query(PrintQueue).count() == 5
    session.expire_all()
    assert session.get(PrintQueue, new_id).label_type == "identifier"
    assert sorted(g.source for g in pq.queued_groups(session)) == ["A", "A", "B"]


def test_a_label_goes_back_into_its_own_group(session, queued):
    log, start = pq.UndoLog(), _state(session)
    with log.step(session, "removed"):
        pq.remove_item(session, session.query(PrintQueue).first().id)
    log.undo(session)
    assert _state(session) == start


def test_an_edit_finds_its_label_under_a_new_id(session, queued):
    """Edited, removed, and its id taken by another label before it comes back."""
    log = pq.UndoLog()
    last = session.query(PrintQueue).order_by(PrintQueue.id.desc()).first()
    with log.step(session, "edited"):
        pq.set_override_for_identical(session, last.id, "Changed")
    with log.step(session, "removed"):
        pq.clear_queue(session)
    _enqueue_identifier_batch(session, 6, group_id=1, source="B")
    log.undo(session)
    assert session.query(PrintQueue).filter(PrintQueue.text_override.isnot(None)).count() == 2
    log.undo(session)
    assert session.query(PrintQueue).filter(PrintQueue.text_override.isnot(None)).count() == 0
    assert session.query(PrintQueue).count() == 10


def test_labels_of_a_deleted_specimen_are_counted_not_forced(session, queued):
    from sqlalchemy import text
    log = pq.UndoLog()
    with log.step(session, "removed"):
        pq.clear_queue(session)
    session.execute(text("DELETE FROM taxon_determination WHERE collection_object_id = :i"), {"i": queued[0]})
    session.execute(text("DELETE FROM collection_object WHERE id = :i"), {"i": queued[0]})
    session.expire_all()
    assert log.undo(session) == ("4 labels removed", 2)
    assert session.query(PrintQueue).count() == 2


def test_a_code_queued_again_is_not_doubled(session):
    _enqueue_identifier_batch(session, 1, group_id=1, source="B")
    code = session.query(PrintQueue).one().label_code_id
    log = pq.UndoLog()
    with log.step(session, "removed"):
        pq.clear_queue(session)
    pq.enqueue_identifier(session, code, print_group_id=1, source="B")
    session.flush()
    log.undo(session)
    assert session.query(PrintQueue).count() == 1


def test_a_removal_the_database_took_back_is_not_doubled(session, queued):
    log, start = pq.UndoLog(), _state(session)
    nested = session.begin_nested()
    with log.step(session, "removed"):
        pq.clear_queue(session)
    nested.rollback()
    log.undo(session)
    assert _state(session) == start
