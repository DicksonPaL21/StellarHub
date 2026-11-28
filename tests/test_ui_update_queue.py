"""Program Updater's queue with several winget updates at once (the functions are taken from the real updater.js and
run in Node with the engine's jobs faked): never more than three at a time, Windows Update, Defender, pip, npm and an
installer opened for the user to answer always alone, everything queued ends, and the queue ends once."""
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest

from tests.test_ui_dialogs import js_function, read

HARNESS = r"""
const out = x => { process.stdout.write(JSON.stringify(x)); process.exit(0); };
const REAL = true, ID = 'updater', S = {}, state = { admin: true };
const t = s => s, dn = s => s;
let toasts = 0, maxPar = 0, live = [], overlaps = [], started = [];
const Q = { list: [], running: false, paused: false };
const SH = { logActivity() {}, requireAdmin() { return false; },
  activity: { start: () => ({ open: true, progress() {}, end() { return false; } }) },
  job(mod, name, args) {
    const pl = args[0][0]; let fin, cancel = false;
    const p = new Promise(r => { fin = r; });
    started.push(pl.name); live.push(pl); maxPar = Math.max(maxPar, live.length);
    if (live.length > 1 && live.some(x => x.kind !== 'winget' || x.interactive)) overlaps.push(live.map(x => x.name).join('+'));
    setTimeout(() => { live = live.filter(x => x !== pl); fin({ items: [{ st: cancel ? 'cancel' : 'done' }] }); }, 5 + (pl.name.length * 7) % 23);
    p.cancel = () => { cancel = true; };
    return p;
  } };
const queueAct = () => {}, updQRow = () => {}, scrollQ = () => {}, renderQueueHead = () => {}, publishPending = () => {};
const onItemDone = () => {}, scanApps = () => {}, scanDev = () => {};
const finishedToast = () => { toasts++; Q.act = null; };
const item = (name, kind = 'winget', extra = {}) => ({ it: { name, kind, wid: name, ...extra }, st: 'queued', p: 0 });
const until = (f, ms = 4000) => new Promise((res, rej) => { const t0 = Date.now(); const k = () => f() ? res() : Date.now() - t0 > ms ? rej(new Error('timeout: ' + JSON.stringify(Q.list.map(q => q.it.name + ':' + q.st)))) : setTimeout(k, 5); k(); });
"""


@unittest.skipUnless(shutil.which("node"), "needs Node.js")
class ParallelQueue(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        src = read("js", "modules", "updater.js")
        consts = re.search(r"^const PAR = .*?^const qWake = .*?$", src, re.S | re.M)
        assert consts, "the queue's constants"
        cls.code = "\n".join([consts.group(0)] + [js_function(src, n) for n in (
            "payload", "startQueue", "runQueueReal", "queueWorkerDone", "queueWorker")])

    def run_js(self, body):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        f = os.path.join(d, "t.js")
        with open(f, "w", encoding="utf-8") as fh:
            fh.write(HARNESS + self.code + "\n(async () => {\n" + body + "\n})().catch(e => { console.log(String(e && e.stack || e)); process.exit(3); });")
        r = subprocess.run(["node", f], capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return json.loads(r.stdout)

    def test_three_winget_updates_at_a_time_and_the_rest_alone(self):
        r = self.run_js("""
          Q.list.push(item('Git'), item('Node.js'), item('Docker Desktop'), item('PowerToys'), item('KB5070773', 'wu'),
                      item('7-Zip'), item('Defender', 'defender'), item('requests', 'pip', { pkgs: ['requests'] }),
                      item('Foxit', 'winget'), item('VLC'));
          Q.list[8].interactive = true;
          startQueue();
          await until(() => !Q.running);
          out({ maxPar, overlaps, toasts, sts: Q.list.map(q => q.st), n: started.length });
        """)
        self.assertEqual(r["maxPar"], 3)
        self.assertEqual(r["overlaps"], [])
        self.assertEqual(r["toasts"], 1)
        self.assertEqual(r["n"], 10)
        self.assertEqual(set(r["sts"]), {"done"})

    def test_pause_lets_the_running_ones_finish_and_resume_fills_the_slots(self):
        r = self.run_js("""
          for (let i = 0; i < 7; i++) Q.list.push(item('App ' + i));
          startQueue(); Q.paused = true;
          await until(() => !Q.running);
          const afterPause = Q.list.filter(q => q.st === 'done').length, queued = Q.list.filter(q => q.st === 'queued').length;
          Q.paused = false; startQueue();
          await until(() => !Q.running);
          out({ afterPause, queued, maxPar, toasts, sts: Q.list.map(q => q.st) });
        """)
        self.assertEqual(r["afterPause"], 3)
        self.assertEqual(r["queued"], 4)
        self.assertLessEqual(r["maxPar"], 3)
        self.assertEqual(r["toasts"], 2)
        self.assertEqual(set(r["sts"]), {"done"})

    def test_cancel_while_installing_ends_the_queue_and_a_later_update_still_runs(self):
        r = self.run_js("""
          for (let i = 0; i < 6; i++) Q.list.push(item('App ' + i));
          startQueue();
          await until(() => Q.list.filter(q => q.st === 'down').length === 3);
          /* what the Cancel button does: queued ones cancelled, the installing ones finish first */
          Q.list.forEach(q => { if (q.st === 'queued') q.st = 'cancel'; else if (q.st === 'down') q.cancelAfter = true; });
          await until(() => !Q.running);
          const first = Q.list.map(q => q.st);
          Q.list.push(item('Later')); startQueue();
          await until(() => !Q.running);
          out({ first, later: Q.list[6].st, toasts });
        """)
        self.assertEqual(sorted(r["first"]), ["cancel"] * 3 + ["done"] * 3)  # the three installing ones finished
        self.assertEqual(r["later"], "done")


if __name__ == "__main__":
    unittest.main()
