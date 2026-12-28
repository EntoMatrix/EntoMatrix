"""Field occurrences: the record, its identifications, its event, and Explore with them (#193)."""
import sqlite3

import pytest
from alembic.command import upgrade
from alembic.config import Config

import app.services.biological as bio_svc
import app.services.events as ev_svc
import app.services.explore as ex
import app.services.external_ids as ext_svc
import app.services.field_occurrence as fo_svc
import app.services.specimens as sp_svc
from app.models import (BiologicalRelationship, ExternalIdentifier, FieldOccurrence, TaxonDetermination)
from tests.test_explore import _fixture, _specimen, _taxon

NOW = "2026-01-01T00:00:00"


@pytest.fixture
def world(session):
    """Three specimens (A1, A2 in Germany, A3 in Austria), one sighting, one host plant of A1."""
    f = _fixture(session)
    plants = _taxon(session, "Asteraceae", "family")
    f["plant"] = _taxon(session, "Petasites hybridus", "species", parent=plants)
    f["seen"] = fo_svc.create_field_occurrence(
        session, collecting_event_id=f["de"].id, taxon_id=f["sp2"].id, sex="male",
        individual_count=3, life_stage="adult")
    rel = BiologicalRelationship(name="feeds on", created_at=NOW, updated_at=NOW)
    session.add(rel)
    session.flush()
    f["co"] = sp_svc.recent_specimens(session)[-1].collection_object_id
    f["ba"] = bio_svc.save_association_as_field_occurrence(
        session, collection_object_id=f["co"], biological_relationship_id=rel.id, taxon_id=f["plant"].id)
    session.expire_all()
    return f


def test_observation_with_its_identification(session, world):
    fo, det = world["seen"], fo_svc.current_determination(session, world["seen"])
    assert (fo.individual_count, fo.life_stage, fo.basis_of_record) == (3, "adult", "HumanObservation")
    assert (det.sex, det.verbatim_identification) == ("male", "Otiorhynchus iratus")
    with pytest.raises(ValueError, match="catalog_number"):
        fo_svc.update_field_occurrence(session, fo.id, catalog_number="A9")
    with pytest.raises(ValueError, match="basis_of_record"):
        fo_svc.update_field_occurrence(session, fo.id, basis_of_record="MachineObservation")


def test_identifications_of_an_observation_like_a_specimens(session, world):
    fo = world["seen"]
    new = sp_svc.create_determination(session, field_occurrence_id=fo.id, taxon_id=world["sp1"].id, is_current=0)
    sp_svc.set_determination_as_current(session, None, new.id, fo_id=fo.id)
    session.expire_all()
    assert [d.is_current for d in sorted(sp_svc.get_determination_history(session, fo_id=fo.id),
                                         key=lambda d: d.id)] == [0, 1]
    assert session.query(TaxonDetermination).filter_by(collection_object_id=world["co"], is_current=1).count() == 1
    with pytest.raises(ValueError, match="exactly one"):
        sp_svc.get_determination_history(session)


def test_delete_a_sighting_but_not_a_host(session, world):
    fo = world["seen"]
    ext_svc.add_identifier(session, target_kind="field_occurrence", target_id=fo.id, value="https://x.org/1")
    assert fo_svc.delete_field_occurrence(session, fo.id) == []
    assert session.get(FieldOccurrence, fo.id) is None and session.query(ExternalIdentifier).count() == 0
    assert ev_svc.get_event(session, world["de"].id) is not None
    with pytest.raises(ValueError, match="host of a collection object"):
        fo_svc.delete_field_occurrence(session, world["ba"].object_field_occurrence_id)


def test_the_host_goes_with_its_association(session, world):
    fo_id = world["ba"].object_field_occurrence_id
    bio_svc.remove_biological_association(session, world["ba"].id)
    assert session.get(FieldOccurrence, fo_id) is None


