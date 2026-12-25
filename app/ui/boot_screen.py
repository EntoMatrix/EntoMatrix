"""Start-up screen ("Entering Entomospace"), in two forms built from one source.

1. **The splash** (`splash_document`): a stand-alone HTML file the launcher writes to
   `data/splash.html` and opens *before* the server is even importing NiceGUI, so a window
   shows at once instead of a blank tab or "connection refused". It is a local file, so it
   needs no server. Weevils rain down the window, each writing genus names, while it checks
   every 100 ms whether the app answers (by loading one of its images). Once it does, the
   rain fades, leaving only the badge and title, and it switches to the app.
2. **The overlay** (`overlay_html`): the same screen inside the app page, placed before NiceGUI's
   `#app` mount point. Arriving from the splash it starts with that same still picture,
   waits until the app has drawn its layout and the browser is free, then lets a curtain
   of weevils fall that uncovers the app column by column.

Why the switch happens on a still picture: while the browser swaps the splash for the
~1 MB app page it shows a frozen frame (Firefox) or a blank one (Chromium) until the new
page draws, and then it is busy setting the page up. Any motion at that moment visibly
breaks. A still picture looks the same frozen or not, so nothing breaks. For the same
reason the badge is inline SVG and the title uses system fonts (no Roboto web font): both
draw in the very first frame, with nothing to load.

The splash marks the switch in the address (`#tp-boot=<start ms>`); the overlay strips
it at once. Opened without it (a reload), the overlay plays the whole sequence itself:
rain for at least 1.5 s, curtain once the app is drawn.

The names are the genera in the collection. The splash opens before anything can read the
database, so the app keeps them in a small file (`write_names`, on every page load) that the
next start reads (`read_names`). Too few of them are topped up from `BUILT_IN_GENERA`.

A page opened from a file cannot read the app's browser storage, so the splash takes the
theme from `config.theme` (which the app keeps in step with its theme toggle) and has it
written in. The colours come from `theme_tokens.CSS`, the app's own tokens. With "reduce
motion" the rain stands still.
"""
from __future__ import annotations

import base64
import html
import json
import logging
import re
from pathlib import Path
from typing import Sequence

from app.ui import theme_tokens

# The address the splash switches to, and the image it loads to see if the app is up.
# A fixed port, like run.py's; the probe is a static file, so it answers as soon as the
# server listens, without building a page.
APP_URL = "http://127.0.0.1:8080/"
PROBE_URL = APP_URL + "static/beetle_white.png"

# After this long without an answer the splash says so (and keeps checking). Matches
# run.py's own deadline for the server to start listening.
SPLASH_TIMEOUT_MS = 60_000

_STATIC_DIR = Path(__file__).resolve().parents[1] / "static"

# Rains while the collection has fewer than MIN_GENERA genera of its own.
BUILT_IN_GENERA = (
    "Otiorhynchus", "Curculio", "Polydrusus", "Phyllobius", "Lixus", "Hylobius", "Sitona",
    "Apion", "Cionus", "Liparus", "Rhynchites", "Anthonomus", "Larinus", "Cleonis",
    "Magdalis", "Tychius", "Gymnetron", "Ceutorhynchus", "Baris", "Bagous", "Dorytomus",
    "Pissodes", "Sitophilus", "Barypeithes", "Trachyphloeus", "Brachycerus",
    "Rhynchophorus", "Cossonus", "Acalles", "Mecinus", "Rhinusa", "Smicronyx", "Ellescus",
    "Orchestes", "Hypera", "Tanymecus",
)
MIN_GENERA = 12

# The label font cut down to the letters of the rain (scripts/build_rain_font.py), written
# into the page: Firefox does not load a font from another folder into a page opened as a file.
_RAIN_FONT = "data:font/woff;base64," + base64.b64encode(
    (_STATIC_DIR / "fonts" / "WeevilRain-Italic.woff").read_bytes()).decode("ascii")


