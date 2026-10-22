"""Pure helpers of the grouped TaxonWorks compare report (no DB, no NiceGUI page)."""
from app.services.tw_divergence import (
    DivergenceReport, Problem, SpecimenDivergence)
from app.ui.tw_divergence_view import heading_text, quiet_line


def _spec(cn, *kinds, state="diverged"):
    return SpecimenDivergence(cn, 1, 10, state, tuple(Problem(k, "x") for k in kinds))


def _report(*specimens, failed=()):
    return DivergenceReport(tuple(specimens), tuple(failed), (), {})


def test_heading_text():
    assert heading_text("duplicate", 2) == "Duplicate catalog numbers on TaxonWorks (2)"
    assert heading_text("leaked", 1) == "Leaked (1)"
    assert heading_text("field", 3) == "Field differs (3)"
    assert heading_text("association", 4) == "Associations (4)"
    assert heading_text("annotation", 5) == "Tags and data attributes (5)"
    assert heading_text("media", 6) == "Media (6)"
    assert heading_text("not_checked", 7) == "Not fully checked (7) — re-run the Check"
    assert heading_text("confirmed_note", 8) == "Confirmed with notes (8)"


def test_quiet_line_lists_empty_red_kinds():
    r = _report(_spec("A", "duplicate"), _spec("B", "field", "association"))
    assert quiet_line(r) == "Tags and data attributes · Media — no differences"


def test_quiet_line_names_every_red_kind_when_nothing_differs():
    r = _report(_spec("A", state="synced"))
    assert quiet_line(r) == (
        "Duplicate catalog numbers on TaxonWorks · Field differs · Associations · "
        "Tags and data attributes · Media — no differences")


def test_quiet_line_empty_when_every_red_kind_has_specimens():
    r = _report(_spec("A", "duplicate", "field", "association", "annotation", "media"))
    assert quiet_line(r) == ""


def test_quiet_line_never_claims_no_differences_for_a_failed_kind():
    # D10 / anti-goal: a kind that could not be checked has no specimens under it, but
    # "no differences" would be a false claim — it is stated by the red banner instead.
    r = _report(_spec("A", "field"),
                failed=(("Associations", "TaxonWorks did not answer"),
                        ("Media", "TaxonWorks did not answer")))
    assert quiet_line(r) == ("Duplicate catalog numbers on TaxonWorks · "
                             "Tags and data attributes — no differences")


def test_render_builds_every_heading_and_banner(engine):
    """Smoke: the whole view renders against a real (temp) schema without raising, and
    states a failed sub-check and a vanished specimen instead of dropping them."""
    from nicegui import ui
    from sqlalchemy.orm import sessionmaker
    from app.ui.tw_divergence_view import render_divergence_report

    kinds = ("duplicate", "leaked", "field", "association", "annotation", "media",
             "not_checked", "confirmed_note")
    specs = [SpecimenDivergence(f"X-{i}", 900000 + i, None if k == "duplicate" else 77,
                                "diverged", (Problem(k, f"{k} line", tw_url="u",
                                                     privacy=k == "leaked"),))
             for i, k in enumerate(kinds)]
    r = DivergenceReport(tuple(specs), (("Media", "TaxonWorks did not answer"),),
                         ("a note",), {})
    opened = []
    with ui.card() as card:
        render_divergence_report(r, session_factory=sessionmaker(engine),
                                 on_open_catalog_numbers=lambda c, l: opened.append((c, l)),
                                 label="Coll")
    texts = [getattr(e, "text", "") for e in card.descendants()]
    assert "Media could not be checked: TaxonWorks did not answer — run Check again." in texts
    for k in kinds:     # the one leaked row is a privacy leak
        assert heading_text(k, 1, confidential=int(k == "leaked")) in texts
    assert "X-2 — no longer in the local database" in texts
    assert "a note" in texts


def test_quiet_line_is_empty_when_nothing_was_compared():
    # #166: nothing on TaxonWorks must not read as "no differences".
    assert quiet_line(_report()) == ""


def test_empty_report_states_nothing_was_compared(engine):
    from nicegui import ui
    from sqlalchemy.orm import sessionmaker
    from app.ui.tw_divergence_view import EMPTY_TEXT, render_divergence_report

    assert EMPTY_TEXT == ("No specimens in scope are on TaxonWorks yet — "
                          "nothing was compared.")
    with ui.card() as card:
        render_divergence_report(_report(), session_factory=sessionmaker(engine),
                                 on_open_catalog_numbers=lambda c, l: None, label="Coll")
    texts = [getattr(e, "text", "") for e in card.descendants()]
    assert EMPTY_TEXT in texts
    assert not any("no differences" in t for t in texts)


def test_leaked_heading_and_badge_count_both_causes(engine):
    # Final review #1: Leaked counts every leaked specimen; the confidential subset is
    # named only when non-zero.
    from nicegui import ui
    from sqlalchemy.orm import sessionmaker
    from app.ui.tw_divergence_view import render_divergence_report

    assert heading_text("leaked", 3, confidential=1) == "Leaked (3) — 1 confidential"
    assert heading_text("leaked", 3, confidential=0) == "Leaked (3)"

    def leak(cn, privacy):
        return SpecimenDivergence(cn, None, 10, "leaked",
                                  (Problem("leaked", "x", privacy=privacy),))
    r = _report(leak("A", True), leak("B", False), leak("C", False))
    with ui.card() as card:
        render_divergence_report(r, session_factory=sessionmaker(engine),
                                 on_open_catalog_numbers=lambda c, l: None, label="Coll")
    texts = [getattr(e, "text", "") for e in card.descendants()]
    assert "3 leaked — 1 confidential" in texts
    assert "Leaked (3) — 1 confidential" in texts

    r2 = _report(leak("B", False))
    with ui.card() as card2:
        render_divergence_report(r2, session_factory=sessionmaker(engine),
                                 on_open_catalog_numbers=lambda c, l: None, label="Coll")
    texts2 = [getattr(e, "text", "") for e in card2.descendants()]
    assert "1 leaked" in texts2 and "Leaked (1)" in texts2
