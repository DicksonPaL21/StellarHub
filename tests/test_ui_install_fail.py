"""A failed install or update row in Program Updater and App Hangar (the functions are taken from the real files and run
in Node against the small DOM of test_ui_dialogs): the plain sentence and the hint, a Details action that holds the
codes and the log (never the path in the row itself), "Close X and retry" only for processes the log named (after a
confirmation, through the engine) and "Open the installer" when it can help."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest

from tests.test_ui_dialogs import DOM, js_function, read

INFO = {"code": "0x8A150049", "icode": 1603, "step": "InstallPDFPrinterWin8", "held": ["FoxitPDFEditorUpdateService"],
        "log": r"C:\Users\user\AppData\Local\Packages\Microsoft.DesktopAppInstaller_8wekyb3d8bbwe\LocalState\DiagOutputDir\Foxit.log",
        "interactive": True,
        "msg": "Foxit PDF Editor's own installer failed while setting up its PDF printer and undid the changes.",
        "hint": "Close Foxit PDF Editor and FoxitPDFEditorUpdateService, then try again. Restarting the PC can also help."}
INFO["text"] = INFO["msg"] + " " + INFO["hint"]

# what both rows are checked for, written once: html is the row's state text, `root` the element it was parsed into
CHECKS = r"""
const rowOf = html => { const el = document.createElement('div'); el.innerHTML = html; return el; };
const unesc = s => s.replace(/&#39;/g, "'").replace(/&quot;/g, '"').replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&amp;/g, '&');
const btn = (el, sel) => { const b = $(sel, el); return b ? unesc(b.textContent) : null; };
function look(html) {
  const el = rowOf(html);
  return { text: unesc(el.textContent), det: btn(el, '[data-qdet]'), close: btn(el, '[data-qclose]'), open: btn(el, '[data-qopen]'),
    log: btn(el, '[data-qlog]'), dir: btn(el, '[data-qdir]'), raw: html };
}
"""


@unittest.skipUnless(shutil.which("node"), "needs Node.js")
class FailRows(unittest.TestCase):
    def run_js(self, code):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        src = os.path.join(d, "t.js")
        with open(src, "w", encoding="utf-8") as fh:
            fh.write(DOM + CHECKS + "(async () => {\n" + code + "\n})().catch(e => { console.log(String(e && e.stack || e)); process.exit(3); });")
        r = subprocess.run(["node", src], capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return json.loads(r.stdout)

    def rows(self, module, item):
        fn = js_function(read("js", "modules", module), "failHTML")
        return self.run_js(f"""
          const Q = {{ list: [] }};
          const info = {json.dumps(INFO)};
          const q = {{ st: 'fail', msg: info.text, info, {item} }}; Q.list.push(q);
          const plain = {{ st: 'fail', msg: 'Cancelled', info: null, {item} }}; Q.list.push(plain);
          const store = {{ st: 'fail', msg: info.text, info, {item.replace("source: 'winget'", "source: 'msstore'")} }}; Q.list.push(store);
          {fn}
          const shut = look(failHTML(q));
          q.det = true; const open = look(failHTML(q));
          out({{ shut, open, plain: look(failHTML(plain)), store: look(failHTML(store)) }});
        """)

    def check(self, r):
        shut, open_ = r["shut"], r["open"]
        self.assertIn(INFO["msg"], shut["text"])                           # the plain sentence
        self.assertIn("Close Foxit PDF Editor and FoxitPDFEditorUpdateService", shut["text"])   # what to do
        self.assertNotIn(":\\", shut["text"])                              # no raw path in the row
        self.assertNotIn("Users", shut["raw"])                             # not even hidden in an attribute
        self.assertNotIn("0x8A150049", shut["text"])                       # nor the code
        self.assertEqual(shut["det"], "Details")
        self.assertEqual(shut["close"], "Close FoxitPDFEditorUpdateService and retry")
        self.assertEqual(shut["open"], "Open the installer")
        self.assertIsNone(shut["log"])
        # Details: the codes, the failed step and the log, with a way to open it
        self.assertEqual(open_["det"], "Hide details")
        for part in ("0x8A150049", "1603", "InstallPDFPrinterWin8", INFO["log"]):
            self.assertIn(part, open_["text"])
        self.assertEqual(open_["log"], "Open the log")
        self.assertEqual(open_["dir"], "Open folder")
        # a failure the engine sent no details for: just its sentence
        self.assertEqual(r["plain"]["text"], "Cancelled")
        self.assertIsNone(r["plain"]["det"])
        # a Store app: winget can't open its installer
        self.assertIsNone(r["store"]["open"])

    def test_program_updater_row(self):
        self.check(self.rows("updater.js", "it: { kind: 'winget', source: 'winget', name: 'Foxit PDF Editor' }"))

    def test_app_hangar_row(self):
        self.check(self.rows("hangar.js", "a: { id: 'Foxit.PhantomPDF.Subscription.MSI', source: 'winget', name: 'Foxit PDF Editor' }"))

    def test_close_and_retry_asks_first_and_goes_through_the_engine(self):
        src = read("js", "modules", "updater.js")
        fns = js_function(src, "askUpd") + "\n" + js_function(src, "closeAndRetry")
        r = self.run_js(r"""
          const ID = 'updater', REAL = true, state = { admin: false }; const v = document.createElement('section'); v.setAttribute('id', 'v-updater'); document.body.appendChild(v);
          const calls = [], retried = [], toasts = [];
          let answer = { closed: ['FoxitPDFEditorUpdateService'], denied: [], gone: [] };
          SH.engine = async (...a) => { calls.push(a); return answer; }; SH.toast = (m, o) => toasts.push(m);
          const retryQ = q => retried.push(q.msg);
          const info = """ + json.dumps(INFO) + r""";
          const q = { st: 'fail', msg: 'one', info };
          """ + fns + r"""
          /* Cancel: nothing closed, nothing retried */
          let p = closeAndRetry(q); await tick(0); const title = $('.u-cbox h3', v).textContent; $('[data-cno]', v).click(); await p;
          const afterCancel = calls.length;
          /* Close and retry */
          p = closeAndRetry(q); await tick(0); $('[data-cyes]', v).click(); await p;
          /* Windows refused: told, not retried */
          answer = { closed: [], denied: ['FoxitPDFEditorUpdateService'], gone: [] };
          p = closeAndRetry(q); await tick(0); $('[data-cyes]', v).click(); await p;
          out({ title, afterCancel, calls, retried, toasts });
        """)
        self.assertEqual(r["title"], "Close FoxitPDFEditorUpdateService?")
        self.assertEqual(r["afterCancel"], 0)
        self.assertEqual(r["calls"][0], ["updater", "close_held", INFO["log"], INFO["held"]])
        self.assertEqual(r["retried"], ["one"])
        self.assertEqual(r["toasts"], ["Windows did not allow closing FoxitPDFEditorUpdateService: try administrator mode."])


if __name__ == "__main__":
    unittest.main()