def _single_path_svg(svg: str) -> str:
    """The same drawing with its many <path>s merged into one.

    The browser may paint part-way through reading the page, and every element is a
    point where it can stop: with the weevil's 87 paths it painted the badge before the
    title existed, so the card sat lower for a frame. One path keeps the whole
    loading-screen markup a handful of elements. Same picture: this is traced artwork
    (potrace), where each path holds a shape and its holes, and under SVG's default
    nonzero fill rule the merged shapes fill exactly as the separate ones did.
    """
    ds = re.findall(r'<path\s+d="([^"]*)"\s*/>', svg)
    if not ds or len(ds) != svg.count("<path"):
        raise ValueError("unexpected SVG structure: expected only <path d=\"…\"/> elements")
    first = svg.index("<path")
    last = svg.rindex("/>", 0, svg.rindex("</g>")) + 2
    merged = '<path d="' + " ".join(" ".join(d.split()) for d in ds) + '"/>'
    return svg[:first] + merged + svg[last:]


# The badge weevil, inline so it draws in the first frame (an image would load later).
_BADGE_SVG = _single_path_svg(
    (_STATIC_DIR / "beetle_white.svg").read_text(encoding="utf-8").strip())

_STYLE = """
<style>
  #tp-boot {
    position: fixed; inset: 0; z-index: 99999; overflow: hidden;
    background: var(--tp-base-background);
    /* The rain's greens; the badge's glow follows them. */
    --tp-boot-rain: #15803d; --tp-boot-bright: #14532d;
    /* System fonts only: a web font would draw late and make the title blink at the
       switch from the splash. */
    font-family: system-ui, -apple-system, "Segoe UI", "Noto Sans", Helvetica, Arial,
      sans-serif;
    /* Pinned, not inherited: the app page's own styles (Quasar) change these, which
       moved the badge and title by a few pixels at the switch. */
    font-size: 16px; line-height: 1.25; font-weight: 400; letter-spacing: normal;
    -webkit-font-smoothing: antialiased; -moz-osx-font-smoothing: grayscale;
    box-sizing: border-box;
    transition: opacity .45s ease;
  }
  .dark #tp-boot { --tp-boot-rain: #22c55e; --tp-boot-bright: #dcfce7; }
  #tp-boot canvas { position: absolute; inset: 0; width: 100%; height: 100%; }
  #tp-boot .tp-boot-card {
    position: absolute; left: 50%; top: 50%; transform: translate(-50%, -50%);
    display: flex; flex-direction: column; align-items: center; gap: 10px;
    color: var(--tp-base-content); text-align: center; pointer-events: none;
  }
  #tp-boot .tp-boot-badge {
    width: 84px; height: 84px; border-radius: 22px; background: var(--tp-primary);
    display: grid; place-items: center;
    box-shadow: 0 0 0 1px color-mix(in srgb, var(--tp-boot-rain) 40%, transparent),
                0 10px 40px color-mix(in srgb, var(--tp-boot-rain) 35%, transparent);
  }
  #tp-boot .tp-boot-badge svg { width: 58px; height: 58px; display: block; }
  #tp-boot .tp-boot-title { font-size: 25.6px; font-weight: 600; letter-spacing: .02em; }
  #tp-boot .tp-boot-note {
    display: none; max-width: 480px; margin-top: 6px; font-size: 15px; line-height: 1.45;
    padding: 10px 14px; border-radius: 10px; pointer-events: auto;
    background: var(--tp-base-foreground); border: 1px solid var(--tp-base-border);
  }
  #tp-boot.tp-boot-late .tp-boot-note { display: block; }
  /* The curtain falls: the app can be used at once, badge and title fade. */
  #tp-boot.tp-boot-open { pointer-events: none; }
  #tp-boot .tp-boot-card { transition: opacity .3s ease; }
  #tp-boot.tp-boot-open .tp-boot-card { opacity: 0; }
  #tp-boot.tp-boot-done { opacity: 0; pointer-events: none; }
</style>
"""

_MARKUP = """
<div id="tp-boot" role="status" aria-label="Entering Entomospace">
  <canvas></canvas>
  <div class="tp-boot-card">
    <div class="tp-boot-badge">__BADGE__</div>
    <div class="tp-boot-title">Entering Entomospace</div>
    <div class="tp-boot-note">The app is still starting. The first start can take several
      minutes, because a component for printing labels is downloaded. Please leave this window
      open. If nothing happens for ten minutes, close it and start the app from a terminal
      (start.sh, or Start-Collection.bat on Windows) to see the error.</div>
  </div>
</div>
""".replace("__BADGE__", _BADGE_SVG)

