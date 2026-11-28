"""The mini sheet (3.0.0, ui/js/minisheet.js): the one small dialog Health over time, the Weekly report and "What's new"
share. Run in Node against the small DOM stand-in of test_ui_dialogs: it opens with its title, sub and actions, one at a
time (a second one replaces the first, which is told once), closes from its X, the backdrop, Esc or an action, runs an
action after closing (or keeps it open), opens a module from a row, and is a known dialog for the controller (focus
trap, B), the dialog sounds and the hover sounds. Its CSS uses tokens only."""
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest

from tests.test_ui_dialogs import DOM, read

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

SETUP = r"""
const gone = [], went = [];
Object.assign(SH, { $, anim, EASE, ic, esc, assemble: noop, effInt: () => 'max', motion: () => 1, go: (m, o) => went.push([m, o || null]),
  modal: { open: null } });
SH.sound.claim = () => sounds.push('claim');
eval(require('fs').readFileSync(process.env.MINISHEET_JS, 'utf8'));
const root = $('.ms-o'), box = $('.ms');
const state = () => ({ on: root.classList.contains('on'), title: ($('#msTitle', box) || {}).textContent, sub: ($('.ms-sub', box) || {}).textContent,
  acts: $$('[data-ms-act]', box).map(b => b.textContent), ms: box.dataset.ms });
"""


