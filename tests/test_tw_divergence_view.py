"""The report of the comparison with TaxonWorks: what it says, and that nothing is lost."""
import pytest
from nicegui import ui
from sqlalchemy.orm import sessionmaker

from app.services.tw_divergence import DivergenceReport, Problem, SpecimenDivergence
from app.ui.tw_divergence_view import EMPTY_TEXT, clean_checks, headline, render_divergence_report


def _spec(cn, *kinds, state="diverged", oid=1):
    return SpecimenDivergence(cn, oid, 10, state, tuple(Problem(k, f"{k} line") for k in kinds))


def _report(*specimens, failed=(), notes=()):
    return DivergenceReport(tuple(specimens), tuple(failed), tuple(notes), {})


@pytest.fixture
def draw(engine):
    def _draw(report, state="diverged"):
        opened = []
        with ui.card() as card:
            render_divergence_report(report, session_factory=sessionmaker(engine), label="Coll", state=state,
                                     on_open_catalog_numbers=lambda c, l: opened.append((c, l)))
        els = list(card.descendants())
        return [t for e in els for t in (getattr(e, "text", ""), getattr(e, "content", ""),
                                         e._props.get("label", "")) if t]
    return _draw


def test_headlines():
    assert headline("diverged", 1) == "1 collection object differs"
    assert headline("diverged", 2) == "2 collection objects differ"
    assert headline("synced", 1) == "1 collection object matches"
    assert headline("leaked", 3) == "3 collection objects should not be on TaxonWorks"
    assert headline("leaked", 3, confidential=1) == "3 collection objects should not be on TaxonWorks, 1 of them confidential"
    assert headline("leaked", 1, confidential=1) == "1 collection object should not be on TaxonWorks, confidential here"


def test_a_failed_check_is_not_among_the_clean_ones(draw):
    r = _report(_spec("A", "field"), failed=(("Media", "TaxonWorks did not answer"),))
    assert clean_checks(r) == ["Associations", "Tags and data attributes"]
    texts = draw(r)
    assert "Media could not be checked: TaxonWorks did not answer — run Check again." in texts
    assert "Associations, tags and data attributes: no differences" in texts


def test_a_box_shows_its_specimens_with_every_problem(draw):
    kinds = ("duplicate", "field", "association", "annotation", "media", "not_checked", "confirmed_note")
    r = _report(_spec("A", *kinds), _spec("B", "leaked", state="leaked"),
                _spec("C", "not_checked", state="not_fully_checked"),
                _spec("D", "confirmed_note", state="synced"), _spec("E", state="synced"), notes=("a note",))
    for state, cn, head in (("diverged", "A", "1 collection object differs"),
                            ("leaked", "B", "1 collection object should not be on TaxonWorks"),
                            ("not_fully_checked", "C", "1 collection object not fully checked. Run Check again."),
                            ("synced", "D", "2 collection objects match")):
        texts = draw(r, state)
        assert head in texts and "a note" in texts
        assert [c for c in "ABCDE" if f"{c} — no longer in the local database" in texts] == [cn]
    assert all(f"{k} line" in draw(r) for k in kinds)
    assert "1 collection object matches, with a note" in draw(r, "synced")


def test_a_field_shows_both_values_and_is_escaped(draw):
    p = Problem("field", "x", field="sex", here="", there="<b>Adult</b>")
    html = " ".join(draw(_report(SpecimenDivergence("A", 1, 10, "diverged", (p,)))))
    assert "empty" in html and "&lt;b&gt;Adult&lt;/b&gt;" in html and "<b>" not in html


def test_names_in_a_sentence_are_italic(draw):
    p = Problem("association", "host differs: Feeds on → here Quercus robur L., TaxonWorks Quercus <x>",
                names=("Quercus robur L.", "Quercus"))
    html = " ".join(draw(_report(SpecimenDivergence("A", 1, 10, "diverged", (p,)))))
    from app.ui.tw_divergence_view import _name_html
    assert _name_html("Curculionidae Latreille, 1802") == "Curculionidae Latreille, 1802"
    assert _name_html("Otiorhynchus (Arammichnus) hystrix (Gyllenhal, 1834)").endswith("</i> (Gyllenhal, 1834)")
    assert "<i>Quercus robur</i> L." in html and "&lt;x&gt;" in html


def test_nothing_compared_is_not_no_differences(draw):
    texts = draw(_report())
    assert EMPTY_TEXT in texts and not any("no differences" in t for t in texts)
