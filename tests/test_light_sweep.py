"""Light mode (3.0.0), the computed-style sweep: sample mode in headless Edge (index.html?mode=light), in each of the three
light themes (Star chart, Dawn, Zenith), every tab of every module, Home in both views, Settings (every section), the
palette and the dialogs. On each visible element: no dark surface (a background darker than the daylight ground) and no
light text on a light ground. Device pictures that are physical things (the 3D view, the monitor drawings, Device
Tester's test screens, app and file-type color chips) are allowed. Heavy (a browser, a few minutes): runs only with
STELLARHUB_UI_SWEEP=1 and Playwright + Edge installed."""
import functools
import http.server
import json
import os
import shutil
import socketserver
import tempfile
import threading
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UI = os.path.join(ROOT, "stellarhub", "ui")
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"

SWEEP = r"""() => {
  /* any CSS color (rgb, oklab from color-mix...) through a 1 px canvas: [relative luminance, alpha] */
  const cv = document.createElement('canvas'); cv.width = cv.height = 1; const cx = cv.getContext('2d', { willReadFrequently: true }), memo = new Map();
  const lum = c => { if (memo.has(c)) return memo.get(c); cx.clearRect(0, 0, 1, 1); cx.fillStyle = '#000'; cx.fillStyle = c; cx.fillRect(0, 0, 1, 1);
    const d = cx.getImageData(0, 0, 1, 1).data, a = d[3] / 255; const [r, g, b] = [d[0], d[1], d[2]].map(v => { v = a ? v / 255 / a : 0; v = Math.min(1, v); return v <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4; });
    const o = [.2126 * r + .7152 * g + .0722 * b, a]; memo.set(c, o); return o; };
  const skip = el => el.closest('canvas,svg,.m3-stage,.hv-model3d .m3-canvas,.sc-ov,.cs-scr,.pi,.flag,.swatch,video,img,.ar-o .ar-art,[data-physical],.nt-desk,.hg-ic,.u-ic,.app-ic,.dk .tip,#v-tester .sw,#langs,#spHead');
  const ground = el => { for (let e = el; e && e !== document.documentElement; e = e.parentElement) { const cs = getComputedStyle(e); const [l, a] = lum(cs.backgroundColor);
      if (a > .5) return l; if (cs.backgroundImage !== 'none') return null; } return lum(getComputedStyle(document.body).backgroundColor)[0]; };
  const bad = [];
  for (const el of document.querySelectorAll('body *')) {
    if (skip(el)) continue;
    const r = el.getBoundingClientRect(); if (r.width < 4 || r.height < 4 || r.bottom < 0 || r.top > innerHeight || r.right < 0 || r.left > innerWidth) continue;
    const cs = getComputedStyle(el); if (cs.visibility === 'hidden' || +cs.opacity < .2 || cs.display === 'none') continue;
    const [bl, ba] = lum(cs.backgroundColor);
    const name = el.tagName.toLowerCase() + (el.id ? '#' + el.id : '') + (typeof el.className === 'string' && el.className ? '.' + el.className.trim().split(/\s+/).slice(0, 3).join('.') : '');
    if (ba > .4 && bl < .08) bad.push(['dark surface', name, cs.backgroundColor]);
    const own = [...el.childNodes].some(n => n.nodeType === 3 && n.textContent.trim());
    if (own) { const [tl, ta] = lum(cs.color), g = ground(el); if (ta > .5 && g !== null && tl > .55 && g > .55) bad.push(['light text on light', name, cs.color]); }
  }
  return bad.slice(0, 40);
}"""


