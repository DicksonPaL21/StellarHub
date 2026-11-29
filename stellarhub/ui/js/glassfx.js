/* StellarHub · Liquid glass (3.0.0, an experiment; setting liquidGlass, Settings > Animation, on by default).
   For the mouse, touch and pen (Pointer Events); the controller and the keyboard never see it.
   - Press: what you press (dock icons, buttons, tabs, Home tiles, rows that act) sinks a little at once (by about the same
     few pixels whatever its size) and lights up like glass under the pointer: a soft caustic that follows it and a
     brighter rim. Released, it comes back on a gentle spring. A plain click is exactly what it was: nothing is
     prevented, the press only adds the look (and stands in for the CSS :active scale of the controls it handles).
   - Long press (450 ms without moving): on a dock icon, a small peek of the module (its status and up to four of its
     palette actions and sections; slide onto one and let go, or tap it); on a Home Mosaic tile, the tile lifts and its
     component sheet grows out of it. The click that would follow a long press never arrives.
   - Stretch: pressing a Home Mosaic tile (or the System health card) and dragging past the threshold pulls its glass
     toward the pointer, rubber-banded (at most ~16 px), longer along the pull and a little thinner across it, the
     drawing inside lagging behind like seen through thick glass, the highlight bending with it. Let go and it springs
     back with a damped wobble (the one place with overshoot, on purpose). It never moves or reorders anything, and the
     click after a stretch is swallowed. Touch keeps scrolling the compact layout (touch-action pan-y there).
   - Off (nothing runs, no listener but pointerdown, click and contextmenu): the setting off, prefers-reduced-motion,
     intensity Minimum, Calm StellarHub (SH.state.fxPaused), controller mode. Lighter effects: the press and the stretch
     without the light, and the release without the wobble.
   Cost: zero when idle. The press and release are Web Animations on the individual scale/translate properties (they run
   on the compositor and never fight the transform other code animates); a frame is asked for only while a stretch moves
   (one per pointer move). The pure part (thresholds, the long press, the click suppression, the rubber band, the
   springs) runs in Node: tests/test_glassfx.py. */
