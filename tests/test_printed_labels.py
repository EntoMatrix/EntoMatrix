"""What was printed with which text, and what the record says today (migration 0085)."""
import pytest

import app.services.print_queue as pq
import app.services.printed_labels as pl
from app.models import LabelBatch, LabelCode, PrintedLabel, PrintQueue, TaxonDetermination
from app.services.specimens import save_specimen_entry
from tests.helpers import ensure_repo
from tests.test_services import _event, _taxon

NOW = "2026-01-01T00:00:00"


@pytest.fixture
def co(session):
    """A specimen with an identification, an event and a bound code."""
    t, ev = _taxon(session), _event(session)
    co = save_specimen_entry(
        session, taxon_id=t.id, event_id=ev.id, event_fields={},
        specimen_fields={"catalog_number": "P-00001", "repository_id": ensure_repo(session, "TEST")},
        determination_fields={})
    batch = LabelBatch(created_at=NOW, updated_at=NOW)
    session.add(batch)
    session.flush()
    session.add(LabelCode(code="P-00001", batch_id=batch.id, status="assigned",
                          collection_object_id=co.id, created_at=NOW, updated_at=NOW))
    session.flush()
    return co


def _print(session, at="2026-10-23 12:00", log=None):
    with (log or pq.UndoLog()).step(session, "printed"):
        ids = pq.queue_ids(session)
        pl.record(session, ids, at, "labels.pdf")
        pq.remove_items(session, ids)


def _states(session, co) -> dict:
    session.expire_all()
    return {x.kind: x for x in pl.specimen_labels(session, co.id)}


def test_from_unknown_to_queue_to_printed(session, co):
    assert {k: x.state for k, x in _states(session, co).items()} == dict.fromkeys(
        ("data", "determination", "identifier"), pl.UNKNOWN)
    pq.reprint_specimen(session, co.id)
    assert {x.state for x in _states(session, co).values()} == {pl.QUEUED}
    _print(session)
    states = _states(session, co)
    assert {(x.state, x.printed_at, x.pdf_name) for x in states.values()} \
        == {(pl.PRINTED, "2026-10-23 12:00", "labels.pdf")}
    assert states["identifier"].html == "P-00001"


def test_removed_from_the_queue_is_not_printed(session, co):
    pq.reprint_specimen(session, co.id)
    pq.clear_queue(session)
    assert {x.state for x in _states(session, co).values()} == {pl.UNKNOWN}


def test_undo_takes_the_note_back(session, co):
    log = pq.UndoLog()
    pq.reprint_specimen(session, co.id)
    _print(session, log=log)
    log.undo(session)
    assert session.query(PrintedLabel).count() == 0
    assert {x.state for x in _states(session, co).values()} == {pl.QUEUED}


def test_what_came_after_the_sheet_was_made_stays_queued(session, co):
    pl.print_label(session, co.id, "data")
    ids = pq.queue_ids(session)
    pl.print_label(session, co.id, "determination")
    pl.record(session, ids, "2026-10-23 12:00")
    pq.remove_items(session, ids)
    states = _states(session, co)
    assert (states["data"].state, states["determination"].state) == (pl.PRINTED, pl.QUEUED)


def test_again_exactly_as_printed_with_the_edit_by_hand(session, co):
    pl.print_label(session, co.id, "data")
    pq.set_override_for_identical(session, session.query(PrintQueue).one().id, "<div>R &amp; D <em>x</em></div>")
    _print(session)
    x = _states(session, co)["data"]
    assert (x.state, x.edited, x.html) == (pl.PRINTED, True, "<div>R &amp; D <em>x</em></div>")
    assert pl.print_label(session, co.id, "data")
    assert _states(session, co)["data"].html == x.html
    assert not pl.print_label(session, co.id, "data")           # no second one
    assert session.query(PrintQueue).count() == 1
    assert pl.unqueue_label(session, co.id, "data") == 1
    assert _states(session, co)["data"].state == pl.PRINTED


def test_an_earlier_print_is_printed_again_as_it_was(session, co):
    """Edited by hand the first time, not the second: the event's row of the first prints the edit."""
    pl.print_label(session, co.id, "data")
    pq.set_override_for_identical(session, session.query(PrintQueue).one().id, "<div>By hand</div>")
    _print(session)
    pl.print_label(session, co.id, "data", None)
    _print(session, "2026-11-01 09:00")
    rows = {x.edited: x for x in pl.event_labels(session, co.collecting_event_id)}
    for edited, text in ((True, "<div>By hand</div>"), (False, None)):
        pl.print_label(session, co.id, "data", rows[edited].override)
        assert session.query(PrintQueue).one().text_override == text
        pl.unqueue_label(session, co.id, "data")