@unittest.skipUnless(os.environ.get("STELLARHUB_UI_SWEEP") == "1" and os.path.exists(EDGE), "set STELLARHUB_UI_SWEEP=1 (needs Edge and Playwright)")
class LightSweep(unittest.TestCase):
    def test_nothing_is_left_dark(self):
        from playwright.sync_api import sync_playwright

        class Q(http.server.SimpleHTTPRequestHandler):
            def log_message(self, *a): pass

            def end_headers(self):
                self.send_header("Cache-Control", "no-store")
                super().end_headers()
        srv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), functools.partial(Q, directory=UI))
        port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        prof = tempfile.mkdtemp(prefix="sh-sweep-")
        found = {}
        try:
            with sync_playwright() as p:
                ctx = p.chromium.launch_persistent_context(prof, executable_path=EDGE, headless=True, viewport={"width": 1280, "height": 720},
                                                           args=["--mute-audio"])
                pg = ctx.pages[0]
                for theme in ("deep", "dusk", "eclipse"):   # the three light themes: Star chart, Dawn, Zenith
                    pg.set_viewport_size({"width": 1280, "height": 720})
                    pg.goto(f"http://127.0.0.1:{port}/index.html?mode=light")
                    pg.evaluate("t => { try { localStorage.setItem('sh.lang', 'en'); sessionStorage.setItem('sh.noteAuto', '1'); const s = JSON.parse(localStorage.getItem('sh.settings') || '{}'); s.theme = t; s.homeVariant = 'bento'; localStorage.setItem('sh.settings', JSON.stringify(s)); } catch (e) {} }", theme)
                    pg.goto(f"http://127.0.0.1:{port}/index.html?mode=light")
                    pg.wait_for_function("() => !document.getElementById('boot')", timeout=30000)
                    time.sleep(1.5)

                    def check(where):
                        time.sleep(.9)
                        b = pg.evaluate(SWEEP)
                        if b:
                            found[f"{theme}: {where}"] = b
                    check("home")
                    mods = pg.evaluate("SH.MODS.filter(m => m.id !== 'home').map(m => [m.id, ((SH.registry.modules[m.id] || {}).tabs || m.tabs || []).map(t => Array.isArray(t) ? t[0] : t.id)])")
                    for mid, tabs in mods:
                        pg.evaluate(f"SH.go({json.dumps(mid)}, {{ silent: true }})")
                        time.sleep(1.2)
                        check(mid)
                        for t in tabs:
                            pg.evaluate(f"SH.go({json.dumps(mid)}, {{ tab: {json.dumps(t)}, silent: true }})")
                            check(f"{mid}/{t}")
                    pg.evaluate("SH.go('home', { silent: true })"); time.sleep(1)
                    pg.evaluate("SH.setSetting('homeVariant', 'model3d')"); check("home 3D")
                    pg.evaluate("SH.setSetting('homeVariant', 'bento')")
                    pg.evaluate("document.getElementById('gearBtn').click()"); time.sleep(.8)
                    for sec in pg.evaluate("[...document.querySelectorAll('#sheet nav [data-sec]')].filter(b => !b.hidden).map(b => b.dataset.sec)"):
                        pg.evaluate(f"document.querySelector('[data-sec={sec}]').click()")
                        check(f"settings/{sec}")
                    pg.keyboard.press("Escape"); time.sleep(.5)
                    pg.evaluate("SH.openPalette()"); check("palette"); pg.keyboard.press("Escape")
                    pg.evaluate("SH.openComponent('cpu')"); check("component sheet"); pg.keyboard.press("Escape")
                    pg.evaluate("SH.toast('Settings exported.', {action:{label:'Undo', run(){}}})"); check("toast")
                    pg.evaluate("SH.requireAdmin('to install drivers.')"); check("admin prompt"); pg.keyboard.press("Escape")
                    # 3.0.0's own surfaces: the profile pill's popover, the health and weekly sheets, a profile's confirmation
                    for name, js in (("profile popover", "SH.profiles && SH.profiles.open()"), ("health sheet", "SH.health && SH.health.open()"),
                                     ("weekly sheet", "SH.weekly && SH.weekly.open()"), ("profile sheet", "SH.emit('opensheet', { kind: 'profile:gaming' })")):
                        pg.evaluate(js); check(name); pg.keyboard.press("Escape"); time.sleep(.4)
                        pg.evaluate("SH.profiles && SH.profiles.close && SH.profiles.close()")
                    for page in ("tray.html", "widget.html"):
                        pg.set_viewport_size({"width": 344, "height": 488})   # the tray panel's size (api/tray_panel.py PANEL_H)
                        pg.goto(f"http://127.0.0.1:{port}/{page}?mode=light"); time.sleep(3)
                        check(page)
                ctx.close()
        finally:
            srv.shutdown()
            shutil.rmtree(prof, True)
        self.assertEqual(found, {}, json.dumps(found, indent=1))


if __name__ == "__main__":
    unittest.main()
