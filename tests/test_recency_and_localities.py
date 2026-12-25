"""Empty dropdowns open with the most recently used entry; "Reuse locality" offers places."""
import pytest
from sqlalchemy import text

from app.services import events as ev_svc
from app.services import persons
from app.services.vocabularies import habitat_vocab


def _event(session, at, **fields):
    ev = ev_svc.create_collecting_event(session, **fields)
    session.flush()
    session.execute(text("UPDATE collecting_event SET updated_at = :a WHERE id = :i"),
                    {"a": at, "i": ev.id})
    session.expire_all()
    return ev.id


def _person(session, name):
    return persons.get_or_create_person(session, full_name=name).id


def _names(all_names, mine):
    return [n for n in all_names if n in mine]


def test_person_order_is_latest_use_then_alphabetical(session):
    a, z, m = (_person(session, f"RL {n}") for n in ("Adam", "Zoe", "Mia"))
    _person(session, "RL Ben")
    _event(session, "2031-01-01", recorded_by_id=a)
    _event(session, "2031-03-01", recorded_by_id=z)
    _event(session, "2031-02-01", recorded_by_id=m)
    mine = {"RL Adam", "RL Zoe", "RL Mia", "RL Ben"}
    got = persons.recent_person_names(session, persons.USED_AS_RECORDED_BY)
    assert _names(got, mine) == ["RL Zoe", "RL Mia", "RL Adam", "RL Ben"]
    # A use as recordedBy says nothing about identifiedBy.
    got = persons.recent_person_names(session, persons.USED_AS_IDENTIFIED_BY)
    assert _names(got, mine) == ["RL Adam", "RL Ben", "RL Mia", "RL Zoe"]


def test_vocab_order_and_equal_timestamps(session):
    ids = {n: habitat_vocab.get_or_create(session, n).id for n in ("rl a", "rl b", "rl c")}
    _event(session, "2031-01-01", habitat_id=ids["rl b"])
    _event(session, "2031-01-01", habitat_id=ids["rl c"])     # same instant, later row
    got = [n for n, _ in habitat_vocab.recent_entries(session)]
    assert _names(got, ids) == ["rl c", "rl b", "rl a"]
    assert sorted(got) == sorted(n for n, _ in habitat_vocab.entries(session))


@pytest.mark.parametrize("refs", ["USED_AS_RECORDED_BY", "USED_AS_IDENTIFIED_BY",
                                  "USED_AS_RIGHTS_HOLDER", "USED_AS_CONTACT"])
def test_every_declared_use_is_a_real_person_fk(session, refs):
    assert set(getattr(persons, refs)) <= set(persons._fk_references_to_person(session))


PLACE = {"country": "Rlland", "locality": "Rl hill", "decimal_latitude": 1.5,
         "decimal_longitude": 2.5}


def _mine(session, needle="Rlland"):
    return [o for o in ev_svc.locality_options(session) if needle in o.summary]


def test_a_place_is_offered_once_from_its_latest_event(session):
    _event(session, "2031-01-01", **PLACE, event_date="2020-01-01")
    late = _event(session, "2031-02-01", **PLACE, event_date="2021-01-01")
    (opt,) = _mine(session)
    assert opt.event_id == late
    assert "2021" not in opt.summary


def test_places_that_read_the_same_are_told_apart(session):
    _event(session, "2031-01-01", **PLACE)
    _event(session, "2031-02-01", **{**PLACE, "decimal_latitude": 1.500001})
    texts = [o.summary for o in _mine(session)]
    assert len(set(texts)) == 2 and all("event #" in t for t in texts)


def test_place_snapshot_has_the_place_and_nothing_else(session):
    p = _person(session, "RL Adam")
    h = habitat_vocab.get_or_create(session, "rl a").id
    eid = _event(session, "2031-01-01", **PLACE, event_date="2020-01-01",
                 recorded_by_id=p, habitat_id=h, verbatim_label="x")
    snap = ev_svc.place_snapshot(session, eid)
    assert set(snap) == set(ev_svc.PLACE_FIELDS)
    assert snap["locality"] == "Rl hill" and snap["country"] == "Rlland"
    assert not {"event_date", "recorded_by", "habitat", "sampling_protocol",
                "verbatim_label"} & set(snap)
    assert ev_svc.place_snapshot(session, 10**9) is None


def test_confidential_place_is_known_from_any_of_its_events(session):
    old = _event(session, "2031-01-01", **PLACE, confidential=1)
    new = _event(session, "2031-02-01", **PLACE)
    other = _event(session, "2031-02-01", **{**PLACE, "locality": "Rl vale"})
    assert ev_svc.place_is_confidential(session, old)
    assert ev_svc.place_is_confidential(session, new)      # whichever of them is offered
    assert not ev_svc.place_is_confidential(session, other)
    with pytest.raises(ValueError):
        ev_svc.place_is_confidential(session, 10**9)


def test_event_without_a_place_offers_nothing(session):
    eid = _event(session, "2031-01-01", event_date="2020-01-01")
    assert eid not in {o.event_id for o in ev_svc.locality_options(session)}


def test_collection_picker_opens_empty_without_the_own_collection(session):
    from app.services import repositories as repo_svc
    from app.ui.repository_field import _RepositoryVocab
    for n in ("Rl B coll", "Rl A coll"):
        repo_svc.get_or_create_by_name(session, n)
    vocab = _RepositoryVocab(exclude_default=True)
    got = vocab.recent_entries(session)
    assert sorted(got, key=str) == sorted(vocab.entries(session), key=str)
    assert _names([n for n, _ in got], {"Rl A coll", "Rl B coll"}) == ["Rl A coll", "Rl B coll"]


def test_last_used_stays_fast_without_an_index():
    import time
    from sqlalchemy import create_engine
    from app.services.recency import last_used
    with create_engine("sqlite://").connect() as c:
        c.execute(text("CREATE TABLE t (id INTEGER PRIMARY KEY, p INTEGER, updated_at TEXT)"))
        c.execute(text("INSERT INTO t (p, updated_at) VALUES (:p, :a)"),
                  [{"p": i % 20, "a": f"{i:06d}"} for i in range(20000)])
        start = time.perf_counter()
        got = last_used(c, (("t", "p"),))
        assert time.perf_counter() - start < 1        # a per-row lookup took 13 s
    assert got[19] == ("019999", 20000) and len(got) == 20