'use strict';
(() => {
/* ---------- the pure part ---------- */
const CFG = {
  SLOP: { mouse: 5, pen: 7, touch: 10 },   /* px a press may wander before it is a drag (no long press any more) */
  HOLD: 450,                               /* ms for a long press */
  TOUCH_DELAY: 70,                         /* ms before a touch shows its press: a swipe that scrolls never flashes */
  PULL: 16,                                /* px: the stretch tends to this, never reaches it */
  SUPPRESS: 800,                           /* ms after the release in which the click it causes is swallowed */
};
/* what the feature does right now: 'off', 'lite' (no light, no wobble) or 'full' */
function level(env) {
  if (!env || env.on === false || env.reduced || env.fxPaused || env.pad || env.int === 'min') return 'off';
  return env.lite ? 'lite' : 'full';
}
/* the rubber band: how far the glass gives for a pull of d px (0 at 0, always under max, ever slower) */
const band = (d, max = CFG.PULL) => max * (1 - 1 / (1 + Math.abs(d) * .55 / max));
/* the stretched glass for a pull (dx, dy) on a w × h box, as translate (px) and scale about its centre: the near edge
   reaches toward the pointer by the band, the far edge follows by less than half, across the pull it thins a little */
function pull(dx, dy, w, h, max = CFG.PULL) {
  const d = Math.hypot(dx, dy);
  if (!(d > 1e-6)) return { t: 0, amt: 0, tx: 0, ty: 0, sx: 1, sy: 1, ux: 0, uy: 0, ang: 180 };
  const t = band(d, max), ux = dx / d, uy = dy / d, W = Math.max(w, 1), H = Math.max(h, 1);
  const grow = t * .55, thin = t * .18;
  const sx = 1 + (Math.abs(ux) * grow - Math.abs(uy) * thin) / W, sy = 1 + (Math.abs(uy) * grow - Math.abs(ux) * thin) / H;
  /* scaled from the far side = scaled from the centre plus half the growth toward the pull */
  const tx = ux * t * .45 + (sx - 1) * W / 2 * Math.sign(ux), ty = uy * t * .45 + (sy - 1) * H / 2 * Math.sign(uy);
  return { t, amt: t / max, tx, ty, sx, sy, ux, uy, ang: Math.atan2(ux, -uy) * 180 / Math.PI };
}
/* A damped spring from 1 to 0, as a CSS linear() easing of the progress (1 - x: past 1 where it overshoots) and the time
   it takes to settle. zeta < 1 wobbles, 1 settles without overshoot; hz is its natural frequency. */
function spring(zeta = .5, hz = 3, eps = .003, cap = 1600) {
  const w = 2 * Math.PI * hz, h = 1 / 1000; let x = 1, v = 0, ms = 0, still = 0;
  const xs = [1];
  for (ms = 1; ms <= cap; ms++) {
    for (let i = 0; i < 4; i++) { const a = -w * w * x - 2 * zeta * w * v; v += a * h / 4; x += v * h / 4; }
    xs.push(x);
    if (Math.abs(x) < eps && Math.abs(v) < eps * w) { if (++still > 24) break; } else still = 0;
  }
  ms = Math.min(ms, cap);
  const n = Math.max(12, Math.min(90, Math.round(ms / 12))), pts = [];
  for (let i = 0; i <= n; i++) pts.push(1 - xs[Math.round(i / n * (xs.length - 1))]);
  pts[0] = 0; pts[n] = 1;
  return { pts, ms, peak: Math.max(...pts), ease: `linear(${pts.map(p => +p.toFixed(4)).join(',')})` };
}
/* one pointer press, from down to up: 'press' (still), 'moved' (wandered off: no long press), 'held' (the long press
   fired), 'stretch' (a stretchable panel being pulled). up()/cancel() say whether the click that follows is swallowed. */
class Gesture {
  /* o.sideways: only a pull that starts mostly sideways stretches (a finger on a panel that lets the page scroll
     vertically: the browser takes a vertical swipe a moment later, which must not flash a stretch first) */
  constructor(o = {}) { this.o = { hold: !!o.hold, stretch: !!o.stretch, sideways: !!o.sideways }; this.st = 'idle'; }
  down(x, y, t, kind = 'mouse') {
    Object.assign(this, { st: 'press', x0: x, y0: y, t0: t, kind, dx: 0, dy: 0 });
    return { holdAt: this.o.hold ? t + CFG.HOLD : null };
  }
  slop() { return CFG.SLOP[this.kind] || CFG.SLOP.mouse; }
  move(x, y) {
    if (this.st === 'idle') return null;
    this.dx = x - this.x0; this.dy = y - this.y0;
    const far = Math.hypot(this.dx, this.dy) > this.slop();
    if (this.st === 'press' && far) {
      if (this.o.stretch && !(this.o.sideways && Math.abs(this.dy) > Math.abs(this.dx))) { this.st = 'stretch'; return { type: 'stretch-start', dx: this.dx, dy: this.dy }; }
      this.st = 'moved'; return { type: 'hold-cancel' };
    }
    if (this.st === 'stretch') return { type: 'stretch', dx: this.dx, dy: this.dy };
    if (this.st === 'held') return { type: 'held-move', x, y };
    return null;
  }
  /* the long-press timer: fires only on a press that has not moved */
  hold(t) {
    if (this.st !== 'press' || !this.o.hold || t - this.t0 < CFG.HOLD - 1) return false;
    this.st = 'held'; return true;
  }
  up() { const from = this.st; this.st = 'idle'; return { type: 'release', from, suppress: from === 'held' || from === 'stretch' }; }
  /* the browser took the pointer (a scroll, a pinch) or the press was abandoned: no click comes, nothing to swallow
     unless the long press already fired */
  cancel() { const from = this.st; this.st = 'idle'; return { type: 'release', from, suppress: from === 'held' }; }
}
/* the click a long press or a stretch would cause: armed at the release, swallowed once within CFG.SUPPRESS, forgotten at
   the next press (a quick real click right after is never eaten) */
function suppressor(ms = CFG.SUPPRESS) {
  let until = -1;
  return { arm(t) { until = t + ms; }, clear() { until = -1; }, take(t) { if (until >= 0 && t <= until) { until = -1; return true; } return false; },
    get armed() { return until >= 0; } };
}
/* how deep a press sinks: about the same few pixels on a 36 px icon and a 600 px tile (scale 0.95 to 0.975) */
const depth = (w, h) => 1 - Math.min(.05, Math.max(.025, 4 / Math.max(w, h, 1)));
const PURE = { CFG, level, band, pull, spring, Gesture, suppressor, depth };
if (typeof window === 'undefined' || !window.document || !window.SH || !SH.state) { if (typeof module !== 'undefined') module.exports = PURE; return; }

/* ---------- the page ---------- */
const { $, state, EASE, ic, esc } = SH;
const ROOT = document.documentElement;
const reduceMQ = matchMedia('(prefers-reduced-motion: reduce)');
const lvl = () => level({ on: state.settings.liquidGlass !== false, reduced: reduceMQ.matches, int: SH.effInt(), fxPaused: state.fxPaused,
  pad: ROOT.classList.contains('pad-mode'), lite: !!state.lite });
/* CSS needs to know (touch-action on the tiles, the :active scale it stands in for): html[data-gfx=off|lite|full] */
const mark = () => { const v = lvl(); if (ROOT.dataset.gfx !== v) ROOT.dataset.gfx = v; };
['setting', 'power', 'profile', 'boot', 'look'].forEach(ev => SH.on(ev, () => setTimeout(mark, 0)));
if (reduceMQ.addEventListener) reduceMQ.addEventListener('change', mark);
mark();

/* what can be pressed, what never, what stretches, what gets the light, what has a long press */
const PRESS = ['.dk', '.hv-bento .bt', '.pan.healthp', '.btn', '.iconbtn', '.wc', '.search', '.mode', '.pf-pill', '.bug-btn', '.vit', '.pend', '.nx',
  '.tool', '.vcard', '.lang', '.swatch', '.subnav button', '.seg button', 'button.row', '.row[role=button]', '.pal .it', '.ms-row[data-go]',
  '.pf-opt', '.gfx-peek button', 'button', 'a[href]', '[role=button]', '[role=tab]', '[role=menuitem]', '[role=option]'].join(', ');
const NEVER = 'input, textarea, select, [contenteditable], .toggle, [role=switch], [role=slider], .rng, .rz, canvas, video, [data-nogfx], .st-map, .m3-stage, .m3-canvas, [draggable=true]';
const STRETCH = '.hv-bento .bt, .pan.healthp';
const LENS = '.dk, .hv-bento .bt, .pan.healthp, .btn, .iconbtn, .search, .mode, .pf-pill, .vit, .pend, .nx, .tool, .vcard, .lang, .subnav button, .seg button, button.row, .pal .it, .ms-row[data-go], .pf-opt, .gfx-peek button';
const holdKind = el => el.matches('.dk[data-go]') ? 'peek' : el.matches('.hv-bento .bt[data-comp]') ? 'lift' : null;

const took = new WeakSet();       /* the pointerdowns handled here (bento.js leaves its own press to it) */
const supp = suppressor();
const debug = { rafs: 0, presses: 0, holds: 0, stretches: 0, swallowed: 0 };
let P = null;                     /* the press in progress */
let raf = 0, lastLongAt = -1e9;

const now = () => performance.now();
const kind = e => e.pointerType === 'touch' ? 'touch' : e.pointerType === 'pen' ? 'pen' : 'mouse';
const scaleOf = el => { const s = getComputedStyle(el).scale; return !s || s === 'none' ? '1' : s; };
const transOf = el => { const s = getComputedStyle(el).translate; return !s || s === 'none' ? '0px' : s; };
const motionK = () => SH.motion();
/* the springs: the press comes back gently; the stretch wobbles (full) or settles (lite) */
const SPR = { press: spring(.52, 3.4), wobble: spring(.32, 2.8), calm: spring(.62, 2.6), flat: spring(1, 3.2) };
const releaseSpring = (lite, stretch) => lite ? SPR.flat : stretch ? (SH.effInt() === 'normal' ? SPR.calm : SPR.wobble) : SPR.press;

function target(e) {
  const t = e.target; if (!t || !t.closest) return null;
  if (t.closest(NEVER)) return null;
  const el = t.closest(PRESS);
  if (!(el instanceof HTMLElement) || el.disabled || el.getAttribute('aria-disabled') === 'true' || el.closest('[inert]')) return null;
  return el;
}

/* ---------- press ---------- */
function onDown(e) {
  if (!e.isTrusted || !e.isPrimary || (e.pointerType === 'mouse' && e.button !== 0) || e.button > 0) return;
  supp.clear();
  if (peek.open && !peek.el.contains(e.target)) closePeek();
  if (P) endPress(true);
  const L = lvl(); if (L === 'off') return;
  const el = target(e); if (!el) return;
  const r = el.getBoundingClientRect();
  if (!r.width || !r.height) return;
  const stretch = el.matches(STRETCH), hk = holdKind(el);
  /* a huge clickable surface that is not one of ours (a whole panel that is a button) only stretches if it is listed */
  if (!stretch && r.width * r.height > innerWidth * innerHeight * .3) return;
  took.add(e);
  debug.presses++;
  const g = new Gesture({ hold: !!hk, stretch, sideways: stretch && kind(e) !== 'mouse' && /pan-y|auto|manipulation/.test(getComputedStyle(el).touchAction) });
  g.down(e.clientX, e.clientY, now(), kind(e));
  const host = el.matches('.hv-bento .bt') ? (el.querySelector('.tilt') || el) : el;
  P = { el, host, g, L, r, id: e.pointerId, kind: kind(e), hk, stretch, s: depth(r.width, r.height), x: e.clientX, y: e.clientY,
    art: el.matches('.hv-bento .bt') ? el.querySelector('.art') : null, shown: false, lens: null, a: null, timers: [] };
  el.classList.add('gfx-p');
  /* touch waits a moment: a swipe that becomes a scroll cancels before anything shows */
  if (P.kind === 'touch') P.timers.push(setTimeout(() => P && P.el === el && showPress(), CFG.TOUCH_DELAY)); else showPress();
  if (hk) P.timers.push(setTimeout(onHold, CFG.HOLD));
  addEventListener('pointermove', onMove, true);
  addEventListener('pointerup', onUp, true);
  addEventListener('pointercancel', onCancel, true);
  addEventListener('dragstart', onCancel, true);
  addEventListener('blur', onCancel);
}
function showPress() {
  if (!P || P.shown) return; P.shown = true;
  const { el, s, hk } = P, k = motionK();
  if (P.L === 'full' && P.host.matches(LENS + ', .tilt')) addLens();
  /* a press that can become a long press sinks, waits, then rises toward its "lift" (tiles) or back (dock) as the hold
     completes, so the long press is felt coming; the rest just sink */
  const kf = hk ? [{ scale: '1', easing: EASE.snappy }, { scale: String(s), offset: .24 }, { scale: String(s), offset: .42, easing: 'cubic-bezier(.5,0,.75,0)' },
    { scale: hk === 'lift' ? '1.025' : '1.04', translate: hk === 'lift' ? '0px -3px' : '0px 0px' }]
    : [{ scale: '1' }, { scale: String(s) }];
  if (hk) kf[0].translate = kf[1].translate = kf[2].translate = '0px 0px';
  P.a = el.animate(kf, { duration: hk ? CFG.HOLD - (P.kind === 'touch' ? CFG.TOUCH_DELAY : 0) : Math.max(1, 110 * k), easing: hk ? 'linear' : EASE.snappy, fill: 'forwards' });
}
function addLens() {
  const h = P.host, lens = document.createElement('i');
  lens.className = 'gfx-lens'; lens.setAttribute('aria-hidden', 'true');
  if (getComputedStyle(h).position === 'static') h.classList.add('gfx-rel');
  /* inside a tile's glass (.tilt) it goes last; elsewhere first, under the label and icon */
  if (h.classList.contains('tilt')) h.appendChild(lens); else h.insertBefore(lens, h.firstChild);
  P.lens = lens; P.hr = h.getBoundingClientRect();
  lensAt(P.x, P.y, null);
  requestAnimationFrame(() => lens.classList.add('on'));  /* one frame, once: the fade-in needs its start drawn */
  debug.rafs++;
}
function lensAt(x, y, p) {
  const L = P && P.lens; if (!L) return;
  const r = P.hr, gx = Math.max(-.2, Math.min(1.2, (x - r.left) / r.width)), gy = Math.max(-.2, Math.min(1.2, (y - r.top) / r.height));
  L.style.setProperty('--gx', (gx * 100).toFixed(1) + '%'); L.style.setProperty('--gy', (gy * 100).toFixed(1) + '%');
  if (p) { L.style.setProperty('--gs', p.amt.toFixed(3)); L.style.setProperty('--ga', p.ang.toFixed(1)); }
}
function onMove(e) {
  if (!P || e.pointerId !== P.id) return;
  P.x = e.clientX; P.y = e.clientY;
  const r = P.g.move(e.clientX, e.clientY);
  if (!r) { if (P.lens && P.g.st !== 'stretch') kick(); return; }
  if (r.type === 'hold-cancel') { clearTimers(); settleHold(); kick(); return; }
  if (r.type === 'stretch-start') {
    clearTimers(); debug.stretches++;
    if (!P.shown) showPress();
    if (P.a) { P.a.cancel(); P.a = null; }
    try { P.el.setPointerCapture(e.pointerId); } catch {}
    P.el.classList.add('gfx-pull');
    P.base = P.s;                    /* the press lets go as the pull starts: back to full size over a few frames */
    frame(); return;                 /* drawn now: the press animation just stopped, no frame may show it undone */
  }
  if (r.type === 'held-move') { peekHover(e.clientX, e.clientY); return; }
  kick();
}
/* a long press that wandered off: no lift coming, it stays pressed */
function settleHold() {
  if (!P || !P.a || !P.hk) return;
  const cur = scaleOf(P.el), tr = transOf(P.el); P.a.cancel();
  P.a = P.el.animate([{ scale: cur, translate: tr }, { scale: String(P.s), translate: '0px 0px' }], { duration: Math.max(1, 160 * motionK()), easing: EASE.snappy, fill: 'forwards' });
}
function kick() { if (!raf) { raf = requestAnimationFrame(frame); debug.rafs++; } }
function frame() {
  raf = 0; if (!P) return;
  if (P.g.st !== 'stretch') { lensAt(P.x, P.y, null); return; }
  const { el, r, g } = P;
  P.base += (1 - P.base) * .35; if (Math.abs(1 - P.base) < 1e-3) P.base = 1;
  const p = pull(g.dx, g.dy, r.width, r.height, P.L === 'lite' ? CFG.PULL * .75 : CFG.PULL);
  el.style.translate = `${p.tx.toFixed(2)}px ${p.ty.toFixed(2)}px`;
  el.style.scale = `${(p.sx * P.base).toFixed(4)} ${(p.sy * P.base).toFixed(4)}`;
  if (P.art && P.L === 'full') P.art.style.translate = `${(-p.tx * .4).toFixed(2)}px ${(-p.ty * .4).toFixed(2)}px`;
  lensAt(P.x, P.y, p);
  if (P.base !== 1) kick();
}
function clearTimers() { if (P) { P.timers.forEach(clearTimeout); P.timers = []; } }
function onHold() {
  if (!P || !P.g.hold(now())) return;
  debug.holds++; lastLongAt = now();
  const { el, hk } = P;
  if (hk === 'lift') {
    /* the sheet grows out of the lifted tile (component-sheet.js reads its box now); it sounds as a click on it would */
    SH.sound('panel_open');
    try { SH.openComponent(el.dataset.comp, el); } catch (e) { console.error(e); }
  } else if (hk === 'peek') openPeek(el);
}
function onUp(e) { if (!P || e.pointerId !== P.id) return; endPress(false); }
function onCancel(e) { if (!P || (e && e.pointerId !== undefined && e.pointerId !== P.id)) return; endPress(true); }
function endPress(cancelled) {
  const p = P; if (!p) return; P = null;
  clearTimers();
  removeEventListener('pointermove', onMove, true); removeEventListener('pointerup', onUp, true);
  removeEventListener('pointercancel', onCancel, true); removeEventListener('dragstart', onCancel, true); removeEventListener('blur', onCancel);
  if (raf) { cancelAnimationFrame(raf); raf = 0; }
  const r = cancelled ? p.g.cancel() : p.g.up();
  if (r.suppress) supp.arm(now());
  /* drag-and-release onto a peek item runs it */
  if (!cancelled && r.from === 'held' && peek.open && peek.hot) { const b = peek.hot; peek.hot = null; SH.sound.gesture(); runPeek(b); }
  const { el } = p, k = motionK();
  /* a tap on touch shorter than the delay still gets its press, as one quick pulse */
  if (!p.shown && !cancelled) { el.animate([{ scale: '1' }, { scale: String(p.s), offset: .35 }, { scale: '1' }], { duration: Math.max(1, 240 * k), easing: EASE.out }); }
  const stretched = r.from === 'stretch', sp = releaseSpring(p.L === 'lite', stretched);
  if (p.shown) {
    const from = { scale: scaleOf(el), translate: transOf(el) }, art = p.art && p.art.style.translate ? transOf(p.art) : null;
    if (p.a) p.a.cancel();
    el.style.translate = ''; el.style.scale = '';
    const d = Math.max(1, sp.ms * k);
    el.animate([from, { scale: '1', translate: '0px 0px' }], { duration: d, easing: sp.ease });
    if (art) { p.art.style.translate = ''; p.art.animate([{ translate: art }, { translate: '0px 0px' }], { duration: d, easing: sp.ease }); }
  }
  el.classList.remove('gfx-pull');
  setTimeout(() => el.classList.remove('gfx-p'), 0);  /* after this event: the CSS :active scale must not snap back in under it */
  const lens = p.lens;
  if (lens) {
    lens.classList.remove('on');
    setTimeout(() => { lens.remove(); if (!p.host.querySelector('.gfx-lens')) p.host.classList.remove('gfx-rel'); }, Math.max(60, 320 * k));
  }
}
/* the click after a long press or a stretch never reaches the page (nor the sounds: this listener comes after
   sounds.js's first one, which only takes notes, and stops the rest) */
addEventListener('click', e => {
  if (supp.armed && supp.take(now())) { e.preventDefault(); e.stopImmediatePropagation(); debug.swallowed++; }
}, true);
/* a long touch or pen press is a right-click to Windows: no context menu over a press or a long press */
addEventListener('contextmenu', e => {
  if ((P && P.kind !== 'mouse') || now() - lastLongAt < 1200) e.preventDefault();
}, true);
addEventListener('pointerdown', onDown, true);

/* ---------- the dock peek ---------- */
const peek = { el: null, open: false, hot: null, items: [], dk: null };
function peekItems(id) {
  const all = typeof SH.paletteItems === 'function' ? SH.paletteItems() : [];
  const acts = all.filter(i => i.g === 'Actions' && (i.go === id || (i.go === 'settings' && i.section === id)));
  const tabs = new Set(acts.map(a => a.tab).filter(Boolean));
  const secs = all.filter(i => i.g === 'Sections' && i.go === id && !tabs.has(i.tab));
  return [...acts, ...secs].slice(0, 4);
}
function peekStatus(id) {
  const A = SH.activity; if (!A || id === 'home') return null;
  const run = A.of(id), done = !run && A.done(id);
  const text = typeof SH.dockStatus === 'function' ? SH.dockStatus(run, done) : '';
  return text ? { text, cls: run ? 'run' : done && done.ok ? 'ok' : 'err' } : null;
}
function openPeek(dk) {
  const id = dk.dataset.go, m = SH.modById && SH.modById(id); if (!m) return;
  if (!peek.el) {
    peek.el = document.createElement('div'); peek.el.className = 'gfx-peek'; peek.el.setAttribute('role', 'menu');
    document.body.appendChild(peek.el);
    peek.el.addEventListener('click', e => { const b = e.target.closest('button'); if (!b) return; SH.sound.claim(); runPeek(b); });
    peek.el.addEventListener('pointermove', e => { if (!P) peekHover(e.clientX, e.clientY); });
  }
  const st = peekStatus(id), items = peek.items = peekItems(id);
  peek.el.setAttribute('aria-label', m.name);
  peek.el.innerHTML = `<button class="gfx-ph" role="menuitem" data-k="open"><span class="gfx-pi">${ic(m.icon)}</span><span class="gfx-pt"><b>${esc(m.name)}</b>`
    + `<small class="${st ? 'gfx-st ' + st.cls : ''}">${esc(st ? st.text : m.desc || SH.t('Open'))}</small></span></button>`
    + (items.length ? `<div class="gfx-pl">${items.map((it, k) => `<button class="gfx-it" role="menuitem" data-k="${k}"><span class="gfx-ii">${ic(it.ic || m.icon)}</span><span>${esc(it.t)}</span></button>`).join('')}</div>` : '');
  peek.dk = dk; dk.classList.add('gfx-peeking');
  peek.el.classList.add('on'); peek.open = true;
  const W = Math.min(320, innerWidth - 24), r = dk.getBoundingClientRect(), dock = dk.closest('.dock'), dr = (dock || dk).getBoundingClientRect();
  const cx = r.left + r.width / 2, left = Math.max(12, Math.min(innerWidth - W - 12, cx - W / 2));
  /* above the dock and its magnified icons (they grow by up to 30 % while the pointer is on them) */
  peek.el.style.width = W + 'px'; peek.el.style.left = left + 'px'; peek.el.style.bottom = Math.max(8, innerHeight - dr.top + 26) + 'px';
  peek.el.style.transformOrigin = `${(cx - left).toFixed(0)}px 100%`;
  SH.anim(peek.el, [{ opacity: 0, transform: 'translate3d(0,10px,0) scale(.9)' }, { opacity: 1, transform: 'none' }], { d: 340, e: EASE.spring });
  addEventListener('keydown', peekKey, true);
  addEventListener('resize', closePeek);
  addEventListener('wheel', closePeek, { passive: true });
  peek.off = SH.on('view', () => closePeek());
}
function peekHover(x, y) {
  if (!peek.open) return;
  const hit = document.elementFromPoint(x, y), b = hit && peek.el.contains(hit) ? hit.closest('button') : null;
  if (b === peek.hot) return;
  if (peek.hot) peek.hot.classList.remove('hot');
  peek.hot = b; if (b) b.classList.add('hot');
}
function runPeek(b) {
  const id = peek.dk && peek.dk.dataset.go, k = b.dataset.k, it = k === 'open' ? null : peek.items[+k];
  closePeek();
  if (!id) return;
  if (it && it.run) it.run(); else if (it) SH.go(it.go, { tab: it.tab, section: it.section }); else SH.go(id);
}
function peekKey(e) { if (e.key === 'Escape') { e.preventDefault(); e.stopImmediatePropagation(); closePeek(); } }
function closePeek() {
  if (!peek.open) return; peek.open = false; peek.hot = null;
  removeEventListener('keydown', peekKey, true); removeEventListener('resize', closePeek); removeEventListener('wheel', closePeek);
  if (peek.off) { peek.off(); peek.off = null; }
  if (peek.dk) { const dk = peek.dk; setTimeout(() => dk.classList.remove('gfx-peeking'), 200); }
  const el = peek.el, a = SH.anim(el, [{ opacity: 1, transform: 'none' }, { opacity: 0, transform: 'translate3d(0,6px,0) scale(.96)' }], { d: 150 });
  const done = () => { if (!peek.open) el.classList.remove('on'); };
  if (a && a.finished) a.finished.then(done, done); else done();
}

SH.glassfx = { took: e => took.has(e), level: lvl, get pressing() { return !!P; }, get stretching() { return !!P && P.g.st === 'stretch'; },
  peek: { open: () => peek.open, close: closePeek }, debug, PURE };
})();
