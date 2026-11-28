"""3.0.0 ORION scaffold (WP0): what the four feature packages (Light mode, Health over time, Profiles, Weekly report)
build on, so each adds its part in its own place and StellarHub works as in 2.x while a part is missing.

- Settings: the new keys, their defaults and checks on both sides (core.js DEFAULTS/ENUM/SHAPE and settings.py), the
  weekly report migration, profiles kept on Reset; the profile state (Calm StellarHub, Quiet's Lighter effects).
- The places reserved for the packages: Settings sections and rows, translation areas, CSS and JS files, markers.
- The engine stubs and their hooks (Scheduled Tasks' tick, quit, session end, telemetry samples)."""
import glob
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

os.environ["STELLARHUB_NO_DIALOGS"] = "1"
os.environ["STELLARHUB_NO_SPLASH"] = "1"

from stellarhub import settings  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UI = os.path.join(ROOT, "stellarhub", "ui")
LANGS = ["es", "pt", "it", "fr", "zh", "ja", "ru"]


def read(*p):
    with open(os.path.join(UI, *p), encoding="utf-8") as fh:
        return fh.read()


def js_list(src, name):
    return re.findall(r"'([^']*)'", re.search(r"const " + name + r" = \[(.*?)\];", src, re.S).group(1))


# core.js in Node with a page stand-in; the engine's answers are SAVED (settings_get) and ANSWERS (engine calls)
PRELUDE = r"""
const calls = [];
globalThis.window = globalThis;
const noop = () => {};
const el = () => ({ dataset: {}, style: { setProperty: noop }, animate: () => ({ finished: Promise.resolve(), cancel: noop }), classList: { add: noop, remove: noop, toggle: noop } });
globalThis.document = { documentElement: el(), hidden: false, addEventListener: noop, querySelector: () => null, querySelectorAll: () => [] };
globalThis.matchMedia = () => ({ matches: false });
globalThis.addEventListener = noop;
globalThis.requestAnimationFrame = noop;
globalThis.setInterval = () => 0;
globalThis.MutationObserver = class { observe() {} };
globalThis.chrome = { webview: {} };
globalThis.localStorage = { getItem: () => null, setItem: noop, removeItem: noop };
const api = { settings_get: () => globalThis.SAVED, settings_set: c => { calls.push(['settings_set', c]); return true; },
  engine: (m, f) => ({ ok: true, data: (globalThis.ANSWERS || {})[m + '.' + f] }) };
globalThis.pywebview = { api };
globalThis.SH = { t: (s, v) => v ? s.replace(/\{(\w+)\}/g, (m, k) => k in v ? v[k] : m) : s };
eval(require('fs').readFileSync(process.env.CORE_JS, 'utf8'));
const out = x => { process.stdout.write(JSON.stringify(x)); process.exit(0); };
"""


def run_core(body, saved=None, answers=None):
    d = tempfile.mkdtemp()
    try:
        src = os.path.join(d, "t.js")
        with open(src, "w", encoding="utf-8") as fh:
            fh.write(f"globalThis.SAVED = {json.dumps(saved or {})}; globalThis.ANSWERS = {json.dumps(answers or {})};\n"
                     + PRELUDE + "(async () => {\n" + body + "\n})().catch(e => { console.log(String(e && e.stack || e)); process.exit(3); });")
        env = dict(os.environ, CORE_JS=os.path.join(UI, "js", "core.js"))
        r = subprocess.run(["node", src], capture_output=True, text=True, encoding="utf-8", timeout=60, env=env)
        assert r.returncode == 0, r.stdout + r.stderr
        return json.loads(r.stdout)
    finally:
        shutil.rmtree(d, True)


