"""Enter presses a dialog's main button and Esc closes it, driven with real key presses."""
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest
from playwright.sync_api import expect, sync_playwright

REPO = Path(__file__).resolve().parents[1]

_SERVER = """
import sys
import time
from nicegui import app as ng_app, ui
from app.ui import dialog_keys
from app.ui.choice_field import build_choice_field
from app.ui.person_field import _NAV_SCRIPT
from app.ui.life_stage_panel import build_life_stage_button
from app.ui.confirm_dialog import choose, confirm
from app.ui.map_picker import add_map_assets, build_map_picker

ng_app.add_static_files('/static', 'app/static')

@ui.page('/')
def page():
    ui.add_head_html(dialog_keys.HEAD_HTML)
    ui.add_head_html(_NAV_SCRIPT)           # as in the app: loaded with the page
    add_map_assets()
    log = ui.label('').props('id=log')
    def say(t): log.set_text(log.text + t + ';')

    def form(persistent=False):
        with ui.dialog().props('persistent' if persistent else '') as dlg, ui.card():
            name = ui.input('name')
            name.on('blur', lambda: name.set_value((name.value or '').strip()))
            ui.textarea('notes')
            ui.select(['one', 'two'], label='pick')
            ui.checkbox('tick')
            ui.button('other', on_click=lambda: say('other'))
            ui.button('Cancel', on_click=dlg.close).classes(dialog_keys.ESC if persistent else '')
            def save():
                say(f'saved[{name.value}]'); dlg.close()
            ui.button('Save', on_click=save).classes(dialog_keys.ENTER)
        dlg.open()

    async def ask():
        say(f"confirm={await confirm(title='Delete?', body='x', action_label='Delete')}")
    async def pending(enter):
        r = await choose(title='Entered', body='x', enter=enter,
                         options=[('skip', 'Skip', 'warning'), ('add', 'Add', 'secondary')])
        say(f'choice={r}')

    def listed():
        with ui.dialog().props('persistent') as dlg, ui.card():
            q = build_choice_field(['cf.', 'aff.'], 'qualifier')
            ui.button('Cancel', on_click=dlg.close).classes(dialog_keys.ESC)
            ui.button('Save', on_click=lambda: (say(f"q={q['get_value']()}"), dlg.close())) \\
                .classes(dialog_keys.ENTER)
        dlg.open()
    ui.button('open-listed', on_click=listed)
    ui.button('lag', on_click=lambda: time.sleep(0.7))     # the server answers late
    def taxon():
        import asyncio
        from app.ui import taxon_search
        async def slow(term):
            await asyncio.sleep(0.8)
            raise RuntimeError('late answer')
        taxon_search.tw_svc.is_configured = lambda: True
        taxon_search.tw_svc.search_taxon_names = slow
        with ui.dialog().props('persistent') as dlg, ui.card():
            taxon_search.build_taxon_search(None, sources=('taxonworks',), placeholder='taxon')
            ui.label('elsewhere')
        dlg.open()
    ui.button('open-taxon', on_click=taxon)
    stages = []
    build_life_stage_button(None, staged=True, staged_store=stages, tooltip='stages')
    ui.button('show-stages', on_click=lambda: say(f"stages={[i['life_stage'] for i in stages]}"))

    ui.button('open-form', on_click=lambda: form())
    ui.button('open-persistent', on_click=lambda: form(True))
    ui.button('open-delete', on_click=ask)
    ui.button('open-choice', on_click=lambda: pending(True))
    ui.button('open-question', on_click=lambda: pending(False))
    picker = build_map_picker(lambda la, lo, u: say(f'unc={u}'))
    ui.button('open-map', on_click=picker['open'])

ui.run(host='127.0.0.1', port=int(sys.argv[1]), show=False, reload=False)
"""


@pytest.fixture(scope="module")
def url(tmp_path_factory):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    log_path = tmp_path_factory.mktemp("keys") / "server.log"
    with log_path.open("w") as log:
        proc = subprocess.Popen([sys.executable, "-c", _SERVER, str(port)],
                                cwd=REPO, stdout=log, stderr=subprocess.STDOUT)
        try:
            deadline = time.monotonic() + 120
            while True:
                with socket.socket() as s:
                    if s.connect_ex(("127.0.0.1", port)) == 0:
                        break
                if proc.poll() is not None or time.monotonic() > deadline:
                    pytest.fail("server did not start:\n" + log_path.read_text())
                time.sleep(0.1)
            yield f"http://127.0.0.1:{port}/"
        finally:
            proc.terminate()
            proc.wait(timeout=10)


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as p:
        b = p.chromium.launch(channel="chromium")
        yield b
        b.close()


@pytest.fixture
def page(browser, url):
    page = browser.new_page()
    page.route("**/*", lambda r: r.continue_() if r.request.url.startswith(url) else r.abort())
    page.goto(url)
    page.wait_for_function("window.did_handshake")
    yield page
    page.close()


def _open(page, name):
    page.get_by_role("button", name=name).click()
    expect(page.locator(".q-dialog")).to_be_visible()
    page.wait_for_timeout(500)


