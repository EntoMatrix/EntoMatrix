"""The zoom slider of the print queue keeps what you look at in the middle."""
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright

_MAIN = Path("app/ui/main.py").read_text(encoding="utf-8")
_JS = _MAIN[_MAIN.index("      // Zoom: set the CSS var on the scale container"):
            _MAIN.index("      // Fit the A4 page to the preview width (210mm")]
_PAGE = """<style>body{margin:0}.pq-sheet-wrap{width:800px;height:500px;overflow:auto;padding:12px}
.pq-sheet-scale{transform-origin:top left;transform:scale(var(--pq-zoom,1.5));width:max-content}
.sheet{position:relative;width:794px;height:1123px}
.pq-edit{position:absolute;width:60px;height:24px}</style>
<div class="pq-sheet-wrap"><div class="pq-sheet-scale"><div class="sheet">
<div class="pq-edit" id="a" contenteditable style="left:380px;top:500px">a</div>
<div class="pq-edit" id="b" contenteditable style="left:420px;top:560px">b</div></div></div></div>"""

_AT = """id => { const w = document.querySelector('.pq-sheet-wrap'), r = document.getElementById(id).getBoundingClientRect(),
  v = w.getBoundingClientRect();
  return [(r.left+r.right)/2 - v.left - w.clientWidth/2, (r.top+r.bottom)/2 - v.top - w.clientHeight/2]; }"""


@pytest.fixture
def page():
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chromium")
        page = browser.new_page(viewport={"width": 900, "height": 600})
        page.set_content(_PAGE)
        page.evaluate("() => {" + _JS + "}")
        page.evaluate("window._pqZoom(1.5)")
        yield page
        browser.close()


def test_the_label_with_the_cursor_goes_to_the_middle(page):
    page.locator("#b").click()
    page.evaluate("document.getElementById('b').blur()")          # the slider takes the focus
    for z in (1.6, 2.5, 4, 2.5):
        page.evaluate("z => window._pqZoomSlider(z)", z)
        assert all(abs(d) < 2 for d in page.evaluate(_AT, "b")), z


def test_without_a_cursor_the_middle_stays(page):
    page.evaluate("""() => { const w = document.querySelector('.pq-sheet-wrap');
        w.scrollLeft = 200; w.scrollTop = 500; }""")
    x, y = page.evaluate(_AT, "a")
    page.evaluate("window._pqZoomSlider(3)")
    assert page.evaluate(_AT, "a") == pytest.approx([2 * x, 2 * y], abs=2)


def test_a_label_out_of_view_does_not_pull_the_page(page):
    page.locator("#b").click()
    page.evaluate("document.querySelector('.pq-sheet-wrap').scrollTop = 0")
    page.evaluate("window._pqZoomSlider(1.6)")
    assert page.evaluate("document.querySelector('.pq-sheet-wrap').scrollTop") < 60
