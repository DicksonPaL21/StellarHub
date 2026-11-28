"""Driver Updater offers (issue #8): Windows Update also offers drivers for devices that were unplugged long ago
("ghost" devices still in the PnP tree) and optional drivers that Windows itself never installs on its own. After a
search only what Windows would install by itself, for a connected device, is ticked; the rest is labelled.

The data below is shaped like the report: an HP EliteDesk 700 G1 with an RTX 5060 Ti that once had a GT 730, a phone
in Qualcomm download mode plugged in once, and Intel RST in use where Windows Update offers the plain AHCI driver."""
import json
import os
import tempfile
import unittest
from unittest import mock

from stellarhub.engine import drivers as D
from stellarhub.engine.jobs import Job


class QuietJob(Job):
    def __init__(self):
        super().__init__("test")

    def _send(self, kind):
        pass


# Get-PnpDevice rows as the search script sends them: p = Present, hw = HardwareID, cid = CompatibleID
DEVICES = [
    {"p": True, "n": "NVIDIA GeForce RTX 5060 Ti", "c": "Display",
     "hw": ["PCI\\VEN_10DE&DEV_2D04&SUBSYS_205E1043&REV_A1", "PCI\\VEN_10DE&DEV_2D04&SUBSYS_205E1043", "PCI\\VEN_10DE&DEV_2D04&CC_030000"],
     "cid": ["PCI\\VEN_10DE&DEV_2D04&REV_A1", "PCI\\VEN_10DE&DEV_2D04", "PCI\\VEN_10DE&CC_030000"]},
    {"p": False, "n": "NVIDIA GeForce GT 730", "c": "Display",
     "hw": ["PCI\\VEN_10DE&DEV_1287&SUBSYS_118B10DE&REV_A1", "PCI\\VEN_10DE&DEV_1287&SUBSYS_118B10DE"],
     "cid": ["PCI\\VEN_10DE&DEV_1287&REV_A1", "PCI\\VEN_10DE&DEV_1287", "PCI\\VEN_10DE&CC_030000"]},
    {"p": False, "n": "QUSB_BULK_CID:0402_SN:1A2B3C4D", "c": "USB", "hw": ["USB\\VID_05C6&PID_9008&REV_0000", "USB\\VID_05C6&PID_9008"],
     "cid": ["USB\\Class_FF&SubClass_FF&Prot_FF", "USB\\Class_FF"]},
    {"p": True, "n": "Intel(R) Wi-Fi 6E AX210 160MHz", "c": "Net", "hw": ["PCI\\VEN_8086&DEV_2725&SUBSYS_00248086&REV_1A"],
     "cid": ["PCI\\VEN_8086&DEV_2725&REV_1A", "PCI\\VEN_8086&DEV_2725"]},
    {"p": True, "n": "Intel(R) Chipset SATA/PCIe RST Premium Controller", "c": "SCSIAdapter",
     "hw": ["PCI\\VEN_8086&DEV_8C02&SUBSYS_18E7103C&REV_04", "PCI\\VEN_8086&DEV_8C02&CC_010601"],
     "cid": ["PCI\\VEN_8086&DEV_8C02&REV_04", "PCI\\VEN_8086&DEV_8C02", "PCI\\VEN_8086&CC_010601"]},
    {"p": True, "n": "Intel(R) Xeon(R) E3 - 1200 v3/4th Gen Core Processor DRAM Controller - 0C00", "c": "System",
     "hw": ["PCI\\VEN_8086&DEV_0C00&SUBSYS_18E7103C&REV_06"], "cid": ["PCI\\VEN_8086&DEV_0C00&REV_06", "PCI\\VEN_8086&DEV_0C00"]},
]

# installed drivers (list_drivers rows: connected devices only, as Win32_PnPSignedDriver returns them)
INSTALLED = [
    {"name": "NVIDIA GeForce RTX 5060 Ti", "cls": "DISPLAY", "provider": "NVIDIA", "version": "32.0.15.9144", "date": "2026-09-30",
     "hw": "PCI\\VEN_10DE&DEV_2D04&SUBSYS_205E1043&REV_A1", "instance": "PCI\\VEN_10DE&DEV_2D04\\4&1", "inf": "oem12.inf"},
    {"name": "Intel(R) Wi-Fi 6E AX210 160MHz", "cls": "NET", "provider": "Intel", "version": "22.200.0.6", "date": "2023-02-14",
     "hw": "PCI\\VEN_8086&DEV_2725&SUBSYS_00248086&REV_1A", "instance": "PCI\\VEN_8086&DEV_2725\\4&2", "inf": "oem3.inf"},
    {"name": "Intel(R) Chipset SATA/PCIe RST Premium Controller", "cls": "SCSIADAPTER", "provider": "Intel Corporation",
     "version": "17.11.3.1010", "date": "2023-05-04", "hw": "PCI\\VEN_8086&DEV_8C02&SUBSYS_18E7103C&REV_04",
     "instance": "PCI\\VEN_8086&DEV_8C02\\3&1", "inf": "oem7.inf"},
    {"name": "Intel(R) Xeon(R) E3 - 1200 v3/4th Gen Core Processor DRAM Controller - 0C00", "cls": "SYSTEM", "provider": "Microsoft",
     "version": "10.0.19041.1", "date": "2006-06-21", "hw": "PCI\\VEN_8086&DEV_0C00&SUBSYS_18E7103C&REV_06",
     "instance": "PCI\\VEN_8086&DEV_0C00\\3&2", "inf": "machine.inf"},
]


