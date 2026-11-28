"""Quarantine: move, restore and delete, on temporary folders and a test-only HKCU key with a random name
(HKCU\\Software\\MiniRevoTest-<random>, always deleted). Nothing else on the system is touched: the quarantine lives in a
temp folder, the Run value is an in-memory stand-in and the "move/delete at the next restart" calls are mocks."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
import uuid
import winreg
from unittest import mock

from stellarhub.engine.removal import paths, quarantine, registry
from stellarhub.engine.removal.registry import RegRef

TEST_KEY = r"Software\MiniRevoTest"   # only ever used with reg.exe mocked (RegImportOutput)
RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
_DATA = {}


def setUpModule():
    # the quarantine of these tests is a temp folder, whatever STELLARHUB_DATA says (or when run on its own)
    _DATA["dir"] = tempfile.mkdtemp(prefix="mrq_data_")
    _DATA["patch"] = mock.patch.object(paths, "DATA_DIR", _DATA["dir"])
    _DATA["patch"].start()


def tearDownModule():
    _DATA["patch"].stop()
    shutil.rmtree(_DATA["dir"], ignore_errors=True)


def make_tree(base):
    os.makedirs(os.path.join(base, "sub"), exist_ok=True)
    with open(os.path.join(base, "a.txt"), "w") as f:
        f.write("hola")
    with open(os.path.join(base, "sub", "b.bin"), "wb") as f:
        f.write(b"\x00\x01" * 1000)


class Quarantine(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="mrq_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.app = os.path.join(self.tmp, "MiniRevoTestApp")
        make_tree(self.app)
        self.file = os.path.join(self.tmp, "MiniRevoTestApp.lnk")
        with open(self.file, "w") as f:
            f.write("x")
        # a key of this test only (random name), removed even when the test fails or setUp stops halfway
        self.key = rf"Software\MiniRevoTest-{uuid.uuid4().hex[:12]}"
        self.addCleanup(self._drop_key)
        k = winreg.CreateKey(winreg.HKEY_CURRENT_USER, self.key + r"\App\Deep")
        winreg.SetValueEx(k, "n", 0, winreg.REG_DWORD, 7)
        winreg.CloseKey(k)
        k = winreg.CreateKey(winreg.HKEY_CURRENT_USER, self.key + r"\Vals")
        winreg.SetValueEx(k, "bin", 0, winreg.REG_BINARY, b"\x01\x02\x03")
        winreg.SetValueEx(k, "multi", 0, winreg.REG_MULTI_SZ, ["a", "b"])
        winreg.CloseKey(k)
        # the user's real Run key is never written: its values live in this dict
        self.run = {"MiniRevoTestRun": (r'"C:\nope\x.exe"', winreg.REG_SZ)}
        real_read, real_del, real_set = registry.read_value_full, registry.delete_value, registry.set_value
        is_run = lambda ref: ref.hive == "HKCU" and ref.path.lower() == RUN.lower()   # noqa: E731

        def read(ref):
            return self.run.get(ref.value) if is_run(ref) else real_read(ref)

        def delete(ref):
            if not is_run(ref):
                return real_del(ref)
            if self.run.pop(ref.value, None) is None:
                raise FileNotFoundError(ref.value)

        def write(ref, data, typ):
            if not is_run(ref):
                return real_set(ref, data, typ)
            self.run[ref.value] = (data, typ)
        # "move/delete at the next restart" is never asked of Windows (as administrator it would be done for real)
        self.reboot_move = mock.Mock(return_value=False)
        self.reboot_delete = mock.Mock(return_value=False)
        for p in (mock.patch.object(registry, "read_value_full", read), mock.patch.object(registry, "delete_value", delete),
                  mock.patch.object(registry, "set_value", write),
                  mock.patch.object(quarantine, "_move_on_reboot", self.reboot_move),
                  mock.patch.object(quarantine.system, "delete_on_reboot", self.reboot_delete)):
            p.start()
            self.addCleanup(p.stop)
        self.prog = {"id": "test", "name": "MiniRevo Test App", "location": self.app}

    def _drop_key(self):
        try:
            registry.delete_tree(RegRef("HKCU", self.key))
        except OSError:
            pass

    def items(self):
        return [
            {"kind": "folder", "target": self.app, "display": self.app},
            {"kind": "file", "target": self.file, "display": self.file},
            {"kind": "regkey", "target": RegRef("HKCU", self.key + r"\App").to_str(), "display": "k"},
            {"kind": "regvalue", "target": RegRef("HKCU", self.key + r"\Vals", 0, "bin").to_str(), "display": "v"},
            {"kind": "regvalue", "target": RegRef("HKCU", self.key + r"\Vals", 0, "multi").to_str(), "display": "m"},
            {"kind": "regvalue", "target": RegRef("HKCU", RUN, 0, "MiniRevoTestRun").to_str(), "display": "run"},
        ]

    def test_quarantine_and_restore_roundtrip(self):
        r = quarantine.remove(self.prog, self.items(), [self.prog])
        self.assertEqual(r["failed"], 0, r["errors"])
        self.assertEqual(r["ok"], 6)
        self.assertFalse(os.path.exists(self.app))
        self.assertFalse(os.path.exists(self.file))
        self.assertFalse(registry.key_exists(RegRef("HKCU", self.key + r"\App")))
        self.assertNotIn("MiniRevoTestRun", self.run)
        s = next(x for x in quarantine.sessions() if x["id"] == r["session"])
        self.assertTrue(s["restorable"])
        self.assertEqual(s["count"], 6)

        rr = quarantine.restore(r["session"])
        self.assertEqual(rr["failed"], 0, rr["errors"])
        with open(os.path.join(self.app, "a.txt")) as f:
            self.assertEqual(f.read(), "hola")
        self.assertEqual(os.path.getsize(os.path.join(self.app, "sub", "b.bin")), 2000)
        self.assertTrue(os.path.exists(self.file))
        self.assertEqual(registry.get_value(winreg.HKEY_CURRENT_USER, self.key + r"\App\Deep", "n"), 7)
        self.assertEqual(registry.get_value(winreg.HKEY_CURRENT_USER, self.key + r"\Vals", "bin"), b"\x01\x02\x03")
        self.assertEqual(registry.get_value(winreg.HKEY_CURRENT_USER, self.key + r"\Vals", "multi"), ["a", "b"])
        self.assertEqual(self.run["MiniRevoTestRun"], (r'"C:\nope\x.exe"', winreg.REG_SZ))
        quarantine.delete_session(r["session"])

    def test_delete_mode_not_restorable(self):
        r = quarantine.remove(self.prog, self.items()[:2], [self.prog], mode="delete")
        self.assertEqual(r["ok"], 2)
        self.assertFalse(os.path.exists(self.app))
        s = next(x for x in quarantine.sessions() if x["id"] == r["session"])
        self.assertFalse(s["restorable"])
        quarantine.delete_session(r["session"])

    def test_protected_items_are_skipped_even_if_requested(self):
        bad = [{"kind": "folder", "target": paths.kf("Documents"), "display": "docs"},
               {"kind": "folder", "target": paths.kf("Windows"), "display": "win"},
               {"kind": "regkey", "target": RegRef("HKCU", r"Software\Microsoft").to_str(), "display": "ms"},
               {"kind": "regkey", "target": RegRef("HKCU", "Software").to_str(), "display": "sw"}]
        # if the safety rules ever let one through, nothing real is moved or deleted: the test just fails
        no = mock.Mock(side_effect=AssertionError("a protected item reached the removal"))
        with mock.patch.object(quarantine, "_do_path", no), mock.patch.object(registry, "delete_tree", no), \
                mock.patch.object(registry, "export_key", no):
            r = quarantine.remove(self.prog, bad, [self.prog])
        self.assertEqual(r["skipped"], 4)
        self.assertEqual(r["ok"], 0)
        self.assertTrue(os.path.isdir(paths.kf("Documents")))
        self.assertTrue(registry.key_exists(RegRef("HKCU", r"Software\Microsoft")))
        quarantine.delete_session(r["session"])

    def test_folder_of_other_installed_program_is_skipped(self):
        other = {"id": "o", "name": "Other", "location": os.path.join(self.app, "sub")}
        r = quarantine.remove(self.prog, self.items()[:1], [self.prog, other])
        self.assertEqual(r["skipped"], 1)
        self.assertTrue(os.path.isdir(self.app))
        quarantine.delete_session(r["session"])

    def test_locked_file_does_not_abort(self):
        self.reboot_move.return_value = True    # as administrator: scheduled for the restart (a mock, never Windows)
        locked = open(os.path.join(self.app, "sub", "b.bin"), "rb")  # without FILE_SHARE_DELETE
        try:
            r = quarantine.remove(self.prog, self.items()[:2], [self.prog])
        finally:
            locked.close()
        # the rest was moved; the locked one is scheduled for the restart
        self.assertFalse(os.path.exists(os.path.join(self.app, "a.txt")))
        self.assertFalse(os.path.exists(self.file))
        self.assertEqual(self.reboot_move.call_args[0][0], os.path.join(self.app, "sub", "b.bin"))
        self.assertTrue(r["restart_required"])
        quarantine.delete_session(r["session"])

    def test_a_file_that_stays_is_said_not_counted_as_freed(self):
        # in use and no administrator rights to schedule it for the restart: it stays where it was, and the result
        # says so instead of reporting the whole folder removed
        locked = open(os.path.join(self.app, "sub", "b.bin"), "rb")  # without FILE_SHARE_DELETE
        try:
            with mock.patch.object(quarantine, "_move_on_reboot", return_value=False), \
                    mock.patch.object(quarantine.system, "delete_on_reboot", return_value=False):
                r = quarantine.remove(self.prog, self.items()[:1], [self.prog])
        finally:
            locked.close()
        self.assertTrue(os.path.exists(os.path.join(self.app, "sub", "b.bin")))
        self.assertEqual(len(r["errors"]), 1, r["errors"])
        self.assertEqual(r["freed"], 4)                 # a.txt only, not the 2000 bytes still in place
        self.assertNotIn("_left", r)
        s = next(x for x in quarantine.sessions() if x["id"] == r["session"])
        self.assertTrue(s["restorable"])                # what did move can still come back...
        rr = quarantine.restore(r["session"])           # ...into the folder that is still there
        self.assertEqual(rr["failed"], 0, rr["errors"])
        with open(os.path.join(self.app, "a.txt")) as f:
            self.assertEqual(f.read(), "hola")
        self.assertEqual(os.path.getsize(os.path.join(self.app, "sub", "b.bin")), 2000)
        quarantine.delete_session(r["session"])

    def test_restoring_into_the_folder_never_replaces_what_is_there(self):
        locked = open(os.path.join(self.app, "sub", "b.bin"), "rb")
        try:
            with mock.patch.object(quarantine, "_move_on_reboot", return_value=False), \
                    mock.patch.object(quarantine.system, "delete_on_reboot", return_value=False):
                r = quarantine.remove(self.prog, self.items()[:1], [self.prog])
        finally:
            locked.close()
        with open(os.path.join(self.app, "a.txt"), "w") as f:   # the program wrote it again meanwhile
            f.write("new")
        rr = quarantine.restore(r["session"])
        self.assertEqual(rr["failed"], 1)
        with open(os.path.join(self.app, "a.txt")) as f:
            self.assertEqual(f.read(), "new")
        s = next(x for x in quarantine.sessions() if x["id"] == r["session"])
        self.assertTrue(s["restorable"])                # the old a.txt is still in the quarantine
        quarantine.delete_session(r["session"])

    def test_missing_items_are_not_errors(self):
        shutil.rmtree(self.app)
        r = quarantine.remove(self.prog, self.items()[:1], [self.prog])
        self.assertEqual(r["failed"], 0)
        quarantine.delete_session(r["session"])

    def test_two_sessions_in_the_same_second_do_not_collide(self):
        a = quarantine.remove(self.prog, self.items()[1:2], [self.prog])   # the .lnk
        b = quarantine.remove(self.prog, self.items()[3:4], [self.prog])   # a registry value
        try:
            self.assertNotEqual(a["session"], b["session"])
            ids = {s["id"]: s for s in quarantine.sessions()}
            self.assertEqual(ids[a["session"]]["count"], 1)
            self.assertEqual(ids[b["session"]]["count"], 1)
            quarantine.restore(a["session"])
            self.assertTrue(os.path.exists(self.file))  # the first session's items can still be restored
        finally:
            for s in (a["session"], b["session"]):
                quarantine.delete_session(s)


class NoUndoNoDelete(unittest.TestCase):
    """Tasks and services are deleted only with the backup that brings them back, and a restore with nothing to
    restore from is a failure, not a success. Everything system-facing is mocked."""
    prog = {"id": "t", "name": "MiniRevo Test App", "location": ""}

    def _run_forbidden(self, *a, **k):
        raise AssertionError("must not run anything on the system")

    def test_task_without_its_xml_is_not_deleted(self):
        with mock.patch.object(quarantine.system, "export_task", return_value=None), \
                mock.patch.object(quarantine.system, "delete_task", side_effect=self._run_forbidden) as dele:
            r = quarantine.remove(self.prog, [{"kind": "task", "target": r"\MiniRevoTestTask"}], [])
        quarantine.delete_session(r["session"])
        self.assertEqual((r["ok"], r["failed"]), (0, 1))
        dele.assert_not_called()

    def test_restoring_a_task_with_no_backup_is_a_failure(self):
        with mock.patch.object(quarantine.system, "export_task", return_value="<Task/>"), \
                mock.patch.object(quarantine.system, "delete_task", return_value=(0, "")):
            r = quarantine.remove(self.prog, [{"kind": "task", "target": r"\MiniRevoTestTask"}], [])
        self.addCleanup(quarantine.delete_session, r["session"])
        self.assertEqual(r["ok"], 1)
        mf = os.path.join(quarantine._session_dir(r["session"]), "manifest.json")
        with open(mf, encoding="utf-8") as f:
            m = json.load(f)
        m["items"][0].pop("task_file")            # a session where the task's XML could not be saved
        quarantine._save(m)
        with mock.patch.object(quarantine.system, "run", side_effect=self._run_forbidden):
            rr = quarantine.restore(r["session"])
        self.assertEqual((rr["ok"], rr["failed"]), (0, 1))

    def test_service_is_not_deleted_when_its_backup_fails(self):
        with mock.patch.object(quarantine.safety, "service_rule", return_value=None), \
                mock.patch.object(quarantine.registry, "export_key", return_value=False), \
                mock.patch.object(quarantine.registry, "key_exists", return_value=True), \
                mock.patch.object(quarantine.system, "delete_service", side_effect=self._run_forbidden) as dele:
            r = quarantine.remove(self.prog, [{"kind": "service", "target": "MiniRevoTestSvc"}], [])
        quarantine.delete_session(r["session"])
        self.assertEqual((r["ok"], r["failed"]), (0, 1))
        dele.assert_not_called()

    def test_a_removed_link_comes_back_as_the_same_link(self):
        """A junction is quarantined as a link: what it points to is recorded, only the link is removed (its target
        and what is in it are never touched or copied), and restore makes the same junction again."""
        tmp = tempfile.mkdtemp(prefix="mrq_link_")
        self.addCleanup(shutil.rmtree, tmp, True)
        target, link = os.path.join(tmp, "target"), os.path.join(tmp, "MiniRevoTestLink")
        os.makedirs(target)
        with open(os.path.join(target, "data.bin"), "wb") as fh:
            fh.write(b"x" * 1000)
        subprocess.run(["cmd", "/c", "mklink", "/J", link, target], capture_output=True)
        if not paths.is_reparse_point(link):
            self.skipTest("could not make a junction")
        r = quarantine.remove(self.prog, [{"kind": "folder", "target": link}], [])
        self.addCleanup(quarantine.delete_session, r["session"])
        self.assertEqual(r["ok"], 1)
        self.assertFalse(os.path.lexists(link))
        self.assertTrue(os.path.isfile(os.path.join(target, "data.bin")))
        sdir = quarantine._session_dir(r["session"])
        self.assertFalse(os.path.isdir(os.path.join(sdir, "files")))      # nothing of the target was copied
        s = next(x for x in quarantine.sessions() if x["id"] == r["session"])
        self.assertTrue(s["items"][0]["restorable"])
        self.assertTrue(quarantine.restore(r["session"])["ok"] == 1)
        self.assertTrue(os.path.isjunction(link))
        self.assertEqual(os.path.normcase(paths.link_info(link)["target"]), os.path.normcase(target))
        self.assertTrue(os.path.isfile(os.path.join(link, "data.bin")))
        os.rmdir(link)

    def test_delete_mode_removes_only_the_link(self):
        tmp = tempfile.mkdtemp(prefix="mrq_link_")
        self.addCleanup(shutil.rmtree, tmp, True)
        target, link = os.path.join(tmp, "target"), os.path.join(tmp, "MiniRevoTestLink")
        os.makedirs(target)
        subprocess.run(["cmd", "/c", "mklink", "/J", link, target], capture_output=True)
        if not paths.is_reparse_point(link):
            self.skipTest("could not make a junction")
        r = quarantine.remove(self.prog, [{"kind": "folder", "target": link}], [], mode="delete")
        self.addCleanup(quarantine.delete_session, r["session"])
        self.assertTrue(os.path.isdir(target) and not os.path.lexists(link))
        s = next(x for x in quarantine.sessions() if x["id"] == r["session"])
        self.assertFalse(s["items"][0]["restorable"])


class RegImportOutput(unittest.TestCase):
    def test_a_localized_message_in_the_console_code_page_does_not_turn_success_into_an_error(self):
        # reg.exe is replaced by a child that answers like a German/French Windows does (OEM bytes, exit code 0)
        import sys
        real = subprocess.run

        def fake(args, **kw):
            code = "import sys; sys.stdout.buffer.write(b'Vorgang erfolgreich \\x81berpr\\x81ft.\\r\\n')"
            return real([sys.executable, "-c", code], **kw)
        with mock.patch.object(registry.subprocess, "run", fake):
            ok, out = registry.import_reg(r"C:\nope\x.reg")
        self.assertTrue(ok)
        self.assertIn("Vorgang", out)

    def test_a_hung_reg_exe_is_given_up(self):
        tmp = tempfile.mkdtemp(prefix="mrq_reg_")
        self.addCleanup(shutil.rmtree, tmp, True)
        out = os.path.join(tmp, "k.reg")

        def hung(args, **kw):
            self.assertIn("timeout", kw)
            with open(out, "w") as fh:          # half-written before it hung
                fh.write("Windows Registry Editor")
            raise subprocess.TimeoutExpired(args, kw["timeout"])
        with mock.patch.object(registry.subprocess, "run", hung):
            self.assertFalse(registry.export_key(RegRef("HKCU", TEST_KEY), out))
            self.assertFalse(os.path.exists(out))
            ok, msg = registry.import_reg(out)
        self.assertFalse(ok)
        self.assertTrue(msg)


class TaskExport(unittest.TestCase):
    def test_the_xml_is_read_in_utf8_and_the_name_never_reaches_cmd(self):
        xml = '<?xml version="1.0" encoding="UTF-16"?>\r\n<Task><Exec><Command>C:\\Users\\张伟\\app.exe</Command></Exec></Task>'
        seen = {}

        def fake(cmd, **kw):
            seen["cmd"], seen["env"] = cmd, kw.get("env") or {}
            return subprocess.CompletedProcess(cmd, 0, xml.encode("utf-8"), b"")
        name = r"\Vendor\Update & Sync"
        with mock.patch.object(quarantine.system.subprocess, "run", fake):
            got = quarantine.system.export_task(name)
        self.assertEqual(got, xml)
        self.assertIn("chcp 65001", seen["cmd"])       # the console speaks UTF-8, not the OEM code page
        self.assertNotIn(name, seen["cmd"])            # "&" in the name is never parsed by cmd
        self.assertEqual(seen["env"].get("SH_TASK_NAME"), name)
        with mock.patch.object(quarantine.system.subprocess, "run",
                               return_value=subprocess.CompletedProcess("", 1, b"", b"ERROR")):
            self.assertIsNone(quarantine.system.export_task(name))


class EnvPath(unittest.TestCase):
    def test_every_copy_comes_back_in_its_place(self):
        parts = [r"C:\Windows", r"C:\Tool\bin", r"C:\Other", r"c:\tool\BIN\\", r"C:\Last"]
        kept, removed = quarantine._path_without(parts, r"C:\Tool\bin")
        self.assertEqual(kept, [r"C:\Windows", r"C:\Other", r"C:\Last"])
        self.assertEqual(len(removed), 2)
        self.assertEqual(quarantine._path_with(kept, removed), parts)   # both copies, as written, where they were

    def test_older_sessions_with_one_index_still_restore(self):
        self.assertEqual(quarantine._path_with(["a", "c"], [[1, "b"]]), ["a", "b", "c"])
        self.assertEqual(quarantine._path_with(["a"], [[9, "b"]]), ["a", "b"])


class WaitingForRestart(unittest.TestCase):
    """A session whose files only move into it at the next restart is not deleted by the purge or Empty."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="mrq_wait_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.src = os.path.join(self.tmp, "locked.dll")      # still at its old place
        with open(self.src, "w") as f:
            f.write("x")
        self.sids = []
        for waiting in (True, False):
            sid = f"20000101-000000-MiniRevoTestWait-{int(waiting)}"
            os.makedirs(quarantine._session_dir(sid), exist_ok=True)
            item = {"kind": "file", "target": self.src, "display": "x", "status": "done", "stored": "s"}
            if waiting:
                item["pending_moves"] = [[self.src, os.path.join(quarantine._session_dir(sid), "files", "0_x")]]
            quarantine._save({"id": sid, "program": "t", "created": 1.0, "mode": "quarantine", "items": [item]})
            self.sids.append(sid)
            self.addCleanup(quarantine.delete_session, sid)

    def test_purge_keeps_it_and_says_so(self):
        kept = []
        quarantine.purge(14, kept=kept)
        ids = {s["id"] for s in quarantine.sessions()}
        self.assertIn(self.sids[0], ids)
        self.assertNotIn(self.sids[1], ids)
        self.assertIn(self.sids[0], kept)

    def test_deleting_it_alone_keeps_it_too(self):
        from stellarhub.engine import remover
        with mock.patch.object(remover.settings, "log"):
            self.assertFalse(remover.quarantine_delete(self.sids[0]))
            self.assertTrue(remover.quarantine_delete(self.sids[1]))
        ids = {s["id"] for s in quarantine.sessions()}
        self.assertIn(self.sids[0], ids)
        self.assertNotIn(self.sids[1], ids)

    def test_empty_keeps_it_and_says_so(self):
        from stellarhub.engine import remover
        real = quarantine.sessions
        with mock.patch.object(remover.settings, "log"), \
                mock.patch.object(remover.quarantine, "sessions",
                                  lambda: [s for s in real() if s["id"] in self.sids]):   # only this test's sessions
            with self.assertRaises(OSError):
                remover.quarantine_empty()
        ids = {s["id"] for s in quarantine.sessions()}
        self.assertIn(self.sids[0], ids)
        self.assertNotIn(self.sids[1], ids)


