"""One new identification for many specimens (#189), and type statuses that outlive one."""
import pytest

import app.services.explore as explore
import app.services.print_queue as pq
from app.models import CollectionObject, PrintQueue, Taxon, TaxonDetermination
import app.config as config
from app.services import batch_ops, dwc_export, permit_report, taxa, tw_sync
from app.services.new_identification import identify
from app.services.type_status import type_status_text
from tests.test_taxonomy_tab import _fill


@pytest.fixture
def world(session, monkeypatch):
    monkeypatch.setattr(config, "_instance", config.AppConfig())        # not the user's settings
    ids = _fill(session)
    cos = [i for (i,) in session.query(CollectionObject.id).filter(
        CollectionObject.catalog_number.in_(("OWN-1", "OWN-2"))).order_by(CollectionObject.catalog_number)]
    old = session.query(TaxonDetermination).filter_by(collection_object_id=cos[0]).one()
    old.type_status, old.sex = "Holotype", "male"
    session.flush()
    return session, ids, cos


def _dets(session, co):
    return session.query(TaxonDetermination).filter_by(collection_object_id=co).order_by(TaxonDetermination.id).all()


def test_the_old_one_stays_as_it_was_and_the_sex_is_carried_over(world):
    s, ids, cos = world
    assert identify(s, cos, taxon_id=ids["Otiorhynchus armadillo"], date_identified="2026-12-26", qualifier="cf.") == 2
    old, new = _dets(s, cos[0])
    assert (old.is_current, old.type_status, old.sex, old.taxon_id) == (0, "Holotype", "male", ids["Curculio armadillo"])
    assert (new.is_current, new.type_status, new.sex, new.identification_qualifier) == (1, None, "male", "cf.")
    assert new.verbatim_identification == "Otiorhynchus armadillo (Rossi, 1792)"
    assert _dets(s, cos[1])[1].sex is None
    assert s.query(PrintQueue).count() == 0


def test_labels_are_one_group_with_the_new_name(world):
    s, ids, cos = world
    identify(s, cos, taxon_id=ids["Otiorhynchus armadillo"], queue_labels=True)
    rows = s.query(PrintQueue).order_by(PrintQueue.id).all()
    assert [r.collection_object_id for r in rows] == cos and len({r.print_group_id for r in rows}) == 1
    assert {pq._row_det_label(r).genus for r in rows} == {"Otiorhynchus"}
    assert {pq._row_det_label(r).type_status for r in rows} == {None}


@pytest.mark.parametrize("change, words", [
    ({"co_ids": []}, "No collection object"), ({"co_ids": [1, 99999]}, "no longer exist"),
    ({"taxon_id": 99999}, "name no longer"), ({"date_identified": "2999-01-01"}, "dateIdentified"),
    ({"date_identified": "2020/2021"}, "dateIdentified"), ({"qualifier": "maybe"}, "qualifier")])
def test_bad_input_changes_nothing(world, change, words):
    s, ids, cos = world
    args = {"co_ids": cos, "taxon_id": ids["Otiorhynchus armadillo"]} | change
    if len(args["co_ids"]) == 2 and args["co_ids"] != cos:
        args["co_ids"] = [cos[0], 99999]
    with pytest.raises(ValueError, match=words):
        identify(s, args.pop("co_ids"), **args)
    assert len(_dets(s, cos[0])) == 1


def test_a_type_stays_a_type_of_its_old_name_everywhere(world):
    s, ids, cos = world
    co = s.get(CollectionObject, cos[0])
    assert dwc_export.occurrence_row(s, co)["typeStatus"] == "Holotype"
    identify(s, cos, taxon_id=ids["Otiorhynchus armadillo"])
    full = "Holotype of Curculio armadillo Rossi, 1792"
    row, other = [explore.specimen_rows_by_id(s, cos)[i] for i in cos]
    assert (row.type_status, other.type_status) == (full, None)
    assert full.encode() in explore.to_csv([row])
    index = {t: s.get(type(co.determinations[0].taxon), t) for t in ids.values()}
    assert permit_report.record_row(s, co, index, frozenset())["typeStatus"] == full
    out = dwc_export.occurrence_row(s, co)
    assert out["typeStatus"] == "Holotype of Curculio armadillo"            # without the author, see there
    assert out["scientificName"].startswith("Otiorhynchus armadillo")
    assert not [p for p in dwc_export._validate_row(out) if p.column == "typeStatus"]


def test_the_same_name_again_and_two_types(world):
    s, ids, cos = world
    co = s.get(CollectionObject, cos[0])
    identify(s, cos[:1], taxon_id=ids["Curculio armadillo"])
    assert dwc_export.occurrence_row(s, co)["typeStatus"] == "Holotype"
    _dets(s, cos[0])[1].type_status = "Paratype"
    s.flush()
    identify(s, cos[:1], taxon_id=ids["Otiorhynchus armadillo"])
    dets = _dets(s, cos[0])
    assert type_status_text(dets, dets[-1], authorship=False) == \
        "Holotype of Curculio armadillo | Paratype of Curculio armadillo"
    out = dwc_export.occurrence_row(s, co)
    assert [p.column for p in dwc_export._validate_row(out) if p.column == "typeStatus"] == ["typeStatus"]


def test_the_old_name_of_a_type_is_protected_and_checked(world):
    """"Holotype of <old name>" tells that name: it may be confidential, or not on TaxonWorks."""
    s, ids, cos = world
    identify(s, cos, taxon_id=ids["Otiorhynchus armadillo"])
    s.expire_all()
    a, b = (s.get(CollectionObject, i) for i in cos)
    old, new = ids["Curculio armadillo"], ids["Otiorhynchus armadillo"]
    assert tw_sync.eligible_taxon_ids([a, b]) == {"OWN-1": (new, old), "OWN-2": (new,)}
    assert {t.id for t in tw_sync.taxa_to_export(s, [a, b])} == {old, new}

    s.get(Taxon, old).confidential = 1
    s.flush()
    s.expire_all()
    d = dwc_export.export_decision(a)
    assert (d.eligible, d.confidential_taxon) == (False, "Curculio armadillo")
    assert dwc_export.export_decision(b).eligible               # was only identified as it, no type
    rows = explore.specimen_rows_by_id(s, cos)
    assert [rows[i].confidential_taxon for i in cos] == ["Curculio armadillo", ""]
    hidden = taxa.confidential_taxa(s)
    assert taxa.specimens_under(s, old) == 1 and taxa.specimens_under(s, new) == 2
    assert [batch_ops._to_match(co, {}, hidden).confidential for co in (a, b)] == ["taxon", ""]
    assert [permit_report.is_confidential(co, hidden) for co in (a, b)] == [True, False]
    result = dwc_export.export_occurrences(s, [a, b])
    assert "Curculio" not in result.tsv and [cn for cn, _ in result.withheld] == ["OWN-1"]
