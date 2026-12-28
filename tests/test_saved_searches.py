"""Explore favorites — saved searches service (#137)."""
import json

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.models import Taxon, Person
from app.models.base import _utcnow
import app.services.saved_searches as ss
from app.services import persons, stored_filters, taxa
from tests.helpers import ensure_repo


def _taxon(session, name, rank="family"):
    t = Taxon(scientific_name=name, taxon_rank=rank, nomenclatural_code="ICZN",
              created_at=_utcnow(), updated_at=_utcnow())
    session.add(t); session.flush()
    return t


def _groups(taxon_id):
    return [{"op": "or", "facets": [
        {"kind": "taxon", "key": taxon_id, "label": "Carabidae", "tag": "Family"}]}]


def test_create_list_and_unique_name(session):
    t = _taxon(session, "Carabidae")
    fav = ss.create(session, "Beetles", _groups(t.id))
    assert fav.id and [f.name for f in ss.list_searches(session)] == ["Beetles"]
    with pytest.raises(ValueError):
        ss.create(session, "Beetles", _groups(t.id))            # duplicate name
    with pytest.raises(ValueError):
        ss.create(session, "  ", _groups(t.id))                 # blank name
    with pytest.raises(ValueError):
        ss.create(session, "Empty", [{"op": "and", "facets": []}])  # nothing to save


def test_single_default(session):
    t = _taxon(session, "Carabidae")
    a = ss.create(session, "A", _groups(t.id))
    b = ss.create(session, "B", _groups(t.id))
    ss.set_default(session, a.id)
    assert ss.get_default(session).id == a.id
    ss.set_default(session, b.id)                                # switches, never two
    assert ss.get_default(session).id == b.id
    ss.set_default(session, None)                               # clear
    assert ss.get_default(session) is None


def test_resolve_refreshes_label_and_flags_stale(session):
    t = _taxon(session, "Carabidae")
    fav = ss.create(session, "Beetles", _groups(t.id))
    # rename the taxon → resolve must show the CURRENT name, not the saved one
    t.scientific_name = "Carabidae (renamed)"
    session.flush()
    r = ss.resolve(session, fav)
    assert r["stale"] == 0
    assert r["groups"][0]["facets"][0]["label"] == "Carabidae (renamed)"
    # delete the taxon → the facet is stale, not silently applied
    session.delete(t); session.flush()
    r2 = ss.resolve(session, fav)
    assert r2["stale"] == 1 and r2["groups"][0]["facets"][0]["stale"] is True


def test_apply_groups_drops_stale_and_empty_groups(session):
    t1 = _taxon(session, "Carabidae")
    t2 = _taxon(session, "Curculionidae")
    ghost = Person(full_name="Ghost", created_at=_utcnow(), updated_at=_utcnow())
    session.add(ghost); session.flush()
    fav = ss.create(session, "Two", [
        {"op": "or", "facets": [
            {"kind": "taxon", "key": t1.id, "label": "Carabidae", "tag": "Family"},
            {"kind": "taxon", "key": t2.id, "label": "Curculionidae", "tag": "Family"}]},
        {"op": "and", "facets": [
            {"kind": "collector", "key": "Ghost", "label": "Ghost", "tag": "Collector"}]},
    ])
    session.delete(t2); session.delete(ghost); session.flush()                         # one facet + one whole group go stale
    resolved = ss.resolve(session, fav)["groups"]
    applied = ss.apply_groups(resolved)
    assert len(applied) == 1                                     # the Ghost-only group dropped
    keys = [f["key"] for f in applied[0]["facets"]]
    assert keys == [t1.id]                                       # Curculionidae dropped, Carabidae kept


def test_reorder(session):
    t = _taxon(session, "Carabidae")
    a = ss.create(session, "A", _groups(t.id))
    b = ss.create(session, "B", _groups(t.id))
    c = ss.create(session, "C", _groups(t.id))
    ss.reorder(session, [c.id, a.id, b.id])
    assert [f.name for f in ss.list_searches(session)] == ["C", "A", "B"]


@pytest.mark.parametrize("kind", ["co_ids", "catalog_numbers"])
def test_a_fixed_list_of_specimens_is_refused(session, kind):
    """It would be dropped when applied, and the favorite show the whole collection."""
    t = _taxon(session, "Xidae")
    groups = _groups(t.id)
    groups[0]["facets"].append({"kind": kind, "key": (1, 2), "label": "Curculio", "tag": "Fixed list"})
    with pytest.raises(ValueError, match="fixed list"):
        ss.create(session, "Mine", groups)
    assert ss.list_searches(session) == []


def test_an_annotation_filter_survives(session):
    from app.models import AnnotationTerm
    term = AnnotationTerm(name="Colour", kind="data_attribute", created_at=_utcnow(), updated_at=_utcnow())
    session.add(term)
    session.flush()
    groups = [{"op": "and", "facets": [
        {"kind": "annotation_term", "key": term.id, "label": "Colour", "tag": "Annotation"},
        {"kind": "annotation_value", "key": [term.id, "red"], "label": "Colour = red", "tag": "Annotation"}]}]
    res = ss.resolve(session, ss.create(session, "Red ones", groups))
    assert res["stale"] == 0 and ss.apply_groups(res["groups"]) == groups


def test_a_favorite_knows_the_identifications_searched(session):
    t = _taxon(session, "Carabidae")
    fav = ss.create(session, "Past", _groups(t.id), {"past", "current"})
    assert ss.resolve(session, fav)["id_scope"] == ["current", "past"]
    fav.payload = json.dumps(_groups(t.id))                      # as stored before 0.2.1
    assert ss.resolve(session, fav)["id_scope"] == ["current"] and ss.resolve(session, fav)["stale"] == 0


@pytest.fixture
def writing(engine):
    """A session that may commit: on a copy, as the other tests share the database."""
    copy = create_engine("sqlite://", poolclass=StaticPool)
    with engine.connect() as there, copy.connect() as here:
        there.connection.driver_connection.backup(here.connection.driver_connection)
    with Session(copy) as s:
        yield s
    copy.dispose()


def test_the_id_of_a_deleted_taxon_is_not_found_again(writing):
    session = writing
    t = _taxon(session, "Mistakus", "genus")
    fav, open_ = ss.create(session, "Old", _groups(t.id)), stored_filters.OpenFilter(groups=_groups(t.id))
    session.commit()
    old = t.id
    taxa.delete_taxon(session, old)
    session.commit()
    assert _taxon(session, "Brandnewus", "genus").id == old      # SQLite gives it away again
    assert ss.resolve(session, fav)["stale"] == 1
    assert open_["groups"][0]["facets"][0]["key"] == stored_filters.NOBODY


def test_the_filter_set_now_follows_a_new_name_once_it_is_written(writing):
    session = writing
    p = Person(full_name="Ann Old", created_at=_utcnow(), updated_at=_utcnow())
    session.add(p)
    session.commit()

    def chip():
        return [{"op": "not", "facets": [{"kind": "collector", "key": "Ann Old", "label": "Ann Old", "tag": "Collector"}]}]
    open_ = stored_filters.OpenFilter(groups=chip(), before={"groups": chip()})
    persons.update_person(session, p.id, full_name="Ann New")
    assert open_["groups"] == chip() and "changed" not in open_
    session.commit()
    assert [g[0]["facets"][0]["key"] for g in (open_["groups"], open_["before"]["groups"])] == ["Ann New"] * 2
    assert open_["changed"]