class ReparseUnknown(unittest.TestCase):
    """GetFileAttributesW failing (INVALID_FILE_ATTRIBUTES, -1 without a restype) must not make a real file a "link":
    the quarantine deletes links outright instead of keeping them."""

    def test_a_real_file_stays_a_file_and_is_quarantined(self):
        import ctypes
        tmp = tempfile.mkdtemp(prefix="mrq_rp_")
        self.addCleanup(shutil.rmtree, tmp, True)
        f = os.path.join(tmp, "MiniRevoTestReal.dat")
        with open(f, "w") as fh:
            fh.write("keep me")
        target, link = os.path.join(tmp, "t"), os.path.join(tmp, "MiniRevoTestJ")
        os.makedirs(target)
        subprocess.run(["cmd", "/c", "mklink", "/J", link, target], capture_output=True)
        fail = mock.Mock(return_value=-1)
        with mock.patch.object(ctypes.windll.kernel32, "GetFileAttributesW", fail), \
                mock.patch.object(paths, "_GetFileAttributesW", fail, create=True):
            self.assertFalse(paths.is_reparse_point(f))
            self.assertFalse(paths.is_reparse_point(os.path.join(tmp, "missing")))
            if os.path.lexists(link):
                self.assertTrue(paths.is_reparse_point(link))       # the answer then comes from lstat
            r = quarantine.remove({"id": "t", "name": "MiniRevo Test App", "location": ""},
                                  [{"kind": "file", "target": f}], [])
        self.addCleanup(quarantine.delete_session, r["session"])
        s = next(x for x in quarantine.sessions() if x["id"] == r["session"])
        self.assertTrue(s["items"][0]["restorable"])
        quarantine.restore(r["session"])
        with open(f) as fh:
            self.assertEqual(fh.read(), "keep me")


