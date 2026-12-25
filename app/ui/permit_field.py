"""The field "permits / projects" (#180): several values, chosen from the existing ones.

In Digitize it can be locked for the next specimens, like the collection of another
collection's specimen: the same look, the lock vibrates after a save, and it opens when the
mode changes. The field is hidden until there is a permit or project at all.
"""
from __future__ import annotations

from nicegui import ui

from app.services import permits

LABEL = "permits / projects"


def shake(button) -> None:
    """Rattle a lock's icon: "this is locked"."""
    ui.run_javascript(f"""setTimeout(() => {{
        const icon = getElement({button.id})?.$el.querySelector('.q-icon');
        if (!icon || matchMedia('(prefers-reduced-motion: reduce)').matches) return;
        icon.animate([0, -13, 13, -13, 13, -8, 0].map((r, i) => ({{
            transform: `translateX(${{Math.sign(r) * (i < 5 ? 3 : 1)}}px) rotate(${{r}}deg)`}})),
            700);
    }}, 100)""")


def permit_options(session_factory) -> dict[int, str]:
    with session_factory() as s:
        return {c.id: c.title + (" (ended)" if c.has_ended else "")
                for c in map(permits.conditions, permits.list_permits(s))}


def build_permit_field(session_factory, *, lockable: bool = False, initial=()) -> dict:
    """Render the field. Returns get_ids / reset / has_content / refresh, and with
    ``lockable`` also locked_names / shake / unlock."""
    lock = [False]
    with ui.element("div").classes("lock-in w-full min-w-0") as box:
        select = ui.select(permit_options(session_factory), label=LABEL, multiple=True,
                           with_input=True, value=[]) \
            .props("outlined dense use-chips").classes("w-full permit-select")
        with select.add_slot("no-option"):
            ui.label("No such permit or project").classes("text-sm p-2")
        lock_btn = None
        if lockable:
            lock_btn = ui.button(icon="lock_open").props("flat dense round size=sm tabindex=-1") \
                .on("click.stop", lambda: _toggle_lock())
            with lock_btn:
                tip = ui.tooltip("")
            box.on("click", lambda: lock[0] and shake(lock_btn))
    loaded = [i for i in initial if i in select.options]
    select.set_value(loaded)

    def _show() -> None:
        box.set_visibility(bool(select.options))
        if lock_btn is not None:
            lock_btn.set_visibility(bool(select.value))

    def _set_lock(on: bool) -> None:
        lock[0] = on
        if lock_btn is None:
            return
        select.props("readonly" if on else "", remove="" if on else "readonly")
        lock_btn.props(f"icon={'lock' if on else 'lock_open'} "
                       f'aria-label="{"Unlock" if on else "Lock"} permits"')
        tip.set_text("Locked: every specimen is added to these. Click to unlock." if on
                     else "Add the next specimens to these as well")
        box.classes(**{"add" if on else "remove": "field-locked"})

    def _toggle_lock() -> None:
        _set_lock(not lock[0])
        if lock[0]:
            shake(lock_btn)

    def refresh() -> None:
        """Follow new, renamed and deleted permits."""
        now = permit_options(session_factory)
        if now == select.options:
            return
        gone = [select.options[i] for i in select.value if i not in now]
        select.set_options(now, value=[i for i in select.value if i in now])
        if gone:
            ui.notify(f"No longer exists: {', '.join(gone)}", type="warning")
        if not select.value:
            _set_lock(False)
        _show()

    def reset() -> None:
        if not lock[0]:
            select.set_value([])

    select.on_value_change(lambda _: _show())
    _set_lock(False)
    _show()
    ui.timer(2.0, refresh)
    return {
        "loaded": loaded,           # what the form was opened with (permits.set_added)
        "get_ids": lambda: list(select.value or []),
        "reset": reset,
        "refresh": refresh,
        "has_content": lambda: bool(select.value) and not lock[0],     # locked = carried over
        "locked_names": lambda: [select.options[i] for i in select.value] if lock[0] else [],
        "shake": lambda: lock[0] and shake(lock_btn),
        "unlock": lambda: _set_lock(False),
    }
