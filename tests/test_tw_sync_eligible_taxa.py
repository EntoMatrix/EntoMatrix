"""eligible_taxon_ids shares taxa_to_export's eligibility walk."""
import pytest

from app.models import Taxon
from app.models.base import _utcnow
from app.services.specimens import create_collection_object, create_determination
from app.services.taxa import compose_scientific_name
from app.services.tw_sync import eligible_taxon_ids, taxa_to_export
from tests.helpers import ensure_repo


def _species(session):
    genus = Taxon(name_element="Otiorhynchus", scientific_name="Otiorhynchus",
                  taxon_rank="genus", nomenclatural_code="ICZN",
                  created_at=_utcnow(), updated_at=_utcnow())
    session.add(genus); session.flush()
    sp = Taxon(name_element="crypticus", scientific_name="crypticus", taxon_rank="species",
               parent_name_usage_id=genus.id, nomenclatural_code="ICZN",
               created_at=_utcnow(), updated_at=_utcnow())
    session.add(sp); session.flush()
    sp.scientific_name = compose_scientific_name(session, sp)
    session.flush()
    return sp


def _specimen(session, cn, taxon):
    co = create_collection_object(session, collecting_event_id=None, catalog_number=cn,
                                  repository_id=ensure_repo(session, "JJPC"))
    session.flush()
    create_determination(session, collection_object_id=co.id, taxon_id=taxon.id,
                         identification_qualifier=None, is_current=1)
    session.flush()
    session.refresh(co)
    return co


def test_eligible_specimen_maps_to_taxon_and_confidential_is_absent(session):
    sp = _species(session)
    ok = _specimen(session, "JJPC-10001", sp)
    secret = _specimen(session, "JJPC-10002", sp)
    secret.confidential = 1
    session.flush()
    assert eligible_taxon_ids([ok, secret]) == {"JJPC-10001": (sp.id,)}
    assert [t.id for t in taxa_to_export(session, [ok, secret])] == [sp.id]


@pytest.mark.parametrize("found", [True, False])
def test_a_failed_otu_lookup_says_nothing_about_the_name(session, monkeypatch, found):
    """The export goes on, and "Look them up again" neither writes nor offers to clear an id."""
    import asyncio

    from app.services import tw_sync

    async def names(name):
        return [{"id": 5, "cached": name, "type": "Protonym", "rank": "species", "cached_is_valid": True}] * found

    async def fails(_id):
        raise tw_sync.tw.TaxonWorksUnreachable("it answered 503.")
    monkeypatch.setattr(tw_sync.tw, "fetch_taxon_names_exact", names)
    monkeypatch.setattr(tw_sync.tw, "fetch_otu_id_for_taxon_name", fails)
    monkeypatch.setattr(tw_sync.tw, "fetch_taxon_names_by_otu", fails)
    taxon = _species(session)
    taxon.taxonworks_otu_id = 77
    (check,) = asyncio.run(tw_sync.check_names(session, [taxon]))
    assert (check.status, check.blocks_export) == (("match", False) if found else ("missing", True))
    result = tw_sync.reconcile_otu_ids(session, [check])
    assert [r.reason for r in result.unvouched_rows] == ["error"] and not result.provenance_recorded
    assert (taxon.taxonworks_otu_id, result.changed) == (77, 0)
    assert "503" in " ".join(result.unvouched_rows[0].notes)

    async def nobody(_id):
        return []
    monkeypatch.setattr(tw_sync.tw, "fetch_taxon_names_by_otu", nobody)     # this answer counts
    checks = asyncio.run(tw_sync.check_names(session, [taxon]))
    assert [r.reason for r in tw_sync.reconcile_otu_ids(session, checks).unvouched_rows] == \
        ["foreign" if found else "missing"]
