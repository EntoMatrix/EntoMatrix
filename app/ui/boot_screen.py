"""Loading screen shown while the browser sets up the page ("Entering Weevilspace").

The server answers in about half a second, but the browser then needs a moment to set up
the ~1 MB page before anything is drawn, and the window stays blank meanwhile. This
overlay is plain HTML in the page body, placed before NiceGUI's `#app` mount point, so it
shows as soon as the HTML arrives. It fades out once the app has drawn its layout and the
jump has played (at least 2.3 s), so it can delay the app by up to about two seconds.

Uses the app's own tokens (`--tp-*`, defined on `:root` / `.dark` in main.py) and its
weevil icons; the `dark` class is already set by main.py's flash-prevention script, so
the right theme shows from the first frame. With "reduce motion" the weevils stay still.
"""

HTML = """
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
    background: url('/static/beetle_white.png') center/contain no-repeat;
  }
  #tp-boot .tp-boot-title { font-size: 1.6rem; font-weight: 600; letter-spacing: .02em; }
  #tp-boot.tp-boot-done { opacity: 0; transform: scale(1.04); pointer-events: none; }
</style>
<div id="tp-boot" role="status" aria-label="Entering Weevilspace">
  <canvas></canvas>
  <div class="tp-boot-card">
    <div class="tp-boot-badge"><span></span></div>
    <div class="tp-boot-title">Entering Weevilspace</div>
  </div>
</div>
<script>
(function () {
  const root = document.getElementById('tp-boot');
  if (!root) return;
  const cv = root.querySelector('canvas'), ctx = cv.getContext('2d');
  const dark = document.documentElement.classList.contains('dark');
  const streak = getComputedStyle(document.documentElement)
    .getPropertyValue('--tp-secondary').trim() || 'rgb(3,105,161)';
  const img = new Image();
  img.src = dark ? '/static/beetle_blue_dark.svg' : '/static/beetle_blue.svg';
  const reduce = matchMedia('(prefers-reduced-motion: reduce)').matches;
  const weevils = [];
  let W = 0, H = 0, running = true;
  function size() {
    const dpr = window.devicePixelRatio || 1;
    W = innerWidth; H = innerHeight;
    cv.width = W * dpr; cv.height = H * dpr; ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }
  function spawn(w, fresh) {
    const a = Math.random() * Math.PI * 2, r = 0.05 + Math.random() * 0.95;
    w.x = Math.cos(a) * r; w.y = Math.sin(a) * r;
    w.z = fresh ? 0.25 + Math.random() * 0.75 : 1; w.pz = w.z;
    w.fade = fresh ? 1 : 0;   // a respawned weevil fades in instead of popping up
    return w;
  }
  for (let i = 0; i < 70; i++) weevils.push(spawn({}, true));
  function project(w, z) {
    const f = Math.min(W, H) * 0.6 / Math.max(z, 0.02);
    return [W / 2 + w.x * f, H / 2 + w.y * f];
  }
  const t0 = performance.now(); let last = t0;
  function frame(now) {
    if (!running) return;
    const t = (now - t0) / 1000;
    // Move by elapsed time, not per frame, so dropped frames don't make the speed jump.
    const dt = Math.min(0.05, (now - last) / 1000); last = now;
    // Barely moving for 1.5 s, then an explosive (cubic) jump to full speed in ~0.6 s.
    const speed = reduce ? 0
      : (t < 1.5 ? 0.008 : Math.min(3.5, 0.008 + Math.pow(t - 1.5, 3) * 14));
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
        const s = 22 + near * 58, ang = Math.atan2(y - H / 2, x - W / 2) + Math.PI / 2;
        ctx.globalAlpha = alpha; ctx.save(); ctx.translate(x, y); ctx.rotate(ang);
        ctx.drawImage(img, -s / 2, -s / 2, s, s); ctx.restore();
      }
    }
    ctx.globalAlpha = 1;
    requestAnimationFrame(frame);
  }
  size(); addEventListener('resize', size); requestAnimationFrame(frame);

  // Fade out once the app has drawn its layout (NiceGUI mounts it into #app) and the
  // jump to Weevilspace has played (MIN_SHOW_MS), whichever comes later.
  const MIN_SHOW_MS = 2300;
  const poll = setInterval(function () {
    if (performance.now() - t0 < MIN_SHOW_MS) return;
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
