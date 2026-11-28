"""Round 9 (B): engine fixes for drivers, sensors, disks and updates. Nothing here touches the PC: every Windows call
is a stand-in."""
import unittest
from unittest import mock

from stellarhub.engine import drivers


class DriverInventoryTests(unittest.TestCase):
    def test_inf_text_is_the_inf_s_own_words(self):
        self.assertEqual(drivers._inf_text("@oem75.inf,%nvhda.devicedesc%;NVIDIA High Definition Audio"),
                         "NVIDIA High Definition Audio")
        self.assertEqual(drivers._inf_text("@usbhub3.inf,%x%;USB Root Hub (USB 3.0)"), "USB Root Hub (USB 3.0)")
        self.assertEqual(drivers._inf_text("Plain name; with a semicolon"), "Plain name; with a semicolon")
        self.assertIsNone(drivers._inf_text("@oem1.inf,%only.a.key%"))  # no text of its own: SetupAPI's is used
        self.assertIsNone(drivers._inf_text(None))
        self.assertIsNone(drivers._inf_text(5))

    def test_driver_dates_keep_the_inf_s_day_and_month(self):
        # 8 November 2026 at midnight UTC, as Windows stores DriverDate ("11-8-2026" in the registry); WMI's
        # Win32_PnPSignedDriver turned it into 11 August on a day-first Windows
        ft = (int((__import__("datetime").datetime(2026, 11, 8) - __import__("datetime").datetime(1601, 1, 1)).total_seconds())
              * 10_000_000)
        self.assertEqual(drivers._filetime_date(ft.to_bytes(8, "little")), "2026-11-08")
        self.assertEqual(drivers._filetime_date(bytes(8)), "")
        self.assertEqual(drivers._filetime_date(b"\xff" * 8), "")  # out of range: no date rather than a crash

    def test_hardware_id_prefixes_stop_at_a_separator(self):
        self.assertTrue(drivers._id_prefix("pci\\ven_10de&dev_2d04", "pci\\ven_10de&dev_2d04&subsys_205e1043&rev_a1"))
        self.assertTrue(drivers._id_prefix("acpi\\int3400", "acpi\\int3400"))
        self.assertFalse(drivers._id_prefix("acpi\\int340", "acpi\\int3400"))
        self.assertFalse(drivers._id_prefix("usb\\vid_046d&pid_c5", "usb\\vid_046d&pid_c52b"))
        u = {"hw": "ACPI\\INT340", "model": ""}
        self.assertIsNone(drivers._match(u, [{"hw": "ACPI\\INT3400", "name": "x"}]))
        u = {"hw": "PCI\\VEN_10DE&DEV_2D04", "model": ""}
        self.assertEqual(drivers._match(u, [{"hw": "PCI\\VEN_10DE&DEV_2D04&SUBSYS_1", "name": "x"}])["name"], "x")

    def test_inventory_order_of_sources(self):
        rows = [{"n": "A", "v": "1", "id": "1"}]
        with mock.patch.object(drivers, "_inventory_setupapi", return_value=rows), \
                mock.patch.object(drivers, "_inventory_wmi", side_effect=AssertionError("WMI asked")):
            self.assertEqual(drivers._inventory(), rows)
        # SetupAPI with nothing to say (or failing): WMI as before
        for bad in (mock.Mock(return_value=[]), mock.Mock(side_effect=OSError("no SetupAPI"))):
            with mock.patch.object(drivers, "_inventory_setupapi", bad), \
                    mock.patch.object(drivers, "_inventory_wmi", return_value=rows):
                self.assertEqual(drivers._inventory(), rows)

    def test_inventory_rows_from_devices(self):
        class Dev:
            def __init__(self, iid, problem, **p):
                self.iid, self.problem, self.p = iid, problem, p

            def prop(self, k):
                return self.p.get(k)
        devs = [Dev("PCI\\VEN_1\\1", 0, ver="1.2", cls="Display", provider="NVIDIA", date="2026-11-08", inf="oem3.inf",
                    hwids="PCI\\VEN_1&DEV_2", desc="Localized name", mfg="NVIDIA"),
                Dev("ROOT\\NODRIVER\\0", 28, desc="No driver"),                       # no driver: not a row
                Dev("USB\\X\\2", 22, ver="10.0", cls="USB", provider="Microsoft", date="2006-06-21", inf="usb.inf",
                    hwids="USB\\X", desc="Disabled thing")]
        texts = {"PCI\\VEN_1\\1": ("English name", None), "USB\\X\\2": (None, "(Standard USB)")}
        with mock.patch.object(drivers, "present_devices", lambda: iter(devs)), \
                mock.patch.object(drivers, "_enum_text", lambda iid: texts.get(iid, (None, None))):
            rows = drivers._inventory_setupapi()
        self.assertEqual(rows, [
            {"n": "English name", "c": "DISPLAY", "p": "NVIDIA", "v": "1.2", "d": "2026-11-08", "inf": "oem3.inf",
             "hw": "PCI\\VEN_1&DEV_2", "id": "PCI\\VEN_1\\1", "m": "NVIDIA", "e": 0},
            {"n": "Disabled thing", "c": "USB", "p": "Microsoft", "v": "10.0", "d": "2006-06-21", "inf": "usb.inf",
             "hw": "USB\\X", "id": "USB\\X\\2", "m": "(Standard USB)", "e": 22}])
        with mock.patch.object(drivers, "present_devices", lambda: iter(devs)):
            self.assertEqual([(p["Name"], p["ConfigManagerErrorCode"]) for p in drivers.device_problems()],
                             [("No driver", 28), ("Disabled thing", 22)])


class AdlTests(unittest.TestCase):
    def test_overdrive_temperatures_in_millidegrees_or_degrees(self):
        from stellarhub.engine import adl
        self.assertEqual([adl._milli_c(v) for v in (66000, 66, 54000000, 54000, -1, 0, None)], [66, 66, None, 54, None, None, None])

    def test_an_apu_without_an_edge_sensor_reports_its_graphics_core(self):
        from stellarhub.engine import adl
        self.assertEqual(adl.pick({adl.PMLOG["gfxTemp"]: 52, adl.PMLOG["cpuTemp"]: 70}, 8)["temp"], 52)
        self.assertEqual(adl.pick({adl.PMLOG["temp"]: 61, adl.PMLOG["gfxTemp"]: 52}, 8)["temp"], 61)

    def test_a_failure_after_the_context_is_made_does_not_leave_it_open(self):
        from tests.test_amd_sensors import FakeAdl
        from stellarhub.engine import adl
        lib = FakeAdl([(0, "AMD Radeon RX 7800 XT", 3, 0x1002, 1)])
        lib.ADL2_Adapter_NumberOfAdapters_Get = mock.Mock(side_effect=OSError("access violation"))
        a = adl.Adl(lib=lib)
        self.assertFalse(a.open())
        self.assertTrue(a.missing)
        self.assertIsNone(a.ctx)
        self.assertEqual(lib.destroyed, 1)

    def test_the_library_is_loaded_from_system32_only(self):
        from stellarhub.engine import adl
        with mock.patch.object(adl.ctypes, "CDLL", side_effect=OSError("missing")) as cdll:
            with self.assertRaises(OSError):
                adl._load()
        paths = [c.args[0].lower() for c in cdll.call_args_list]
        self.assertTrue(paths and all(p.endswith(("\\system32\\atiadlxx.dll", "\\system32\\atiadlxy.dll")) for p in paths), paths)


if __name__ == "__main__":
    unittest.main()
