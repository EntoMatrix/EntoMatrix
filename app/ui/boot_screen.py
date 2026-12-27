"""Start-up screen ("Entering EntoMatrix"), in three forms built from one source.

1. **The splash** (`splash_document`): a stand-alone HTML file the launcher writes to
   `data/splash.html` and opens *before* the server is even importing NiceGUI, so a window
   shows at once instead of a blank tab or "connection refused". It is a local file, so it
   needs no server. Weevils rain down the window, each writing genus names, while it checks
   every 100 ms whether the app answers (by loading one of its images). Once it does, it
   changes to the start page.
2. **The start page** (`start_document`, at `/start`): small, so it draws at once, and there from
   the beginning, because `app/services/early_server.py` serves it while the app still loads. It
   carries on the rain, fetches the app's page and writes it into its own document under the
   rain; once the app has drawn its layout, a curtain of weevils falls that uncovers it.
3. **The overlay** (`overlay_html`): the same screen inside the app's page, for opening it
   without the start page (a reload).

Why it does not stutter: changing the page stops the rain until the new page has drawn
something, so the only change is right after the window opens. The rain
(`app/static/boot_rain.js`) is worked out from the clock and a seed, not from the frame before,
so all pages draw the same rain. The splash hands over its start time in the address
(`#tp-boot=<start ms>-<usual ms>-<1 if the app had to start>`, stripped at once). Everything in
the first frame is written into the page (letters and weevils as outlines, no font or image),
because whatever loads later blinks. And setting up the app's ~1 MB page keeps the browser busy
for long stretches, so rain, ring and curtain are drawn by a worker, which that does not stop. A
browser that cannot do this draws them on the page itself.

The rain lasts as long as the loading, with no minimum. The badge's rim is a ring that closes
meanwhile: it runs against the usual time (the median of the last five starts, `remember_time`;
for a reload the last one, in browser storage), and only the app being ready closes it.

The names are the genera in the collection. The splash opens before anything can read the
database, so the app keeps them in a small file (`write_names`, on every page load) that the
next start reads (`read_names`). Too few of them are topped up from `BUILT_IN_GENERA`.

A page opened from a file cannot read the app's browser storage, so the splash takes the
theme from `config.theme` (which the app keeps in step with its theme toggle) and has it
written in. The colours come from `theme_tokens.CSS`, the app's own tokens. With "reduce
motion" the rain stands still.
"""
from __future__ import annotations

import html
import json
import logging
import re
import statistics
from pathlib import Path
from typing import Sequence

from app.paths import APP_NAME, PREVIOUS_LOG, NoDataFolder, is_installed, user_dir
from app.ui import theme_tokens

# The address the splash switches to, and the image it loads to see if the app is up.
# A fixed port, like run.py's; the probe is a static file, so it answers as soon as the
# server listens, without building a page.
APP_URL = "http://127.0.0.1:8080/"
PROBE_URL = APP_URL + "static/beetle_white.png"

# The small page the splash switches to (`start_document`), and where that gets the app from:
# the app's page without the overlay, because the rain is there already.
START_PATH = "/start"
START_URL = APP_URL.rstrip("/") + START_PATH
APP_PATH = "/?raining=1"

# After this long without an answer the splash says so (and keeps checking). Matches
# run.py's own deadline for the server to start listening.
SPLASH_TIMEOUT_MS = 60_000

# What the ring assumes before any start was timed.
FIRST_START_MS = 5_000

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

# The rain itself, and the label font's letters as outlines (scripts/build_rain_letters.py).
_RAIN_JS = (_STATIC_DIR / "boot_rain.js").read_text(encoding="utf-8")
_LETTERS = json.loads((_STATIC_DIR / "rain_letters.json").read_text(encoding="utf-8"))

# The badge: the app icon as a drawing, its rim the ring that closes while the app loads.
# Inline, so it draws in the first frame, and one path for the weevil: the browser may paint
# part-way through reading the page, and with the many paths of an earlier drawing it painted
# the badge before the title existed, so the card sat lower for a frame.
_WEEVIL_PATH = re.search(
    r' d="([^"]+)"', (_STATIC_DIR / "weevil_front.svg").read_text(encoding="utf-8")).group(1)
_RIM = ("M128 8H190A58 58 0 0 1 248 66V190A58 58 0 0 1 190 248H66"
        "A58 58 0 0 1 8 190V66A58 58 0 0 1 66 8Z")          # from the top centre, clockwise
