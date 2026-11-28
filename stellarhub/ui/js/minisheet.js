/* StellarHub · mini sheet (3.0.0): the one small dialog that Health over time, the Weekly report and "What's new" use.

     const h = SH.minisheet.open({
       id: 'weekly', icon: 'calendar', title: t('Your week'), sub: '23 – 29 Nov',
       head(el) {},      // optional: something next to the title (a segmented control)
       body(el) {},      // fills the body; it scrolls inside the sheet
       actions: [{ label: t('Close'), pri: true }, { label: t('Don’t send weekly reports'), ghost: true, run(h) {} }],
       origin: el,       // optional: the sheet grows out of it (and shrinks back into it)
       onClose(why) {},  // once, when it has closed: 'close' (X, Esc, controller B, the backdrop, an action) or 'replaced'
     });
     h.el (the dialog), h.update(fn) (fn(body, h) again, or { title, sub, actions }), h.close(), h.open (still showing)

   One at a time: opening another one replaces it at once (no second sound, no closing animation in between). An action
   closes the sheet and then runs (run(h)); keep: true runs it and leaves the sheet open. A row of the body that opens a
   module is <div class="ms-row" data-go="storage" data-tab="map" role="button" tabindex="0">: the sheet closes and the
   module opens (it makes the sound). Sounds (sounds.js), focus trap, B and Esc, focus back to the opener (gamepad.js):
   .ms-o.on is in their MODALS. Looks like the component sheet (css/minisheet.css), 560 px wide. */
