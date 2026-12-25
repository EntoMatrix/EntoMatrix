"""Pure helpers of the TaxonWorks Export step (no DB, no NiceGUI page)."""
from datetime import datetime

from app.services.tw_export_preview import ExportPreview
from app.ui.tw_export_view import exported_line, heading_slots, plan_is_current


def _preview(*, ready=(), name_blocked=(), rejected=()):
    return ExportPreview(
        ready=tuple(ready), name_blocked=tuple(name_blocked), rejected=tuple(rejected),
        blocking_names=(), term_problems=(), terms_error=None, already_on_tw=0,
        withheld=0, can_export=bool(ready), block_reasons=())


def test_heading_slots_always_three_in_order():
    # Spec D6 variety B: every heading keeps its slot, even when empty.
    assert heading_slots(_preview()) == (("ready", 0), ("names", 0), ("rejected", 0))


def test_heading_slots_counts():
    p = _preview(ready=("A", "B"), name_blocked=(("C", "missing on TaxonWorks"),),
                 rejected=(("D", ("sex: x",)), ("E", ("sex: y",)), ("F", ("sex: z",))))
    assert heading_slots(p) == (("ready", 2), ("names", 1), ("rejected", 3))


def test_exported_line():
    at = datetime(2026, 10, 23, 9, 5, 41)
    assert exported_line(at, 12, "taxonworks_export_20261023_0905.tsv") == \
        "✓ Exported 09:05 · 12 specimens · taxonworks_export_20261023_0905.tsv"
    assert exported_line(at, 1, "f.tsv") == "✓ Exported 09:05 · 1 specimen · f.tsv"


def test_plan_is_current_only_when_nothing_changed_during_the_check():
    # A scope/collection change or a save during the Check bumps the generation; the
    # finished Check's plan must then not arm the Export button.
    assert plan_is_current(3, 3)
    assert not plan_is_current(3, 4)


def test_render_states_every_heading_and_a_vanished_row():
    """Smoke: renders without a DB, keeps all three slots, puts the reason and the
    rejected message under their rows, and states a row it could not load."""
    from nicegui import ui
    from app.services.dwc_export import ExportResult
    from app.ui.tw_export_view import render_export_preview, render_summary

    p = ExportPreview(
        ready=(), name_blocked=(("C-1", "missing on TaxonWorks"),),
        rejected=(("C-2", ("sex: whitespace",)),), blocking_names=(), term_problems=(),
        terms_error=None, already_on_tw=4, withheld=2, can_export=False,
        block_reasons=("x",))
    result = ExportResult(tsv="", written=(), withheld=(), redacted=(), refused=(),
                          preparations_used=(), row_count=0)
    with ui.card() as card:
        render_summary(p, result)
        render_export_preview(p, rows={})
    texts = [getattr(e, "text", "") for e in card.descendants()]
    assert "Ready to export" in texts and "none" in texts
    assert "Name blocks export (1)" in texts
    assert "Value TaxonWorks would reject (1)" in texts
    assert "missing on TaxonWorks" in texts and "sex: whitespace" in texts
    assert "C-1 — no longer in the local database" in texts
    assert "4 already on TaxonWorks" in texts and "2 withheld" in texts
    assert "1 value TaxonWorks would reject" in texts
    assert not any(t.startswith("1 values") or t.startswith("1 names") for t in texts)
