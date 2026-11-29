"""3.0.0 "Orion", the four features together: what Settings > Import brings in and leaves out (the profiles' options and the
mode yes, the auto-starts marked as safe no), Reset settings keeping the profiles, the first-run defaults and the weekly
report's migration (also after a Reset), and the weekly report reading Health over time's own headline."""
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

from stellarhub import config, settings
from tests.test_round10d import node
from tests.test_ui_dialogs import js_function, read


def core_consts(core):
    i = core.index("const RANGE = ")
    return core[i:core.index("\n", core.index("const isObj = "))]


class SettingsFile(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        p = mock.patch.object(config, "SETTINGS", os.path.join(self.d, "settings.json"))
        p.start()
        self.addCleanup(p.stop)

    def write(self, data):
        with open(config.SETTINGS, "w", encoding="utf-8") as fh:
            json.dump(data, fh)

    def test_import_brings_the_profiles_and_the_mode_never_the_trusted_list(self):
        got = settings.import_filter({"colorMode": "light", "healthHistory": False, "weeklyReport": False,
                                      "profiles": {"gaming": {"apps": [{"exe": "discord.exe", "name": "Discord"}]}},
                                      "trustedAutostart": [{"path": "C:\\x.exe"}]})
        self.assertEqual(set(got), {"colorMode", "healthHistory", "weeklyReport", "profiles"})
        self.assertEqual(settings.profiles_config(got)["gaming"]["apps"], [{"exe": "discord.exe", "name": "Discord"}])

    def test_reset_keeps_the_profiles(self):
        prof = {"gaming": {"power": "keep", "apps": [{"exe": "steam.exe", "name": "Steam"}]}}
        self.write({"colorMode": "light", "weeklyReport": False, "healthHistory": False, "profiles": prof,
                    "autopilotNotify": {"weekly": False}})
        old, ok = settings.reset()
        self.assertTrue(ok)
        self.assertEqual(old["colorMode"], "light")
        now = settings.read()
        self.assertEqual(now.get("profiles"), prof)
        self.assertNotIn("colorMode", now)
        self.assertEqual(settings.color_mode(now), "system")
        self.assertTrue(settings.health_history_on(now))
        self.assertFalse(settings.weekly_report_on(now))      # the old weekly notification was off: so is the report

    def test_first_run_defaults(self):
        self.assertEqual(settings.color_mode({}), "system")
        self.assertTrue(settings.health_history_on({}))
        self.assertTrue(settings.weekly_report_on({}))
        self.assertFalse(settings.weekly_report_on({"autopilotNotify": {"weekly": False}}))
        self.assertTrue(settings.weekly_report_on({"autopilotNotify": {"weekly": False}, "weeklyReport": True}))
        core = read("js", "core.js")
        self.assertIn("colorMode: 'system', healthHistory: true, weeklyReport: true", core)


class InterfaceReset(unittest.TestCase):
    """shell.js's Reset branch, as the engine: the profiles kept, the weekly report off again for someone who had turned
    off Scheduled Tasks' weekly notification, the mode back to Match Windows."""

    def run_reset(self, before):
        shell = read("js", "shell.js")
        start = shell.index("  } else if (a === 'reset') {") + len("  } else ")
        end = shell.index("\n}\nsheet.addEventListener('input'")
        branch = shell[start:end]
        keep = shell[shell.index("const RESET_KEEP = "):]
        keep = keep[:keep.index("\n")]
        code = keep + r"""
const DEFAULTS = { theme: 'deep', colorMode: 'system', healthHistory: true, weeklyReport: true, registryCleaner: false };
const state = { settings: """ + json.dumps(before) + r""" };
const calls = []; const toast = () => {}; const applyAll = () => {}; const showSection = () => {}; const secOn = 'data';
const localStorage = { removeItem() {} };
const SH = { t: s => s, DEFAULTS, call: async (...a) => { calls.push(a[0]); } };
const a = 'reset';
""" + branch + r"""
console.log(JSON.stringify(state.settings));
"""
        return node(self, code)

    def test_profiles_kept_mode_reset_and_the_weekly_migration(self):
        prof = {"gaming": {"apps": [{"exe": "steam.exe", "name": "Steam"}]}}
        s = self.run_reset({"theme": "dusk", "colorMode": "dark", "weeklyReport": False, "profiles": prof,
                            "trustedAutostart": [], "autopilotNotify": {"weekly": False}})
        self.assertEqual((s["theme"], s["colorMode"], s["healthHistory"]), ("deep", "system", True))
        self.assertEqual(s["profiles"], prof)
        self.assertIs(s["weeklyReport"], False)
        s = self.run_reset({"weeklyReport": False, "autopilotNotify": {"weekly": True}})
        self.assertIs(s["weeklyReport"], True)                # a report turned off by its own switch: back to the default


class InterfaceImport(unittest.TestCase):
    def test_a_bad_mode_or_profiles_shape_is_dropped(self):
        core = read("js", "core.js")
        code = "const DEFAULTS = { colorMode: 'system', weeklyReport: true, healthHistory: true };\n" + core_consts(core) + "\n" \
            + js_function(core, "sanitizeSettings") + r"""
console.log(JSON.stringify([sanitizeSettings({ colorMode: 'light', profiles: { quiet: { lite: true } }, weeklyReport: false }),
  sanitizeSettings({ colorMode: 'sepia', profiles: ['x'], healthHistory: 'yes' })]));
"""
        good, bad = node(self, code)
        self.assertEqual(good, {"colorMode": "light", "profiles": {"quiet": {"lite": True}}, "weeklyReport": False})
        self.assertEqual(bad, {})


class WeeklyReadsHealth(unittest.TestCase):
    """health.headline(7) gives {level, text} with .text the whole line; the report keeps it and its notification says
    the health word."""

    def test_the_headline_as_the_report_keeps_it(self):
        from stellarhub.engine import health, weekly
        alert = {"id": "S1", "level": "warn", "chip": "C: filling up", "text": "At this pace, C: fills up in about 12 days.",
                 "action": None}
        with mock.patch.object(health, "_enabled", return_value=True), \
                mock.patch.object(health, "summary", return_value={"days": 30, "alert": alert}):
            h = health.headline(7)
            got = weekly._health_headline()
        self.assertEqual(h["text"], "Health: one thing to look at. At this pace, C: fills up in about 12 days.")
        self.assertEqual(got, {"level": "warn", "text": h["text"]})
        with mock.patch.object(health, "_enabled", return_value=True), \
                mock.patch.object(health, "summary", return_value={"days": 30, "alert": None}):
            self.assertEqual(weekly._health_headline(), {"level": "ok", "text": "Health: steady."})
        with mock.patch.object(health, "_enabled", return_value=True), \
                mock.patch.object(health, "summary", return_value={"days": 3, "alert": None}):
            self.assertIsNone(weekly._health_headline())      # fewer than 7 data days: no health line
        rep = {"lines": [{"k": "freed", "v": 4.2}], "health": got}
        self.assertEqual(weekly.note_text(rep), "4.2 GB freed, health: one thing to look at.")


if __name__ == "__main__":
    unittest.main()