class EngineSettings(unittest.TestCase):
    def test_color_mode(self):
        self.assertEqual(settings.color_mode({}), "system")
        for v in ("system", "light", "dark"):
            self.assertEqual(settings.color_mode({"colorMode": v}), v)
        for bad in ("auto", "always", 1, None, ["light"]):       # lightMode's values are not colorMode's
            self.assertEqual(settings.color_mode({"colorMode": bad}), "system")
        self.assertEqual(settings.color_mode(None), "system")

    def test_health_history_and_weekly_report(self):
        self.assertTrue(settings.health_history_on({}))
        self.assertFalse(settings.health_history_on({"healthHistory": False}))
        self.assertTrue(settings.health_history_on({"healthHistory": "no"}))   # only an explicit off turns it off
        self.assertTrue(settings.weekly_report_on({}))
        self.assertFalse(settings.weekly_report_on({"weeklyReport": False}))
        # Scheduled Tasks' weekly notification turned off before: the report starts off, until a choice is saved
        self.assertFalse(settings.weekly_report_on({"autopilotNotify": {"weekly": False}}))
        self.assertTrue(settings.weekly_report_on({"autopilotNotify": {"weekly": False}, "weeklyReport": True}))
        self.assertTrue(settings.weekly_report_on({"autopilotNotify": "x", "weeklyReport": "x"}))
        self.assertEqual(settings.weekly_day({}), 6)
        self.assertEqual(settings.weekly_day({"autopilotNotify": {"weeklyDay": 2}}), 2)
        for bad in (7, -1, "x", True, None):
            self.assertEqual(settings.weekly_day({"autopilotNotify": {"weeklyDay": bad}}), 6)

    def test_profiles_config(self):
        d = settings.profiles_config({})
        self.assertEqual(set(d), {"gaming", "quiet"})
        self.assertEqual((d["gaming"]["power"], d["gaming"]["mute"], d["gaming"]["calm"], d["gaming"]["reopen"]), ("best", True, True, True))
        self.assertEqual((d["quiet"]["power"], d["quiet"]["mute"], d["quiet"]["lite"], d["quiet"]["calm"]), ("efficiency", False, True, False))
        apps = [{"exe": "Discord.exe", "name": "Discord"}, {"exe": "discord.EXE"}, {"exe": "..\\evil.exe"}, {"exe": "C:/x.exe"},
                {"exe": "notes.txt"}, {"exe": 5}, "Steam.exe", {"exe": "Steam.exe", "name": 3}]
        p = settings.profiles_config({"profiles": {"gaming": {"apps": apps, "calm": "no", "power": "efficiency", "mute": False},
                                                   "quiet": {"power": "keep"}, "other": {}}})
        self.assertEqual(p["gaming"]["apps"], [{"exe": "Discord.exe", "name": "Discord"}, {"exe": "Steam.exe", "name": "Steam"}])
        self.assertEqual((p["gaming"]["calm"], p["gaming"]["power"], p["gaming"]["mute"]), (True, "best", False))  # wrong ones keep the default
        self.assertEqual(p["quiet"]["power"], "keep")
        many = [{"exe": f"app{i}.exe"} for i in range(80)]
        self.assertEqual(len(settings.profiles_config({"profiles": {"quiet": {"apps": many}}})["quiet"]["apps"]), settings.PROFILE_APPS_MAX)
        self.assertEqual(settings.profiles_config({"profiles": []})["gaming"]["apps"], [])

    def test_reset_keeps_the_profiles_on_both_sides(self):
        self.assertIn("profiles", settings.KEEP_ON_RESET)
        self.assertEqual(set(js_list(read("js", "shell.js"), "RESET_KEEP")), set(settings.KEEP_ON_RESET))

    def test_the_widget_and_tray_panel_follow_a_mode_change(self):
        from stellarhub.api.settings_api import SettingsApi
        self.assertIn("colorMode", SettingsApi.LOOK_KEYS)
        self.assertNotIn("lightMode", SettingsApi.LOOK_KEYS)


