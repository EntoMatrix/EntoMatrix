"""UI helper for Darwin Core date input fields.

Call attach_date_validation(inp) on any ui.input that holds a DwC date.
On blur, non-ISO values are normalised (e.g. European format → ISO 8601)
and invalid values produce a warning notification. Changes are signalled
with the standard auto_fix_high notification (see design.md §3).
"""
from __future__ import annotations

from datetime import date

from nicegui import ui

from app.services.dates import parse_dwc_date


def append_today_pin(inp, *, visible_when_empty: bool = True) -> None:
    """Add a push_pin button that inserts today's date into a DwC date input, and the ✕
    that empties it (looks like the person field's, whose CSS it uses).

    The Tier-2 one-click default for every dateIdentified field (see design.md →
    Auto-fill tiers). Shared so the standard, records, mounting and plain-label
    forms stay consistent. The full date, not just the year: it is what makes
    identification activity countable per day/month. The determination label still
    prints only the year.
    """
    with inp.add_slot("append"):
        btn = (
            ui.button("", icon="push_pin")
            .props("flat dense round size=xs")
            .tooltip("Insert today's date")
            .on_click(lambda: inp.set_value(date.today().isoformat()))
        )
        if visible_when_empty:
            btn.bind_visibility_from(inp, "value", lambda v: not v)
        ui.html('<span class="pf-clear-btn text-sm" title="Clear">✕</span>') \
            .on("click", lambda _: inp.set_value("")) \
            .bind_visibility_from(inp, "value", bool)


def not_a_full_date(value: str | None, what: str) -> str | None:
    """What to tell the user when a field that needs a day has only a year or a month, which
    ``attach_date_validation`` accepts; None when it is empty or a full date."""
    value = (value or "").strip()
    try:
        if not value or (len(value) == 10 and date.fromisoformat(value)):
            return None
    except ValueError:
        pass
    return f"“{what}” needs a full date, e.g. 2026-04-01"


_FORMAT_HINT = {
    False: "Expected: YYYY, YYYY-MM, YYYY-MM-DD, YYYY/MM/DD, European DD.MM.YYYY / MM.YYYY, or a Roman month (5.VI.1987).",
    True:  "Expected: YYYY-MM-DD, YYYY-MM-DD/YYYY-MM-DD, YYYY/MM/DD, European equivalents, or a Roman month (5.VI.1987).",
}


def attach_date_validation(
    inp: ui.input,
    *,
    allow_interval: bool = False,
    no_future: bool = False,
) -> None:
    """Validate and normalise *inp*.value on blur.

    - Valid ISO 8601: silent, no change.
    - Parseable non-ISO (European format, missing zero-padding, etc.):
      value replaced with ISO form; notification "Normalised: old → new".
    - Unparseable or constraint violated: field wiped, warning with format hint.

    allow_interval=True for eventDate and life-stage dates (a collecting trip really
    does span days); False (default) everywhere else — notably **dateIdentified**, where
    an identification is made on one date and TaxonWorks rejects a range outright
    (migration 0069, ck_td_date_identified_no_interval).
    no_future=True rejects dates after today (use for dateIdentified).
    """
    hint = _FORMAT_HINT[allow_interval]

    def _on_blur(_):
        raw = (inp.value or "").strip()
        if not raw:
            return
        normalised, err = parse_dwc_date(raw, allow_interval=allow_interval, no_future=no_future)
        if err:
            inp.value = ""
            ui.notify(
                f"Invalid date removed — {err}  {hint}",
                icon="auto_fix_high",
                type="warning",
                timeout=8000,
            )
        elif normalised != raw:
            inp.value = normalised
            ui.notify(
                f"Normalised: {raw} → {normalised}",
                icon="auto_fix_high",
                type="info",
                timeout=4000,
            )

    inp.on("blur", _on_blur)
