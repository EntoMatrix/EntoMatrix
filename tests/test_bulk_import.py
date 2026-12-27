"""Staged bulk taxon import (#39), modelled on TaxonWorks' Import Dataset.

Two phases: stage (validate every row, write no taxa) then import (create rows through
the idempotent get_or_create_from_chain seam, which is also the dedup). Resumable via a
cursor; blockers surfaced per distinct reason.
"""
import json

import pytest

from app.models import ImportDataset, ImportDatasetRecord, Taxon
from app.services import bulk_import as bi


_CSV = (
    "scientificName,taxonRank,family,scientificNameAuthorship\n"
    "Otiorhynchus sulcatus,species,Curculionidae,\"(Fabricius, 1775)\"\n"
    "Otiorhynchus,genus,Curculionidae,\n"
    "Curculio nucum,species,Curculionidae,\"Linnaeus, 1758\"\n"
)


def _mk(session, content=_CSV, code="ICZN", name="Beetles"):
    return bi.create_taxon_dataset(
        session, name=name, filename="list.csv", content=content,
        nomenclatural_code=code)


# ── staging writes no taxa, only records ────────────────────────────────────

def test_staging_creates_records_but_no_taxa(session):
    before = session.query(Taxon).count()
    ds = _mk(session)
    assert ds.id and ds.status == "staged"
    assert session.query(ImportDatasetRecord).filter_by(import_dataset_id=ds.id).count() == 3
    assert session.query(Taxon).count() == before          # nothing written yet
    assert bi.progress(session, ds.id)["ready"] == 3


def test_row_resolves_name_and_authorship(session):
    ds = _mk(session)
    rec = (session.query(ImportDatasetRecord)
           .filter_by(import_dataset_id=ds.id, row_index=0).one())
    assert rec.status == "ready"
    assert rec.resolved_name == "Otiorhynchus sulcatus"


def test_inline_authorship_is_split_off_the_name(session):
    # authorship inline in scientificName, no separate column — must not pollute the name
    csv = ("scientificName,taxonRank\n"
           "\"Bembidion minimum (Fabricius, 1792)\",species\n")
    ds = _mk(session, content=csv)
    rec = session.query(ImportDatasetRecord).filter_by(import_dataset_id=ds.id).one()
    assert rec.status == "ready"
    assert rec.resolved_name == "Bembidion minimum"


# ── importing is idempotent (the dedup) and resumable ───────────────────────

def test_import_creates_taxa_and_marks_imported(session):
    ds = _mk(session)
    counts = bi.import_ready(session, ds.id)
    assert counts["imported"] == 3
    assert counts["ready"] == 0
    assert session.query(Taxon).filter_by(scientific_name="Otiorhynchus sulcatus").count() == 1
    # ancestor rows were built too (family + genus)
    assert session.query(Taxon).filter_by(scientific_name="Curculionidae").count() == 1
    assert session.get(ImportDataset, ds.id).status == "completed"


def test_import_links_the_created_taxon_to_its_record(session):
    ds = _mk(session)
    bi.import_ready(session, ds.id)
    rec = (session.query(ImportDatasetRecord)
           .filter_by(import_dataset_id=ds.id, row_index=0).one())
    assert rec.status == "imported"
    assert rec.taxon_id is not None
    assert session.get(Taxon, rec.taxon_id).scientific_name == "Otiorhynchus sulcatus"


def test_reimport_does_not_duplicate(session):
    ds1 = _mk(session, name="First")
    bi.import_ready(session, ds1.id)
    n = session.query(Taxon).count()
    ds2 = _mk(session, name="Second")           # same names again
    bi.import_ready(session, ds2.id)
    assert session.query(Taxon).count() == n    # matched, not duplicated


def test_import_is_resumable_via_cursor(session):
    ds = _mk(session)
    bi.import_ready(session, ds.id, max_records=1)     # first chunk
    assert session.get(ImportDataset, ds.id).import_cursor == 1
    assert bi.progress(session, ds.id)["imported"] == 1
    bi.import_ready(session, ds.id, max_records=100)   # finish
    assert bi.progress(session, ds.id)["imported"] == 3
    assert bi.progress(session, ds.id)["ready"] == 0


