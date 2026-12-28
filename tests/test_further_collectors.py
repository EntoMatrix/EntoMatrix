"""Several people in recordedBy (migration 0077): every reader sees the second collector."""
import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.models import CollectingEvent, CollectionObject, Person, Repository
from app.services import dwc_export, events, explore, persons
from app.services.label_text import abbreviate_people, format_locality_label, people_text


def _event(s, people, **fields):
    return events.create_collecting_event(s, **persons.recorded_by_ids(s, people), **fields)


def _specimen(s, ev, number):
    now = "2026-01-01T00:00:00"
    repo = s.query(Repository).filter_by(collection_full_name="Further test").first()
    if repo is None:
        repo = Repository(collection_full_name="Further test", collection_code="FTC",
                          created_at=now, updated_at=now)
        s.add(repo)
        s.flush()
    co = CollectionObject(catalog_number=number, repository_id=repo.id, individual_count=1,
                          basis_of_record="PreservedSpecimen", collecting_event_id=ev.id,
                          created_at=now, updated_at=now)
    s.add(co)
    s.flush()
    return co


def test_order_is_kept_and_shown(session):
    ev = _event(session, "Zoe Last | Adam First|Zoe Last ", locality="X")
    session.expire_all()
    assert ev.recorded_by == "Zoe Last | Adam First"
    assert people_text(ev.recorded_by) == "Zoe Last & Adam First"
    assert people_text("A | B | C") == "A, B & C"
    assert abbreviate_people(ev.recorded_by) == "Z. Last & A. First"
    assert "leg. Z. Last & A. First" in format_locality_label(ev, html=False)


def test_a_known_person_with_a_bar_in_the_name_is_not_split(session):
    persons.create_person(session, full_name="Old | Entry", confidential=True)
    assert [p.full_name for p in persons.resolve_people(session, "Old | Entry")] == ["Old | Entry"]


def test_exact_event_match_needs_the_same_people(session):
    one = _event(session, "A Person", locality="Same")
    two = _event(session, "A Person | B Person", locality="Same")

    def found(people):
        return events.get_or_create_exact_event(
            session, locality="Same", **persons.recorded_by_ids(session, people))

    assert found("A Person") == (one, False)
    assert found("A Person | B Person") == (two, False)
    assert found("B Person | A Person")[1] is True
    assert found("A Person | C Person")[1] is True


def test_update_replaces_and_can_promote_the_second(session):
    ev = _event(session, "A Person | B Person")
    events.update_collecting_event(session, ev.id, **persons.recorded_by_ids(session, "B Person"))
    assert ev.recorded_by == "B Person"
    events.update_collecting_event(
        session, ev.id, **persons.recorded_by_ids(session, "C Person | B Person | A Person"))
    session.expire_all()
    assert ev.recorded_by == "C Person | B Person | A Person"
    events.update_collecting_event(session, ev.id, locality="only this")
    assert ev.recorded_by == "C Person | B Person | A Person"


def test_detached_copy_keeps_all_collectors(session):
    ev = _event(session, "A Person | B Person")
    co = _specimen(session, ev, "FTC-1")
    new = session.get(CollectingEvent, events.copy_and_relink_event(session, "collection_object", co.id))
    assert new.id != ev.id and new.recorded_by == ev.recorded_by == "A Person | B Person"


@pytest.mark.parametrize("people", ["Conf Person | Fine Person", "Fine Person | Conf Person"])
def test_one_confidential_collector_withholds_the_record(session, people):
    persons.create_person(session, full_name="Conf Person", confidential=True)
    persons.create_person(session, full_name="Fine Person", consent_approved=True)
    d = dwc_export.export_decision(_specimen(session, _event(session, people), "FTC-2"))
    assert d.recorded_by_state == "confidential" and d.withheld_for_privacy


