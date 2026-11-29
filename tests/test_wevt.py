"""The event log read in process (engine/wevt.py, Windows only): counting the System log answers an int quickly, a
bad XPath raises instead of reading as zero, and the helpers that read an event's XML."""
import sys
import time
import unittest

from stellarhub.engine import wevt


@unittest.skipUnless(sys.platform == "win32", "Windows event log")
class EventLog(unittest.TestCase):
    def test_counting_the_system_log_is_an_int_and_quick(self):
        t0 = time.perf_counter()
        n = wevt.count("System", f"*[System[(Level=1 or Level=2) and {wevt.since_ms(7 * 86400e3)}]]")
        self.assertIsInstance(n, int)
        self.assertGreaterEqual(n, 0)
        self.assertLess(time.perf_counter() - t0, 5)
        self.assertLessEqual(wevt.count("System", "*", cap=3), 3)      # stops at the cap

    def test_a_bad_xpath_or_channel_raises(self):
        with self.assertRaises(OSError):
            wevt.count("System", "*[System[EventID=")
        with self.assertRaises(OSError):
            wevt.count("No-Such-Channel/Operational", "*")

    def test_newest_event_and_its_time(self):
        xml = wevt.first_xml("System", "*")
        self.assertIn("<Event", xml or "<Event")
        ts = wevt.times("System", "*", cap=2)
        self.assertLessEqual(len(ts), 2)
        self.assertTrue(all(isinstance(t, int) and t > 1e9 for t in ts))


class Helpers(unittest.TestCase):
    def test_data_and_time_condition(self):
        xml = "<Event><EventData><Data Name='BootTime'>31000</Data><Data Name=\"MainPathBootTime\">23400</Data></EventData></Event>"
        self.assertEqual(wevt.data(xml, "MainPathBootTime"), "23400")
        self.assertIsNone(wevt.data(xml, "Missing"))
        self.assertIsNone(wevt.data(None, "x"))
        self.assertEqual(wevt.since_ms(86400e3), "TimeCreated[timediff(@SystemTime) <= 86400000]")


if __name__ == "__main__":
    unittest.main()