def _log(page, text):
    expect(page.locator("#log")).to_have_text(text)


def test_enter_in_a_field_saves_once_with_the_tidied_value(page):
    _open(page, "open-form")
    page.get_by_label("name").fill("  Curculio ")
    page.keyboard.press("Enter")
    page.keyboard.press("Enter")            # a double press must not save twice
    expect(page.locator(".q-dialog")).to_have_count(0)
    _log(page, "saved[Curculio];")


def test_enter_saves_without_a_focused_field(page):
    _open(page, "open-form")
    page.keyboard.press("Enter")
    _log(page, "saved[];")


def test_enter_keeps_its_own_meaning(page):
    _open(page, "open-form")
    page.get_by_label("notes").fill("a")
    page.keyboard.press("Enter")            # a new line
    page.keyboard.type("b")
    assert page.get_by_label("notes").input_value() == "a\nb"
    page.get_by_label("pick").click()       # an open list
    page.keyboard.press("ArrowDown")
    page.keyboard.press("Enter")
    expect(page.locator(".q-menu")).to_have_count(0)
    page.get_by_label("name").click()
    for _ in range(4):                      # name → notes → pick → tick → other
        page.keyboard.press("Tab")
    page.keyboard.press("Enter")            # the button reached with Tab
    _log(page, "other;")
    expect(page.locator(".q-dialog")).to_be_visible()


@pytest.mark.parametrize("clicked", ["tick", "other"])
def test_enter_after_a_mouse_click_means_done(page, clicked):
    _open(page, "open-form")
    if clicked == "tick":
        page.locator(".q-checkbox").click()
    else:
        page.get_by_role("button", name="other").click()
    page.keyboard.press("Enter")
    _log(page, "saved[];" if clicked == "tick" else "other;saved[];")


@pytest.mark.parametrize("name", ["open-form", "open-persistent"])
def test_esc_closes_without_saving(page, name):
    _open(page, name)
    page.get_by_label("pick").click()
    expect(page.locator(".q-menu")).to_be_visible()
    page.keyboard.press("Escape")           # first the open list only
    expect(page.locator(".q-menu")).to_have_count(0)
    expect(page.locator(".q-dialog")).to_be_visible()
    page.keyboard.press("Escape")
    expect(page.locator(".q-dialog")).to_have_count(0)
    _log(page, "")


def test_enter_never_confirms_a_deletion_or_answers_a_question(page):
    for name, answer in (("open-delete", "confirm=False;"), ("open-question", "choice=None;")):
        _open(page, name)
        page.keyboard.press("Enter")
        page.wait_for_timeout(600)
        expect(page.locator(".q-dialog")).to_be_visible()
        page.keyboard.press("Escape")
        expect(page.locator("#log")).to_contain_text(answer)
        expect(page.locator(".q-dialog")).to_have_count(0)


def test_enter_takes_the_marked_choice(page):
    _open(page, "open-choice")
    page.keyboard.press("Enter")
    _log(page, "choice=add;")


def test_map_closes_with_enter_and_esc(page):
    done = page.get_by_role("button", name="Done")

    def open_map():
        page.get_by_role("button", name="open-map").click()
        expect(page.locator(".leaflet-control-zoom")).to_be_visible()
        page.wait_for_timeout(500)

    open_map()                              # the cursor is in the empty place search
    page.keyboard.press("Enter")
    expect(done).to_be_hidden()
    open_map()
    page.keyboard.press("Escape")
    expect(done).to_be_hidden()
    open_map()
    page.get_by_role("button", name="Region").click()
    page.keyboard.press("Enter")            # done, not "zoom again"
    expect(done).to_be_hidden()

    open_map()
    page.locator(".leaflet-container").click(position={"x": 300, "y": 300})
    page.locator("[id$=uncinput]").fill("1923")
    page.keyboard.press("Enter")            # takes the number and closes
    expect(done).to_be_hidden()
    expect(page.locator("#log")).to_contain_text("unc=1923.0;")

    open_map()                              # in the place search, Enter searches
    page.locator(".leaflet-control-geocoder-icon").click()
    page.locator(".leaflet-control-geocoder input").fill("Wien")
    page.keyboard.press("Enter")
    page.wait_for_timeout(300)
    expect(done).to_be_visible()
    page.keyboard.press("Escape")           # leaves the search ...
    expect(done).to_be_visible()
    page.keyboard.press("Escape")           # ... then the map
    expect(done).to_be_hidden()


def test_enter_does_not_drop_text_that_was_not_picked(page):
    _open(page, "open-listed")
    field = page.get_by_label("qualifier").first
    field.fill("cff")                       # a typo: nothing in the list
    page.keyboard.press("Enter")
    expect(page.get_by_text("“cff” is not in the list")).to_be_visible()
    expect(page.locator(".q-dialog")).to_be_visible()
    _log(page, "")
    field.fill("cf")
    expect(page.locator(".pf-item")).to_be_visible()
    page.keyboard.press("Enter")            # picks
    expect(page.locator(".pf-selected-display")).to_be_visible()
    page.wait_for_timeout(300)
    page.keyboard.press("Enter")            # saves
    _log(page, "q=cf.;")


