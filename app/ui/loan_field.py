"""How a loan looks wherever it appears, and the field "loan" in Digitize (#186).

The field is shown for another collection's specimens while there is an open incoming loan.
Choosing one fills in its collection; locked, all contents of the loan can be digitized one
after the other. See docs/loans.md.
"""
from __future__ import annotations

import html

from nicegui import ui

from app.services import loans
from app.ui.permit_field import CSS as KIND_CSS
from app.ui.permit_field import shake

# Name, icon and what it means: a box with an arrow out of it, or into it.
DIRECTIONS = {loans.OUT: ("Outgoing", "output", "You lend specimens to somebody."),
              loans.IN: ("Incoming", "input", "Somebody lends specimens to you.")}
_STATUS = {loans.OPEN: ("active", "schedule"), loans.OVERDUE: ("late", "event_busy"),
           loans.RETURNED: ("done", "check")}

CSS = KIND_CSS + """<style>
.pm-status--late { color: var(--tp-danger); background: color-mix(in srgb, var(--tp-danger) 13%, transparent); }
.loan-io { display: inline-grid; place-items: center; width: 30px; height: 30px; flex: none;
           border-radius: 7px; color: var(--io);
           background: color-mix(in srgb, var(--io) 16%, transparent); }
.loan-io .material-icons { font-size: 20px; }
.loan-io--big { width: 44px; height: 44px; border-radius: 10px; }
.loan-io--big .material-icons { font-size: 29px; }
.loan-io--out { --io: #7c3aed; } .loan-io--in { --io: #0f766e; }
.dark .loan-io--out { --io: #c4b5fd; } .dark .loan-io--in { --io: #5eead4; }
.loan-bar { display: block; height: 6px; border-radius: 3px; overflow: hidden;
            background: var(--tp-base-muted); }
.loan-bar i { display: block; height: 100%; background: var(--tp-secondary); }
.loan-item { display: grid; grid-template-columns: 30px minmax(0, 1fr); gap: 10px; }
.loan-item .pm-mini { grid-template-columns: auto minmax(40px, 1fr); }
.loan-item .pm-mini > :first-child { max-width: none; }
.loan-done { display: grid; grid-template-columns: 1fr auto; gap: 8px; align-items: center;
             padding: 4px 2px 0; font-size: .8rem; color: var(--tp-base-soft); }
</style>"""


def io_html(direction: str, *, big: bool = False) -> str:
    name, icon, _ = DIRECTIONS[direction]
    return (f'<span class="loan-io loan-io--{direction}{" loan-io--big" if big else ""}" '
            f'title="{name}"><span class="material-icons" aria-hidden="true">{icon}</span></span>')


def status_html(v: loans.LoanView) -> str:
    look, icon = _STATUS[v.status]
    return (f'<span class="pm-status pm-status--{look}"><span class="material-icons" '
            f'aria-hidden="true">{icon}</span>{v.status}</span>')


def bar_html(part: int, whole: int) -> str:
    return f'<span class="loan-bar"><i style="width:{min(100, 100 * part / whole):.1f}%"></i></span>'


def digitized_text(v: loans.LoanView) -> str:
    """"12 of 40 digitized"; without a number of specimens only what is there."""
    return f"{v.entered} of {v.expected} digitized" if v.expected else f"{v.entered} digitized"


def build_loan_field(session_factory, *, on_pick) -> dict:
    """Render the field. ``on_pick(view, locked)`` after the user chose a loan or locked it.
    Returns get_id / view / start / clear / reset / refresh / lock state."""
    ui.add_head_html(CSS)
    lock = [False]
    known: dict[int, loans.LoanView] = {}

    with ui.element("div").classes("w-full min-w-0") as box:
        with ui.element("div").classes("lock-in w-full min-w-0") as lock_box:
            select = ui.select({}, label="loan", clearable=True, with_input=True) \
                .props("outlined dense").classes("w-full permit-select")
            lock_btn = ui.button(icon="lock_open").props("flat dense round size=sm tabindex=-1") \
                .on("click.stop", lambda: _toggle())
            with lock_btn:
                tip = ui.tooltip("")
        lock_box.on("click", lambda: lock[0] and shake(lock_btn))
        done = ui.html("").classes("loan-done")

    def view() -> loans.LoanView | None:
        return known.get(select.value)

    def _show() -> None:
        v = view()
        box.set_visibility(bool(known))
        lock_btn.set_visibility(v is not None)
        done.set_visibility(v is not None)
        if v is not None:
            over = v.expected and v.entered > v.expected
            done.set_content((bar_html(v.entered, v.expected) if v.expected else "<span></span>")
                             + f'<span{" class=pm-warn" if over else ""}>{digitized_text(v)}</span>')

    def _set_lock(on: bool) -> None:
        lock[0] = on
        select.props("readonly" if on else "clearable", remove="clearable" if on else "readonly")
        lock_btn.props(f"icon={'lock' if on else 'lock_open'} "
                       f'aria-label="{"Unlock" if on else "Lock"} loan"')
        tip.set_text("Locked: every specimen is added to this loan. Click to unlock." if on
                     else "Digitize the contents of this loan: keep it for the next specimens")
        lock_box.classes(**{"add" if on else "remove": "field-locked"})

    def _toggle() -> None:
        _set_lock(not lock[0])
        if lock[0]:
            shake(lock_btn)
            on_pick(view(), True)

    def _picked() -> None:
        _show()
        if select.value is None:
            _set_lock(False)
        elif not filling[0]:
            on_pick(view(), False)

    filling = [False]

    def refresh() -> None:
        """Follow the database: new loans, returned ones, and how many are digitized."""
        with session_factory() as s:
            now = {v.id: v for v in loans.open_incoming(s)}
        if now == known:
            return
        before = view()
        known.clear()
        known.update(now)
        filling[0] = True
        select.set_options(loans.option_names(list(now.values())),
                           value=select.value if select.value in now else None)
        filling[0] = False
        if before is not None and before.id not in now:
            _set_lock(False)
            with box:           # called from another tab, whose button may be gone by now
                ui.notify(f"The loan “{before.title}” is no longer open.", type="warning")
        _show()

    def clear() -> None:
        _set_lock(False)
        select.set_value(None)

    def start(loan_id: int) -> bool:
        """Choose and lock a loan; False if it is not open any more."""
        refresh()
        if loan_id not in known:
            return False
        select.set_value(loan_id)
        _set_lock(True)
        on_pick(view(), True)
        return True

    select.on_value_change(lambda _: _picked())
    _set_lock(False)
    refresh()
    _show()
    ui.timer(2.0, refresh)
    return {
        "get_id": lambda: select.value,
        "view": view,
        "start": start,
        "clear": clear,
        "reset": lambda: None if lock[0] else clear(),
        "refresh": refresh,
        "unlock": lambda: _set_lock(False),
        "lock": lambda: select.value is not None and _set_lock(True),
        "is_locked": lambda: lock[0],
        "shake": lambda: lock[0] and shake(lock_btn),
        "has_content": lambda: select.value is not None and not lock[0],
    }
