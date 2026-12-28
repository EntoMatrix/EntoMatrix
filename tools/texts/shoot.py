"""Pictures of a page in its states, with the place of every text: ``python tools/texts/shoot.py export``.
Runs on an invented collection in a temporary folder; the user's data is never opened."""
from __future__ import annotations

import importlib
import json
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT), str(HERE)]
import extract  # noqa: E402

FIND = """texts => {
  const seen = el => { for (let e = el; e; e = e.parentElement) if (+getComputedStyle(e).opacity < .1) return false;
    const r = el.getBoundingClientRect(); return el.checkVisibility({visibilityProperty: true}) && r.width > 1 && r.height > 1; };
  const places = [], walk = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  for (let n; n = walk.nextNode();) {
    const el = n.parentElement;
    if (!n.data.trim() || el.closest('script,style') || el.matches('.material-icons, .q-icon') || !seen(el)) continue;
    places.push({kind: 'text', text: n.data, node: n, el});
  }
  for (const [a, sel] of [['placeholder', 'input'], ['title', '[title]'], ['aria-label', '[aria-label]']])
    for (const el of document.querySelectorAll(sel)) if (el.getAttribute(a) && seen(el))
      places.push({kind: a, text: el.getAttribute(a), el: el.closest('.q-field') && a !== 'title' ? el.closest('.q-field') : el});
  const fits = {button: '.q-btn, .q-item', choice: '.q-btn-toggle, .q-checkbox, .q-btn, .q-item', message: '.q-notification',
                help: '#dwc-pop', heading: '.ce-title, .ex-fav-hd, .text-sm, .section-label, #dwc-pop b', field: '.q-field__label'};
  const found = {}, covered = new Set();
  for (const t of texts) {
    const whole = new RegExp('^\\\\s*(?:' + t.re + ')(?: \\\\([\\\\d,]+\\\\))?\\\\s*$'), part = new RegExp(t.re);
    let best = 0, rects = [];
    for (const p of places) {
      let m = whole.exec(p.text), score = m ? 2 : 0;
      if (!m && t.loose && (m = part.exec(p.text))) score = 1;
      if (!m) continue;
      if (p.kind === 'text') covered.add(p.node);
      const own = {placeholder: 'placeholder', title: 'tooltip', 'aria-label': 'read aloud'}[p.kind];
      if (own ? own !== t.role : ['placeholder', 'tooltip', 'read aloud'].includes(t.role)) continue;
      score = score * 2 + (own || !fits[t.role] || p.el.closest(fits[t.role]) ? 1 : 0);
      if (score < best) continue;
      if (score > best) { best = score; rects = []; }
      let r;
      if (p.node) { const range = document.createRange(); range.setStart(p.node, m.index);
        range.setEnd(p.node, m.index + m[0].length); r = range.getBoundingClientRect(); }
      else r = p.el.getBoundingClientRect();
      rects.push([r.left, r.top, r.width, r.height].map(Math.round));
    }
    if (best) found[t.id] = {score: best, rects};
  }
  return {found, rest: places.filter(p => p.node && !covered.has(p.node)).map(p => p.text.trim())};
}"""


def pattern(t) -> dict:
    out = ""
    for piece in re.split(r"(\{[^{}]*\})", t.text.strip()):
        out += ".*?" if piece.startswith("{") else re.escape(piece).replace(r"\ ", " ")
    if out.endswith(".*?"):
        out = out[:-1]
    return {"id": t.id, "re": re.sub(r"\\([^\w.*+?^$()\[\]{}|\\/])", r"\1", out), "role": t.role,
            "loose": bool(t.parts) or len(t.text) > 7}


class Shot:
    def __init__(self, part: str, page, texts, folder: Path, areas):
        self.part, self.page, self.texts, self.folder, self.areas = part, page, texts, folder, areas
        self.patterns = [pattern(t) for t in texts if not extract.in_a_file(t.role)]
        self.scenes, self.best, self.rest, self.helped = [], {}, {}, set()

    def __call__(self, title: str, area: str, *, wait: int = 500, clip=None) -> None:
        self.page.wait_for_timeout(wait)
        name = f"{self.part}-{len(self.scenes):02d}.png"
        found = self.page.evaluate(FIND, self.patterns)
        size = self.page.viewport_size
        x, y, w, h = clip or (0, 0, size["width"], size["height"])
        self.page.screenshot(path=self.folder / name, clip=dict(x=x, y=y, width=w, height=h))
        at = len(self.scenes)
        self.scenes.append({"title": title, "image": name, "width": w, "height": h})
        for text in found["rest"]:
            self.rest.setdefault(text, title)
        for t in self.texts:
            if not (hit := found["found"].get(t.id)):
                continue
            rects = [[a - x, b - y, c, d] for a, b, c, d in hit["rects"] if x <= a < x + w and y <= b < y + h]
            others = set().union(*(f for a, f in self.areas.items() if a != area))
            score = (t.file not in others, hit["score"])
            if rects and score > self.best.get(t.id, ((False, 0),))[0]:
                self.best[t.id] = (score, at, rects)

    def help(self, area: str, only: str | None = None) -> None:
        """One picture for each text of the app's own behind a "?"."""
        page, seen = self.page, self.helped         # by the whole text: two may have the same title
        page.evaluate("dwcHelp.toggle()")
        page.wait_for_timeout(700)
        for i in range(page.locator(".dwc-bubble[data-dwc='help:']").count()):
            page.locator(".dwc-bubble[data-dwc='help:']").nth(i).dispatch_event("mouseenter")
            page.wait_for_timeout(250)
            title = page.locator("#dwc-pop b").inner_text()
            if (only is None or title == only) and (told := page.locator("#dwc-pop").inner_text()) not in seen:
                seen.add(told)
                b = page.locator("#dwc-pop").bounding_box()
                size = page.viewport_size
                x, y = max(0, b["x"] - 60), max(0, b["y"] - 110)
                self(f"“?” on {title}", area, wait=0, clip=(x, y, min(size["width"] - x, b["width"] + 160),
                                                         min(size["height"] - y, b["height"] + 190)))
        page.evaluate("dwcHelp.toggle()")


