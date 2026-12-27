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


# What an entry is called and its icon, wherever permits and projects are told apart.
KINDS = {None: ("Permit or project?", "Permit or project?", "help_outline"),
         permits.PERMIT: ("Permit", "Permits", "gavel"),
         permits.PROJECT: ("Project", "Projects", "folder_special")}
_STATUS = {permits.ACTIVE: ("active", "check_circle"), permits.NOT_YET: ("future", "schedule"),
           permits.EXPIRED: ("expired", "event_busy")}

# The heading of a group is part of every choice and shown only at the first of its kind, so
# it is right for a searched list too.
CSS = """<style>
.pm-status { display: inline-flex; align-items: center; gap: 4px; padding: 4px 9px 4px 6px;
             border-radius: 20px; font-size: .74rem; font-weight: 600; line-height: 1;
             white-space: nowrap; color: var(--tp-base-soft); background: var(--tp-base-muted); }
.pm-status .material-icons { font-size: 14px; }
.pm-status--active { color: var(--tp-success); background: color-mix(in srgb, var(--tp-success) 16%, transparent); }
.pm-kind { display: flex; align-items: center; gap: 7px; font-size: .72rem; font-weight: 700;
           letter-spacing: .08em; text-transform: uppercase; color: var(--tp-heading); }
.pm-kind .material-icons { font-size: 17px; color: var(--tp-secondary); }
.pm-opt .pm-kind { display: none; padding: 10px 14px 3px; }
.pm-opt--permit:not(.pm-opt--permit ~ *) > .pm-kind,
.pm-opt--project:not(.pm-opt--project ~ *) > .pm-kind,
.pm-opt--none:not(.pm-opt--none ~ *) > .pm-kind { display: flex; }
.pm-opt .q-item { padding-left: 38px; }
.field-locked .permit-select .q-chip__icon--remove { display: none; }
</style>"""


def kind_html(kind: str | None, *, plural: bool = False) -> str:
    one, many, icon = KINDS[kind]
    return (f'<span class="material-icons" aria-hidden="true">{icon}</span>'
            f'<span>{many if plural else one}</span>')


def status_html(c: permits.Conditions) -> str:
    """"active" or "expired" for a permit with a time frame, else ""."""
    if c.status is None:
        return ""
    look, icon = _STATUS[c.status]
    return (f'<span class="pm-status pm-status--{look}"><span class="material-icons" '
            f'aria-hidden="true">{icon}</span>{c.status}</span>')


def _options(session_factory) -> dict[int, permits.Conditions]:
    with session_factory() as s:
        return {c.id: c for c in map(permits.conditions, permits.list_permits(s))}


class PermitSelect(ui.select):
    """A choice of permits and projects in their two groups; permits say if they are valid."""
    _info: dict = {}

    def __init__(self, session_factory, *, label: str, multiple: bool = False):
        ui.add_head_html(CSS)
        self._factory = session_factory
        self._known = _options(session_factory)
        self._describe()
        super().__init__({i: c.title for i, c in self._known.items()}, label=label,
                         multiple=multiple, with_input=True, value=[] if multiple else None)
        self.add_slot("option", """
            <div :class="'pm-opt pm-opt--' + props.opt.kind">
              <div class="pm-kind"><span class="material-icons">{{ props.opt.icon }}</span>
                <span>{{ props.opt.heading }}</span></div>
              <q-item v-bind="props.itemProps">
                <q-item-section>{{ props.opt.label }}</q-item-section>
                <q-item-section side v-if="props.opt.status">
                  <span :class="'pm-status pm-status--' + props.opt.look"><span
                    class="material-icons">{{ props.opt.status_icon }}</span>{{ props.opt.status }}</span>
                </q-item-section>
              </q-item>
            </div>""")
        if multiple:
            # mousedown.prevent: the field taking the focus would redraw the chip between
            # press and release, and the click on its ✕ would be lost.
            self.add_slot("selected-item", """
                <q-chip dense removable @mousedown.prevent :icon="props.opt.icon" :tabindex="props.tabindex"
                        @remove="props.removeAtIndex(props.index)">{{ props.opt.label }}</q-chip>""")
        with self.add_slot("no-option"):
            ui.label("No such permit or project").classes("text-sm p-2")

    def _describe(self) -> None:
        self._info = {}
        for i, c in self._known.items():
            look, status_icon = _STATUS.get(c.status, ("", ""))
            self._info[i] = {"kind": c.kind or "none", "heading": KINDS[c.kind][1],
                             "icon": KINDS[c.kind][2], "status": c.status or "", "look": look,
                             "status_icon": status_icon}

    def _update_options(self) -> None:
        super()._update_options()
        for option, i in zip(self._props["options"], self._values):
            option.update(self._info[i])

    def _value_to_model_value(self, value):
        model = super()._value_to_model_value(value)
        for chosen in model if isinstance(model, list) else [model] if model else []:
            chosen.update(self._info[self._values[chosen["value"]]])
        return model

    def reload(self) -> list[str] | None:
        """Follow the database. None if nothing changed, else the titles of chosen ones that
        no longer exist (and are no longer chosen)."""
        now = _options(self._factory)
        if now == self._known:
            return None
        chosen = self.value if isinstance(self.value, list) else [self.value] if self.value else []
        gone = [self.options[i] for i in chosen if i not in now]
        self._known = now
        self._describe()
        left = [i for i in chosen if i in now]
        self.set_options({i: c.title for i, c in now.items()},
                         value=left if self.multiple else next(iter(left), None))
        return gone


def build_permit_field(session_factory, *, lockable: bool = False, initial=()) -> dict:
    """Render the field. Returns get_ids / reset / has_content / refresh, and with
    ``lockable`` also locked_names / shake / unlock."""
    lock = [False]
    with ui.element("div").classes("lock-in w-full min-w-0") as box:
        select = PermitSelect(session_factory, label=LABEL, multiple=True) \
            .props("outlined dense use-chips").classes("w-full permit-select")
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
        tip.set_text("Locked: every collection object is added to these. Click to unlock." if on
                     else "Add the next collection objects to these as well")
        box.classes(**{"add" if on else "remove": "field-locked"})

    def _toggle_lock() -> None:
        _set_lock(not lock[0])
        if lock[0]:
            shake(lock_btn)

    def refresh() -> None:
        """Follow new, renamed and deleted permits."""
        gone = select.reload()
        if gone is None:
            return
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
