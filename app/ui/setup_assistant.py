"""The setup assistant: a window at the start of a new, empty collection (docs/app_structure.md).

Your name, your collection, TaxonWorks. Nothing is stored before the last step. "Later" puts it off
until the app is started again, or until it is opened in Settings.
"""
from __future__ import annotations

import logging
from dataclasses import replace

from nicegui import ui

import app.services.taxonworks as tw_svc
from app.config import get_config, reload_config, save_config
from app.services import first_setup
from app.ui import dialog_keys, step_keys
from app.ui.controlled_vocab_tab import label_fit_ok
from app.ui.form_section import text_field

_log = logging.getLogger(__name__)
_SOFT = "color:var(--tp-base-soft)"
_put_off = False                        # "Later", until the app is started again

_STEPS = (("person", "Your name"), ("museum", "Your collection"), ("cloud_sync", "TaxonWorks"))
CSS = """<style>
.su-steps { display: flex; gap: 6px; width: 100%; }
.su-step { flex: 1; display: flex; align-items: center; gap: 7px; padding: 0 2px 8px; font-size: .86rem;
           color: var(--tp-base-soft); border-bottom: 3px solid var(--tp-base-border); }
.su-step--done { border-color: var(--tp-success); }
.su-step--on { color: var(--tp-heading); font-weight: 600; border-color: var(--tp-secondary); }
.su-help { font-size: .9rem; line-height: 1.5; color: var(--tp-base-soft); }
.su-help ol { margin: 0; padding-left: 20px; list-style: decimal; } .su-help b { color: var(--tp-base-content); }
</style>"""


def is_due(session_factory) -> bool:
    if _put_off:
        return False
    with session_factory() as s:
        return first_setup.needed(s)