_BADGE_SVG = (
    '<svg viewBox="0 0 256 256" aria-hidden="true">'
    f'<path class="tp-boot-rim" d="{_RIM}"/>'
    f'<path class="tp-boot-ring" pathLength="100" d="{_RIM}"/>'
    f'<path class="tp-boot-weevil" d="{_WEEVIL_PATH}"/></svg>')

_STYLE = """
<style>
  #tp-boot {
    position: fixed; inset: 0; z-index: 99999; overflow: hidden;
    background: var(--tp-base-background);
    /* The rain's greens; the badge's glow follows them. */
    --tp-boot-rain: var(--tp-rain); --tp-boot-bright: var(--tp-rain-bright);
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
  #tp-boot canvas { position: absolute; inset: 0; width: 100%; height: 100%; }
  #tp-boot .tp-boot-badge { position: relative; }
  #tp-boot .tp-boot-card {
    position: absolute; left: 50%; top: 50%; transform: translate(-50%, -50%);
    display: flex; flex-direction: column; align-items: center; gap: 10px;
    color: var(--tp-base-content); text-align: center; pointer-events: none;
  }
  #tp-boot .tp-boot-badge {
    width: 104px; height: 104px; border-radius: 27px;
    box-shadow: 0 10px 40px color-mix(in srgb, var(--tp-boot-rain) 35%, transparent);
  }
  #tp-boot .tp-boot-badge svg { width: 104px; height: 104px; display: block; }
  #tp-boot .tp-boot-rim { fill: var(--tp-badge); stroke: var(--tp-badge-rim); stroke-width: 14; }
  /* --tp-boot-p: how much of the ring is closed, 0 to 1. */
  #tp-boot .tp-boot-ring { fill: none; stroke: var(--tp-rain-ring); stroke-width: 14;
    stroke-dasharray: 100px; stroke-dashoffset: calc((1 - var(--tp-boot-p, 0)) * 100px); }
  #tp-boot .tp-boot-weevil { fill: var(--tp-on-fill); }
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

# The first script runs before the badge exists: arriving from the splash, the ring must
# stand where it stood there in the very first frame.

def _previous_log() -> str:
    try:
        return str(user_dir() / PREVIOUS_LOG)
    except NoDataFolder:            # Windows does not tell where; the app says so itself
        return PREVIOUS_LOG


_MARKUP = """
<script>
__RAIN__
window.tpBoot = (function () {
  const m = /^#tp-boot=(\\d+)-(\\d+)-([01])$/.exec(location.hash);
  if (!m || Date.now() - Number(m[1]) > 10 * 60 * 1000) return null;
  const b = { start: Number(m[1]), usual: Number(m[2]), cold: m[3] === '1' };
  document.documentElement.style.setProperty('--tp-boot-p',
    tpRing((Date.now() - b.start) / b.usual));
  return b;
})();
</script>
<div id="tp-boot" role="status" aria-label="Entering EntoMatrix">
  <canvas></canvas>
  <div class="tp-boot-card">
    <div class="tp-boot-badge">__BADGE__</div>
    <div class="tp-boot-title">Entering EntoMatrix</div>
    <div class="tp-boot-note">The app is still starting. The first start can take several
      minutes, because a component for printing labels is downloaded. Please leave this window
      open. If nothing happens for ten minutes, __HELP__</div>
  </div>