# ── blockers are surfaced, not guessed ──────────────────────────────────────

def test_missing_code_blocks_until_dataset_code_is_set(session):
    ds = _mk(session, code=None)                       # no dataset code
    assert bi.progress(session, ds.id)["blocked"] == 3
    assert bi.progress(session, ds.id)["ready"] == 0
    # the resolve-once seam: setting the code flips every row ready
    counts = bi.set_dataset_code(session, ds.id, "ICZN")
    assert counts["ready"] == 3 and counts["blocked"] == 0


def test_single_word_name_without_rank_is_blocked_not_guessed(session):
    csv = "scientificName\nOtiorhynchus\n"            # genus? family? order?
    ds = _mk(session, content=csv)
    rec = session.query(ImportDatasetRecord).filter_by(import_dataset_id=ds.id).one()
    assert rec.status == "blocked"
    assert "taxonRank" in rec.error_message


def test_row_with_no_scientific_name_errors(session):
    csv = "scientificName,taxonRank\n,species\n"
    ds = _mk(session, content=csv)
    rec = session.query(ImportDatasetRecord).filter_by(import_dataset_id=ds.id).one()
    assert rec.status == "errored"


def test_invalid_code_is_blocked_at_staging(session):
    ds = _mk(session, code="ICBN")                     # not a real code
    assert bi.progress(session, ds.id)["blocked"] == 3


def test_blocker_summary_groups_by_reason(session):
    ds = _mk(session, code=None)
    summary = bi.blocker_summary(session, ds.id)
    assert summary and summary[0][1] == 3              # all three share one reason
    assert "nomenclatural code" in summary[0][0]


# ── unknown columns are preserved, nothing dropped ──────────────────────────

def test_unknown_columns_are_kept_in_the_raw_row(session):
    csv = ("scientificName,taxonRank,LEGACY:note\n"
           "Otiorhynchus sulcatus,species,keep me\n")
    ds = _mk(session, content=csv)
    rec = session.query(ImportDatasetRecord).filter_by(import_dataset_id=ds.id).one()
    assert json.loads(rec.data)["LEGACY:note"] == "keep me"


# ── delete keeps imported taxa ──────────────────────────────────────────────

def test_delete_dataset_keeps_imported_taxa(session):
    ds = _mk(session)
    bi.import_ready(session, ds.id)
    n = session.query(Taxon).count()
    bi.delete_dataset(session, ds.id)
    assert session.get(ImportDataset, ds.id) is None
    assert session.query(Taxon).count() == n           # taxa are local rows now


def _chain(rank, name, code="ICZN", **columns):
    row = {"scientificName": name, "taxonRank": rank, "family": "Curculionidae", **columns}
    return bi._chain_for_name({bi._norm(k): v for k, v in row.items()}, code)


@pytest.mark.parametrize("columns", [
    {}, {"tribe": "Otiorhynchini"}, {"genus": "Otiorhynchus"},
    {"tribe": "OTIORHYNCHINI"}, {"tribe": "Otiorhynchini Schoenherr, 1826"}])
def test_a_name_between_family_and_genus_is_not_taken_for_its_family(columns):
    chain, error, _ = _chain("tribe", "Otiorhynchini", scientificNameAuthorship="Schoenherr, 1826", **columns)
    assert error is None
    assert [(c["name"], c["rank"], c["authorship"]) for c in chain] == [
        ("Curculionidae", "family", None), ("Otiorhynchini", "tribe", "Schoenherr, 1826")]


@pytest.mark.parametrize("rank, name, author", [
    ("subgenus", "Otiorhynchus (Dorymerus)", None), ("", "Otiorhynchus (Dorymerus)", None),
    ("subgenus", "Otiorhynchus (Dorymerus) Seidlitz, 1890", "Seidlitz, 1890")])