def test_one_unasked_collector_blanks_the_whole_field(session, monkeypatch):
    import app.config as config
    monkeypatch.setattr(config, "_instance", config.AppConfig(tw_export_nonconsent="name_removed"))
    persons.create_person(session, full_name="Fine Person", consent_approved=True)
    d = dwc_export.export_decision(
        _specimen(session, _event(session, "Fine Person | New Person"), "FTC-3"))
    assert d.recorded_by_state == "redacted"


def test_search_finds_the_second_collector(session):
    ev = _event(session, "A Person | Findme Second")
    co = _specimen(session, ev, "FTC-4")
    other = _specimen(session, _event(session, "A Person"), "FTC-5")
    assert [o.id for o in events.search_collecting_events(session, "findme")] == [ev.id]
    facet = [{"kind": "collector", "key": "Findme Second"}]
    assert {r.co_id for r in explore.query_specimens(session, facet)} == {co.id}
    rows = explore.query_specimens(session, [{"op": "not", "facets": facet}])
    assert other.id in {r.co_id for r in rows} and co.id not in {r.co_id for r in rows}


@pytest.mark.parametrize("people, merged", [
    ("Keep Me | Absorb Me", "Keep Me"), ("Absorb Me | Keep Me", "Keep Me"),
    ("X One | Keep Me | Absorb Me", "X One | Keep Me"), ("X One | Absorb Me", "X One | Keep Me")])
def test_merging_two_collectors_of_one_event(session, people, merged):
    ev = _event(session, people)
    keep = persons.get_or_create_person(session, full_name="Keep Me")
    absorb = persons.get_or_create_person(session, full_name="Absorb Me")
    persons.merge_persons(session, keep.id, absorb.id)
    assert ev.recorded_by == merged


def test_a_second_collector_cannot_be_deleted(session):
    _event(session, "A Person | B Person")
    b = session.query(Person).filter_by(full_name="B Person").one()
    with pytest.raises(ValueError, match="recorded-by"):
        persons.delete_person(session, b.id)


def test_db_refuses_a_further_collector_without_or_equal_to_the_first(session):
    a = persons.get_or_create_person(session, full_name="A Person")
    none, one = _event(session, None), _event(session, "A Person")
    both = _event(session, "A Person | B Person")
    ins = ("INSERT INTO collecting_event_collector (collecting_event_id, person_id, position, "
           "created_at, updated_at) VALUES ({}, {}, 2, 'x', 'x')")
    for sql in (ins.format(none.id, a.id), ins.format(one.id, a.id),
                f"UPDATE collecting_event SET recorded_by_id = NULL WHERE id = {both.id}"):
        with pytest.raises(IntegrityError), session.begin_nested():
            session.execute(text(sql))


def test_a_name_with_a_bar_stays_whole_beside_others(session):
    old = persons.create_person(session, full_name="Old | Entry", confidential=True)
    ids = persons.recorded_by_ids(session, "C Person | Old | Entry")
    assert ids["further_recorded_by_ids"] == [old.id]
    assert session.query(Person).filter(Person.full_name.in_(["Old", "Entry"])).count() == 0


def test_merging_leaves_no_gap_between_the_collectors(session):
    ev = _event(session, "Keep | Absorb | Zoe", locality="Gap")
    ids = {p.full_name: p.id for p in session.query(Person)}
    persons.merge_persons(session, ids["Keep"], ids["Absorb"])
    assert events.get_or_create_exact_event(
        session, locality="Gap", **persons.recorded_by_ids(session, "Keep | Zoe")) == (ev, False)


def test_names_with_an_empty_part_are_known_too(session):
    for name in ("Smith |", "A || B"):
        old = persons.create_person(session, full_name=name, confidential=True)
        assert persons.resolve_people(session, name) == [old]
    assert persons.split_people(session, " | X | ") == ["X"]


@pytest.mark.parametrize("order", [("A | B", "A || B"), ("A || B", "A | B")])
def test_the_exact_name_wins_over_one_with_an_empty_part(session, order):
    for name in order:
        persons.create_person(session, full_name=name)
    assert persons.split_people(session, "C | A | B") == ["C", "A | B"]