def offer(uid, title, hw, cls, date, browse=True, auto=False, model=""):
    return {"id": uid, "title": title, "cls": cls, "maker": "", "provider": title.split(" - ")[0], "model": model, "hw": hw,
            "date": date, "mb": 1.0, "reboot": False, "eula": True, "browse": browse, "auto": auto}


OFFERS = [
    offer("00000000-0000-0000-0000-000000000001", "NVIDIA - Display - 23.21.13.9135", "PCI\\VEN_10DE&DEV_1287", "Display", "2018-03-23",
          model="NVIDIA GeForce GT 730"),
    offer("00000000-0000-0000-0000-000000000002", "Qualcomm Incorporated - Ports - 2.1.2.2", "USB\\VID_05C6&PID_9008", "Ports", "2016-03-29",
          model="Qualcomm HS-USB QDLoader 9008"),
    offer("00000000-0000-0000-0000-000000000003", "Intel - HDC - 10.1.1.42", "PCI\\VEN_8086&DEV_8C02", "HDC", "2015-11-05",
          model="Intel(R) 8 Series/C220 Chipset Family SATA AHCI Controller"),
    offer("00000000-0000-0000-0000-000000000004", "Intel - System - 10.1.1.38", "PCI\\VEN_8086&DEV_0C00", "System", "2016-10-03",
          model="Intel(R) Xeon(R) E3 - 1200 v3/4th Gen Core Processor DRAM Controller - 0C00"),
    offer("00000000-0000-0000-0000-000000000005", "Intel - Net - 23.60.1.2", "PCI\\VEN_8086&DEV_2725&SUBSYS_00248086", "Net", "2026-06-10",
          browse=False, auto=True, model="Intel(R) Wi-Fi 6E AX210 160MHz"),
    offer("00000000-0000-0000-0000-000000000006", "Intel - Display - 31.0.101.2111", "PCI\\VEN_8086&DEV_0412", "Display", "2022-09-01",
          browse=False, model="Intel(R) HD Graphics 4600"),
]


def classify_all(devices=DEVICES):
    out = {}
    for u in OFFERS:
        cur = D._match(u, INSTALLED)
        cur = {k: cur[k] for k in ("name", "version", "date", "cls", "provider", "instance")} if cur else None
        out[u["title"].split(" - ")[0] + " " + u["cls"]] = D._classify(u, cur, devices)
    return out


class OfferClassification(unittest.TestCase):
    def test_ghost_devices_are_recognised_and_never_ticked(self):
        k = classify_all()
        gt730, qdl = k["NVIDIA Display"], k["Qualcomm Incorporated Ports"]
        self.assertIs(gt730["present"], False)
        self.assertEqual(gt730["device"], "NVIDIA GeForce GT 730")
        self.assertFalse(gt730["preselect"])
        self.assertIs(qdl["present"], False)
        self.assertFalse(qdl["preselect"])

    def test_a_ghost_offer_is_not_compared_with_the_driver_of_another_device(self):
        # the GT 730 package must not read "older than" or "replaces" the RTX 5060 Ti's driver
        gt730 = classify_all()["NVIDIA Display"]
        self.assertFalse(gt730["older"])
        self.assertFalse(gt730["classChange"])

    def test_storage_controller_swap_is_flagged(self):
        ahci = classify_all()["Intel HDC"]
        self.assertIs(ahci["present"], True)
        self.assertTrue(ahci["classChange"])  # RST (SCSIAdapter) -> plain AHCI (HDC)
        self.assertFalse(ahci["preselect"])

    def test_only_what_windows_would_install_by_itself_is_ticked(self):
        k = classify_all()
        self.assertTrue(k["Intel Net"]["preselect"])           # recommended, connected, newer, same class
        self.assertFalse(k["Intel Net"]["optional"])
        self.assertTrue(k["Intel System"]["optional"])          # an optional chipset INF replacing the inbox one
        self.assertFalse(k["Intel System"]["preselect"])
        self.assertEqual(sum(v["preselect"] for v in k.values()), 1)

    def test_no_matching_device_at_all_is_not_ticked(self):
        k = classify_all()["Intel Display"]
        self.assertIsNone(k["present"])
        self.assertFalse(k["preselect"])

    def test_older_than_installed_is_flagged(self):
        u = offer("00000000-0000-0000-0000-000000000007", "Intel - Net - 22.0.0.1", "PCI\\VEN_8086&DEV_2725", "Net", "2021-01-01", browse=False)
        cur = {"name": "Intel(R) Wi-Fi 6E AX210 160MHz", "version": "22.200.0.6", "date": "2023-02-14", "cls": "NET"}
        k = D._classify(u, cur, DEVICES)
        self.assertTrue(k["older"])
        self.assertFalse(k["preselect"])

    def test_without_the_device_list_only_a_matched_installed_driver_counts_as_connected(self):
        k = classify_all(devices=None)
        self.assertTrue(k["Intel Net"]["present"])
        self.assertTrue(k["Intel Net"]["preselect"])
        self.assertIsNone(k["NVIDIA Display"]["present"])
        self.assertFalse(k["NVIDIA Display"]["preselect"])

    def test_a_search_saved_before_this_change_is_treated_as_optional(self):
        u = dict(OFFERS[4])
        del u["browse"]
        k = D._classify(u, None, DEVICES)
        self.assertTrue(k["optional"])
        self.assertFalse(k["preselect"])

    def test_matching_ignores_case_and_odd_values(self):
        devs = [{"p": True, "n": "X", "hw": [None, "pci\\ven_1234&dev_5678"], "cid": None}]
        self.assertEqual(len(D._devices_for("PCI\\VEN_1234&DEV_5678", devs)), 1)
        self.assertEqual(D._devices_for("", devs), [])
        self.assertEqual(D._devices_for("PCI\\VEN_1234", devs), [])  # exact ids only, like Windows Update


