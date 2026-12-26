"""Pure tests for the export preview (no DB)."""
from app.services.annotation_export import TermCheck
from app.services.dwc_export import ExportResult, RowProblem
from app.services.tw_export_preview import build_export_preview
from app.services.tw_sync import NameCheck


def _result(written=(), refused=(), withheld=(), annotation_blocked=(), **kw):
    return ExportResult(tsv="", written=tuple(written), withheld=tuple(withheld),
                        redacted=(), refused=tuple(refused), preparations_used=(),
                        row_count=len(written), annotation_blocked=tuple(annotation_blocked),
                        **kw)


def _nc(taxon_id, status):
    return NameCheck(taxon_id=taxon_id, local_name="n", local_authorship=None,
                     local_rank="species", status=status, matched=None, candidates=(),
                     notes=(), stored_otu_id=None, otu_id=None)


def test_clean_export_is_ready_and_enabled():
    p = build_export_preview(_result(written=("A1", "A2")), taxa_of={"A1": (1,), "A2": (2,)},
                             name_checks=[_nc(1, "match"), _nc(2, "match")],
                             term_checks=[], terms_error=None, already_on_tw=3)
    assert p.ready == ("A1", "A2") and p.can_export and p.block_reasons == ()
    assert p.already_on_tw == 3


def test_name_block_lists_real_reason_and_blocks_all():
    p = build_export_preview(_result(written=("A1", "A2")), taxa_of={"A1": (1,), "A2": (2,)},
                             name_checks=[_nc(1, "ambiguous"), _nc(2, "match")],
                             term_checks=[], terms_error=None, already_on_tw=0)
    assert p.name_blocked == (("A1", "several matches on TaxonWorks"),)
    assert p.ready == ("A2",) and not p.can_export
    assert p.block_reasons == ("1 name blocks the export",)


def test_error_status_is_never_called_missing():
    p = build_export_preview(_result(written=("A1",)), taxa_of={"A1": (1,)},
                             name_checks=[_nc(1, "error")], term_checks=[],
                             terms_error=None, already_on_tw=0)
    assert p.name_blocked == (("A1", "lookup failed — re-run the Check"),)


def test_rejected_value_blocks_whole_export():
    r = _result(written=("A2",), refused=(RowProblem("A1", "eventDate", "bad date"),))
    p = build_export_preview(r, taxa_of={"A1": (1,), "A2": (2,)},
                             name_checks=[_nc(1, "match"), _nc(2, "match")],
                             term_checks=[], terms_error=None, already_on_tw=0)
    assert p.rejected == (("A1", ("eventDate: bad date",)),)
    assert p.ready == ("A2",) and not p.can_export
    assert p.block_reasons == ("1 value TaxonWorks would reject blocks the export",)


def test_specimen_with_both_problems_is_under_both():
    r = _result(written=(), refused=(RowProblem("A1", "eventDate", "bad date"),))
    p = build_export_preview(r, taxa_of={"A1": (1,)}, name_checks=[_nc(1, "missing")],
                             term_checks=[], terms_error=None, already_on_tw=0)
    assert [c for c, _ in p.name_blocked] == ["A1"] and [c for c, _ in p.rejected] == ["A1"]


def test_name_of_other_taxon_is_ignored():
    p = build_export_preview(_result(written=("A1",)), taxa_of={"A1": (1,)},
                             name_checks=[_nc(1, "match"), _nc(9, "missing")],
                             term_checks=[], terms_error=None, already_on_tw=0)
    assert p.blocking_names == () and p.can_export


def test_terms_not_checked_blocks():
    p = build_export_preview(_result(written=("A1",), annotation_columns=(object(),)),
                             taxa_of={"A1": (1,)}, name_checks=[_nc(1, "match")],
                             term_checks=None, terms_error="timeout", already_on_tw=0)
    assert not p.can_export
    assert p.block_reasons == (
        "Annotation terms could not be checked: timeout — re-run the Check",)