async def open_setup_assistant(session_factory) -> bool:
    """True when it was finished: the page must then be loaded again, it was built without all this."""
    global _put_off
    ui.add_head_html(CSS)
    cfg = get_config()
    at = [0]

    with ui.dialog().props("persistent") as dlg, \
            ui.card().classes("w-[620px] max-w-full gap-4").props('role=dialog aria-label="Setup assistant"'):
        title = ui.label().classes("section-label")
        bar = ui.element("div").classes("su-steps")
        with bar:
            marks = []
            for icon, text in _STEPS:
                with ui.element("div").classes("su-step") as mark:
                    ui.icon(icon, size="18px")
                    ui.label(text)
                marks.append(mark)

        pages = [ui.column().classes("w-full gap-3") for _ in _STEPS]
        with pages[0]:
            ui.label("A few questions, then you can start. Everything can be changed later.") \
                .classes("su-help")
            person = text_field("Your name", placeholder="e.g. Ann Example").classes("w-full")
            ui.label("As it should stand on labels. It is offered with one click where a collector or "
                     "an identifier is asked for, and for your pictures.").classes("su-help")
        with pages[1]:
            collection = text_field("Name of your collection", placeholder="e.g. Ann Example collection") \
                .classes("w-full")
            code = text_field("Abbreviation", placeholder="e.g. AEC").classes("w-full")
            sample = ui.label().classes("su-help")
        with pages[2]:
            ui.html("<b>TaxonWorks</b> is a web workbench for taxonomy, where a project can publish its names and "
                    "collection objects. The app can take names from it and compare your collection with it. "
                    "You do not need it: your collection always stays on this computer.").classes("su-help")
            use_tw = ui.radio({False: "Work without TaxonWorks", True: "Connect to my TaxonWorks project"},
                              value=bool(cfg.taxonworks_enabled))
            with ui.column().classes("w-full gap-3").bind_visibility_from(use_tw, "value"):
                # Where the token is: app/views/projects/show.html.erb and _form.html.erb @ 897f385
                ui.html("<ol><li>Sign in to TaxonWorks and open the page of your <b>project</b>.</li>"
                        "<li>Copy what stands under <b>API Access Token</b>. If it says “None”, someone who may "
                        "edit the project ticks <b>Generate new token</b> there.</li>"
                        "<li>Paste it here.</li></ol>").classes("su-help")
                token = text_field("Project token", value=cfg.tw_token, password=True,
                                   password_toggle_button=True).classes("w-full")
                base = text_field("Address of the server (API)", value=cfg.tw_base).classes("w-full")
                ui.label("Leave the address as it is if you sign in at sfg.taxonworks.org.").classes("su-help")

        problem = ui.label().classes("text-sm w-full").style("color:var(--tp-danger)").props("role=alert")
        with ui.row().classes("w-full items-center gap-2"):
            later = ui.button("Later", on_click=lambda: dlg.submit(False)).props("flat no-caps") \
                .classes(dialog_keys.ESC)
            ui.space()
            untested = ui.button("Save without a connection", on_click=lambda: finish(test=False)) \
                .props("flat no-caps")
            back = ui.button("Back", icon="chevron_left", on_click=lambda: show(at[0] - 1)).props("flat no-caps")
            go = ui.button("Next", on_click=lambda: forward()).props("no-caps unelevated") \
                .classes("btn-save " + dialog_keys.ENTER)
        step_keys.mark("setup", bar, back, go)

    def say(text: str = "") -> None:
        problem.set_text(text)
        problem.set_visibility(bool(text))
        untested.set_visibility(False)

    def show(step: int) -> None:
        at[0] = step
        for i, (page, mark) in enumerate(zip(pages, marks)):
            page.set_visibility(i == step)
            mark.classes(remove="su-step--on su-step--done",
                         add="su-step--on" if i == step else "su-step--done" if i < step else "")
        title.set_text("Welcome to your collection database" if step == 0 else _STEPS[step][1])
        back.set_visibility(step > 0)
        last = step == len(_STEPS) - 1
        go.set_text("Finish" if last else "Next")
        # The arrow keys go from step to step; saving needs the button or Enter.
        go.props(remove="data-steps-next") if last else go.props('data-steps-next="setup"')
        say()
        if step < 2:
            (person, collection)[step].run_method("focus")

    def missing() -> str:
        if at[0] == 0 and not person.value.strip():
            return "Please enter your name."
        if at[0] == 1 and not collection.value.strip():
            return "Please enter a name for your collection."
        if at[0] == 1 and not code.value.strip():
            return "Please enter an abbreviation: every catalog number begins with it."
        if at[0] == 2 and use_tw.value and not (token.value.strip() and base.value.strip()):
            return "Please enter the token and the address, or choose to work without TaxonWorks."
        return ""

    async def forward() -> None:
        if text := missing():
            say(text)
        elif at[0] == 1 and not await label_fit_ok(collection.value, f"{(code.value or '').strip()}-"):
            return
        elif at[0] < len(_STEPS) - 1:
            show(at[0] + 1)
        else:
            await finish(test=use_tw.value)

    async def finish(*, test: bool) -> None:
        say()
        before = None
        go.props("loading")
        buttons = (later, back, go, untested)
        for b in buttons:
            b.disable()
        try:
            if test:
                try:
                    await tw_svc.check_connection(base=base.value.strip(), token=token.value.strip())
                except tw_svc.TaxonWorksUnreachable as exc:
                    say(str(exc))
                    untested.set_visibility(True)
                    return
            wanted = {"tw_on": bool(use_tw.value)}
            if use_tw.value:
                wanted |= {"tw_base": base.value.strip(), "tw_token": token.value.strip()}
            before = reload_config()
            with session_factory() as s, s.begin():
                first_setup.save(s, person=person.value, collection=collection.value, code=code.value)
                save_config(replace(before, **wanted))     # both or, if one is refused, neither
        except Exception as exc:
            _log.warning("Setup not saved", exc_info=True)
            say(f"Not saved: {exc}")
            if before is not None and get_config() != before:   # the database refused at the very end
                try:
                    save_config(before)
                except OSError as again:
                    say(f"Not saved: {exc} The TaxonWorks settings could not be put back: {again}")
            return
        finally:
            go.props(remove="loading")
            for b in buttons:
                b.enable()
        dlg.submit(True)

    def number() -> None:
        sample.set_text("Every catalog number begins with it: "
                        f"{code.value.strip() or 'AEC'}-00001, {code.value.strip() or 'AEC'}-00002 … "
                        "Choose it with care, it is printed on your labels.")

    code.on_value_change(number)
    number()
    for field in (person, collection, code, token, base, use_tw):
        field.on_value_change(lambda: say())
    show(0)
    done = bool(await dlg)
    dlg.delete()
    _put_off = not done
    return done