# The animation, shared by both forms. `O` is filled in per form (see _script).
_ENGINE = """
<script>
(function () {
  const O = __OPTIONS__;
  const root = document.getElementById('tp-boot');
  if (!root) return;

  // Arrived from the splash? Then start on its still picture (no rain).
  let start = Date.now(), handed = false;
  if (O.mode === 'overlay') {
    const m = /^#tp-boot=(\\d+)$/.exec(location.hash);
    if (m) {
      handed = Date.now() - Number(m[1]) < 10 * 60 * 1000;
      history.replaceState(null, '', location.pathname + location.search);
    }
  }

  const cv = root.querySelector('canvas'), ctx = cv.getContext('2d');
  const card = root.querySelector('.tp-boot-card');
  const css = getComputedStyle(root);
  const COLOURS = [css.getPropertyValue('--tp-boot-rain').trim(),
                   css.getPropertyValue('--tp-boot-bright').trim()];
  const ground = css.backgroundColor;
  const reduce = matchMedia('(prefers-reduced-motion: reduce)').matches;
  const CELL = 26;                 // width of a column, and size of a weevil
  const BIT = 17;                  // height of a 0 or 1
  const FRESH = 62;                // this far behind the weevil, letters are still 0 and 1
  const HOLD = 1.6, FADE = 0.9;    // seconds a finished name stays, then fades
  const OUT = 380;                 // ms for the whole rain to fade
  const FONT = 'italic 400 23px "Weevil Rain", "Noto Sans", sans-serif';
  const BIT_FONT = '600 15px ui-monospace, "DejaVu Sans Mono", Menlo, Consolas, monospace';
  let W = 0, H = 0, columns = [], ready = false, running = true;
  // 'rain' → 'out' (it fades) → 'still' (badge and title only) → 'open' (the curtain)
  let phase = handed ? 'still' : 'rain', since = 0;

  // Every weevil, digit and name is drawn once and then copied, so a frame stays cheap.
  const weevil = new Image();
  const store = new Map();
  function picture(key, w, h, paint) {
    let c = store.get(key);
    if (!c) {
      const d = Math.min(2, window.devicePixelRatio || 1);
      c = document.createElement('canvas'); c.width = Math.ceil(w * d); c.height = Math.ceil(h * d);
      c.unit = d;
      const x = c.getContext('2d'); x.scale(d, d); x.textBaseline = 'middle'; paint(x);
      store.set(key, c);
    }
    return c;
  }
  function weevilPicture(bright) {           // head down, in one colour
    return picture('weevil' + bright, CELL, CELL, function (x) {
      x.translate(CELL / 2, CELL / 2); x.rotate(Math.PI);
      x.drawImage(weevil, -CELL * .47, -CELL * .47, CELL * .94, CELL * .94);
      x.globalCompositeOperation = 'source-in'; x.fillStyle = COLOURS[bright];
      x.fillRect(-CELL, -CELL, 2 * CELL, 2 * CELL);
    });
  }
  function bitPicture(bit, bright) {
    return picture('bit' + bit + bright, CELL, BIT, function (x) {
      x.font = BIT_FONT; x.textAlign = 'center'; x.fillStyle = COLOURS[bright];
      x.fillText(bit, CELL / 2, BIT / 2);
    });
  }
  const PAD = 6;                             // room for letters that lean over their start
  function namePicture(m, bright) {          // turned sideways, like on a book spine
    return picture('name' + bright + m.name, CELL, m.len + 2 * PAD, function (x) {
      x.font = FONT; x.fillStyle = COLOURS[bright];
      x.translate(CELL / 2, PAD); x.rotate(Math.PI / 2);
      m.chars.forEach(function (ch, i) { x.fillText(ch, m.ends[i], 0); });
    });
  }

  // Badge and title stay free: no name crosses them, and weevils fade near them.
  let zone = { left: 0, right: 0, top: 0, bottom: 0 };
  function blocked(x, top, bottom) {
    return x + CELL > zone.left && x < zone.right && bottom > zone.top && top < zone.bottom;
  }
  function clearness(x, y) {
    const dx = Math.max(zone.left - x, 0, x - zone.right);
    const dy = Math.max(zone.top - y, 0, y - zone.bottom);
    return Math.min(1, Math.hypot(dx, dy) / 45);
  }

  // One weevil writes a column of names, with 0 and 1 between them.
  function send(c, y, first) {
    const marks = [];
    let at = 8 + Math.random() * (first ? H * .25 : 60);
    while (at < H) {
      const name = O.names[Math.floor(Math.random() * O.names.length)], chars = Array.from(name);
      ctx.font = FONT;
      const ends = [0];                      // where each letter starts, and the name's end
      for (let i = 1; i <= chars.length; i++)
        ends.push(ctx.measureText(chars.slice(0, i).join('')).width * 1.06);
      const len = ends[chars.length];
      if (blocked(c.x, at, at + len)) { at = zone.bottom + 4 + Math.random() * 30; continue; }
      marks.push({ name: name, chars: chars, ends: ends, at: at, len: len });
      at += len + 16;
      const n = 3 + Math.floor(Math.random() * 5);
      if (!blocked(c.x, at, at + n * BIT)) {
        const bits = [];
        for (let i = 0; i < n; i++) bits.push(Math.floor(Math.random() * 2));
        marks.push({ bits: bits, at: at, len: n * BIT });
      }
      at += n * BIT + 14;
    }
    c.drops.push({ y: y, marks: marks });
  }
  function gone(c, d) {                      // everything this weevil wrote has faded
    const m = d.marks[d.marks.length - 1];
    return d.y > H + CELL && (!m || (d.y - m.at - m.len) / c.v > HOLD + FADE);
  }

  function size() {
    const dpr = window.devicePixelRatio || 1;
    W = innerWidth; H = innerHeight;
    cv.width = W * dpr; cv.height = H * dpr; ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    const b = card.getBoundingClientRect();
    zone = { left: b.left - 24, right: b.right + 24, top: b.top - 14, bottom: b.bottom + 14 };
    // Keep the rain that is there; only what would now cross badge and title goes.
    columns = columns.filter(function (c) { return c.x < W; });
    for (const c of columns) for (const d of c.drops)
      d.marks = d.marks.filter(function (m) { return !blocked(c.x, m.at, m.at + m.len); });
    while (columns.length * CELL < W) {
      const bright = Math.random() < .4 ? 1 : 0;
      const c = { x: columns.length * CELL, v: 150 + Math.random() * 130, bright: bright,
                  strength: bright ? 1 : .38 + .3 * Math.random(),
                  delay: Math.random() * .45, drops: [] };
      send(c, Math.random() * H * 1.25, true);   // start in the middle of the rain
      columns.push(c);
    }
    if (reduce && ready && phase === 'rain') rain(performance.now(), 0);
  }

  function rain(now, dt) {
    ctx.clearRect(0, 0, W, H);
    const left = phase === 'out' ? Math.max(0, 1 - (now - since) / OUT) : 1;
    for (const c of columns) {
      for (const d of c.drops) {
        d.y += c.v * dt * (phase === 'out' ? 2 : 1);
        for (const m of d.marks) {
          const done = d.y - m.at;           // how far the weevil is past the start
          if (done < 0) break;
          const age = (done - m.len) / c.v;
          const a = c.strength * left * Math.min(1, Math.max(0, 1 - (age - HOLD) / FADE));
          if (a <= 0) continue;
          let settled = 0;                   // the part that is already letters
          if (m.bits) {
            ctx.globalAlpha = a * .55;
            for (let i = 0; i < m.bits.length && (i + 1) * BIT <= done; i++)
              ctx.drawImage(bitPicture(m.bits[i], c.bright), c.x, m.at + i * BIT, CELL, BIT);
            continue;
          }
          for (const e of m.ends) if (e <= done - FRESH) settled = e;
          if (settled > 0) {
            const p = namePicture(m, c.bright);
            const h = settled >= m.len ? m.len + 2 * PAD : settled + PAD;
            ctx.globalAlpha = a;
            ctx.drawImage(p, 0, 0, p.width, h * p.unit, c.x, m.at - PAD, CELL, h);
          }
          ctx.globalAlpha = a * .9;          // the newest letters still flicker as 0 and 1
          for (let i = Math.ceil(settled / BIT); (i + 1) * BIT <= Math.min(done, m.len); i++)
            ctx.drawImage(bitPicture((Math.floor(now / 110) + i * 7 + m.chars.length) % 3 % 2,
                                     c.bright), c.x, m.at + i * BIT, CELL, BIT);
        }
        if (d.y < H + CELL) {
          ctx.globalAlpha = left * Math.max(.6, c.strength)
            * clearness(c.x + CELL / 2, d.y + CELL / 2);
          ctx.drawImage(weevilPicture(c.bright), c.x, d.y, CELL, CELL);
        }
      }
      if (phase !== 'rain') continue;
      const l = c.drops[c.drops.length - 1], f = l && l.marks[0];
      if (!l || (f ? (l.y - f.at - f.len) / c.v > HOLD + FADE : l.y > H)) send(c, -CELL, false);
      c.drops = c.drops.filter(function (d) { return !gone(c, d); });
    }
    ctx.globalAlpha = 1;
  }

  // The curtain: a row of weevils falls and leaves the app uncovered behind it.
  const TAIL = 9;
  function curtain(now) {
    let falling = false;
    ctx.clearRect(0, 0, W, H);
    for (const c of columns) {
      const t = Math.max(0, (now - since) / 1000 - c.delay);
      const row = Math.floor((t * t * 2600 + t * 500) / CELL) - 2;
      const top = Math.max(0, row * CELL);
      if ((row - TAIL) * CELL < H) falling = true;
      ctx.globalAlpha = 1; ctx.fillStyle = ground;
      if (top < H) ctx.fillRect(c.x, top, CELL + 1, H - top);
      if (!ready) continue;
      for (let k = 0; k < TAIL; k++) {
        ctx.globalAlpha = Math.pow(1 - k / TAIL, 1.4);
        ctx.drawImage(weevilPicture(k ? 0 : 1), c.x, (row - k) * CELL, CELL, CELL);
      }
    }
    ctx.globalAlpha = 1;
    root.style.background = 'none';          // from here on the canvas covers the app
    if (!falling) finish();
  }
  function finish() {
    if (!running) return;
    running = false; removeEventListener('resize', size); root.remove();
  }

  let last = performance.now();
  function frame(now) {
    if (!running) return;
    // Move by elapsed time, not per frame, so dropped frames don't make the speed jump.
    const dt = Math.min(0.05, (now - last) / 1000); last = now;
    if (phase === 'open') curtain(now);
    else if (phase !== 'still' && ready) rain(now, dt);
    if (running) requestAnimationFrame(frame);
  }
  function fadeRain(then) {
    if (phase === 'still') { then(); return; }
    phase = 'out'; since = performance.now();
    setTimeout(function () {
      phase = 'still'; ctx.clearRect(0, 0, W, H); then();
    }, reduce ? 0 : OUT);
  }

  // Font and weevil first, so nothing changes its look in mid-fall. Both take a moment only;
  // a font that cannot be read leaves the names in the next font of the list.
  const letters = new FontFace('Weevil Rain', 'url(' + O.font + ')', { style: 'italic' });
  document.fonts.add(letters);
  weevil.onload = function () {
    letters.load().catch(function (e) { console.warn('start screen font', e); })
      .then(function () { columns = []; ready = true; size(); });
  };
  weevil.src = O.staticBase + '/beetle_white.svg';
  size(); addEventListener('resize', size);
  if (!reduce) requestAnimationFrame(frame);

  if (O.mode === 'splash') {
    // Switch to the app as soon as it answers. Loading an image is allowed from a page
    // opened as a file, where reading another address's data is not.
    let leaving = false;
    const probe = setInterval(function () {
      if (Date.now() - start > O.timeoutMs && !root.classList.contains('tp-boot-late')) {
        root.classList.add('tp-boot-late'); size();      // the rain makes room for the note
      }
      const p = new Image();
      p.onload = function () {
        if (leaving) return;
        leaving = true; clearInterval(probe);
        root.classList.remove('tp-boot-late');
        // Fade the rain out first, so the switch happens on a still picture.
        fadeRain(function () { location.replace(O.appUrl + '#tp-boot=' + start); });
      };
      p.src = O.probeUrl + '?' + Date.now();
    }, 100);
    return;
  }

  // Overlay: open once the app has drawn its layout (NiceGUI mounts it into #app) and
  // the browser is free again, so the curtain falls smoothly; without the splash, also not
  // before 1.5 s of rain.
  function idle(fn) {
    if (window.requestIdleCallback) requestIdleCallback(fn, { timeout: 400 });
    else setTimeout(fn, 50);
  }
  const poll = setInterval(function () {
    if (!handed && Date.now() - start < 1500) return;
    if (!document.querySelector('#app .q-layout, #app .nicegui-content')) return;
    clearInterval(poll);
    idle(function () {
      fadeRain(function () {
        if (reduce) {                        // no curtain, only a fade
          root.classList.add('tp-boot-done'); setTimeout(finish, 500); return;
        }
        phase = 'open'; since = performance.now();
        root.classList.add('tp-boot-open');
        setTimeout(finish, 4000);            // a window in the background draws no frames
      });
    });
  }, 100);
})();
</script>
"""