class PackagedRestore(unittest.TestCase):
    def test_powershell_gets_long_names(self):
        # with the Store Python the move back goes through Windows PowerShell, whose Move-Item can't find 8.3 paths
        import ctypes
        tmp = tempfile.mkdtemp(prefix="mrq_pk_")
        self.addCleanup(shutil.rmtree, tmp, True)
        longd = os.path.join(tmp, "A folder with a long name")
        os.makedirs(longd)
        src = os.path.join(longd, "stored.bin")
        with open(src, "w") as fh:
            fh.write("x")
        buf = ctypes.create_unicode_buffer(1024)
        n = ctypes.windll.kernel32.GetShortPathNameW(longd, buf, 1024)
        if not 0 < n < 1024 or "~" not in buf.value:
            self.skipTest("8.3 names are turned off on this drive")
        short = buf.value
        with mock.patch.object(quarantine.paths, "running_packaged", return_value=True), \
                mock.patch.object(quarantine.system, "powershell", return_value=(0, "")) as ps:
            quarantine._real_move(os.path.join(short, "stored.bin"), os.path.join(short, "new", "back.bin"))
        cmd = ps.call_args[0][0]
        self.assertNotIn("~", cmd)
        self.assertIn(os.path.join(paths._long_name(longd), "new", "back.bin").replace("'", "''"), cmd)


