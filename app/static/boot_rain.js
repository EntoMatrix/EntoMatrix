// The rain of the start screen (app/ui/boot_screen.py writes this file into its pages).
//
// Everything is worked out from the clock and a seed, never from the frame before: two pages
// with the same start time draw the same rain, so it carries on across the switch from the
// splash to the app. `tpRain` uses nothing outside itself but its arguments, because on the
// app page its source runs in a worker, where the busy page cannot hold it up.

// How far the ring is closed `t` usual times after the start. Later than usual it slows down
// and never closes: only the app being ready closes it.
function tpRing(t) {
  return t < .8 ? Math.max(0, t) : .8 + .17 * (1 - Math.exp(-(t - .8) / .6));
}

// o: names, letters, weevil, rim (paths), colours [rain, bright], ground, ringColour, seed,
//    start and usual (ms), still, ring, plus the size
//    {W, H, dpr, zone}. Draws the first frame before it returns.
function tpRain(o, canvas, ringCanvas, done) {
  const CELL = 26, BIT = 17;       // width of a column = size of a weevil; height of a digit
  const FRESH = 62;                // this far behind the weevil, letters are still 0 and 1
  const HOLD = 1.6, FADE = .9;     // seconds a finished name stays, then fades
  const NAME = 23 / 1000, DIGIT = 17 / 1000, PAD = 6;
  const SOFT = 240, TAIL = 6;      // the curtain's soft edge, and the weevils in its tail
  const ctx = canvas.getContext('2d'), rtx = ringCanvas && ringCanvas.getContext('2d');
  const weevil = new Path2D(o.weevil), rim = new Path2D(o.rim), RIM = 860.43;
  let W, H, dpr, zone, columns = [], store = new Map(), running = true;
  let clock = 0, closed = o.ring, opened = 0, last = 0;
  // Seconds of rain so far, by the computer's clock: the same on every page and in a worker.
  function tick() {
    clock = o.still ? 3 : (performance.timeOrigin + performance.now() - o.start) / 1000;
  }

  function random(a, b) {          // a repeatable row of random numbers (mulberry32)
    let s = (o.seed ^ Math.imul(a + 1, 0x9E3779B1) ^ Math.imul(b + 1, 0x85EBCA6B)) >>> 0;
    return function () {
      s = (s + 0x6D2B79F5) >>> 0;
      let t = Math.imul(s ^ (s >>> 15), 1 | s);
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }

  // Weevils, digits and names are drawn once and then copied, so a frame stays cheap.
  function picture(key, w, h, paint) {
    let c = store.get(key);
    if (!c) {
      const cw = Math.ceil(w * dpr), ch = Math.ceil(h * dpr);
      if (typeof document === 'undefined') c = new OffscreenCanvas(cw, ch);
      else { c = document.createElement('canvas'); c.width = cw; c.height = ch; }
      const x = c.getContext('2d'); x.scale(dpr, dpr); paint(x);
      store.set(key, c);
    }
    return c;
  }
  function put(p, x, y) { ctx.drawImage(p, x, y, p.width / dpr, p.height / dpr); }
  function weevilPicture(bright) {           // head down
    return picture('weevil' + bright, CELL, CELL, function (x) {
      x.translate(CELL / 2, CELL / 2); x.rotate(Math.PI); x.scale(CELL / 200, CELL / 200);
      x.translate(-128, -128); x.fillStyle = o.colours[bright]; x.fill(weevil);
    });
  }
  function digitPicture(digit, bright) {
    return picture('digit' + digit + bright, CELL, BIT, function (x) {
      const l = o.letters[digit];
      x.translate(CELL / 2 - l[0] * DIGIT / 2, BIT / 2 + 5.7); x.scale(DIGIT, -DIGIT);
      x.fillStyle = o.colours[bright]; x.fill(new Path2D(l[1]));
    });
  }
  function namePicture(m, bright) {          // turned sideways, like on a book spine
    return picture('name' + bright + m.name, CELL, m.len + 2 * PAD, function (x) {
      x.translate(CELL / 2 - 6, PAD); x.rotate(Math.PI / 2); x.fillStyle = o.colours[bright];
      Array.from(m.name).forEach(function (ch, i) {
        x.save(); x.translate(m.ends[i], 0); x.scale(NAME, -NAME);
        x.fill(new Path2D(o.letters[ch][1])); x.restore();
      });
    });
  }
  function softPicture() {                   // wipes the canvas, more and more upwards
    return picture('soft', CELL + 2, SOFT, function (x) {
      const g = x.createLinearGradient(0, 0, 0, SOFT);
      for (let i = 0; i <= 8; i++) {
        const s = i / 8; g.addColorStop(s, 'rgba(0,0,0,' + (1 - s * s * (3 - 2 * s)) + ')');
      }
      x.fillStyle = g; x.fillRect(0, 0, CELL + 2, SOFT);
    });
  }

  // Badge and title stay free: no name crosses them, and weevils fade near them.
  function blocked(x, top, bottom) {
    return x + CELL > zone.left && x < zone.right && bottom > zone.top && top < zone.bottom;
  }
  function clearness(x, y) {
    const dx = Math.max(zone.left - x, 0, x - zone.right);
    const dy = Math.max(zone.top - y, 0, y - zone.bottom);
    return Math.min(1, Math.hypot(dx, dy) / 45);
  }

  // One weevil writes a column of names, with 0 and 1 between them. The next one follows when
  // the first name has faded.
  function send(c) {
    const k = c.sent++, r = random(c.i, k), marks = [];
    const y = k ? -CELL : r() * o.H * 1.25;  // the first ones start in the middle of the rain
    let at = 8 + r() * (k ? 60 : o.H * .25);
    while (at < H) {
      const name = o.names[Math.floor(r() * o.names.length)], ends = [0];
      for (const ch of name) ends.push(ends[ends.length - 1] + o.letters[ch][0] * NAME * 1.06);
      const len = ends[ends.length - 1];
      if (blocked(c.x, at, at + len)) { at = zone.bottom + 4 + r() * 30; continue; }
      marks.push({ name: name, ends: ends, at: at, len: len });
      at += len + 16;
      const digits = [];
      for (let n = 3 + Math.floor(r() * 5); n > 0; n--) digits.push(r() < .5 ? 0 : 1);
      if (!blocked(c.x, at, at + digits.length * BIT))
        marks.push({ digits: digits, at: at, len: digits.length * BIT });
      at += digits.length * BIT + 14;
    }
    const f = marks[0], l = marks[marks.length - 1], stay = HOLD + FADE;
    const time = c.next;
    c.next = time + ((f ? f.at + f.len : H) - y) / c.v + (f ? stay : 0);
    c.drops.push({ y: y, time: time, marks: marks,
                   end: time + Math.max((H + CELL - y) / c.v,
                                        l ? (l.at + l.len - y) / c.v + stay : 0) });
  }

  function size(s) {
    W = s.W; H = s.H; dpr = s.dpr; zone = s.zone; store = new Map();
    canvas.width = Math.round(W * dpr); canvas.height = Math.round(H * dpr);
    if (ringCanvas) ringCanvas.width = ringCanvas.height = Math.round(s.badge * dpr);
    if (rtx) rtx.setTransform(ringCanvas.width / 256, 0, 0, ringCanvas.width / 256, 0, 0);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    columns = [];
    for (let i = 0; i * CELL < W; i++) {
      const r = random(i, -1), bright = r() < .4 ? 1 : 0;
      // On whole screen pixels, so neighbouring columns leave no line between them.
      const x = Math.round(i * CELL * dpr) / dpr;
      columns.push({ i: i, x: x, w: Math.round((i + 1) * CELL * dpr) / dpr - x, bright: bright,
                     v: 150 + r() * 130, strength: bright ? 1 : .38 + .3 * r(),
                     delay: r() * .28, sent: 0, next: 0, drops: [] });
    }
    draw(0);
  }

  function drawColumn(c) {
    while (c.next <= clock) send(c);
    c.drops = c.drops.filter(function (d) { return d.end > clock; });
    for (const d of c.drops) {
      const y = d.y + c.v * (clock - d.time);
      for (const m of d.marks) {
        const past = y - m.at;               // how far the weevil is past the start
        if (past < 0) break;
        const a = c.strength
          * Math.min(1, Math.max(0, 1 - ((past - m.len) / c.v - HOLD) / FADE));
        if (a <= 0) continue;
        if (m.digits) {
          for (let i = 0; i < m.digits.length; i++) {
            const in_ = Math.min(1, (past - i * BIT) / BIT - 1);     // each fades in
            if (in_ <= 0) break;
            ctx.globalAlpha = a * .55 * in_;
            put(digitPicture(m.digits[i], c.bright), c.x, m.at + i * BIT);
          }
          continue;
        }
        // Behind the weevil 0 and 1 flicker, and turn into the name without a step.
        const settled = Math.min(m.len + PAD, past - FRESH);
        if (settled > 0) {
          const p = namePicture(m, c.bright), h = Math.min(p.height / dpr, settled + PAD);
          ctx.globalAlpha = a;
          ctx.drawImage(p, 0, 0, p.width, h * dpr, c.x, m.at - PAD, p.width / dpr, h);
        }
        for (let i = Math.max(0, Math.floor(settled / BIT)); (i + 1) * BIT <= m.len; i++) {
          const in_ = Math.min(1, (past - i * BIT) / BIT - 1);
          if (in_ <= 0) break;
          const out = Math.min(1, Math.max(0, i + 1 - settled / BIT));
          ctx.globalAlpha = a * .9 * in_ * out;
          put(digitPicture((Math.floor(clock * 9) + i * 7 + m.name.length) % 3 % 2, c.bright),
              c.x, m.at + i * BIT);
        }
      }
      if (y < H + CELL) {
        ctx.globalAlpha = Math.max(.6, c.strength) * clearness(c.x + CELL / 2, y + CELL / 2);
        put(weevilPicture(c.bright), c.x, y);
      }
    }
  }

  // The curtain falls out of the running rain: in every column a weevil runs down, and behind
  // it the canvas becomes transparent softly and uncovers the app.
  function openColumn(c, t) {
    const front = 700 * t + 2300 * t * t - CELL;
    if (t <= 0) return true;
    ctx.globalAlpha = 1;
    if (front > SOFT) ctx.clearRect(c.x, 0, c.w, front - SOFT);
    ctx.save(); ctx.beginPath(); ctx.rect(c.x, 0, c.w, H); ctx.clip();
    ctx.globalCompositeOperation = 'destination-out';
    put(softPicture(), c.x - 1, front - SOFT); ctx.restore();
    for (let k = TAIL - 1; k >= 0; k--) {
      ctx.globalAlpha = Math.pow(1 - k / TAIL, 1.5);
      put(weevilPicture(k ? 0 : 1), c.x, front - k * CELL);
    }
    return front - SOFT < H;
  }

  function draw(now) {
    ctx.globalAlpha = 1; ctx.fillStyle = o.ground; ctx.fillRect(0, 0, W, H);
    for (const c of columns) drawColumn(c);
    let falling = !opened;
    if (opened) for (const c of columns)
      if (openColumn(c, (now - opened) / 1000 - .1 - c.delay)) falling = true;
    ctx.globalAlpha = 1;
    if (rtx) {
      rtx.clearRect(0, 0, 256, 256); rtx.strokeStyle = o.ringColour; rtx.lineWidth = 14;
      if (closed >= .999) rtx.setLineDash([]);
      else rtx.setLineDash([closed * RIM, RIM]);
      if (closed > 0) rtx.stroke(rim);
    }
    return falling;
  }
  function frame(now) {
    if (!running) return;
    const dt = last ? Math.min(.1, (now - last) / 1000) : 0; last = now;
    tick();
    const goal = opened ? 1.02 : tpRing((Date.now() - o.start) / o.usual);
    closed = Math.min(1, Math.max(closed, closed + (goal - closed) * (1 - Math.exp(-dt * (opened ? 14 : 8)))));
    if (!draw(now)) { running = false; done(); return; }
    requestAnimationFrame(frame);
  }
  tick(); size(o); requestAnimationFrame(frame);
  return {
    size: size,
    open: function () { opened = performance.now(); },
    stop: function () { running = false; }
  };
}
