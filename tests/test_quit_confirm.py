"""Quitting while something runs: one "still running, quit anyway?" box at a time. Pressing the X (or closing from
the taskbar) again while the box was up queued another box each time, so "Yes" seemed not to work: the next box came
up. Now every request made meanwhile takes the first box's answer, and the app is torn down once."""
import threading
import time
import unittest
from unittest import mock

from stellarhub.api.main_window import MainWindowApi


class _Win(MainWindowApi):
    def __init__(self):
        self._quitting = False


class OneBox(unittest.TestCase):
    def _run(self, answer, n=3):
        from stellarhub import paths
        from stellarhub.engine import jobs
        w = _Win()
        calls = []

        def box(*a):
            calls.append(a)
            time.sleep(0.3)  # the user reads it; meanwhile more close requests arrive
            return answer

        out = []
        with mock.patch.object(jobs, "running", side_effect=[[{"id": "j1", "text": "Foxit PDF Editor"}]] + [[]] * 50), \
                mock.patch.object(jobs, "cancel"), mock.patch.object(paths, "dialogs_allowed", return_value=True), \
                mock.patch("ctypes.windll.user32.MessageBoxW", side_effect=box):
            ts = [threading.Thread(target=lambda: out.append(w._confirm_quit())) for _ in range(n)]
            for t in ts:
                t.start()
                time.sleep(0.02)
            for t in ts:
                t.join(5)
        return calls, out

    def test_yes_once_answers_every_request(self):
        calls, out = self._run(6)  # IDYES
        self.assertEqual(len(calls), 1)
        self.assertEqual(out, [True, True, True])

    def test_no_once_answers_every_request(self):
        calls, out = self._run(7)  # IDNO
        self.assertEqual(len(calls), 1)
        self.assertEqual(out, [False, False, False])

    def test_a_job_slow_to_stop_does_not_bring_the_box_back(self):
        """After Yes the jobs get 1.5 s to stop. A winget install takes longer, and the request that waited behind
        the box (the X pressed again) got the lock before the first one had started quitting: it saw the job still
        running and put the same box up again. The Yes is now remembered under the lock."""
        from stellarhub import paths
        from stellarhub.engine import jobs
        w = _Win()
        calls, out = [], []

        def box(*a):
            calls.append(a)
            time.sleep(0.2)
            return 6  # IDYES
        with mock.patch.object(jobs, "running", return_value=[{"id": "j1", "text": "Visual Studio"}]), \
                mock.patch.object(jobs, "cancel"), mock.patch.object(paths, "dialogs_allowed", return_value=True), \
                mock.patch("ctypes.windll.user32.MessageBoxW", side_effect=box):
            ts = [threading.Thread(target=lambda: out.append(w._confirm_quit())) for _ in range(2)]
            for t in ts:
                t.start()
                time.sleep(0.05)
            for t in ts:
                t.join(10)
        self.assertEqual(len(calls), 1)
        self.assertEqual(out, [True, True])

    def test_quit_tears_down_once(self):
        w = _Win()
        w._sampler = None
        w._panel = None
        w._tray = None
        w._visible = False
        w.widget_close = mock.Mock()
        w._window = mock.Mock()
        with mock.patch.object(w, "_confirm_quit", return_value=True), mock.patch("stellarhub.engine.autopilot.stop") as stop:
            self.assertTrue(w.quit())
            self.assertTrue(w.quit())
        self.assertEqual(stop.call_count, 1)
        self.assertEqual(w.widget_close.call_count, 1)


if __name__ == "__main__":
    unittest.main()