def test_who_shares_an_event(session, world):
    ev = world["de"]
    assert (ev_svc.count_co_at_event(session, ev.id), ev_svc.count_sightings_at_event(session, ev.id)) == (2, 1)
    assert ev_svc.users_text(2, 1) == "2 collection objects and 1 field occurrence"
    assert ev_svc.users_text(0, 0) == "0 collection objects"


def test_a_detached_event_takes_the_host_along(session, world):
    new = ev_svc.copy_and_relink_event(session, "collection_object", world["co"])
    assert world["ba"].object_field_occurrence.collecting_event_id == new
    assert world["seen"].collecting_event_id == world["de"].id


def _names(rows):
    return sorted((r.taxon_name, r.co_id is None) for r in rows)


def test_explore_shows_them_only_when_switched_on(session, world):
    assert _names(ex.query_records(session)) == _names(ex.query_specimens(session))
    rows = ex.query_records(session, observations=True)
    assert len(rows) == 5 and len({r.key for r in rows}) == 5
    c = ex.counts(session, observations=True)
    assert (c["specimens"], c["observations"], c["events"]) == (3, 2, 2)
    host = next(r for r in rows if r.taxon_name == "Petasites hybridus")
    assert host.host_of == [("feeds on", "Otiorhynchus sulcatus", "species", "A1")]
    by_name = {s.label: (s.count, s.n_observations)
               for g in ex.checklist(session, observations=True) for s in g.species}
    assert by_name == {"Otiorhynchus sulcatus": (2, 0), "Otiorhynchus iratus": (1, 1), "Petasites hybridus": (0, 1)}
    ev = next(e for e in ex.events(session, observations=True) if e.event_id == world["de"].id)
    assert (ev.n_specimens, ev.n_observations) == (2, 2)
    assert [r.basis_of_record for r in rows].count("HumanObservation") == 2
    assert world["seen"].occurrence_id in {r.occurrence_id for r in rows}


@pytest.mark.parametrize("op, facet, found", [
    ("and", lambda w: {"kind": "taxon", "key": w["gen"].id}, 1),
    ("and", lambda w: {"kind": "country", "key": w["de"].country_id}, 2),
    ("and", lambda w: {"kind": "country", "key": w["at"].country_id}, 0),
    ("not", lambda w: {"kind": "taxon", "key": w["sp2"].id}, 1),
    ("and", lambda w: {"kind": "catalog_numbers", "key": ["A1"]}, 0),
    ("not", lambda w: {"kind": "catalog_numbers", "key": ["A1"]}, 2),
    ("and", lambda w: {"kind": "collection", "null": True}, 0),
    ("and", lambda w: {"kind": "annotations", "null": True}, 2),
    ("and", lambda w: {"kind": "collector", "null": True}, 2),
])
def test_the_same_filters_find_observations(session, world, op, facet, found):
    assert len(ex.query_observations(session, [{"op": op, "facets": [facet(world)]}])) == found


def test_past_identifications_of_an_observation(session, world):
    fo = world["seen"]
    sp_svc.create_determination(session, field_occurrence_id=fo.id, taxon_id=world["sp1"].id, is_current=0)
    sp1 = [{"kind": "taxon", "key": world["sp1"].id}]
    assert ex.query_observations(session, sp1) == []
    assert [r.fo_id for r in ex.query_observations(session, sp1, id_scope=("past",))] == [fo.id]


def _to(path, revision):
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{path}")
    upgrade(cfg, revision)


