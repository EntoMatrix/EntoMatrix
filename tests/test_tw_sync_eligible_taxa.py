"""eligible_taxon_ids shares taxa_to_export's eligibility walk."""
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