def test_esc_closes_an_open_pick_list_first(page):
    _open(page, "open-listed")
    page.get_by_label("qualifier").first.click()
    expect(page.locator(".pf-item").first).to_be_visible()
    page.keyboard.press("Escape")
    expect(page.locator(".pf-item").first).to_be_hidden()
    expect(page.locator(".q-dialog")).to_be_visible()
    page.keyboard.press("Escape")
    expect(page.locator(".q-dialog")).to_have_count(0)


def test_closing_the_life_stage_dialog_adds_nothing_by_itself(page):
    def open_stages():
        page.locator("button").filter(has_text="timeline").click()
        expect(page.locator(".q-dialog")).to_be_visible()
        page.wait_for_timeout(500)

    open_stages()
    page.keyboard.press("Enter")
    expect(page.locator(".q-dialog")).to_have_count(0)
    page.get_by_role("button", name="show-stages").click()
    _log(page, "stages=[];")

    open_stages()                           # a date without a stage is not dropped either
    page.get_by_label("eventDate").fill("2026-05-01")
    page.keyboard.press("Enter")
    expect(page.get_by_text("Pick a lifeStage for this date")).to_be_visible()
    page.get_by_label("lifeStage").click()
    page.locator(".q-menu .q-item").filter(has_text="larva").click()
    page.get_by_role("button", name="Save & close").click()
    expect(page.locator(".q-dialog")).to_have_count(0)
    page.get_by_role("button", name="show-stages").click()
    _log(page, "stages=[];stages=['larva'];")


@pytest.mark.parametrize("typed, picked", [("aff", "aff."), ("cff", None)])
def test_fast_enter_never_picks_from_the_list_of_the_text_before(page, typed, picked):
    _open(page, "open-listed")
    field = page.get_by_label("qualifier").first
    field.click()
    expect(page.locator(".pf-item").first).to_have_text("cf.")      # highlighted
    page.evaluate("Array.from(document.querySelectorAll('button'))"
                  ".find(b => b.innerText.toLowerCase() === 'lag').click()")
    page.wait_for_timeout(100)
    page.keyboard.type(typed)
    page.keyboard.press("Enter")
    page.wait_for_timeout(1500)
    if picked:
        expect(page.locator(".pf-selected-content")).to_have_text(picked)
    else:
        expect(field).to_have_value(typed)
        expect(page.get_by_text("“cff” is not in the list")).to_be_visible()
    expect(page.locator(".q-dialog")).to_be_visible()


def test_leaving_a_pick_field_with_unpicked_text_does_not_reopen_its_list(page):
    _open(page, "open-listed")
    field = page.get_by_label("qualifier").first
    field.fill("aff")
    expect(page.locator(".pf-item")).to_have_count(1)
    page.locator(".q-dialog .q-card").click(position={"x": 4, "y": 4})
    expect(field).to_have_value("")
    page.wait_for_timeout(300)
    expect(page.locator(".pf-dropdown")).to_be_hidden()


def _type_while_the_server_is_busy(page, text):
    _open(page, "open-listed")
    page.get_by_label("qualifier").first.click()
    expect(page.locator(".pf-item").first).to_have_text("cf.")
    page.evaluate("Array.from(document.querySelectorAll('button'))"
                  ".find(b => b.innerText.toLowerCase() === 'lag').click()")
    page.wait_for_timeout(100)
    page.keyboard.type(text)
    page.keyboard.press("Enter")


@pytest.mark.parametrize("leave", ["tab", "save"])
def test_leaving_while_enter_waits_does_not_lose_the_pick(page, leave):
    _type_while_the_server_is_busy(page, "aff")
    save = page.get_by_role("button", name="Save")
    if leave == "tab":
        page.keyboard.press("Tab")
    else:
        save.click()
    expect(page.locator(".pf-selected-content")).to_have_text("aff.")
    page.wait_for_timeout(300)
    save.click()
    expect(page.locator("#log")).to_contain_text("q=aff.;")


def test_typing_on_cancels_a_waiting_enter_and_says_so(page):
    _type_while_the_server_is_busy(page, "a")
    page.keyboard.type("ff")
    expect(page.get_by_text("“a” was not picked")).to_be_visible()
    page.wait_for_timeout(900)
    expect(page.get_by_label("qualifier").first).to_have_value("aff")
    expect(page.locator(".pf-selected-content")).to_be_hidden()


def test_a_late_taxon_answer_does_not_reopen_a_closed_list(page):
    _open(page, "open-taxon")
    field = page.get_by_placeholder("taxon")
    field.fill("Otiorhynchus")
    page.wait_for_timeout(300)
    page.get_by_text("elsewhere").click()
    page.wait_for_timeout(1200)
    expect(page.locator(".tw-dropdown")).to_contain_text("late answer")
    expect(page.locator(".tw-dropdown")).to_be_hidden()
    field.focus()                                # back in the field: here is the answer
    expect(page.locator(".tw-dropdown")).to_be_visible()
    field.fill("Otiorhynchus a")                 # searching again shows it again
    expect(page.locator(".tw-dropdown")).to_be_visible()
