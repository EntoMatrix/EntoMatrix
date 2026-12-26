"""Keys and mouse in the selects with typed input (`app/ui/select_keys.py`), in a real browser."""
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

pytest.importorskip("playwright.sync_api")

from playwright.sync_api import expect, sync_playwright

REPO = Path(__file__).resolve().parents[1]
_SERVER = r"""
import sys
from nicegui import ui
from app.ui import select_keys
main = open("app/ui/main.py", encoding="utf-8").read()
start = main.index("    document.addEventListener('keydown', function(e) {\n        if (e.key !== 'Tab')")
TAB = "<script>" + main[start:main.index("</script>", start)] + "</script>"      # the page's own Tab

@ui.page("/")
def page():
    ui.add_head_html(TAB)
    ui.add_head_html(select_keys.HEAD_HTML)
    out = ui.label("-").props("id=out")
    show = lambda e: out.set_text(str(e.value))
    ui.select({i: f"Name {i:04d}" for i in range(900)}, label="Plain", with_input=True, on_change=show)
    ui.select({i: f"{'Bigidae' if i < 899 else 'Big'} {i:04d}" for i in range(900)}, label="Exact",
              with_input=True, on_change=show).classes("exact-first")
    ui.input("Next")

ui.run(host="127.0.0.1", port=int(sys.argv[1]), show=False, reload=False)
"""