class BatchUninstall(unittest.TestCase):
    def test_one_unknown_program_does_not_stop_the_batch(self):
        from stellarhub.engine import remover

        class Job:
            cancelled = False

            def progress(self, *a, **k):
                pass
        good = {"id": "good", "name": "Good App"}
        get = lambda pid: good if pid == "good" else (_ for _ in ()).throw(KeyError("gone"))   # noqa: E731
        with mock.patch.object(remover, "_get", get), \
                mock.patch.object(remover.uninstaller, "close_processes"), \
                mock.patch.object(remover.uninstaller, "uninstall", return_value={"ok": True}) as un, \
                mock.patch.object(remover.uninstaller, "still_registered", return_value=False), \
                mock.patch.object(remover.scanner, "scan", return_value={"items": []}), \
                mock.patch.object(remover.settings, "log"), mock.patch.object(remover, "_all", return_value=[]):
            r = remover.batch_uninstall(Job(), ["missing", "good"], {"restore_point": False})
        self.assertEqual([("error" in e) for e in r["results"]], [True, False])
        un.assert_called_once()


class DamagedManifests(unittest.TestCase):
    """A manifest edited by hand, cut short or from a damaged disk is left out of the list; the other sessions still
    show (one bad manifest used to raise KeyError / AttributeError and empty the whole Quarantine tab)."""

    def test_a_bad_manifest_never_hides_the_others(self):
        good = "20000102-000000-MiniRevoTestGood"
        quarantine._save({"id": good, "program": "t", "created": 1.0, "mode": "quarantine",
                          "items": [{"kind": "file", "target": "x", "display": "x", "status": "done", "size": 5}]})
        self.addCleanup(quarantine.delete_session, good)
        bad = {"list": [1, 2], "no-status": {"items": [{"kind": "file"}]}, "items-text": {"items": "abc"},
               "size-text": {"items": [{"kind": "file", "display": "x", "status": "done", "size": "big"}]},
               "moves-bad": {"items": [{"kind": "file", "display": "x", "status": "done", "pending_moves": [1]}]}}
        for name, data in bad.items():
            sid = f"20000102-000001-MiniRevoTestBad-{name}"
            os.makedirs(quarantine._session_dir(sid), exist_ok=True)
            with open(os.path.join(quarantine._session_dir(sid), "manifest.json"), "w", encoding="utf-8") as fh:
                json.dump(data, fh)
            self.addCleanup(quarantine.delete_session, sid)
        rows = {r["id"]: r for r in quarantine.sessions()}
        self.assertEqual((rows[good]["count"], rows[good]["size"], rows[good]["restorable"]), (1, 5, True))
        self.assertFalse([sid for sid in rows if "MiniRevoTestBad" in sid])