</div>
""".replace("__RAIN__", _RAIN_JS).replace("__BADGE__", _BADGE_SVG).replace(
    "__HELP__", f"restart the computer and start the app again. The reason is then in the file "
                f"{html.escape(_previous_log())}." if is_installed() else
    "close it and start the app from a terminal (start.sh, or Start-Collection.bat on Windows) to see the error.")

# The animation, shared by both forms. `O` is filled in per form (see _script).
_ENGINE = """
<script>
(function () {
  const O = __OPTIONS__;
  const root = document.getElementById('tp-boot');
  if (!root) return;
  const from = O.mode === 'splash' ? null : window.tpBoot;       // arrived from the splash
  if (location.hash.startsWith('#tp-boot='))
    history.replaceState(null, '', location.pathname + location.search);

  // Pages opened without a start (a reload) take their own time; the browser remembers it.
  const OPENING = 'tp-boot-opening-ms';
  const start = from ? from.start : Date.now();
  let usual = from ? from.usual : O.usualMs;
  if (!usual) {
    try { usual = Number(localStorage.getItem(OPENING)); } catch (e) { /* storage is off */ }
    if (!(usual > 0)) usual = 1500;
  }

  const card = root.querySelector('.tp-boot-card'), badge = root.querySelector('.tp-boot-badge');
  const css = getComputedStyle(root);
  const still = matchMedia('(prefers-reduced-motion: reduce)').matches;
  let first = root.querySelector('canvas'), engine = null, worker = null, over = false;

  function sizes() {
    const b = card.getBoundingClientRect();
    return { W: innerWidth, H: innerHeight, dpr: window.devicePixelRatio || 1,
             badge: badge.offsetWidth,
             zone: { left: b.left - 24, right: b.right + 24, top: b.top - 14, bottom: b.bottom + 14 } };
  }
  const setup = Object.assign(sizes(), {
    names: O.names, letters: O.letters, seed: start % 4294967296, still: still,
    weevil: root.querySelector('.tp-boot-weevil').getAttribute('d'),
    rim: root.querySelector('.tp-boot-rim').getAttribute('d'),
    colours: [css.getPropertyValue('--tp-boot-rain').trim(),
              css.getPropertyValue('--tp-boot-bright').trim()],
    ground: css.backgroundColor,
    ringColour: getComputedStyle(root.querySelector('.tp-boot-ring')).stroke,
    start: start, usual: usual, ring: from ? tpRing((Date.now() - start) / usual) : 0 });

  function ringCanvas() { const c = document.createElement('canvas'); badge.append(c); return c; }
  function finish() {
    if (over) return;
    over = true; removeEventListener('resize', resized); root.remove();
    if (worker) worker.terminate();
    if (engine) engine.stop();
    document.documentElement.style.removeProperty('--tp-boot-p');
  }
  function resized() {
    if (worker) worker.postMessage({ size: sizes() });
    if (engine) engine.size(sizes());
  }
  addEventListener('resize', resized);
  let ownRing;
  function onThisPage() { ownRing = ringCanvas(); engine = tpRain(setup, first, ownRing, finish); }

  if (O.mode === 'splash') {
    onThisPage();
    // Switch to the app as soon as it answers. Loading an image is allowed from a page
    // opened as a file, where reading another address's data is not. The rain goes on until
    // the browser has the next page.
    let leaving = false;
    const look = function () {
      if (Date.now() - start > O.timeoutMs && !root.classList.contains('tp-boot-late')) {
        root.classList.add('tp-boot-late'); resized();   // the rain makes room for the note
      }
      const p = new Image();
      p.onload = function () {
        if (leaving) return;
        leaving = true; clearInterval(probe);
        if (root.classList.contains('tp-boot-late')) {
          root.classList.remove('tp-boot-late'); resized();
        }
        // Answered at once: the app was already running, so this start says nothing.
        location.replace(O.startUrl + '#tp-boot=' + start + '-' + usual + '-'
          + (Date.now() - start > 500 ? 1 : 0));
      };
      p.src = O.probeUrl + '?' + Date.now();
    };
    const probe = setInterval(look, 100);
    look();
    return;
  }

  // This page is about to be busy setting up the app, so the rain moves to a worker. This page
  // draws it at once and until the worker's canvas is on the screen; both draw the same, so
  // the change is not seen. Until then `onScreen` keeps the browser from setting up the app (see _HOLD).
  let shown; const onScreen = new Promise(function (ok) { shown = ok; });
  window.tpBootOnScreen = onScreen;
  // A window in the background draws no frames; the app must load there all the same.
  function shownIfHidden() { if (document.hidden) shown(); }
  document.addEventListener('visibilitychange', shownIfHidden);
  shownIfHidden();
  function inWorker() {
    const c = document.createElement('canvas'), ring = ringCanvas();
    first.after(c);
    const code = tpRing + ';' + tpRain + ';let e;onmessage=function(m){const d=m.data;'
      + 'if(d.setup)e=tpRain(d.setup,d.canvas,d.ring,function(){postMessage("done")}),postMessage("drawn");'
      + 'else if(d.size)e.size(d.size);else if(d.open)e.open();}';
    const url = URL.createObjectURL(new Blob([code], { type: 'text/javascript' }));
    worker = new Worker(url);
    worker.onmessage = function (m) {
      if (m.data === 'done') { finish(); return; }
      requestAnimationFrame(function () { requestAnimationFrame(function () {
        engine.stop(); engine = null; first.remove(); ownRing.remove(); shown();
      }); });
    };
    worker.onerror = function (e) {          // then this page draws it itself
      console.warn('start screen worker', e.message);
      worker.terminate(); worker = null; c.remove(); ring.remove(); shown();
    };
    const a = c.transferControlToOffscreen(), b = ring.transferControlToOffscreen();
    worker.postMessage({ setup: setup, canvas: a, ring: b }, [a, b]);
  }
  if (first.transferControlToOffscreen && window.Worker) {
    onThisPage(); inWorker();
  } else { onThisPage(); shown(); }

  // The start page: fetch the app and put its page under the rain, in this same document. A
  // change of page would stop the rain until the new page has drawn something.
  function putAppUnderneath() {
    // Not listening, or 503 from early_server.py: the app is still starting. Ask again.
    const again = function () {
      if (from) from.cold = true;
      if (Date.now() - start > O.timeoutMs && !root.classList.contains('tp-boot-late')) {
        root.classList.add('tp-boot-late'); resized();   // the rain makes room for the note
      }
      return new Promise(function (ok) { setTimeout(ok, 100); }).then(ask);
    };
    const ask = function () {
      return fetch(O.appPath, { cache: 'no-store' }).then(function (a) {
        if (a.status === 503) return again();
        if (!a.ok) throw new Error('HTTP ' + a.status);
        return a.text();
      }, again);
    };
    const page = ask().then(function (text) {
      if (root.classList.contains('tp-boot-late')) {
        root.classList.remove('tp-boot-late'); resized();
      }
      return text;
    });
    Promise.all([page, onScreen]).then(function (got) {
      history.replaceState(null, '', '/');
      document.open();                       // empties the document; timers and worker stay
      document.write(got[0]);
      document.documentElement.append(root); // before the browser draws again
      document.close();
      addEventListener('resize', resized);   // document.open() took it away
    }).catch(function (e) {                  // then the ordinary way, with a new page
      console.warn('start screen', e); location.replace('/');
    });
  }
  if (O.mode === 'start') putAppUnderneath();

  // Open once the app has drawn its layout (NiceGUI mounts it into #app). Not a moment
  // later: the rain lasts as long as the loading.
  function idle(fn) {
    if (window.requestIdleCallback) requestIdleCallback(fn, { timeout: 200 });
    else setTimeout(fn, 50);
  }
  const poll = setInterval(function () {
    if (!document.querySelector('#app .q-layout, #app .nicegui-content')) return;
    clearInterval(poll);
    idle(function () {
      const took = Date.now() - start;
      if (!from) {
        try { localStorage.setItem(OPENING, took); } catch (e) { /* storage is off */ }
      } else if (from.cold) emitEvent('tp_boot_took', took);     // kept for the next start
      if (still) {                           // no curtain, only a fade
        root.classList.add('tp-boot-done'); setTimeout(finish, 500); return;
      }
      setTimeout(finish, 4000);              // a window in the background draws no frames
      onScreen.then(function () {
        if (worker) worker.postMessage({ open: true }); else engine.open();
        root.style.background = 'none';      // from here on the rain alone covers the app
        root.classList.add('tp-boot-open');
      });
    });
  }, 50);
})();
</script>
"""


# Holds the page here until the rain runs in its worker, about a tenth of a second (0.3 s at
# most). Once the browser has read the page to its end it runs NiceGUI's scripts and builds the
# app, and a worker's canvas cannot appear for the first time while it does. A script the
# browser has to fetch from the server stops the reading but not the drawing, so this asks for
# boot_hold.js again and again until the rain is on the screen. (Measured: with a blob: address
# instead there is no pause between two of them, and the page is blocked all the time.)
_HOLD = """
<script>
(function () {
  const began = performance.now(); let rains = false;
  if (!window.tpBootOnScreen) return;
  window.tpBootOnScreen.then(function () { rains = true; });
  let n = 0;
  window.tpBootHold = function () {
    if (rains || performance.now() - began > 300) return;
    document.write('<scr' + 'ipt src="/static/boot_hold.js?' + began + '-' + n++ + '"></scr' + 'ipt>');
  };
  window.tpBootHold();
})();
</script>
"""


def _script(options: dict, names: Sequence[str]) -> str:
    text = json.dumps({**options, "names": rain_names(names), "letters": _LETTERS})
    # A name is data: "</script>" in one must not end the script.
    return _ENGINE.replace("__OPTIONS__", text.replace("<", "\\u003c"))


def rain_names(genera: Sequence[str]) -> list[str]:
    """The names that rain: the collection's genera, topped up while there are only a few.
    A name with a character that has no outline in rain_letters.json is left out."""
    names = [g for g in dict.fromkeys(genera) if g and set(g) <= _LETTERS.keys()]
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


def usual_start_ms(times: Sequence[int]) -> int:
    """How long a start usually takes: the middle one of the last few."""
    return int(statistics.median(times)) if times else FIRST_START_MS


def read_times(path: Path) -> list[int]:
    """How long the last starts took. None yet, or a damaged file (logged): an empty list."""
    try:
        times = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(times, list) or not all(type(t) is int and t > 0 for t in times):
            raise ValueError("expected a list of milliseconds")
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as exc:
        logging.getLogger(__name__).warning("Start times not read (%s): %s", path, exc)
        return []
    return times


def remember_time(path: Path, took_ms: int) -> None:
    """Keep how long this start took, for the ring of the next ones. Not a start with a
    download or a problem in it (the one that showed the note): it says nothing about the next."""
    if 0 < took_ms < SPLASH_TIMEOUT_MS:
        path.write_text(json.dumps([*read_times(path), int(took_ms)][-5:]), encoding="utf-8")


def start_document(genera: Sequence[str] = ()) -> str:
    """The page the splash switches to: small, so it draws at once. It carries on the rain,
    fetches the app's page without the overlay (`APP_PATH`) and puts it under the rain."""
    icon = '<link rel="icon" type="image/png" href="/static/collection_icon_green_rim.png">'
    return (
        '<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{APP_NAME}</title>\n{icon}\n"
        # The same choice as main.py's flash prevention.
        "<script>(function () { const s = localStorage.getItem('tp-theme');"
        " if (s ? s === 'dark' : matchMedia('(prefers-color-scheme: dark)').matches)"
        " document.documentElement.classList.add('dark'); })();</script>\n"
        "<style>html, body { margin: 0; height: 100%; background: var(--tp-base-background); }"
        "</style>\n</head>\n<body>\n"
        + _MARKUP.replace('<canvas></canvas>', f"<style>{theme_tokens.CSS}</style>{_STYLE}<canvas></canvas>", 1)
        + _script({"mode": "start", "usualMs": 0, "appPath": APP_PATH,
                   "timeoutMs": SPLASH_TIMEOUT_MS}, genera)
        + "</body>\n</html>\n")