'use strict';
(() => {
const { $, anim, EASE, ic, esc } = SH;
const t = SH.t;

const root = document.createElement('div'); root.className = 'ms-o';
root.innerHTML = '<div class="ms-scrim"></div><div class="ms" role="dialog" aria-modal="true" aria-labelledby="msTitle"></div>';
document.body.appendChild(root);
const box = $('.ms', root), scrim = $('.ms-scrim', root);
let cur = null, gen = 0;

const plain = () => SH.effInt() === 'min';
function actionsHTML(list) {
  return (list || []).map((a, i) => `<button class="btn ${a.pri ? 'pri' : a.ghost ? 'ghost' : 'sec'}" data-ms-act="${i}">${a.icon ? ic(a.icon) : ''}${esc(a.label)}</button>`).join('');
}
function headHTML(o) {
  return `<header class="ms-h"><span class="ms-ic">${ic(o.icon || 'info')}</span><div class="ms-t"><h2 id="msTitle">${esc(o.title || '')}</h2>${o.sub ? `<span class="ms-sub">${esc(o.sub)}</span>` : ''}</div>
    <div class="ms-hx"></div><button class="iconbtn ms-x" data-close aria-label="${esc(t('Close'))}" title="${esc(t('Close'))}">${ic('x')}</button></header>
    <div class="ms-b"></div><footer class="ms-f"${(o.actions || []).length ? '' : ' hidden'}>${actionsHTML(o.actions)}</footer>`;
}
function fill(h) {
  const o = h._o;
  box.dataset.ms = o.id || '';
  box.innerHTML = headHTML(o);
  try { if (o.head) o.head($('.ms-hx', box), h); } catch (e) { console.error(e); }
  try { if (o.body) o.body($('.ms-b', box), h); } catch (e) { console.error(e); }
}

function open(o = {}) {
  const was = cur;
  if (was) { finish(was, 'replaced'); }
  const h = { _o: { ...o }, _gen: ++gen, el: box, id: o.id || '',
    get open() { return cur === h; },
    update(x) {
      if (cur !== h) return h;
      if (typeof x === 'function') { const b = $('.ms-b', box); try { x(b, h); } catch (e) { console.error(e); } return h; }
      if (x && typeof x === 'object') {
        Object.assign(h._o, x);
        if ('title' in x) $('#msTitle', box).textContent = x.title || '';
        if ('sub' in x) { let s = $('.ms-sub', box); if (!s && x.sub) { s = document.createElement('span'); s.className = 'ms-sub'; $('.ms-t', box).appendChild(s); } if (s) { s.textContent = x.sub || ''; s.hidden = !x.sub; } }
        if ('actions' in x) { const f = $('.ms-f', box); f.innerHTML = actionsHTML(x.actions); f.hidden = !(x.actions || []).length; }
      }
      return h;
    },
    close() { if (cur === h) close('close'); },
  };
  cur = h;
  fill(h);
  root.classList.add('on');
  if (was) return h;  /* replaced in place: the dialog never went away, so nothing moves and nothing sounds */
  const origin = o.origin && o.origin.isConnected && o.origin.getBoundingClientRect().width > 0 ? o.origin : null;
  h._origin = origin;
  anim(scrim, [{ opacity: 0 }, { opacity: 1 }], { d: 240 });
  if (plain()) anim(box, [{ opacity: 0 }, { opacity: 1 }], { d: 200 });
  else if (origin) {
    const to = box.getBoundingClientRect(), from = origin.getBoundingClientRect();
    const dx = (from.left + from.width / 2) - (to.left + to.width / 2), dy = (from.top + from.height / 2) - (to.top + to.height / 2);
    anim(box, [{ transform: `translate3d(${dx}px,${dy}px,0) scale(${Math.max(.05, from.width / to.width)},${Math.max(.05, from.height / to.height)})`, opacity: .4 },
      { transform: 'none', opacity: 1 }], { d: 420, e: EASE.spring });
  } else anim(box, [{ transform: 'translate3d(0,14px,0)', opacity: 0 }, { transform: 'none', opacity: 1 }], { d: 420, e: EASE.spring });
  if (!plain()) SH.assemble(box, 120, 35, '.ms-h > *, .ms-b > *, .ms-f');
  setTimeout(() => { if (cur !== h) return; const f = $('.ms-f .btn.pri', box) || $('.ms-x', box); if (f && !box.contains(document.activeElement)) f.focus({ preventScroll: true }); }, 60);
  return h;
}
/* the sheet h is over: its onClose, once */
function finish(h, why) {
  if (h._done) return; h._done = true;
  if (cur === h) cur = null;
  try { if (h._o.onClose) h._o.onClose(why); } catch (e) { console.error(e); }
}
/* fades out before it goes (sounds.js counts a dialog that fades to 0 as closed: exactly one panel_close) */
function close(why = 'close') {
  const h = cur; if (!h) return;
  const g = h._gen; finish(h, why);
  const done = () => { if (gen === g && !cur) { root.classList.remove('on'); box.innerHTML = ''; } };
  anim(scrim, [{ opacity: 1 }, { opacity: 0 }], { d: 200 });
  let a;
  const origin = h._origin && h._origin.isConnected ? h._origin : null;
  if (plain()) a = anim(box, [{ opacity: 1 }, { opacity: 0 }], { d: 160 });
  else if (origin) {
    const to = box.getBoundingClientRect(), from = origin.getBoundingClientRect();
    const dx = (from.left + from.width / 2) - (to.left + to.width / 2), dy = (from.top + from.height / 2) - (to.top + to.height / 2);
    a = anim(box, [{ transform: 'none', opacity: 1 }, { transform: `translate3d(${dx}px,${dy}px,0) scale(${Math.max(.05, from.width / to.width)},${Math.max(.05, from.height / to.height)})`, opacity: 0 }], { d: 320, e: EASE.out });
  } else a = anim(box, [{ transform: 'none', opacity: 1 }, { transform: 'translate3d(0,10px,0)', opacity: 0 }], { d: 220, e: EASE.io });
  if (a && a.finished) a.finished.then(done, done); else done();
}

root.addEventListener('click', e => {
  const h = cur; if (!h) return;
  if (e.target === scrim || e.target.closest('.ms-x')) { close(); return; }
  const b = e.target.closest('[data-ms-act]');
  if (b) {
    const a = (h._o.actions || [])[+b.dataset.msAct]; if (!a) return;
    if (a.keep) { try { a.run && a.run(h); } catch (err) { console.error(err); } return; }
    close();
    try { a.run && a.run(h); } catch (err) { console.error(err); }
    return;
  }
  /* a row that opens a module: the module makes the sound (navigate), not the sheet closing on the way */
  const r = e.target.closest('.ms-row[data-go]');
  if (r) { SH.sound.claim(); close(); const go = r.dataset.go, tab = r.dataset.tab; setTimeout(() => SH.go(go, tab ? { tab } : undefined), 160 * SH.motion()); }
});
root.addEventListener('keydown', e => {
  if ((e.key === 'Enter' || e.key === ' ') && e.target.matches && e.target.matches('.ms-row[data-go]')) { e.preventDefault(); e.target.click(); }
});
/* Esc closes it, unless a dialog opened on top of it (the update window): that one goes first */
addEventListener('keydown', e => {
  if (!cur || e.key !== 'Escape') return;
  const top = SH.modal && SH.modal.open; if (top && top !== root && !root.contains(top) && top.id !== 'setO') return;
  e.stopImmediatePropagation(); close();
}, true);

SH.minisheet = { open, close: () => close(), get current() { return cur; } };
})();