def test_failed_term_check_blocks():
    p = build_export_preview(_result(written=("A1",)), taxa_of={"A1": (1,)},
                             name_checks=[_nc(1, "match")],
                             term_checks=[TermCheck("TW:Tag:x", "x", False, "renamed")],
                             terms_error=None, already_on_tw=0)
    assert p.term_problems == (("x", "renamed"),) and not p.can_export
    assert p.block_reasons == ("1 annotation term(s) block the export",)


def test_blocked_annotation_terms_from_the_export_count():
    p = build_export_preview(_result(written=("A1",), annotation_blocked=(("t", "unlinked"),)),
                             taxa_of={"A1": (1,)}, name_checks=[_nc(1, "match")],
                             term_checks=[], terms_error=None, already_on_tw=0)
    assert p.block_reasons == ("1 annotation term(s) block the export",)


def test_nothing_new_to_export():
    p = build_export_preview(_result(written=()), taxa_of={}, name_checks=[],
                             term_checks=[], terms_error=None, already_on_tw=5)
    assert p.block_reasons == ("Nothing new to export",) and not p.can_export


def test_plural_wording_and_withheld_count():
    p = build_export_preview(_result(written=("A1", "A2"), withheld=(("A3", ("x",)),)),
                             taxa_of={"A1": (1,), "A2": (2,)},
                             name_checks=[_nc(1, "missing"), _nc(2, "missing")],
                             term_checks=[], terms_error=None, already_on_tw=0)
    assert p.block_reasons == ("2 names block the export",)
    assert p.withheld == 1


# ── Final review: unchecked names fail closed; earlier export files block ────────────
from datetime import datetime  # noqa: E402


def test_taxon_without_a_name_check_is_name_blocked_never_ready():
    # A taxon the Check did not look up (e.g. a determination changed mid-Check) must
    # never reach Ready.
    p = build_export_preview(_result(written=("A1", "A2")), taxa_of={"A1": (1,), "A2": (7,)},
                             name_checks=[_nc(1, "match")], term_checks=[],
                             terms_error=None, already_on_tw=0)
    assert p.name_blocked == (("A2", "not checked — re-run the Check"),)
    assert p.ready == ("A1",) and not p.can_export
    assert p.unchecked_taxa == (7,)
    assert p.n_blocking_names == 1
    assert p.block_reasons == ("1 name blocks the export",)


def test_unchecked_and_blocking_names_count_together():
    p = build_export_preview(_result(written=("A1", "A2")), taxa_of={"A1": (1,), "A2": (7,)},
                             name_checks=[_nc(1, "missing")], term_checks=[],
                             terms_error=None, already_on_tw=0)
    assert p.block_reasons == ("2 names block the export",)


def test_specimen_in_an_earlier_file_blocks_but_may_be_overridden():
    at = datetime(2026, 10, 23, 9, 5)
    p = build_export_preview(
        _result(written=("A1", "A2")), taxa_of={"A1": (1,), "A2": (1,)},
        name_checks=[_nc(1, "match")], term_checks=[], terms_error=None, already_on_tw=0,
        previously_exported={"A1": ("taxonworks_export_20261023_0905.tsv", at)})
    assert not p.can_export and p.can_export_anyway
    assert p.ready == ("A1", "A2")
    assert p.exported_files == ("taxonworks_export_20261023_0905.tsv",)
    assert p.block_reasons == (
        "1 specimen already exported in taxonworks_export_20261023_0905.tsv "
        "(2026-10-23 09:05) and not yet on TaxonWorks — upload that file",)


def test_earlier_files_name_the_newest_and_count_the_rest():
    old, new = datetime(2026, 10, 1, 8, 0), datetime(2026, 10, 23, 9, 5)
    p = build_export_preview(
        _result(written=("A1", "A2", "A3")), taxa_of={"A1": (1,), "A2": (1,), "A3": (1,)},
        name_checks=[_nc(1, "match")], term_checks=[], terms_error=None, already_on_tw=0,
        previously_exported={"A1": ("old.tsv", old), "A2": ("new.tsv", new),
                             "A3": ("new.tsv", new)})
    assert p.block_reasons == (
        "3 specimens already exported in new.tsv (2026-10-23 09:05) and not yet on "
        "TaxonWorks — upload that file (and 1 more file)",)
    assert p.exported_files == ("new.tsv", "old.tsv")