@pytest.fixture(scope="module")
def url():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    proc = subprocess.Popen([sys.executable, "-c", _SERVER, str(port)], cwd=REPO,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(200):
            with socket.socket() as sock:
                if sock.connect_ex(("127.0.0.1", port)) == 0:
                    break
            time.sleep(0.1)
        yield f"http://127.0.0.1:{port}/"
    finally:
        proc.terminate()
        proc.wait(timeout=10)


@pytest.fixture
def page(url):
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chromium")
        page = browser.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(url)
        page.wait_for_function("window.did_handshake")
        yield page
        browser.close()
        assert errors == []


def _lit(page):
    return page.locator(".q-menu:not(.q-transition--fade-leave-active) .q-manual-focusable--focused")


def _type(page, label, text, lit):
    page.get_by_label(label).fill(text)
    expect(_lit(page)).to_have_text(lit)


def _hover(page, n):
    box = page.locator(".q-menu .q-item").nth(n).bounding_box()
    page.mouse.move(box["x"] + 30, box["y"] + 5)
    page.mouse.move(box["x"] + 40, box["y"] + 8)
    return box["x"] + 40, box["y"] + 8


def _taken(page, value):
    expect(page.locator("#out")).to_have_text(str(value))


def test_enter_takes_what_was_typed_or_chosen(page):
    _type(page, "Plain", "Name 08", "Name 0800")
    page.keyboard.press("Enter")
    expect(page.get_by_label("Exact")).to_be_focused()          # Enter goes on
    _taken(page, 800)
    _type(page, "Plain", "Name 07", "Name 0700")
    page.keyboard.press("ArrowDown")
    page.keyboard.press("Enter")
    expect(page.get_by_label("Exact")).to_be_focused()          # Enter goes on
    _taken(page, 701)
    _type(page, "Plain", "Name 06", "Name 0600")
    _hover(page, 2)
    expect(_lit(page)).to_have_text("Name 0602")
    page.keyboard.press("Enter")
    expect(page.get_by_label("Exact")).to_be_focused()          # Enter goes on
    _taken(page, 602)
    _type(page, "Exact", "Big", "Big 0899")             # the very name, last in the list
    expect(page.locator(".q-menu:visible .q-item").nth(1)).to_have_text("Bigidae 0000")
    page.keyboard.press("Enter")
    _taken(page, 899)


def test_the_row_enter_takes_is_in_sight(page):
    """Quasar scrolls to the old value on every key."""
    seen = """() => { const r = document.querySelector('.q-menu .q-manual-focusable--focused');
        if (!r) return false;
        const a = r.getBoundingClientRect(), m = r.closest('.q-menu').getBoundingClientRect();
        return a.top >= m.top - 1 && a.bottom <= m.bottom + 1; }"""
    for label, old, text, lit in (("Plain", "Name 0555", "Name 0", "Name 0555"),      # still matches: stays
                                  ("Exact", "Bigidae 0555", "Big", "Big 0899")):
        _type(page, label, old, old)
        page.keyboard.press("Enter")
        _taken(page, 555)
        page.wait_for_timeout(300)
        _type(page, label, text, lit)
        page.wait_for_timeout(1200)
        expect(_lit(page)).to_have_text(lit)
        assert page.evaluate(seen), label
        page.keyboard.press("Escape")
        page.reload()
        page.wait_for_function("window.did_handshake")


def test_a_lost_scroll_is_asked_for_again(page):
    _type(page, "Exact", "Bigidae 0", "Bigidae 0000")
    page.evaluate("""() => { const q = Object.values(mounted_app.$refs).find(c => c && c.$el ===
        document.querySelector('.exact-first')).$refs.qRef; q.scrollTo(700); }""")      # after the first look
    expect(page.locator(".q-menu .q-item", has_text="Bigidae 0000")).to_be_in_viewport()
    page.wait_for_function("""() => { const r = document.querySelector('.q-menu .q-manual-focusable--focused');
        if (!r) return false;
        const a = r.getBoundingClientRect(), m = r.closest('.q-menu').getBoundingClientRect();
        return a.top >= m.top - 1 && a.bottom <= m.bottom + 1; }""")


def test_the_users_own_scrolling_is_left_alone(page):
    _type(page, "Exact", "Bigidae 0", "Bigidae 0000")
    page.locator(".q-menu:visible").evaluate("""m => {
        m.dispatchEvent(new WheelEvent('wheel', {bubbles: true, deltaY: 600}));      // over the scroll bar
        m.scrollTop = 600; }""")
    page.wait_for_timeout(1300)
    assert page.locator(".q-menu:visible").evaluate("m => m.scrollTop") > 300


def test_scrolling_stops_neither_the_highlight_nor_the_cursor(page):
    wheel = """() => { const m = [...document.querySelectorAll('.q-menu')].pop();
        if (m) m.dispatchEvent(new WheelEvent('wheel', {bubbles: true, deltaY: 1})); }"""
    page.get_by_label("Exact").fill("Bigidae 0")
    page.locator(".q-menu").wait_for()
    page.evaluate(wheel)                                 # before the later looks
    expect(_lit(page)).to_have_text("Bigidae 0000")
    page.evaluate("(w) => { window.glide = setInterval(eval(w), 5); }", wheel)      # gliding on
    page.keyboard.press("Enter")
    _taken(page, 0)
    expect(page.get_by_label("Next")).to_be_focused()


def test_no_row_moves_away_under_the_hand(page):
    page.get_by_label("Exact").fill("Big")
    page.evaluate("""() => new Promise(done => { const look = () => {          // before the first look
        const m = document.querySelector('.q-menu');
        if (!m) return setTimeout(look, 1);
        m.dispatchEvent(new MouseEvent('mousedown', {bubbles: true})); done(); }; look(); })""")
    page.wait_for_timeout(1300)
    expect(page.locator(".q-menu .q-item").first).to_have_text("Bigidae 0000")
    page.keyboard.press("Enter")
    _taken(page, 899)


def test_a_press_without_a_click_chooses_nothing(page):
    _type(page, "Exact", "Bigidae 0555", "Bigidae 0555")
    page.keyboard.press("Enter")
    _taken(page, 555)
    page.wait_for_timeout(300)
    page.get_by_label("Exact").fill("Big")
    page.evaluate("""() => new Promise(done => { const look = () => {          // before the first look
        const m = document.querySelector('.q-menu');
        if (!m) return setTimeout(look, 1);
        const row = document.createElement('div'); row.className = 'q-item'; m.append(row);
        row.dispatchEvent(new MouseEvent('mousedown', {bubbles: true})); row.remove(); done(); }; look(); })""")
    page.keyboard.press("Enter")
    _taken(page, 899)


def test_a_list_opening_under_a_resting_mouse(page):
    _type(page, "Plain", "Name 08", "Name 0800")
    page.locator(".q-menu .q-item").nth(3).evaluate(
        "e => e.dispatchEvent(new MouseEvent('mousemove', {bubbles: true, movementX: 0, movementY: 0}))")
    page.keyboard.press("Enter")
    _taken(page, 800)


def test_tab_completes_only_when_one_is_left(page):
    _type(page, "Plain", "Name 07", "Name 0700")
    page.keyboard.press("Tab")
    page.wait_for_timeout(300)
    _taken(page, "-")
    _type(page, "Plain", "Name 0777", "Name 0777")
    page.keyboard.press("Tab")
    _taken(page, 777)


def test_the_wheel_brings_a_row_under_the_mouse_in_this_list_only(page):
    _type(page, "Plain", "Name 0", "Name 0000")
    x, y = _hover(page, 3)
    expect(_lit(page)).to_have_text("Name 0003")
    page.mouse.wheel(0, 600)
    page.wait_for_function("n => document.elementFromPoint(...n).closest('.q-item').textContent.trim() !== 'Name 0003'",
                           arg=[x, y])
    page.wait_for_timeout(150)
    name = page.evaluate("n => document.elementFromPoint(...n).closest('.q-item').textContent.trim()", [x, y])
    page.keyboard.press("Enter")
    _taken(page, int(name.split()[1]))
    page.wait_for_timeout(700)                           # longer than the look after the wheel
    assert page.evaluate("""() => [...document.querySelectorAll('.q-select--with-input')].map(q =>
        Object.values(mounted_app.$refs).find(c => c && c.$el === q).$refs.qRef.getOptionIndex())""")[1] == -1
