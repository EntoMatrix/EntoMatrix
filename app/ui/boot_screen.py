"""Start-up screen ("Entering Weevilspace"), in two forms built from one source.

1. **The splash** (`splash_document`): a stand-alone HTML file the launcher writes to
   `data/splash.html` and opens *before* the server is even importing NiceGUI, so a window
   shows at once instead of a blank tab or "connection refused". It is a local file, so it
   needs no server; it only shows the slow drift and checks every 100 ms whether the app
   answers (by loading one of its images). Once it does, it switches to the app.
2. **The overlay** (`HTML`): the same screen inside the app page, placed before NiceGUI's
   `#app` mount point, so it shows as soon as the page's HTML arrives and covers the time
   the browser needs to set up the ~1 MB page. It plays the jump to hyperspace and fades
   out once the app has drawn its layout.

The splash hands its start time and random seed to the overlay in the address
(`#tp-boot=<start ms>.<seed>`), so the overlay draws the same weevils at the same places
and the two read as one sequence. The overlay strips that from the address at once.
Opened without it (a reload, a second tab), the overlay plays the whole sequence itself.

A page opened from a file cannot read the app's browser storage, so the splash takes the
theme from `config.theme` (which the app keeps in step with its theme toggle) and has it
written in. The colours come from `theme_tokens.CSS`, the app's own tokens. With "reduce
motion" the weevils stay still.
"""
from __future__ import annotations

import html
import json
from pathlib import Path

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

_STYLE = """
<style>
  #tp-boot {
    position: fixed; inset: 0; z-index: 99999; overflow: hidden;
    background: radial-gradient(ellipse at center,
      color-mix(in srgb, var(--tp-secondary) 9%, var(--tp-base-background)) 0%,
      var(--tp-base-background) 70%);
    font-family: Roboto, -apple-system, "Segoe UI", Helvetica, Arial, sans-serif;
    transition: opacity .45s ease, transform .45s ease;
  }
  #tp-boot canvas { position: absolute; inset: 0; width: 100%; height: 100%; }
  #tp-boot .tp-boot-card {
    position: absolute; left: 50%; top: 50%; transform: translate(-50%, -50%);
    display: flex; flex-direction: column; align-items: center; gap: 10px;
    color: var(--tp-base-content); text-align: center; pointer-events: none;
  }
  #tp-boot .tp-boot-badge {
    width: 84px; height: 84px; border-radius: 22px; background: var(--tp-primary);
    display: grid; place-items: center;
    box-shadow: 0 0 0 1px color-mix(in srgb, var(--tp-secondary) 40%, transparent),
                0 10px 40px color-mix(in srgb, var(--tp-secondary) 35%, transparent);
  }
  #tp-boot .tp-boot-badge span {
    width: 58px; height: 58px;
    background: url('__STATIC__/beetle_white.png') center/contain no-repeat;
  }
  #tp-boot .tp-boot-title { font-size: 1.6rem; font-weight: 600; letter-spacing: .02em; }
  #tp-boot .tp-boot-note {
    display: none; max-width: 30rem; margin-top: 6px; font-size: .95rem; line-height: 1.45;
    padding: 10px 14px; border-radius: 10px; pointer-events: auto;
    background: var(--tp-base-foreground); border: 1px solid var(--tp-base-border);
  }
  #tp-boot.tp-boot-late .tp-boot-note { display: block; }
  #tp-boot.tp-boot-done { opacity: 0; transform: scale(1.04); pointer-events: none; }
</style>
"""

_MARKUP = """
<div id="tp-boot" role="status" aria-label="Entering Weevilspace">
  <canvas></canvas>
  <div class="tp-boot-card">
    <div class="tp-boot-badge"><span></span></div>
    <div class="tp-boot-title">Entering Weevilspace</div>
    <div class="tp-boot-note">The app has not started after a minute. Close this window and
      start it again. If it keeps failing, start it from a terminal (start.sh, or
      Start-Collection.bat on Windows) to see the error.</div>
  </div>
</div>
"""

