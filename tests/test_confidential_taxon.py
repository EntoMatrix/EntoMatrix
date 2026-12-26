"""A confidential taxon withholds everything below it and all its synonyms."""
import pytest
from sqlalchemy.exc import IntegrityError

import app.config as config
import app.services.taxa as taxa
from app.models import CollectionObject, Taxon, TaxonDetermination
from app.services import batch_ops, dwc_export, explore, permit_report
from tests.test_taxonomy_tab import NOW, _fill


@pytest.fixture(autouse=True)
def default_settings(monkeypatch):
    """Not the settings of whoever runs the tests: consent is not what is tested here."""
    monkeypatch.setattr(config, "_instance", config.AppConfig())


@pytest.fixture
def ids(session):
    out = _fill(session)
    session.flush()
    return out


def _decide(session, co):
    session.expire_all()
    return dwc_export.export_decision(co)


@pytest.fixture
def co(session, ids):
    return session.query(CollectionObject).join(TaxonDetermination).filter(
        TaxonDetermination.taxon_id == ids["Curculio armadillo"]).first()


def _flag(session, ids, name, on=1):
    session.get(Taxon, ids[name]).confidential = on
    session.flush()


@pytest.mark.parametrize("name", ["Curculio armadillo", "Curculio", "Curculionidae", "Animalia"])
def test_the_taxon_and_every_rank_above(session, ids, co, name):
    assert _decide(session, co).eligible
    _flag(session, ids, name)
    d = _decide(session, co)
    assert (d.eligible, d.confidential_taxon) == (False, name)
    assert d.privacy_reasons == (f"taxon {name} is flagged confidential",)
    _flag(session, ids, name, 0)
    assert _decide(session, co).eligible


def test_another_taxon_does_not(session, ids, co):
    _flag(session, ids, "Otiorhynchus")
    assert _decide(session, co).eligible


@pytest.mark.parametrize("flagged", ["Otiorhynchus armadillo", "Otiorhynchus", "Curculio armadillo"])
def test_synonyms_in_both_directions(session, ids, co, flagged):
    taxa.synonymize(session, name_id=ids["Curculio armadillo"], accepted_id=ids["Otiorhynchus armadillo"])
    _flag(session, ids, flagged)
    assert not _decide(session, co).eligible
    td = next(d for d in co.determinations if d.is_current)
    td.taxon_id = ids["Otiorhynchus armadillo"]
    session.flush()
    assert not _decide(session, co).eligible


def test_a_species_moved_below_it_is_covered_at_once(session, ids, co):
    _flag(session, ids, "Otiorhynchus")
    taxa.reparent(session, taxon_id=ids["Curculio armadillo"], new_parent_id=ids["Otiorhynchus"])
    assert not _decide(session, co).eligible


def test_an_earlier_identification_does_not_count(session, ids, co):
    _flag(session, ids, "Curculio")
    old = next(d for d in co.determinations if d.is_current)
    old.is_current = 0
    session.flush()
    session.add(TaxonDetermination(collection_object_id=co.id, taxon_id=ids["Otiorhynchus armadillo"],
                                   is_current=1, created_at=NOW, updated_at=NOW))
    session.flush()
    assert _decide(session, co).eligible


def test_merging_keeps_the_flag(session, ids, co):
    _flag(session, ids, "Curculio armadillo")
    taxa.merge_taxa(session, ids["Otiorhynchus armadillo"], ids["Curculio armadillo"])
    assert session.get(Taxon, ids["Otiorhynchus armadillo"]).confidential == 1
    assert not _decide(session, co).eligible


def test_rows_reports_and_batch_tools_say_so(session, ids, co):
    _flag(session, ids, "Curculio")
    session.expire_all()
    rows = {r.co_id: r for r in explore.query_specimens(session)}
    assert rows[co.id].confidential_taxon == "Curculio"
    assert permit_report.is_confidential(co, taxa.confidential_taxa(session))
    (match, _other) = batch_ops.fetch_by_taxon(
        session, repository_id=co.repository_id, taxon_id=ids["Curculio armadillo"])
    assert match.confidential == "taxon"
    assert taxa.specimens_under(session, ids["Curculio"]) == 2


def test_only_0_and_1(session, ids):
    with pytest.raises(IntegrityError):
        _flag(session, ids, "Curculio", 2)


def test_an_edit_that_does_not_mention_it_keeps_it(session, ids):
    _flag(session, ids, "Curculio")
    taxa.update_taxon(session, ids["Curculio"], taxon_rank="genus", scientific_name_authorship="L.",
                      parent_name_usage_id=ids["Curculionidae"], accepted_name_usage_id=None,
                      nomenclatural_code="ICZN", taxonworks_otu_id=None, name_element="Curculio")
    assert session.get(Taxon, ids["Curculio"]).confidential == 1