def test_a_new_identification_makes_the_label_outdated(session, co):
    pq.reprint_specimen(session, co.id)
    _print(session)
    new = _taxon(session, "Otiorhynchus", "sulcatus")
    old = session.query(TaxonDetermination).filter_by(collection_object_id=co.id).one()
    old.is_current = 0
    session.flush()
    session.add(TaxonDetermination(collection_object_id=co.id, taxon_id=new.id, is_current=1,
                                   identification_qualifier="cf.", created_at=NOW, updated_at=NOW))
    session.flush()
    x = _states(session, co)["determination"]
    assert (x.state, x.note) == (pl.CHANGED, "Now cf. Otiorhynchus sulcatus")
    assert _states(session, co)["data"].state == pl.PRINTED
    pl.print_label(session, co.id, "determination")
    assert "sulcatus" in _states(session, co)["determination"].html
    _print(session, "2026-11-01 09:00")
    assert _states(session, co)["determination"].state == pl.PRINTED


def test_only_what_the_label_shows_makes_it_outdated(session, co):
    pq.reprint_specimen(session, co.id)
    _print(session)
    co.collecting_event.event_remarks = "Not on the label"
    session.flush()
    assert _states(session, co)["data"].state == pl.PRINTED
    # The app writes the same record differently after an update: still the same label.
    session.query(PrintedLabel).filter_by(label_type="data").one().auto_text = "In another layout"
    session.flush()
    assert _states(session, co)["data"].state == pl.PRINTED
    co.collecting_event.event_date = "2020-02-02"
    session.flush()
    assert (_states(session, co)["data"].state, _states(session, co)["data"].note) \
        == (pl.CHANGED, "Changed since: date")


def test_labels_of_an_event(session, co):
    ev = co.collecting_event
    pl.print_label(session, co.id, "data")
    pq.enqueue_event_data(session, collecting_event_id=ev.id, count=10)
    _print(session)
    pq.enqueue_event_data(session, collecting_event_id=ev.id, count=3, text_override="<div>Short</div>")
    got = [(x.state, x.count, x.with_specimens, x.edited) for x in pl.event_labels(session, ev.id)]
    assert got[0] == (pl.QUEUED, 3, False, True)
    assert sorted(got[1:]) == [(pl.PRINTED, 1, True, False), (pl.PRINTED, 10, False, False)]


def test_a_loose_identification_label_is_not_noted(session, co):
    pq.enqueue_plain_determinations(session, taxon_id=_taxon(session, "Otiorhynchus", "sulcatus").id, count=2)
    _print(session)
    assert session.query(PrintedLabel).count() == 0 and session.query(PrintQueue).count() == 0


def test_a_code_printed_before_it_was_bound(session, co):
    code = session.query(LabelCode).one()
    code.collection_object_id = None
    session.flush()
    pq.enqueue_identifier(session, code.id)
    _print(session)
    code.collection_object_id = co.id
    session.flush()
    assert _states(session, co)["identifier"].state == pl.PRINTED


def test_only_the_last_print_counts(session, co):
    ev, first = co.collecting_event, co.collecting_event.event_date
    for at, day in (("2026-10-23 12:00", first), ("2026-10-24 12:00", "2020-02-02")):
        ev.event_date = day
        session.flush()
        pl.print_label(session, co.id, "data")
        _print(session, at)
        assert _states(session, co)["data"].state == pl.PRINTED
    ev.event_date = first                       # back to what the first label says
    session.flush()
    assert (_states(session, co)["data"].state, _states(session, co)["data"].printed_at) \
        == (pl.CHANGED, "2026-10-24 12:00")


def test_the_event_prints_an_unedited_label_again_as_unedited(session, co):
    pl.print_label(session, co.id, "data")
    pq.enqueue_event_data(session, collecting_event_id=co.collecting_event_id, count=2)
    _print(session)
    session.query(PrintedLabel).update({"html": "<div>As it looked before an update of the app</div>"})
    found = pl.event_labels(session, co.collecting_event_id)
    assert {(x.with_specimens, x.override, x.co_ids) for x in found} == {(True, None, (co.id,)), (False, None, ())}


def test_no_two_identifications_share_a_place_on_the_sheet(session, co):
    """The number of a queue row may be that of another row's identification."""
    old = session.query(TaxonDetermination).filter_by(collection_object_id=co.id).one()
    new = TaxonDetermination(collection_object_id=co.id, taxon_id=old.taxon_id, is_current=0,
                             created_at=NOW, updated_at=NOW)
    session.add(new)
    session.flush()
    pq.reprint_specimen(session, co.id)
    pl.unqueue_label(session, co.id, "determination")
    pl.print_label(session, co.id, "determination")
    row = max(session.query(PrintQueue).filter_by(label_type="determination"), key=lambda r: r.id)
    assert row.taxon_determination_id == old.id
    rows = [PrintQueue(id=i, collection_object_id=9, taxon_determination_id=d) for i, d in ((57, None), (3, 57))]
    taken = {("co", 9): "x"}
    assert len({pq._det_column_key(r, taken, lambda c: True) for r in rows}) == 2
