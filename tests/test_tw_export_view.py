"""What the export says is in its way (pure), and that nothing is lost."""
from datetime import datetime

from app.services.dwc_export import ExportResult
from app.services.tw_export_preview import ExportPreview
from app.services.tw_sync import NameCheck, TwCandidate
from app.ui.tw_export_view import exported_line, plan_is_current, problems


def _preview(**kw):
    d = dict(ready=(), name_blocked=(), rejected=(), blocking_names=(), term_problems=(), terms_error=None,
             already_on_tw=0, withheld=0, can_export=False, block_reasons=())
    return ExportPreview(**{**d, **kw})


def _result(**kw):
    d = dict(tsv="", written=(), withheld=(), redacted=(), refused=(), preparations_used=(), row_count=0)
    return ExportResult(**{**d, **kw})


def _check(tid, status, *candidates):
    return NameCheck(tid, "Curculio glandium", "Marsham, 1802", "species", status, None, tuple(candidates), (), None, None)


def _cand(author):
    return TwCandidate(taxon_name_id=1, cached="Curculio glandium", authorship=author, rank="species", is_valid=True,
                       valid_taxon_name_id=None, nomenclatural_code="iczn")


def _all(preview, result=None):
    return problems(preview, result or _result())


def test_names_say_what_is_wrong_and_how_many_specimens_wait():
    p = _preview(name_blocked=(("A", "x"), ("B", "x"), ("C", "x")), waiting={1: 2, 2: 1},
                 blocking_names=(_check(1, "missing"), _check(2, "ambiguous", _cand("Marsham, 1802"), _cand("Fabricius, 1792"))))
    one, two = _all(p)
    assert one.text == "<i>Curculio glandium</i> Marsham, 1802 is not on TaxonWorks"
    assert (one.sub, one.action) == ("2 collection objects", "create")
    assert "has 2 matches" in two.text and "Fabricius, 1792" in two.sub
    assert (two.action, two.target) == ("taxon", 2)


def test_a_failed_lookup_is_never_called_missing():
    (fix,) = _all(_preview(blocking_names=(_check(1, "error"),)))
    assert "could not be looked up" in fix.text and "not on TaxonWorks" not in fix.text
    assert fix.action == "recheck"


def test_every_other_reason_has_its_own_line():
    p = _preview(rejected=(("X-1", ("sex: whitespace",)),), term_problems=(("Habitat", "not verified"),),
                 terms_error="no answer", unchecked_taxa=(7,))
    fixes = _all(p, _result(annotation_blocked=(("Trap", "wrong server"),)))
    assert [f.action for f in fixes] == ["recheck", "specimen", "terms", "terms", "recheck"]
    assert fixes[1].target == "X-1" and fixes[1].sub == "sex: whitespace"


def test_a_problem_many_share_is_said_once():
    fixes = _all(_preview(rejected=(("A", ("occurrenceID: the collection has no institutionCode; set it", "sex: x")),
                                    ("B", ("occurrenceID: the collection has no institutionCode; set it", "sex: x")))))
    assert [(f.text, f.action) for f in fixes] == [
        ("The collection has no institutionCode", "collection"),
        ("2 collection objects have a value TaxonWorks would reject", "specimens")]
    assert fixes[0].sub == "2 collection objects" and fixes[1].target == ("A", "B")


def test_an_unknown_reason_is_shown_as_it_is_and_none_is_none():
    assert [f.text for f in _all(_preview(block_reasons=("Nothing new to export",)))] == ["Nothing new to export"]
    assert _all(_preview(ready=("A",), can_export=True)) == []


def test_exported_line():
    assert exported_line(datetime(2026, 10, 23, 9, 5), 1) == "File with 1 collection object saved at 09:05"


def test_plan_is_current_only_when_nothing_changed_during_the_check():
    assert plan_is_current(3, 3) and not plan_is_current(3, 4)


def test_a_missing_code_is_one_problem_also_with_moved_objects():
    own, moved = ("occurrenceID: occurrenceID cannot be formed because the collection has no institutionCode; set it",
                  "institutionCode: the collection it is in has no institutionCode; set it")
    first = "occurrenceID: occurrenceID cannot be formed because the collection that gave its first number has no codes; set it"
    fixes = _all(_preview(rejected=(("A", (own,)), ("B", (moved,)), ("C", (first,)))))
    assert "The collection has no institutionCode" in str(fixes[0]) and "2 collection objects" in str(fixes[0])
    assert len(fixes) == 2 and "first number" in str(fixes[1])                  # another collection: said in full
