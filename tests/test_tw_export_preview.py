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
    p = build_export_preview(_result(written=("A1", "A2")), taxon_of={"A1": 1, "A2": 2},
                             name_checks=[_nc(1, "match"), _nc(2, "match")],
                             term_checks=[], terms_error=None, already_on_tw=3)
    assert p.ready == ("A1", "A2") and p.can_export and p.block_reasons == ()
    assert p.already_on_tw == 3


def test_name_block_lists_real_reason_and_blocks_all():
    p = build_export_preview(_result(written=("A1", "A2")), taxon_of={"A1": 1, "A2": 2},
                             name_checks=[_nc(1, "ambiguous"), _nc(2, "match")],
                             term_checks=[], terms_error=None, already_on_tw=0)
    assert p.name_blocked == (("A1", "several matches on TaxonWorks"),)
    assert p.ready == ("A2",) and not p.can_export
    assert p.block_reasons == ("1 name blocks the export",)


def test_error_status_is_never_called_missing():
    p = build_export_preview(_result(written=("A1",)), taxon_of={"A1": 1},
                             name_checks=[_nc(1, "error")], term_checks=[],
                             terms_error=None, already_on_tw=0)
    assert p.name_blocked == (("A1", "lookup failed — re-run the Check"),)


def test_rejected_value_blocks_whole_export():
    r = _result(written=("A2",), refused=(RowProblem("A1", "eventDate", "bad date"),))
    p = build_export_preview(r, taxon_of={"A1": 1, "A2": 2},
                             name_checks=[_nc(1, "match"), _nc(2, "match")],
                             term_checks=[], terms_error=None, already_on_tw=0)
    assert p.rejected == (("A1", ("eventDate: bad date",)),)
    assert p.ready == ("A2",) and not p.can_export
    assert p.block_reasons == ("1 value TaxonWorks would reject blocks the export",)


def test_specimen_with_both_problems_is_under_both():
    r = _result(written=(), refused=(RowProblem("A1", "eventDate", "bad date"),))
    p = build_export_preview(r, taxon_of={"A1": 1}, name_checks=[_nc(1, "missing")],
                             term_checks=[], terms_error=None, already_on_tw=0)
    assert [c for c, _ in p.name_blocked] == ["A1"] and [c for c, _ in p.rejected] == ["A1"]


def test_name_of_other_taxon_is_ignored():
    p = build_export_preview(_result(written=("A1",)), taxon_of={"A1": 1},
                             name_checks=[_nc(1, "match"), _nc(9, "missing")],
                             term_checks=[], terms_error=None, already_on_tw=0)
    assert p.blocking_names == () and p.can_export


def test_terms_not_checked_blocks():
    p = build_export_preview(_result(written=("A1",), annotation_columns=(object(),)),
                             taxon_of={"A1": 1}, name_checks=[_nc(1, "match")],
                             term_checks=None, terms_error="timeout", already_on_tw=0)
    assert not p.can_export
    assert p.block_reasons == (
        "Annotation terms could not be checked: timeout — re-run the Check",)


def test_failed_term_check_blocks():
    p = build_export_preview(_result(written=("A1",)), taxon_of={"A1": 1},
                             name_checks=[_nc(1, "match")],
                             term_checks=[TermCheck("TW:Tag:x", "x", False, "renamed")],
                             terms_error=None, already_on_tw=0)
    assert p.term_problems == (("x", "renamed"),) and not p.can_export
    assert p.block_reasons == ("1 annotation term(s) block the export",)


def test_blocked_annotation_terms_from_the_export_count():
    p = build_export_preview(_result(written=("A1",), annotation_blocked=(("t", "unlinked"),)),
                             taxon_of={"A1": 1}, name_checks=[_nc(1, "match")],
                             term_checks=[], terms_error=None, already_on_tw=0)
    assert p.block_reasons == ("1 annotation term(s) block the export",)


def test_nothing_new_to_export():
    p = build_export_preview(_result(written=()), taxon_of={}, name_checks=[],
                             term_checks=[], terms_error=None, already_on_tw=5)
    assert p.block_reasons == ("Nothing new to export",) and not p.can_export


def test_plural_wording_and_withheld_count():
    p = build_export_preview(_result(written=("A1", "A2"), withheld=(("A3", ("x",)),)),
                             taxon_of={"A1": 1, "A2": 2},
                             name_checks=[_nc(1, "missing"), _nc(2, "missing")],
                             term_checks=[], terms_error=None, already_on_tw=0)
    assert p.block_reasons == ("2 names block the export",)
    assert p.withheld == 1