def test_a_subgenus_is_read_as_the_app_writes_it(rank, name, author):
    chain, error, _ = _chain(rank, name)
    assert error is None
    assert [(c["name"], c["rank"], c["authorship"]) for c in chain] == [
        ("Curculionidae", "family", None), ("Otiorhynchus", "genus", None),
        ("Otiorhynchus (Dorymerus)", "subgenus", author)]


def test_columns_below_a_family_are_not_its_name():
    chain, _, _ = _chain("family", "Curculionidae", tribe="Otiorhynchini")
    assert [c["name"] for c in chain] == ["Curculionidae"]


@pytest.mark.parametrize("rank, name, code, columns", [
    ("tribe", "Otiorhynchini", "ICZN", {"tribe": "Entimini"}),          # the file contradicts itself
    ("species", "Otiorhynchus", "ICZN", {}),
    ("genus", "Otiorhynchus sulcatus", "ICZN", {}),
    ("species", "Otiorhynchus sulcatus alpinus", "ICZN", {}),
    ("subgenus", "Dorymerus", "ICZN", {}),
    ("genus", "Otiorhynchus (Dorymerus)", "ICZN", {}),
    ("subgenus", "Otiorhynchus (Dorymerus)", "ICVCN", {})])
def test_a_name_that_does_not_fit_its_rank_is_refused(rank, name, code, columns):
    chain, error, _ = _chain(rank, name, code, **columns)
    assert chain is None and rank in error
    assert name not in error                                # one line per reason, not one per name


@pytest.mark.parametrize("rank, name", [
    ("", "Otiorhynchus (Dorymerus) cf. sulcatus"), ("subgenus", "Otiorhynchus (Dorymerus) sp."),
    ("genus", "Otiorhynchus cf. sulcatus"), ("tribe", "Otiorhynchini indet."),
    ("variety", "Quercus robur var. pilosa"), ("species", "Quercus robur f. pilosa"),
    ("", "Quercus robur L. subsp. pedunculiflora (K.Koch) Menitsky"), ("", "Quercus robur L. f. pilosa"),
    ("", "Carabus granulatus Linnaeus, 1758 cf."), ("", "Otiorhynchus sp"), ("genus", "Otiorhynchus Sp."),
    ("", "Otiorhynchus cf sulcatus"), ("", "Quercus robur var pilosa"),
    ("", "Quercus robur var.pilosa"), ("", "Quercus robur f.pilosa"), ("", "Otiorhynchus sp.1"),
    ("genus", "Otiorhynchus cf.sulcatus"), ("genus", "Quercus sect. Cerris"), ("genus", "Otiorhynchus sulcatus?")])
def test_doubt_is_not_taken_for_the_author(rank, name):
    chain, error, _ = _chain(rank, name, "ICN" if name.startswith("Q") else "ICZN")
    assert chain is None and "qualifier" in error


@pytest.mark.parametrize("rank, name, leaf, author", [
    ("family", "CURCULIONIDAE", "Curculionidae", None),     # never a second one in capitals
    ("genus", "Forbicina de Geer, 1774", "Forbicina", "de Geer, 1774"),
    ("species", "Carabus granulatus F., 1775", "Carabus granulatus", "F., 1775"),
    ("species", "Carabus violaceus de Geer", "Carabus violaceus", "de Geer"),
    ("species", "Rosa agrestis Ser.", "Rosa agrestis", "Ser."),
    ("species", "Salix aegyptiaca L. f. ex Willd.", "Salix aegyptiaca", "L. f. ex Willd."),
    ("species", "Rosa gigantea (Hook.f.) K.Koch", "Rosa gigantea", "(Hook.f.) K.Koch")])
def test_name_and_author_are_told_apart(rank, name, leaf, author):
    chain, error, _ = _chain(rank, name)
    assert error is None and (chain[-1]["name"], chain[-1]["authorship"]) == (leaf, author)


def test_a_family_column_in_capitals_makes_no_second_family():
    chain, error, _ = _chain("species", "Otiorhynchus sulcatus", family="CURCULIONIDAE")
    assert error is None and chain[0]["name"] == "Curculionidae"


def test_an_inferred_rank_must_exist_in_the_code():
    assert _chain("", "Genus (Subgenus)", "ICVCN")[0] is None