# The animation, shared by both forms. `O` is filled in per form (see _script).
_ENGINE = """
<script>
(function () {
  const O = __OPTIONS__;
  const root = document.getElementById('tp-boot');
  if (!root) return;

  // Start time and seed: handed over by the splash in the address, or fresh.
  let start = Date.now(), seed = Math.floor(Math.random() * 2147483647);
  if (O.mode === 'overlay') {
    const m = /^#tp-boot=(\\d+)\\.(\\d+)$/.exec(location.hash);
    if (m && Date.now() - Number(m[1]) < 10 * 60 * 1000) {
      start = Number(m[1]); seed = Number(m[2]);
    }
    if (m) history.replaceState(null, '', location.pathname + location.search);
  }
  // Seeded random numbers, so splash and overlay lay out the same weevils.
  let s = seed >>> 0;
  function rnd() {
    s = (s + 0x6D2B79F5) >>> 0;
    let t = Math.imul(s ^ (s >>> 15), 1 | s);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  }

  const cv = root.querySelector('canvas'), ctx = cv.getContext('2d');
  const dark = document.documentElement.classList.contains('dark');
  const streak = getComputedStyle(document.documentElement)
    .getPropertyValue('--tp-secondary').trim() || 'rgb(3,105,161)';
  const img = new Image();
  img.src = O.staticBase + (dark ? '/beetle_blue_dark.svg' : '/beetle_blue.svg');
  const reduce = matchMedia('(prefers-reduced-motion: reduce)').matches;
  const DRIFT = 0.008;
  const weevils = [];
  let W = 0, H = 0, running = true;
  function size() {
    const dpr = window.devicePixelRatio || 1;
    W = innerWidth; H = innerHeight;
    cv.width = W * dpr; cv.height = H * dpr; ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }
  function spawn(w, fresh) {
    const a = rnd() * Math.PI * 2, r = 0.05 + rnd() * 0.95;
    w.x = Math.cos(a) * r; w.y = Math.sin(a) * r;
    w.z = fresh ? 0.25 + rnd() * 0.75 : 1; w.pz = w.z;
    w.fade = fresh ? 1 : 0;   // a respawned weevil fades in instead of popping up
    return w;
  }
  // Seconds since the sequence started (on the splash, if there was one).
  const arrived = reduce ? 0 : Math.max(0, (Date.now() - start) / 1000);
  for (let i = 0; i < 70; i++) {
    const w = spawn({}, true);
    w.z = Math.max(0.03, w.z - DRIFT * arrived); w.pz = w.z;   // where the drift took it
    weevils.push(w);
  }
  // Barely moving for 1.5 s, then an explosive (cubic) jump to full speed in ~0.6 s.
  // The splash only drifts; the jump plays in the app, from 1.5 s or on arrival.
  const jumpAt = O.mode === 'splash' ? Infinity : Math.max(1.5, arrived);
  function project(w, z) {
    const f = Math.min(W, H) * 0.6 / Math.max(z, 0.02);
    return [W / 2 + w.x * f, H / 2 + w.y * f];
  }
  let last = performance.now();
  function frame(now) {
    if (!running) return;
    const t = (Date.now() - start) / 1000;
    // Move by elapsed time, not per frame, so dropped frames don't make the speed jump.
    const dt = Math.min(0.05, (now - last) / 1000); last = now;
    const speed = reduce ? 0
      : (t < jumpAt ? DRIFT : Math.min(3.5, DRIFT + Math.pow(t - jumpAt, 3) * 14));
    ctx.clearRect(0, 0, W, H);
    for (const w of weevils) {
      w.pz = w.z; w.z -= speed * dt; w.fade = Math.min(1, w.fade + dt * 2);
      if (w.z <= 0.02) { spawn(w, false); continue; }
      const [x, y] = project(w, w.z), [px, py] = project(w, w.pz + speed * 0.025);
      const near = 1 - w.z;
      // Keep the title readable: weevils fade in only outside a clear zone round it.
      const d = Math.hypot((x - W / 2) / 1.7, y - H / 2);
      const alpha = (0.45 + 0.55 * near) * w.fade * Math.min(1, Math.max(0, (d - 95) / 40));
      ctx.globalAlpha = alpha * 0.35; ctx.strokeStyle = streak;
      ctx.lineWidth = 0.5 + near * 1.1; ctx.lineCap = 'round';
      ctx.beginPath(); ctx.moveTo(px, py); ctx.lineTo(x, y); ctx.stroke();
      if (img.complete && img.naturalWidth) {
        const sz = 22 + near * 58, ang = Math.atan2(y - H / 2, x - W / 2) + Math.PI / 2;
        ctx.globalAlpha = alpha; ctx.save(); ctx.translate(x, y); ctx.rotate(ang);
        ctx.drawImage(img, -sz / 2, -sz / 2, sz, sz); ctx.restore();
      }
    }
    ctx.globalAlpha = 1;
    requestAnimationFrame(frame);
  }
  size(); addEventListener('resize', size); requestAnimationFrame(frame);

  if (O.mode === 'splash') {
    // Switch to the app as soon as it answers. Loading an image is allowed from a page
    // opened as a file, where reading another address's data is not.
    let leaving = false;
    const probe = setInterval(function () {
      if (Date.now() - start > O.timeoutMs) root.classList.add('tp-boot-late');
      const p = new Image();
      p.onload = function () {
        if (leaving) return;
        leaving = true; clearInterval(probe);
        location.replace(O.appUrl + '#tp-boot=' + start + '.' + seed);
      };
      p.src = O.probeUrl + '?' + Date.now();
    }, 100);
    return;
  }

  // Overlay: fade out once the app has drawn its layout (NiceGUI mounts it into #app)
  // and the jump has played, whichever comes later.
  const poll = setInterval(function () {
    if ((Date.now() - start) / 1000 < jumpAt + 0.8) return;
    if (!document.querySelector('#app .q-layout, #app .nicegui-content')) return;
    clearInterval(poll);
    requestAnimationFrame(function () {
      requestAnimationFrame(function () {
        root.classList.add('tp-boot-done');
        setTimeout(function () {
          running = false; removeEventListener('resize', size); root.remove();
        }, 500);
      });
    });
  }, 100);
})();
</script>
"""


def _script(options: dict) -> str:
    return _ENGINE.replace("__OPTIONS__", json.dumps(options))


# The overlay inside the app page: images from the server, theme already set on <html>
# by main.py's flash-prevention script, tokens from the page's own stylesheet.
HTML = (_STYLE.replace("__STATIC__", "/static") + _MARKUP
        + _script({"mode": "overlay", "staticBase": "/static"}))


def splash_document(theme: str, static_dir: Path = _STATIC_DIR) -> str:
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
        + _STYLE.replace("__STATIC__", static)
        + "</head>\n<body>\n" + _MARKUP
        + _script({"mode": "splash", "staticBase": static, "appUrl": APP_URL,
                   "probeUrl": PROBE_URL, "timeoutMs": SPLASH_TIMEOUT_MS})
        + "</body>\n</html>\n"
    )


def write_splash(path: Path, theme: str) -> Path:
    """Write the splash page to *path* (replacing it) and return the path."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(splash_document(theme), encoding="utf-8")
    return path