@unittest.skipUnless(shutil.which("node"), "needs Node.js")
class MiniSheet(unittest.TestCase):
    def run_js(self, code):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        src = os.path.join(d, "t.js")
        with open(src, "w", encoding="utf-8") as fh:
            fh.write(DOM + SETUP + "(async () => {\n" + code + "\n})().catch(e => { console.log(String(e && e.stack || e)); process.exit(3); });")
        env = dict(os.environ, MINISHEET_JS=os.path.join(ROOT, "stellarhub", "ui", "js", "minisheet.js"))
        r = subprocess.run(["node", src], capture_output=True, text=True, encoding="utf-8", timeout=60, env=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return json.loads(r.stdout)

    def test_opens_with_its_parts_and_closes_from_the_x(self):
        out = self.run_js(r"""
          let bodyEl = null, headEl = null;
          const h = SH.minisheet.open({ id: 'weekly', icon: 'calendar', title: 'Your week', sub: '23 – 29 Nov',
            head(el) { headEl = el.className; }, body(el) { bodyEl = el.className; el.innerHTML = '<p class="ms-p">Hello</p>'; },
            actions: [{ label: 'Close', pri: true }, { label: 'Turn off', ghost: true }], onClose: w => gone.push(w) });
          const a = { ...state(), role: box.getAttribute('role'), modal: box.getAttribute('aria-modal'), lab: box.getAttribute('aria-labelledby'),
            bodyEl, headEl, text: $('.ms-b', box).textContent, cur: SH.minisheet.current === h, isOpen: h.open, el: h.el === box };
          $('.ms-x', box).click(); await tick(5);
          out({ a, b: state(), gone, isOpen: h.open, cur: SH.minisheet.current });
        """)
        a = out["a"]
        self.assertEqual((a["on"], a["title"], a["sub"], a["acts"], a["ms"]), (True, "Your week", "23 – 29 Nov", ["Close", "Turn off"], "weekly"))
        self.assertEqual((a["role"], a["modal"], a["lab"]), ("dialog", "true", "msTitle"))
        self.assertEqual((a["bodyEl"], a["headEl"], a["text"]), ("ms-b", "ms-hx", "Hello"))
        self.assertTrue(a["cur"] and a["isOpen"] and a["el"])
        self.assertFalse(out["b"]["on"])                      # gone once its fade ended
        self.assertEqual(out["gone"], ["close"])              # told once
        self.assertFalse(out["isOpen"])
        self.assertIsNone(out["cur"])

    def test_one_at_a_time(self):
        out = self.run_js(r"""
          const a = SH.minisheet.open({ id: 'health', title: 'Health over time', onClose: w => gone.push('a:' + w) });
          const b = SH.minisheet.open({ id: 'weekly', title: 'Your week', onClose: w => gone.push('b:' + w) });
          const mid = { ...state(), gone: gone.slice(), cur: SH.minisheet.current === b };
          a.close(); a.update({ title: 'stale' });                 /* the replaced one can no longer touch the sheet */
          const after = state();
          SH.minisheet.close(); await tick(5);
          out({ mid, after, end: state(), gone });
        """)
        self.assertEqual((out["mid"]["on"], out["mid"]["title"], out["mid"]["ms"]), (True, "Your week", "weekly"))
        self.assertEqual(out["mid"]["gone"], ["a:replaced"])
        self.assertTrue(out["mid"]["cur"])
        self.assertEqual((out["after"]["on"], out["after"]["title"]), (True, "Your week"))
        self.assertFalse(out["end"]["on"])
        self.assertEqual(out["gone"], ["a:replaced", "b:close"])

    def test_escape_the_backdrop_and_the_actions(self):
        out = self.run_js(r"""
          const ran = [];
          let later = 0; globalThis.addEventListener('keydown', () => later++);   /* a listener behind it (Home, Settings) */
          SH.minisheet.open({ title: 'A', onClose: w => gone.push(w) });
          const e = key('Escape'); await tick(5);
          const esc1 = { on: state().on, later, stopped: true };
          SH.minisheet.open({ title: 'B', onClose: w => gone.push(w) });
          $('.ms-scrim').click(); await tick(5);
          const scrim = state().on;
          const h = SH.minisheet.open({ title: 'C', actions: [{ label: 'Keep', keep: true, run: x => ran.push(['keep', x.open]) },
                                                           { label: 'Go', pri: true, run: x => ran.push(['go', x.open, SH.minisheet.current]) }] });
          $('[data-ms-act="0"]', box).click(); const kept = state().on;
          $('[data-ms-act="1"]', box).click(); await tick(5);
          /* a dialog on top of it (the update window) takes Esc first */
          SH.minisheet.open({ title: 'D' }); SH.modal.open = { id: 'x' }; key('Escape'); const under = state().on; SH.modal.open = null; key('Escape'); await tick(5);
          out({ esc1, scrim, kept, ran, end: state().on, under, gone });
        """)
        self.assertFalse(out["esc1"]["on"])
        self.assertEqual(out["esc1"]["later"], 0)              # Esc closed the sheet only
        self.assertFalse(out["scrim"])
        self.assertTrue(out["kept"])
        self.assertEqual(out["ran"], [["keep", True], ["go", False, None]])   # closed first, then it runs
        self.assertTrue(out["under"])
        self.assertFalse(out["end"])
        self.assertEqual(out["gone"], ["close", "close"])

    def test_a_row_opens_its_module_and_update(self):
        out = self.run_js(r"""
          const h = SH.minisheet.open({ title: 'Health over time', sub: '', body(el) {
            el.innerHTML = '<div class="ms-row" data-go="storage" data-tab="map" role="button" tabindex="0"><b>C:</b></div>'; } });
          h.update({ title: 'Health', sub: '12 days recorded on this PC', actions: [{ label: 'Close', pri: true }] });
          h.update((body, me) => { body.appendChild(new El('p')).textContent = me === h ? 'patched' : 'wrong'; });
          const a = { ...state(), text: $('.ms-b', box).textContent, foot: $('.ms-f', box).hidden };
          $('.ms-row', box).click(); await tick(220);
          out({ a, went, sounds, on: state().on });
        """)
        self.assertEqual((out["a"]["title"], out["a"]["sub"], out["a"]["acts"]), ("Health", "12 days recorded on this PC", ["Close"]))
        self.assertIn("patched", out["a"]["text"])
        self.assertFalse(out["a"]["foot"])
        self.assertEqual(out["went"], [["storage", {"tab": "map"}]])
        self.assertIn("claim", out["sounds"])                 # the module makes the sound, not the sheet closing
        self.assertFalse(out["on"])

    def test_registered_with_the_controller_the_sounds_and_the_page(self):
        g, snd = read("js", "gamepad.js"), read("js", "sounds.js")
        for pat in (r"const OVERLAYS = \[(.*?)\];", r"const MODALS = \[(.*?)\];"):
            self.assertIn("'.ms-o.on'", re.search(pat, g).group(1))
        self.assertIn(".ms-o.on", re.search(r"const MODALS = '(.*?)';", snd).group(1))
        for name in ("ROWS", "ROW_ACTS"):
            block = re.search(r"const " + name + r" = \[(.*?)\]\.join", snd, re.S).group(1)
            self.assertIn("'.ms-row[data-go]'", block)
        html = read("index.html")
        scripts = re.findall(r'<script src="js/([\w/.-]+)"></script>', html)
        self.assertLess(scripts.index("minisheet.js"), scripts.index("gamepad.js"))
        self.assertGreater(scripts.index("minisheet.js"), scripts.index("core.js"))
        self.assertIn('<link rel="stylesheet" href="css/minisheet.css">', html)
        css = re.sub(r"/\*.*?\*/", "", read("css", "minisheet.css"), flags=re.S)
        self.assertNotRegex(css, r"#[0-9a-fA-F]{3,8}\b|rgba?\(|backdrop-filter")   # tokens only; a plain dim
        self.assertIn("width:min(560px,calc(100vw - 80px))", css)
        self.assertIn("max-height:calc(100vh - 140px)", css)


if __name__ == "__main__":
    unittest.main()