def _run(part: str, config, texts, out: Path, home: Path) -> Shot:
    """The pictures of one part, on the copy in ``home``."""
    from playwright.sync_api import sync_playwright
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    url = f"sqlite:///{home / 'invented.db'}"
    engine = create_engine(url)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    base, log = f"http://127.0.0.1:{port}/", home / "log"
    with log.open("w") as f:
        server = subprocess.Popen([sys.executable, "-c", config.SERVER, str(port), url, str(home)], cwd=ROOT,
                                  stdout=f, stderr=subprocess.STDOUT)

    def do(**state):
        urllib.request.urlopen(f"{base}do?{urllib.parse.urlencode(state)}", timeout=10).read()
    try:
        for _ in range(300):
            try:
                do()
                break
            except OSError:
                if server.poll() is not None:
                    raise RuntimeError("The page did not start")
                time.sleep(0.2)
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="chromium")
            page = browser.new_page(viewport={"width": 1300, "height": 1500})
            page.set_default_timeout(8000)
            page.goto(base)
            shot = Shot(part, page, texts, out, config.AREAS)
            try:
                config.scenes(part, page, shot, do, lambda: Session(engine), home)
            except Exception:
                page.screenshot(path=out / f"failed-{part}.png")
                raise
            browser.close()
        return shot
    except Exception as e:
        raise RuntimeError(f"{part}: {e}\n{log.read_text()[-2000:]}") from e
    finally:
        server.terminate()
        server.wait(timeout=10)


def main(name: str, *only: str) -> None:
    """``only``: some of the parts, to try them; the pictures in use stay as they are."""
    from alembic.command import upgrade
    from alembic.config import Config
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from app.services import media
    config = importlib.import_module(f"pages.{name}")
    texts, out = config.texts(), HERE / "shots" / (f"{name}-try" if only else name)
    parts = only or config.PARTS
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    with tempfile.TemporaryDirectory(prefix="entomatrix-texts-") as tmp:
        first = Path(tmp) / "first"
        first.mkdir()
        cfg = Config()                             # not alembic.ini, which logs each step
        cfg.set_main_option("script_location", str(ROOT / "alembic"))
        cfg.set_main_option("sqlalchemy.url", f"sqlite:///{first / 'invented.db'}")
        upgrade(cfg, "head")
        engine = create_engine(f"sqlite:///{first / 'invented.db'}")
        media.media_dir = lambda: first / "media"
        with Session(engine) as s, s.begin():
            config.build(s, first)
        engine.dispose()
        homes = [Path(shutil.copytree(first, Path(tmp) / part)) for part in parts]
        with ThreadPoolExecutor(4) as pool:        # the computer is used for other things, too
            runs = [pool.submit(_run, part, config, texts, out, home) for part, home in zip(parts, homes)]
        if failed := [str(e) for run in runs if (e := run.exception())]:
            sys.exit("\n\n".join(failed))
        shots = [run.result() for run in runs]
    scenes, best, rest = [], {}, {}
    for shot in shots:
        for i, (score, at, rects) in shot.best.items():
            if i not in best or score > best[i][0]:
                best[i] = (score, at + len(scenes), rects)
        scenes += shot.scenes
        rest = shot.rest | rest
    places = {i: {"scene": at, "rects": rects} for i, (_, at, rects) in best.items()}
    (out / "places.json").write_text(json.dumps({"scenes": scenes, "places": places}, indent=1), "utf-8")
    print(f"{len(texts)} texts, {len(places)} with a picture, {len(scenes)} pictures")
    print("\nWithout a picture:")
    for t in texts:
        if t.id not in places:
            known = extract.when(config, t)
            print(f"  {'' if known else 'SAY WHEN: '}{t.id} {t.file.split('/')[-1]}:{t.line} [{t.role}] {t.text}")
    print("\nSeen, but in none of the texts:")
    for text, where in rest.items():
        print(f"  {text[:110]}   ({where})")


if __name__ == "__main__":
    main(*sys.argv[1:])