def _script(options: dict, names: Sequence[str]) -> str:
    text = json.dumps({**options, "names": rain_names(names), "font": _RAIN_FONT})
    # A name is data: "</script>" in one must not end the script.
    return _ENGINE.replace("__OPTIONS__", text.replace("<", "\\u003c"))


def rain_names(genera: Sequence[str]) -> list[str]:
    """The names that rain: the collection's genera, topped up while there are only a few."""
    names = list(dict.fromkeys(genera))
    if len(names) < MIN_GENERA:
        names += [g for g in BUILT_IN_GENERA if g not in names]
    return names


def write_names(path: Path, genera: Sequence[str]) -> None:
    """Keep the collection's genera for the next start's splash (written only if changed)."""
    text = json.dumps(list(genera), ensure_ascii=False)
    if not path.is_file() or path.read_bytes() != text.encode("utf-8"):
        path.write_bytes(text.encode("utf-8"))


def read_names(path: Path) -> list[str]:
    """The genera the app kept. None yet, or a damaged file (logged), means the built-in
    ones rain: they are decoration, and must not cost the start screen."""
    try:
        names = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(names, list) or not all(isinstance(n, str) and n for n in names):
            raise ValueError("expected a list of names")
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as exc:
        logging.getLogger(__name__).warning("Start screen names not read (%s): %s", path, exc)
        return []
    return names