class SearchEndToEnd(unittest.TestCase):
    def test_search_labels_every_offer_and_saves_it(self):
        out = json.dumps({"u": OFFERS, "d": DEVICES})
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(D, "LAST", os.path.join(tmp, "last.json")), \
                mock.patch.object(D, "_ps_job", return_value=(out, "")), \
                mock.patch.object(D, "list_drivers", return_value=[dict(d, id=f"d{i}") for i, d in enumerate(INSTALLED)]):
            r = D.search(QuietJob())
            saved = D.last_search()
        self.assertEqual(len(r["updates"]), len(OFFERS))
        by = {u["model"]: u for u in r["updates"]}
        gt = by["NVIDIA GeForce GT 730"]
        self.assertIs(gt["present"], False)
        self.assertIsNone(gt["current"])  # not "from the RTX driver to a 2018 one"
        self.assertEqual([u["model"] for u in r["updates"] if u["preselect"]], ["Intel(R) Wi-Fi 6E AX210 160MHz"])
        self.assertEqual(saved["updates"], r["updates"])

    def test_the_older_output_shape_still_parses(self):
        ups, devs = D._parse_search(json.dumps(OFFERS[:2]))
        self.assertEqual(len(ups), 2)
        self.assertIsNone(devs)
        ups, devs = D._parse_search(json.dumps({"u": OFFERS[0], "d": DEVICES[0]}))  # PowerShell unwraps one-item arrays
        self.assertEqual(len(ups), 1)
        self.assertEqual(len(devs), 1)
        self.assertEqual(D._parse_search(""), ([], None))


class InterfaceTicksOnlyPreselected(unittest.TestCase):
    """The module must not tick every offer after a search (st.sel = new Set(st.updates.map(...)))."""
    def test_no_select_all_by_default(self):
        with open(os.path.join(os.path.dirname(__file__), "..", "stellarhub", "ui", "js", "modules", "drivers.js"), encoding="utf-8") as fh:
            js = fh.read()
        self.assertNotIn("st.sel = new Set(st.updates.map(u => u.id))", js)
        self.assertNotIn("st.sel = new Set(r.updates.map(u => u.id))", js)
        self.assertEqual(js.count("st.sel = preselected("), 3)  # after a search, a cancelled search and the saved last search

    def test_a_failed_install_keeps_its_reason_on_the_row(self):
        """The install's step list goes away when it ends (the list of offers comes back) while the summary says "See
        the reason on each row": the reason is kept on the offer (u.err) and its row shows it, with a Failed chip.
        Checked end to end in a browser with a fake engine; here the pieces that carry it."""
        with open(os.path.join(os.path.dirname(__file__), "..", "stellarhub", "ui", "js", "modules", "drivers.js"), encoding="utf-8") as fh:
            js = fh.read()
        self.assertIn("const flag = u.err ? ['chip bad', t('Failed'), u.err] :", js)
        self.assertIn("<span>${u.err ? esc(u.err) : vtxt}</span>", js)
        self.assertIn("const u = todo.find(x => x.id === id); if (u) u.err = why;", js)
        self.assertIn("if (phase === 'none') gone(d);", js)  # Windows Update no longer offers them
        self.assertIn("todo.forEach(u => { delete u.err; });", js)  # a new try starts clean


if __name__ == "__main__":
    unittest.main()
