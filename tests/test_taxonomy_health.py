"""Collection objects under invalid names, and those that stay as identified (#185)."""
import pytest

import app.services.taxa as taxa
import app.services.taxonomy_health as health
from app.models import CollectionObject, TaxonDetermination
from tests.test_taxonomy_tab import NOW, _fill


@pytest.fixture
def ids(session):
    out = _fill(session)
    taxa.synonymize(session, name_id=out["Curculio armadillo"], accepted_id=out["Otiorhynchus armadillo"])
    return out


def _open(session):
    return dict(health.specimens_under_invalid_names(session))


def test_kept_ones_are_not_counted_and_can_come_back(session, ids):
    name = ids["Curculio armadillo"]
    (a, b) = _open(session)[name]
    assert health.keep_as_identified(session, name, [a]) == 1
    assert health.keep_as_identified(session, name, [a]) == 1          # twice is no error
    assert _open(session) == {name: [b]}
    assert dict(health.specimens_under_invalid_names(session, kept=True)) == {name: [a]}
    health.list_again(session, [a])
    assert _open(session) == {name: [a, b]}


def test_another_valid_name_brings_it_back(session, ids):
    name = ids["Curculio armadillo"]
    health.keep_as_identified(session, name, _open(session)[name])
    assert _open(session) == {}
    other = taxa.create_taxon_direct(session, name_element="other", taxon_rank="species",
                                     parent_name_usage_id=ids["Otiorhynchus"], nomenclatural_code="ICZN")
    taxa.make_accepted(session, name)
    assert _open(session) == {} and health.specimens_under_invalid_names(session, kept=True) == []
    taxa.synonymize(session, name_id=name, accepted_id=other.id)
    assert len(_open(session)[name]) == 2


def test_another_identification_brings_it_back_and_a_resave_does_not(session, ids):
    name = ids["Curculio armadillo"]
    (a, b) = _open(session)[name]
    health.keep_as_identified(session, name, [a, b])
    session.query(TaxonDetermination).filter_by(collection_object_id=a).delete()
    session.add(TaxonDetermination(collection_object_id=a, taxon_id=name, is_current=1,
                                   created_at=NOW, updated_at=NOW))
    session.flush()
    assert _open(session) == {}
    second = taxa.create_taxon_direct(session, name_element="second", taxon_rank="species",
                                      parent_name_usage_id=ids["Curculio"], nomenclatural_code="ICZN",
                                      accepted_name_usage_id=ids["Otiorhynchus armadillo"])
    session.query(TaxonDetermination).filter_by(collection_object_id=a).update({"taxon_id": second.id})
    assert _open(session) == {second.id: [a]}


def test_merging_names_and_deleting_specimens(session, ids):
    name = ids["Curculio armadillo"]
    (a, b) = _open(session)[name]
    health.keep_as_identified(session, name, [a, b])
    third = taxa.create_taxon_direct(session, name_element="third", taxon_rank="species",
                                     parent_name_usage_id=ids["Otiorhynchus"], nomenclatural_code="ICZN")
    taxa.merge_taxa(session, third.id, ids["Otiorhynchus armadillo"])   # the valid name was double
    assert _open(session) == {}
    session.expire_all()
    session.delete(session.get(CollectionObject, a))
    session.flush()
    assert dict(health.specimens_under_invalid_names(session, kept=True)) == {name: [b]}