def overlay_html(genera: Sequence[str] = ()) -> str:
    """The overlay inside the app page: images from the server, theme already set on <html>
    by main.py's flash-prevention script, tokens from the page's own stylesheet."""
    return _STYLE + _MARKUP + _script({"mode": "overlay", "staticBase": "/static"}, genera)


def splash_document(theme: str, genera: Sequence[str] = (),
                    static_dir: Path = _STATIC_DIR) -> str:
    """The stand-alone splash page, for opening as a local file.

    *theme* is ``"dark"``, ``"light"`` or ``"auto"`` (follow the system setting, which is
    also what the app does when no choice was made). Anything else is refused: a
    silently wrong theme would only flash, but the value comes from config.json and a bad
    one is a bug to see, not to paper over.
    """
    if theme not in ("dark", "light", "auto"):
        raise ValueError(f"unknown theme {theme!r} (expected dark, light or auto)")
    static = static_dir.resolve().as_uri()
    html_class = ' class="dark"' if theme == "dark" else ""
    follow_system = (
        "<script>if (matchMedia('(prefers-color-scheme: dark)').matches)"
        " document.documentElement.classList.add('dark');</script>"
        if theme == "auto" else "")
    icon = html.escape(static + "/collection_icon.png", quote=True)
    return (
        "<!doctype html>\n"
        f"<html lang=\"en\"{html_class}>\n<head>\n<meta charset=\"utf-8\">\n"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n"
        "<title>Collection</title>\n"
        f"<link rel=\"icon\" type=\"image/png\" href=\"{icon}\">\n"
        f"{follow_system}\n"
        f"<style>{theme_tokens.CSS}\n"
        "  html, body { margin: 0; height: 100%; background: var(--tp-base-background); }\n"
        "</style>\n"
        + _STYLE
        + "</head>\n<body>\n" + _MARKUP
        + _script({"mode": "splash", "staticBase": static, "appUrl": APP_URL,
                   "probeUrl": PROBE_URL, "timeoutMs": SPLASH_TIMEOUT_MS}, genera)
        + "</body>\n</html>\n"
    )


def write_splash(path: Path, theme: str, genera: Sequence[str] = ()) -> Path:
    """Write the splash page to *path* (replacing it) and return the path."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(splash_document(theme, genera), encoding="utf-8")
    return path