class PipeInNames(unittest.TestCase):
    """A registry value (or key) whose name holds "|": RegRef.from_str split its id from the left, so "Foo|bar" became
    the whole key and removing that one leftover value took every value of its key. The key is this test's own
    (HKCU, Software, MiniRevoTest-<random>, deleted afterwards)."""

    def setUp(self):
        self.key = rf"Software\MiniRevoTest-{uuid.uuid4().hex[:12]}"
        self.addCleanup(lambda: registry.delete_tree(RegRef("HKCU", self.key)))
        k = winreg.CreateKey(winreg.HKEY_CURRENT_USER, self.key + r"\Vals")
        winreg.SetValueEx(k, "Foo|bar", 0, winreg.REG_SZ, "leftover")
        winreg.SetValueEx(k, "keep", 0, winreg.REG_SZ, "still needed")
        winreg.CloseKey(k)

    def test_ids_round_trip(self):
        for ref in (RegRef("HKCU", self.key + r"\Vals", 0, "Foo|bar"), RegRef("HKCU", r"Software\A|B", 0, "v|1"),
                    RegRef("HKLM", r"SOFTWARE\X", registry.V64), RegRef("HKLM", r"SOFTWARE\X", registry.V32, ""),
                    RegRef("HKCU", r"Software\X", 0, "|0|")):
            with self.subTest(ref=ref):
                self.assertEqual(RegRef.from_str(ref.to_str()), ref)
        for bad in ("HKCU|x", "HKCU|x|0|v|2", "HKCU|x|zz|v|1", "HKCU|x|0|v|0"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                RegRef.from_str(bad)

    def test_removing_the_value_leaves_its_key(self):
        ref = RegRef("HKCU", self.key + r"\Vals", 0, "Foo|bar")
        with mock.patch.object(quarantine.system, "delete_on_reboot", return_value=False):
            r = quarantine.remove({"id": "t", "name": "MiniRevo Test Pipe"},
                                  [{"kind": "regvalue", "target": ref.to_str(), "display": "v"}])
        self.addCleanup(quarantine.delete_session, r["session"])
        self.assertEqual((r["ok"], r["failed"]), (1, 0))
        self.assertIsNone(registry.read_value_full(ref))
        self.assertEqual(registry.get_value(winreg.HKEY_CURRENT_USER, self.key + r"\Vals", "keep"), "still needed")
        quarantine.restore(r["session"])
        self.assertEqual(registry.read_value_full(ref)[0], "leftover")


class DataReparseFiles(unittest.TestCase):
    """A file can be a reparse point and still hold its own data: compressed by Windows (CompactOS, compact /exe:
    tag 0x80000017), deduplicated (0x80000013), a OneDrive file kept on this PC. walk_nolinks reported them as links,
    so when a leftover folder had to be moved file by file (another drive, a file in use) such a file was removed as
    a link: its data was gone and not in the quarantine. Only real links (junctions, symbolic links, any folder that
    is a reparse point) are links now."""

    class Entry:
        def __init__(self, path, attrs, tag):
            self.path, self.name = path, os.path.basename(path)
            self._st = mock.Mock(st_file_attributes=attrs, st_reparse_tag=tag)

        def stat(self, follow_symlinks=True):
            return self._st

    def test_what_is_a_link(self):
        root = r"C:\Leftover"
        listing = {root: [self.Entry(root + r"\wof.exe", 0x400 | 0x20, 0x80000017),
                          self.Entry(root + r"\dedup.vhdx", 0x400 | 0x20, 0x80000013),
                          self.Entry(root + r"\plain.txt", 0x20, 0),
                          self.Entry(root + r"\link.dll", 0x400 | 0x20, 0xA000000C),
                          self.Entry(root + r"\junction", 0x400 | 0x10, 0xA0000003),
                          self.Entry(root + r"\cloud", 0x400 | 0x10, 0x9000701A)]}

        class It(list):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False
        with mock.patch.object(paths.os, "scandir", lambda d: It(listing.get(d, []))):
            (dp, files, dirs, links), = list(paths.walk_nolinks(root))
        self.assertEqual(sorted(os.path.basename(f) for f in files), ["dedup.vhdx", "plain.txt", "wof.exe"])
        self.assertEqual(sorted(os.path.basename(f) for f in links), ["cloud", "junction", "link.dll"])
        for attrs, tag, link in ((0x420, 0x80000017, False), (0x420, 0xA000000C, True), (0x410, 0xA0000003, True),
                                 (0x410, 0x9000701A, True), (0x20, 0, False), (0x420, 0, True)):
            with self.subTest(attrs=hex(attrs), tag=hex(tag)),                     mock.patch.object(paths.os, "lstat", return_value=mock.Mock(st_file_attributes=attrs, st_reparse_tag=tag)):
                self.assertEqual(paths.is_link(r"C:\x"), link)


class CrossVolumeLinks(unittest.TestCase):
    """A leftover folder on another volume than the quarantine is moved file by file (shutil.move copied it with
    copytree, which goes INTO a junction and copied everything it points to). A junction inside it is removed as a
    link and recorded; restore puts the folder back and makes the junction again. The other volume is simulated
    (_same_volume says no, and os.replace refuses links, as it does between volumes)."""

    def test_a_junction_inside_is_kept_as_a_link(self):
        tmp = tempfile.mkdtemp(prefix="mrq_xv_")
        self.addCleanup(shutil.rmtree, tmp, True)
        app, outside = os.path.join(tmp, "MiniRevoTestXV"), os.path.join(tmp, "outside")
        make_tree(app)
        os.makedirs(outside)
        with open(os.path.join(outside, "big.bin"), "wb") as fh:
            fh.write(b"y" * 5000)
        link = os.path.join(app, "sub", "shared")
        subprocess.run(["cmd", "/c", "mklink", "/J", link, outside], capture_output=True)
        if not paths.is_reparse_point(link):
            self.skipTest("could not make a junction")
        real_replace = os.replace

        def replace(a, b):
            if paths.is_reparse_point(a):
                raise OSError(17, "not the same device")
            return real_replace(a, b)
        with mock.patch.object(quarantine, "_same_volume", return_value=False), \
                mock.patch.object(quarantine.os, "replace", replace), \
                mock.patch.object(quarantine.shutil, "move", side_effect=AssertionError("copytree enters junctions")), \
                mock.patch.object(quarantine.system, "delete_on_reboot", return_value=False):
            r = quarantine.remove({"id": "t", "name": "MiniRevo Test XV"}, [{"kind": "folder", "target": app}])
        self.addCleanup(quarantine.delete_session, r["session"])
        self.assertEqual((r["ok"], r["failed"]), (1, 0))
        self.assertFalse(os.path.lexists(app))
        self.assertTrue(os.path.isfile(os.path.join(outside, "big.bin")))       # what it points to: untouched
        stored = os.path.join(quarantine._session_dir(r["session"]), "files")
        for dp, _, fs in os.walk(stored):
            self.assertNotIn("big.bin", fs)                                        # and never copied
        self.assertEqual(quarantine.restore(r["session"])["ok"], 1)
        self.assertTrue(os.path.isfile(os.path.join(app, "a.txt")))
        self.assertTrue(os.path.isjunction(link))
        self.assertTrue(os.path.isfile(os.path.join(link, "big.bin")))
        os.rmdir(link)


class Crash(BaseException):
    """The process dies here: no except, no finally that saves (the manifest's saves are cut off from this point)."""


class WriteAhead(unittest.TestCase):
    """Each item is in the manifest, with how to undo it, BEFORE the step that changes the system. A crash between
    the step and the next save leaves it "moving"; reading the session settles it from what is on disk."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="mrq_wa_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.app = os.path.join(self.tmp, "MiniRevoTestWA")
        make_tree(self.app)
        self.key = rf"Software\MiniRevoTest-{uuid.uuid4().hex[:12]}"
        self.addCleanup(lambda: registry.delete_tree(RegRef("HKCU", self.key)))
        k = winreg.CreateKey(winreg.HKEY_CURRENT_USER, self.key + r"\Vals")
        winreg.SetValueEx(k, "v", 0, winreg.REG_SZ, "data")
        winreg.CloseKey(k)

    def crash(self, target, kind, fn_name, after):
        """Runs remove() and kills it in fn_name, after the real call (after=True) or instead of it."""
        real_save, real_fn = quarantine._save, getattr(quarantine if fn_name == "_move_tree" else registry, fn_name)
        dead = []

        def save(m):
            if not dead:
                real_save(m)

        def fn(*a, **k):
            if after:
                real_fn(*a, **k)
            dead.append(1)
            raise Crash()
        owner = quarantine if fn_name == "_move_tree" else registry
        with mock.patch.object(quarantine, "_save", save), mock.patch.object(owner, fn_name, fn), \
                mock.patch.object(quarantine.system, "delete_on_reboot", return_value=False):
            with self.assertRaises(Crash):
                quarantine.remove({"id": "t", "name": "MiniRevo Test WA"}, [{"kind": kind, "target": target, "display": "x"}])
        sid = max(s for s in os.listdir(quarantine.qroot()) if "MiniRevo-Test-WA" in s)
        self.addCleanup(quarantine.delete_session, sid)
        with open(os.path.join(quarantine._session_dir(sid), "manifest.json"), encoding="utf-8") as fh:
            self.assertEqual(json.load(fh)["items"][0]["status"], "moving")          # written ahead
        return sid

    def test_crash_after_the_move(self):
        sid = self.crash(self.app, "folder", "_move_tree", after=True)
        self.assertFalse(os.path.lexists(self.app))
        s = next(x for x in quarantine.sessions() if x["id"] == sid)
        self.assertEqual((s["items"][0]["status"], s["items"][0]["restorable"]), ("done", True))
        self.assertEqual(quarantine.restore(sid)["ok"], 1)
        self.assertTrue(os.path.isfile(os.path.join(self.app, "sub", "b.bin")))

    def test_crash_before_the_move(self):
        sid = self.crash(self.app, "folder", "_move_tree", after=False)
        s = next(x for x in quarantine.sessions() if x["id"] == sid)
        self.assertEqual(s["items"][0]["status"], "failed")                          # nothing happened
        self.assertTrue(os.path.isfile(os.path.join(self.app, "a.txt")))
        self.assertFalse(s["restorable"])

    def test_crash_after_a_registry_value_is_deleted(self):
        ref = RegRef("HKCU", self.key + r"\Vals", 0, "v")
        sid = self.crash(ref.to_str(), "regvalue", "delete_value", after=True)
        self.assertIsNone(registry.read_value_full(ref))
        s = next(x for x in quarantine.sessions() if x["id"] == sid)
        self.assertEqual(s["items"][0]["status"], "done")
        quarantine.restore(sid)
        self.assertEqual(registry.read_value_full(ref)[0], "data")

    def test_crash_before_a_registry_value_is_deleted(self):
        ref = RegRef("HKCU", self.key + r"\Vals", 0, "v")
        sid = self.crash(ref.to_str(), "regvalue", "delete_value", after=False)
        s = next(x for x in quarantine.sessions() if x["id"] == sid)
        self.assertEqual(s["items"][0]["status"], "failed")
        self.assertEqual(registry.read_value_full(ref)[0], "data")


class PartlyMoved(unittest.TestCase):
    """A folder whose move stops halfway with an error (here a subfolder the quarantine can't make, as with a path too
    long for it) keeps what already moved restorable: it was marked failed, and no restore reads a failed item."""
    setUp, _drop_key, items = Quarantine.setUp, Quarantine._drop_key, Quarantine.items

    def test_what_moved_before_the_error_comes_back(self):
        for sub, name in (("aaa", "c.txt"), ("zzz", "d.txt")):     # read in this order: aaa, sub, zzz, then the root
            os.makedirs(os.path.join(self.app, sub))
            with open(os.path.join(self.app, sub, name), "w") as f:
                f.write(sub)
        real = os.makedirs

        def makedirs(p, *a, **k):
            if os.path.basename(os.path.normpath(p)) == "zzz" and quarantine.qroot() in p:
                raise FileNotFoundError(2, "The filename or extension is too long", p)
            return real(p, *a, **k)
        locked = open(os.path.join(self.app, "sub", "b.bin"), "rb")   # the folder can't be renamed: file by file
        try:
            with mock.patch.object(quarantine.os, "makedirs", makedirs):
                r = quarantine.remove(self.prog, self.items()[:1], [self.prog])
        finally:
            locked.close()
        self.addCleanup(quarantine.delete_session, r["session"])
        self.assertEqual(r["failed"], 1, r)                                         # said as an error
        self.assertFalse(os.path.exists(os.path.join(self.app, "aaa", "c.txt")))    # c.txt reached the quarantine
        s = next(x for x in quarantine.sessions() if x["id"] == r["session"])
        self.assertEqual((s["items"][0]["status"], s["items"][0]["restorable"]), ("done", True))
        rr = quarantine.restore(r["session"])
        self.assertEqual(rr["failed"], 0, rr["errors"])
        with open(os.path.join(self.app, "aaa", "c.txt")) as f:
            self.assertEqual(f.read(), "aaa")
        for rel in (("a.txt",), ("zzz", "d.txt"), ("sub", "b.bin")):              # what never moved is still there
            self.assertTrue(os.path.isfile(os.path.join(self.app, *rel)), rel)

class ForcedStoreApp(unittest.TestCase):
    """Forced mode skips a broken official uninstaller. A Store app has none: Windows removes its package. Forced used to
    skip that too, so the app stayed installed while its data folder was offered (preselected) as a leftover."""
    def run_forced(self, source):
        from stellarhub.engine import remover

        class Job:
            cancelled = False

            def progress(self, *a, **k):
                pass

            def check(self):
                pass
        app = {"id": "a", "name": "Some App", "source": source, "protected": {}}
        with mock.patch.object(remover, "_get", return_value=app), \
                mock.patch.object(remover.uninstaller, "close_processes", return_value=[]), \
                mock.patch.object(remover.uninstaller, "uninstall", return_value={"ok": True}) as un, \
                mock.patch.object(remover.uninstaller, "still_registered", return_value=False), \
                mock.patch.object(remover.scanner, "scan", return_value={"items": []}), \
                mock.patch.object(remover.settings, "log"), mock.patch.object(remover, "_all", return_value=[]), \
                mock.patch.object(remover.settings, "load", return_value={"default_level": "moderate"}):
            r = remover.uninstall(Job(), "a", {"mode": "forced", "restore_point": False})
        return r, un

    def test_a_store_app_is_removed_by_windows(self):
        r, un = self.run_forced("store")
        un.assert_called_once()
        self.assertEqual(r["uninstall"], {"ok": True})

    def test_a_win32_program_skips_its_uninstaller(self):
        r, un = self.run_forced("win32")
        un.assert_not_called()
        self.assertNotIn("uninstall", r)


if __name__ == "__main__":
    unittest.main()