@unittest.skipUnless(shutil.which("node"), "needs Node.js")
class InterfaceSettings(unittest.TestCase):
    def test_defaults_and_checks(self):
        out = run_core(r"""
          const D = SH.DEFAULTS, s = SH.sanitizeSettings({ colorMode: 'auto', healthHistory: 'yes', weeklyReport: 0, profiles: [] });
          const ok = SH.sanitizeSettings({ colorMode: 'light', healthHistory: false, weeklyReport: false, profiles: { gaming: { calm: false } } });
          out({ d: [D.colorMode, D.healthHistory, D.weeklyReport, D.lightMode], s, ok, st: [SH.state.fxPaused, SH.state.profileLite, SH.state.profile] });
        """)
        self.assertEqual(out["d"], ["system", True, True, "auto"])     # lightMode keeps its meaning (Lighter effects)
        self.assertEqual(out["s"], {})
        self.assertEqual(out["ok"], {"colorMode": "light", "healthHistory": False, "weeklyReport": False, "profiles": {"gaming": {"calm": False}}})
        self.assertEqual(out["st"], [False, False, "normal"])

    def test_the_weekly_report_starts_off_for_who_had_the_weekly_notification_off(self):
        off = run_core("await SH.loadSettings(); out(SH.state.settings.weeklyReport);", saved={"autopilotNotify": {"weekly": False}, "soundVolume": .4, "registryCleaner": False})
        chosen = run_core("await SH.loadSettings(); out(SH.state.settings.weeklyReport);", saved={"autopilotNotify": {"weekly": False}, "weeklyReport": True, "soundVolume": .4, "registryCleaner": False})
        fresh = run_core("await SH.loadSettings(); out([SH.state.settings.weeklyReport, SH.state.settings.colorMode]);", saved={"soundVolume": .4, "registryCleaner": False})
        self.assertFalse(off)
        self.assertTrue(chosen)
        self.assertEqual(fresh, [True, "system"])

    def test_calm_and_quiet_follow_the_profile_event(self):
        out = run_core(r"""
          SH.state.settings.intensity = 'max';
          const seen = [];
          SH.on('profile', () => seen.push([SH.state.profile, SH.effInt(), SH.state.profileLite]));  /* a later listener sees the new state */
          SH.emit('profile', { active: 'gaming', calm: true, lite: false });
          SH.emit('profile', { active: 'quiet', calm: false, lite: true });
          SH.emit('profile', { active: 'normal', calm: true, lite: true });   /* back to Normal: nothing is held */
          SH.emit('profile', { active: 'party' });
          SH.emit('profile', null);
          out(seen);
        """)
        self.assertEqual(out, [["gaming", "min", False], ["quiet", "max", True], ["normal", "max", False], ["normal", "max", False],
                               ["normal", "max", False]])   # an unknown profile is Normal; a broken event changes nothing

    def test_lighter_effects_while_the_quiet_profile_is_on(self):
        tele = read("js", "telemetry.js")
        self.assertIn("const lite = !!SH.state.profileLite || mode === 'always'", tele)
        self.assertIn("SH.on('profile', apply);", tele)
        self.assertIn("SH.on('profile', () => applyLook());", read("js", "shell.js"))

    def test_color_mode_contract(self):
        core = read("js", "core.js")
        block = re.search(r"/\* ---------- color mode \(WP1\) ----------(.*?)/\* ---------- end of color mode \(WP1\) ---------- \*/", core, re.S)
        self.assertIsNotNone(block)
        for fn in ("function resolveMode()", "function applyMode()", "function tone("):
            self.assertIn(fn, block.group(1))
        self.assertRegex(core, r"\n  resolveMode, applyMode, tone,\n")
        self.assertIn("/* weekly x (WP4) */", core)
        out = run_core("out([SH.resolveMode(), SH.tone('#FF7A66', 'light'), typeof SH.applyMode()]);")
        self.assertEqual(out, ["dark", "#FF7A66", "undefined"])   # dark until WP1, as in 2.x


if __name__ == "__main__":
    unittest.main()
