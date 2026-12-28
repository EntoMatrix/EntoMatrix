"""What the deep review of 0.2.1 found (2026-12-28), each with the case it named."""
import hashlib
import os
import time

import pytest
from alembic.command import upgrade
from alembic.config import Config
from sqlalchemy import create_engine, text

from app.models import BiologicalRelationship, CollectionObject, FieldOccurrence, Taxon
from app.services import batch_ops, biological, catalog_numbers as cn, deleting, dwc_export, media, specimens
from tests.test_catalog_numbers import NOW, _object, repos  # noqa: F401


# ── a picture in a form that is not saved yet ────────────────────────────────

@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(media, "media_dir", lambda: tmp_path)
    monkeypatch.setattr(media, "media_path", lambda: tmp_path)
    return tmp_path


def _old(path) -> None:
    os.utime(path, (time.time() - 3600,) * 2)


def test_a_picture_a_form_may_still_hold_is_not_offered_for_deletion(session, store):
    meta = media.store_bytes(b"held by a form", "a.jpg")
    left = hashlib.sha256(b"from an earlier run").hexdigest()
    (store / left[:2]).mkdir(exist_ok=True)
    (store / left[:2] / f"{left}.jpg").write_bytes(b"from an earlier run")
    for path in store.glob("*/*"):
        _old(path)
    assert [path for path, *_ in media.unused(session)] == [f"{left[:2]}/{left}.jpg"]
    with pytest.raises(ValueError, match="used again"):
        media.delete_unused(_same(session), meta["relative_path"])


def _same(session):
    from contextlib import nullcontext

    class Same:
        def __call__(self):
            return nullcontext(self)
        begin = staticmethod(nullcontext)

        def __getattr__(self, name):
            return getattr(session, name)
    return Same()


def test_a_picture_whose_file_is_gone_is_not_saved_without_a_word(session, store, repos):  # noqa: F811
    co = _object(session, repos[0], "NOW-00001")
    meta = media.store_bytes(b"gone", "a.jpg")
    media.delete_stored_file(meta["relative_path"])
    with pytest.raises(ValueError, match="a.jpg is no longer in the media folder"):
        media.attach_stored(session, target_kind="collection_object", target_id=co.id, meta=meta)


# ── the migration ────────────────────────────────────────────────────────────

def test_only_a_number_the_app_gave_out_is_filed_with_another_collection(tmp_path):
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{tmp_path / 'old.db'}")
    upgrade(cfg, "0090")
    engine = create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    stamps = {"t": NOW}
    with engine.begin() as c:
        c.execute(text("UPDATE repository SET is_default = 0"))
        for i, name, code, own in ((901, "Own", "OWN", 1), (902, "ZSM", "ZSM", 0), (903, "ZSM Lepidoptera", "ZSML", 0)):
            c.execute(text('INSERT INTO repository (id, collection_full_name, "dwc:collectionCode", is_default, created_at, updated_at) '
                           "VALUES (:i, :n, :c, :o, :t, :t)"), {"i": i, "n": name, "c": code, "o": own, **stamps})
        c.execute(text("INSERT INTO collecting_event (id, created_at, updated_at) VALUES (901, :t, :t)"), stamps)
        for i, repo, number in ((901, 903, "ZSM-Lep-0001"), (902, 903, "OWN-00001"), (903, 903, "OWN-Lep-2"),
                                (904, 901, "ZSM-7"), (905, 902, "OWN-00012")):
            c.execute(text('INSERT INTO collection_object (id, repository_id, collecting_event_id, "dwc:catalogNumber", '
                           "created_at, updated_at) VALUES (:i, :r, 901, :n, :t, :t)"), {"i": i, "r": repo, "n": number, **stamps})
        c.execute(text("INSERT INTO label_code (code, status, collection_object_id, created_at, updated_at) "
                       "VALUES ('OWN-00001', 'assigned', 902, :t, :t)"), stamps)
    engine.dispose()
    upgrade(cfg, "head")
    with engine.connect() as c:
        given = dict(tuple(r) for r in c.execute(text(
            'SELECT "dwc:catalogNumber", repository_id FROM catalog_number WHERE collection_object_id > 900')))
    assert given == {"ZSM-Lep-0001": 903, "OWN-00001": 901, "OWN-Lep-2": 903, "ZSM-7": 901, "OWN-00012": 901}      # the last: imported, not reserved


# ── what a batch move does to the numbers ────────────────────────────────────

def test_a_move_says_which_numbers_change(session, repos):  # noqa: F811
    own, museum = repos
    plain, other = _object(session, own, "NOW-00001"), _object(session, own, "NOW-00002")
    cn.add_other(session, other.id, museum.namespace_id, "NMU-7")
    ids = [plain.id, other.id]
    assert batch_ops.numbers_after_move(session, co_ids=ids, target_repository_id=museum.id) == [("NOW-00002", "NMU-7")]
    batch_ops.apply_repository(session, source_repository_id=own.id, co_ids=ids, target_repository_id=museum.id)
    assert (plain.catalog_number, other.catalog_number) == ("NOW-00001", "NMU-7")


# ── TaxonWorks: a namespace it has to know ───────────────────────────────────

def test_the_namespaces_that_must_be_on_taxonworks_are_named(session, repos):  # noqa: F811
    own, museum = repos
    assert dwc_export.namespaces_needed([{dwc_export.NUMBER_NAMESPACE: x} for x in ("", "NOW", "NOW", "ABC")]) == (("ABC", 1), ("NOW", 2))


# ── deleting ─────────────────────────────────────────────────────────────────

def _with_host(session, repo, number):
    taxon = Taxon(scientific_name=f"Salix {number[-1]}a", name_element=f"{number[-1]}a", taxon_rank="species",
                  nomenclatural_code="ICN", created_at=NOW, updated_at=NOW)
    relation = BiologicalRelationship(name=f"on {number}", created_at=NOW, updated_at=NOW)
    session.add_all([taxon, relation])
    session.flush()
    co = _object(session, repo, number)
    return co, biological.save_association_as_field_occurrence(
        session, collection_object_id=co.id, biological_relationship_id=relation.id, taxon_id=taxon.id)


@pytest.mark.parametrize("whole_object", [True, False])
def test_the_id_of_a_deleted_host_is_not_given_again(session, repos, whole_object):  # noqa: F811
    co, ba = _with_host(session, repos[0], "NOW-00001")
    gone = ba.object_field_occurrence_id
    if whole_object:
        deleting.delete(session, deleting.OBJECT, co.id)
    else:
        biological.remove_biological_association(session, ba.id)
    assert session.get(FieldOccurrence, gone) is None
    _, new = _with_host(session, repos[0], "NOW-00002")
    assert new.object_field_occurrence_id > gone


def test_nothing_is_deleted_that_the_question_did_not_show(session, repos):  # noqa: F811
    co = _object(session, repos[0], "NOW-00001")
    shown = deleting.plan(session, deleting.OBJECT, co.id)
    specimens.create_collection_object(session, collecting_event_id=co.collecting_event_id, catalog_number="NOW-00002",
                                       repository_id=repos[0].id)              # its event is used by another one by now
    with pytest.raises(ValueError, match="changed meanwhile"):
        deleting.delete(session, deleting.OBJECT, co.id, with_event=True, shown=shown)
    assert session.get(CollectionObject, co.id) is not None
    deleting.delete(session, deleting.OBJECT, co.id, shown=deleting.plan(session, deleting.OBJECT, co.id))