def test_hard_block_wins_over_override():
    at = datetime(2026, 10, 23, 9, 5)
    p = build_export_preview(
        _result(written=("A1",)), taxa_of={"A1": (1,)}, name_checks=[_nc(1, "missing")],
        term_checks=[], terms_error=None, already_on_tw=0,
        previously_exported={"A1": ("f.tsv", at)})
    assert not p.can_export and not p.can_export_anyway


def test_unreadable_earlier_file_blocks_loudly():
    p = build_export_preview(
        _result(written=("A1",)), taxa_of={"A1": (1,)}, name_checks=[_nc(1, "match")],
        term_checks=[], terms_error=None, already_on_tw=0,
        archive_errors=(("bad.tsv", "no catalogNumber column"),))
    assert not p.can_export and p.can_export_anyway
    assert p.block_reasons == (
        "Could not read the earlier export bad.tsv: no catalogNumber column — it may "
        "already hold these specimens",)


def test_a_type_is_blocked_by_the_name_it_is_the_type_of():
    p = build_export_preview(_result(written=("A1", "A2")), taxa_of={"A1": (1, 7), "A2": (1,)},
                             name_checks=[_nc(1, "match"), _nc(7, "missing")], term_checks=[],
                             terms_error=None, already_on_tw=0)
    assert p.ready == ("A2",) and [cn for cn, _ in p.name_blocked] == ["A1"] and not p.can_export


def test_an_original_combination_is_enough_for_a_type_but_not_for_an_identification():
    from dataclasses import replace
    checks = [_nc(1, "match"), replace(_nc(7, "missing"), is_original_combination=True)]

    def build(taxa_of):
        return build_export_preview(_result(written=tuple(taxa_of)), taxa_of=taxa_of, name_checks=checks,
                                    term_checks=[], terms_error=None, already_on_tw=0)
    assert build({"A1": (1, 7)}).can_export
    p = build({"A1": (1, 7), "A2": (7,)})
    assert p.ready == ("A1",) and [c.taxon_id for c in p.blocking_names] == [7]
    checks.append(_nc(2, "missing"))
    assert build({"A1": (2, 7), "A2": (7,)}).waiting == {2: 1, 7: 1}        # 7 blocks only A2


def test_the_check_sees_an_original_combination(monkeypatch):
    import asyncio
    from app.services import tw_sync
    row = {"id": 5, "cached": "Otiorhynchus armadillo", "cached_original_combination": "Curculio armadillo",
           "type": "Protonym", "rank": "species"}
    rows = [row]

    async def fetch(_name):
        return rows
    monkeypatch.setattr(tw_sync.tw, "fetch_taxon_names_exact", fetch)
    ask = lambda: asyncio.run(tw_sync._exact_candidates("Curculio armadillo"))      # noqa: E731
    assert ask() == ([], True)
    rows.append({**row, "id": 6})           # two of them: the importer cannot choose either
    assert ask() == ([], False)


def test_a_type_name_with_subgenus_is_looked_up_without_it(session, monkeypatch):
    import asyncio
    from app.models import Taxon
    from app.services import tw_sync
    now = "2026-01-01"
    parent = None
    for element, rank in (("Curculio", "genus"), ("Curculio", "subgenus"), ("armadillo", "species")):
        parent = Taxon(scientific_name=element, name_element=element, taxon_rank=rank, nomenclatural_code="ICZN",
                       parent_name_usage_id=parent and parent.id, created_at=now, updated_at=now)
        session.add(parent)
        session.flush()

    async def fetch(name):
        return [{"id": 5, "cached": "Otiorhynchus armadillo", "cached_original_combination": "Curculio armadillo",
                 "type": "Protonym", "rank": "species"}] if name == "Curculio armadillo" else []
    monkeypatch.setattr(tw_sync.tw, "fetch_taxon_names_exact", fetch)
    (check,) = asyncio.run(tw_sync.check_names(session, [parent]))
    assert (check.local_name, check.status, check.is_original_combination) == \
        ("Curculio (Curculio) armadillo", "missing", True)