def _old_database(path, *, det_sex=None, det=True, link=True, sex="male", remark=None):
    _to(path, "0085")
    db = sqlite3.connect(path)
    db.execute("INSERT INTO collecting_event (id, created_at, updated_at) VALUES (1, 'x', 'x')")
    db.execute("""INSERT INTO taxon (id, "dwc:scientificName", "dwc:taxonRank", "dwc:nomenclaturalCode",
                  created_at, updated_at) VALUES (1, 'Aus bus', 'species', 'ICZN', 'x', 'x')""")
    db.execute("""INSERT INTO field_occurrence (id, "dwc:occurrenceID", collecting_event_id, "dwc:sex",
                  "dwc:occurrenceRemarks", created_at, updated_at) VALUES (1, 'u', 1, ?, ?, 'x', 'x')""", (sex, remark))
    if det:
        db.execute("""INSERT INTO taxon_determination (field_occurrence_id, taxon_id, "dwc:sex", is_current,
                      created_at, updated_at) VALUES (1, 1, ?, 1, 'x', 'x')""", (det_sex,))
    if link:
        db.execute("""INSERT INTO external_identifier (field_occurrence_id, value, created_at, updated_at)
                      VALUES (1, 'https://example.org', 'x', 'x')""")
    db.commit()
    return db


def test_the_sex_moves_to_the_identification(tmp_path):
    db = _old_database(tmp_path / "a.db")
    _to(tmp_path / "a.db", "0086")
    assert db.execute('SELECT "dwc:sex" FROM taxon_determination').fetchall() == [("male",)]
    assert "dwc:sex" not in [c[1] for c in db.execute("PRAGMA table_info(field_occurrence)")]
    assert db.execute("SELECT strict FROM pragma_table_list('field_occurrence')").fetchone() == (1,)


@pytest.mark.parametrize("remark, left", [(None, 0), ("larvae in the stem", 1)])
def test_a_host_left_behind_by_its_association_does_not_turn_up_as_a_sighting(tmp_path, remark, left):
    """Unless it says something of its own: that is never deleted."""
    db = _old_database(tmp_path / "a.db", link=False, sex=None, remark=remark)
    _to(tmp_path / "a.db", "0086")
    assert db.execute("SELECT (SELECT count(*) FROM field_occurrence),"
                      " (SELECT count(*) FROM taxon_determination)").fetchone() == (left, left)


@pytest.mark.parametrize("column, value", [("dwc:dateIdentified", "2024-06-15"), ("dwc:sex", "male"),
                                           ("dwc:identificationQualifier", "cf."), ("identified_by_id", 1)])
def test_nor_is_a_host_whose_identification_says_more(tmp_path, column, value):
    db = _old_database(tmp_path / "a.db", link=False, sex=None)
    db.execute("INSERT INTO person (id, full_name, created_at, updated_at) VALUES (1, 'Jane Doe', 'x', 'x')")
    db.execute(f'UPDATE taxon_determination SET "{column}" = ?', (value,))
    db.commit()
    _to(tmp_path / "a.db", "0086")
    assert db.execute("SELECT count(*) FROM field_occurrence").fetchone() == (1,)


def test_a_renamed_place_or_relationship_changes_the_signature(session, world):
    for record in (world["de"].country_obj, world["ba"].biological_relationship):
        before = ex.observations_signature(session)
        record.name += " (new)"
        session.flush()
        assert ex.observations_signature(session) != before


def test_many_hosts_do_not_push_the_sightings_out(session, world):
    host, seen = world["ba"].object_field_occurrence, world["seen"]
    older = fo_svc.create_field_occurrence(session, collecting_event_id=world["de"].id, taxon_id=world["sp1"].id)
    host.updated_at, seen.updated_at, older.updated_at = "2030", "2029", "2001"
    session.flush()
    found = lambda **more: [r.fo_id for r in ex.recent_observations(session, limit=1, **more)]  # noqa: E731
    assert found() == [host.id, seen.id]
    assert found(also=older.id) == [host.id, seen.id, older.id]     # the open one stays listed


@pytest.mark.parametrize("case", [{"det": False}, {"det_sex": "female"}])
def test_no_sex_is_lost_on_the_way(tmp_path, case):
    db = _old_database(tmp_path / "a.db", **case)
    with pytest.raises(RuntimeError, match=r"\[1\]"):
        _to(tmp_path / "a.db", "0086")
    assert db.execute('SELECT "dwc:sex" FROM field_occurrence').fetchall() == [("male",)]
