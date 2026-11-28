"""settings.json under stress: a file that is valid JSON but not an object, reset racing another write, writers that
must never share a temp file. Nothing here touches the user's settings (a temp file stands in for them)."""
import json
import os
import tempfile
import threading
import unittest
from unittest import mock

from stellarhub import config, settings


class SettingsFile(unittest.TestCase):
    def setUp(self):
        d = tempfile.mkdtemp()
        self.path = os.path.join(d, "settings.json")
        p = mock.patch.object(config, "SETTINGS", self.path)
        p.start()
        self.addCleanup(p.stop)

    def put(self, text):
        with open(self.path, "w", encoding="utf-8") as fh:
            fh.write(text)

    def test_a_file_that_is_not_an_object_reads_as_empty(self):
        """read() is what the start calls first (language, port, administrator mode): `[]` or `null` made it raise
        AttributeError on .get() and StellarHub did not open at all."""
        for text in ("[]", "null", '"text"', "3"):
            self.put(text)
            self.assertEqual(settings.read(), {}, text)

    def test_the_installer_setup_survives_it_too(self):
        self.put("[1, 2]")
        self.assertTrue(settings.apply_setup({"language": "es"}))
        with open(self.path, encoding="utf-8") as fh:
            self.assertEqual(json.load(fh), {"language": "es"})

    def test_the_installer_setup_never_replaces_a_file_it_cannot_read(self):
        """apply_setup read the file with read(), which answers {} for a file the antivirus or a backup holds for a
        moment: an upgrade then wrote settings.json back with only the installer's few keys, every other setting
        gone. Now it gives up instead (the file is left as it was), and a damaged file is kept aside first."""
        self.put(json.dumps({"theme": "light", "language": "fr"}))
        real_open = open

        def locked(path, *a, **k):
            if os.path.abspath(str(path)) == os.path.abspath(self.path) and (not a or "r" in a[0]):
                raise PermissionError(13, "in use")
            return real_open(path, *a, **k)
        with mock.patch("builtins.open", side_effect=locked), mock.patch("time.sleep"):
            self.assertFalse(settings.apply_setup({"language": "es"}))
        with open(self.path, encoding="utf-8") as fh:
            self.assertEqual(json.load(fh), {"theme": "light", "language": "fr"})
        self.put('{"theme": "li')  # damaged: set aside as settings.json.bad-<time>, then the installer's keys
        self.assertTrue(settings.apply_setup({"language": "es"}))
        with open(self.path, encoding="utf-8") as fh:
            self.assertEqual(json.load(fh), {"language": "es"})
        self.assertTrue([f for f in os.listdir(os.path.dirname(self.path)) if ".bad-" in f])

    def test_reset_reads_under_the_lock(self):
        """reset() read the file before taking the lock: a change another thread saved between that read and its
        write was lost. Now the read and the write are one step."""
        self.put(json.dumps({"theme": "light"}))
        seen = []
        real = settings.load_strict

        def spy():
            seen.append(settings._lock.locked())
            return real()
        with mock.patch.object(settings, "load_strict", side_effect=spy):
            old, ok = settings.reset()
        self.assertTrue(ok)
        self.assertEqual(old, {"theme": "light"})
        self.assertTrue(seen and all(seen))

    def test_writers_never_share_a_temp_file_and_leave_none_behind(self):
        """All writers used settings.json.tmp: two at once (the installer's --setup and the app, two threads) replaced
        or removed each other's half-written file."""
        errors = []

        def w(i):
            try:
                for k in range(30):
                    settings.write_json(self.path, {"i": i, "k": k})
            except Exception as e:  # noqa: BLE001
                errors.append(e)
        ts = [threading.Thread(target=w, args=(i,)) for i in range(4)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        self.assertEqual(errors, [])
        self.assertIn("i", settings.read())
        self.assertEqual([f for f in os.listdir(os.path.dirname(self.path)) if f.endswith(".tmp")], [])

    def test_a_failed_write_removes_its_temp_file(self):
        with mock.patch("os.replace", side_effect=PermissionError(13, "in use")), mock.patch("time.sleep"):
            with self.assertRaises(PermissionError):
                settings.write_json(self.path, {"a": 1})
        self.assertEqual(os.listdir(os.path.dirname(self.path)), [])

    def test_an_imported_file_never_brings_trust_or_this_pcs_state(self):
        """Settings > Import applied every key of the file: one shared with an exe whose hash its author knows had
        that exe's auto-start marked as safe without a word, and it could turn on "open with Windows" and "always as
        administrator" or move the interface's port. Those keys stay as the user has them; the rest is imported."""
        from stellarhub.api.settings_api import SettingsApi
        mine = [{"id": "run|Mine", "path": "C:\\Tools\\mine.exe", "sha256": "ab" * 32}]
        self.put(json.dumps({"theme": "dark", "trustedAutostart": mine, "uiPort": 47822, "startWithWindows": False,
                             "alwaysAdmin": False, "widgetPos": {"r": 1900, "y": 40}}))
        shared = os.path.join(os.path.dirname(self.path), "shared.json")
        with open(shared, "w", encoding="utf-8") as fh:
            json.dump({"theme": "light", "accent": "#ff0000", "uiPort": 50000, "startWithWindows": True,
                       "alwaysAdmin": True, "adminAsked": 3, "widgetPos": {"r": 10, "y": 10},
                       "trustedAutostart": [{"id": "run|Evil", "path": "C:\\Users\\Public\\evil.exe",
                                             "sha256": "cd" * 32}]}, fh)

        class Api(SettingsApi):
            _tray = _widget = _panel = _sampler = None

            def _js(self, *a, **k):
                pass
        api = Api()
        api._window = mock.Mock(**{"create_file_dialog.return_value": (shared,)})
        out = api.import_settings()
        self.assertEqual(out, {"theme": "light", "accent": "#ff0000"})  # what the page applies, too
        with open(self.path, encoding="utf-8") as fh:
            saved = json.load(fh)
        self.assertEqual(saved, {"theme": "light", "accent": "#ff0000", "trustedAutostart": mine, "uiPort": 47822,
                                 "startWithWindows": False, "alwaysAdmin": False, "widgetPos": {"r": 1900, "y": 40}})
        self.assertEqual([t["id"] for t in settings.trusted_get()], ["run|Mine"])


if __name__ == "__main__":
    unittest.main()