def overlay_html(genera: Sequence[str] = ()) -> str:
    """The overlay inside the app page: theme already set on <html> by main.py's flash-prevention script, tokens from the page's own stylesheet."""
    return _STYLE + _MARKUP + _script({"mode": "overlay", "usualMs": 0}, genera) + _HOLD


def splash_document(theme: str, genera: Sequence[str] = (),
                    usual_ms: int = FIRST_START_MS, static_dir: Path = _STATIC_DIR) -> str:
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
    icon = html.escape(static + "/collection_icon_green_rim.png", quote=True)
    return (
        "<!doctype html>\n"
        f"<html lang=\"en\"{html_class}>\n<head>\n<meta charset=\"utf-8\">\n"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n"
        f"<title>{APP_NAME}</title>\n"
        f"<link rel=\"icon\" type=\"image/png\" href=\"{icon}\">\n"
        f"{follow_system}\n"
        f"<style>{theme_tokens.CSS}\n"
        "  html, body { margin: 0; height: 100%; background: var(--tp-base-background); }\n"
        "</style>\n"
        + _STYLE
        + "</head>\n<body>\n" + _MARKUP
        + _script({"mode": "splash", "startUrl": START_URL,
                   "probeUrl": PROBE_URL, "timeoutMs": SPLASH_TIMEOUT_MS,
                   "usualMs": usual_ms}, genera)
        + "</body>\n</html>\n"
    )


def write_splash(path: Path, theme: str, genera: Sequence[str] = (),
                 usual_ms: int = FIRST_START_MS) -> Path:
    """Write the splash page to *path* (replacing it) and return the path."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(splash_document(theme, genera, usual_ms), encoding="utf-8")
    return path
