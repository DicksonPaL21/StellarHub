"""AMD hardware (issues #10 and #38): an AMD card showed no temperature or power and its video memory without a total;
a Ryzen showed no processor temperature. Nothing here touches the system: ADL (atiadlxx.dll), PDH and D3DKMT are
stood in for by plain Python with the values such a PC reports."""
import ctypes
import time
import unittest
from unittest import mock

from stellarhub.engine import adl, sensors, system, telemetry

RX = "AMD Radeon RX 7800 XT"
IGPU = "AMD Radeon(TM) Graphics"


class FakeAdl:
    """atiadlxx.dll as ctypes sees it: every out-parameter arrives as a ctypes pointer."""

    def __init__(self, adapters, pmlog=None, od=None, odn_temp=None, odn_power=None):
        self.adapters = adapters          # [(index, name, bus, vendor, present)]
        self.pmlog = pmlog or {}          # index -> {sensor: value}
        self.od = od or {}                # index -> overdrive version
        self.odn_temp, self.odn_power = odn_temp or {}, odn_power or {}
        self.destroyed = 0

    def ADL2_Main_Control_Create(self, cb, enum_connected, pctx):
        pctx.contents.value = 0x1234
        return 0

    def ADL2_Main_Control_Destroy(self, ctx):
        self.destroyed += 1
        return 0

    def ADL2_Adapter_NumberOfAdapters_Get(self, ctx, pn):
        pn.contents.value = len(self.adapters)
        return 0

    def ADL2_Adapter_AdapterInfo_Get(self, ctx, parr, size):
        for i, (idx, name, bus, vendor, present) in enumerate(self.adapters):
            a = parr[i]
            a.iAdapterIndex, a.iBusNumber, a.iVendorID, a.iPresent = idx, bus, vendor, present
            a.strAdapterName = name.encode()
        return 0

    def ADL2_Overdrive_Caps(self, ctx, idx, psup, pen, pver):
        v = self.od.get(idx, 0)
        psup.contents.value, pen.contents.value, pver.contents.value = int(bool(v)), int(bool(v)), v
        return 0

    def ADL2_New_QueryPMLogData_Get(self, ctx, idx, pdata):
        for k, v in self.pmlog.get(idx, {}).items():
            pdata.contents.sensors[k].supported = 1
            pdata.contents.sensors[k].value = v
        return 0

    def ADL2_OverdriveN_Temperature_Get(self, ctx, idx, kind, pt):
        if idx not in self.odn_temp:
            return -1
        pt.contents.value = self.odn_temp[idx]
        return 0

    def ADL2_Overdrive6_CurrentPower_Get(self, ctx, idx, kind, pp):
        if idx not in self.odn_power:
            return -1
        pp.contents.value = self.odn_power[idx]
        return 0


# an RX 7800 XT (Overdrive 8) with three display outputs listed by ADL, and a Ryzen 7 9700X's Radeon graphics
RDNA3 = {adl.PMLOG["clock"]: 2430, adl.PMLOG["temp"]: 61, adl.PMLOG["hotspot"]: 78, adl.PMLOG["fanRpm"]: 1350,
         adl.PMLOG["fanPct"]: 34, adl.PMLOG["asicPower"]: 212, adl.PMLOG["boardPower"]: 247}
RAPHAEL = {adl.PMLOG["temp"]: 47, adl.PMLOG["cpuTemp"]: 68, adl.PMLOG["cpuPower"]: 61}
ADAPTERS = [(0, RX, 3, 0x1002, 1), (1, RX, 3, 0x1002, 1), (2, RX, 3, 0x1002, 1), (5, IGPU, 18, 0x1002, 1),
            (9, "Some other GPU", 40, 0x10DE, 1)]


def session(**kw):
    lib = FakeAdl(ADAPTERS, pmlog={0: RDNA3, 5: RAPHAEL}, od={0: 8, 5: 8}, **kw)
    return adl.Adl(lib=lib), lib


class AdlReads(unittest.TestCase):
    def test_one_entry_per_physical_amd_gpu(self):
        a, _ = session()
        self.assertTrue(a.open())
        self.assertEqual([(i, n) for i, n, _b in a.adapters], [(0, RX), (5, IGPU)])

    def test_an_rdna_card_gives_temperature_power_clock_and_fan(self):
        a, _ = session()
        r = a.read(RX)
        self.assertEqual((r["temp"], r["hotspot"], r["power"], r["fanPct"], r["clock"]), (61, 78, 247, 34, 2.43))

    def test_board_power_first_then_asic_power(self):
        r = adl.pick({adl.PMLOG["asicPower"]: 150}, 8)
        self.assertEqual(r["power"], 150)
        r = adl.pick({adl.PMLOG["temp"]: 0, adl.PMLOG["hotspot"]: 70}, 8)
        self.assertEqual(r["temp"], 70)  # some cards report no edge sensor: the hotspot stands in

    def test_overdrive_n_cards_use_their_own_calls(self):
        lib = FakeAdl([(0, "Radeon RX 580 Series", 1, 0x1002, 1)], od={0: 7}, odn_temp={0: 66000}, odn_power={0: 120 << 8})
        r = adl.Adl(lib=lib).read("Radeon RX 580 Series")
        self.assertEqual((r["temp"], r["power"]), (66, 120))

    def test_the_apu_reports_the_processor_temperature(self):
        a, _ = session()
        self.assertEqual(a.cpu_temp([IGPU]), 68)
        self.assertIsNone(a.cpu_temp([RX]))  # the dedicated card is not asked for it (and reports none)

    def test_no_amd_driver_is_missing_not_an_error(self):
        a = adl.Adl()
        with mock.patch.object(adl, "_load", side_effect=OSError("atiadlxx.dll not found")):
            self.assertIsNone(a.read(RX))
        self.assertTrue(a.missing)
        self.assertIsNone(a.cpu_temp([IGPU]))

    def test_an_unknown_name_reads_nothing(self):
        a, _ = session()
        self.assertIsNone(a.read("AMD Radeon RX 9070 XT"))

    def test_close_releases_the_context(self):
        a, lib = session()
        a.read(RX)
        a.close()
        self.assertEqual(lib.destroyed, 1)
        self.assertIsNone(a.ctx)


def _sampler(adapters, vram=None, states=None):
    s = telemetry.Sampler.__new__(telemetry.Sampler)
    s._adapters, s._adapters_at = adapters, time.monotonic()
    s._pdh = mock.Mock(array=mock.Mock(return_value=[]))
    s._pstate, s._pstate_at = states or {}, time.monotonic()
    s._nv = mock.Mock(read=mock.Mock(return_value=None))
    s._nv_last, s._dgpu_quiet_since, s.gpu_wanted = {}, None, True
    s._amd = None
    return s


class SamplerWithAmd(unittest.TestCase):
    def test_an_amd_card_gets_its_sensors_and_its_memory_total(self):
        s = _sampler([("0000000000001111", RX), ("0000000000002222", IGPU)])
        s._amd, _lib = session()
        with mock.patch.dict(telemetry.VRAM, {"0000000000001111": 16 * 1024 ** 3 - 200 * 1024 ** 2}, clear=True):
            g = s._gpu(on_battery=False)
        self.assertEqual(g["state"], "active")
        self.assertEqual((g["temp"], g["power"], g["clock"], g["fan"]), (61, 247, 2.43, 34))
        self.assertEqual(g["vramTotal"], 16)

    def test_an_asleep_card_still_has_its_memory_total(self):
        s = _sampler([("0000000000001111", RX)], states={RX: 4})
        s._amd, lib = session()
        with mock.patch.dict(telemetry.VRAM, {"0000000000001111": 8 * 1024 ** 3}, clear=True):
            g = s._gpu(on_battery=False)
        self.assertEqual(g["state"], "asleep")
        self.assertEqual(g["vramTotal"], 8)
        self.assertIsNone(g.get("temp"))  # never woken for its sensors

    def test_an_apu_alone_shows_its_graphics_sensors(self):
        s = _sampler([("0000000000002222", IGPU)])
        s._amd, _lib = session()
        g = s._gpu(on_battery=False)
        self.assertEqual(g["state"], "integrated")
        self.assertEqual(g["temp"], 47)


class CpuPowerFromWindows(unittest.TestCase):
    def test_package_power_from_the_energy_meter(self):
        s = telemetry.Sampler.__new__(telemetry.Sampler)
        s._pdh = mock.Mock(array=mock.Mock(return_value=[("RAPL_Package0_PKG", 45123.0), ("RAPL_Package0_PP0", 38000.0),
                                                           ("RAPL_Package0_DRAM", 0.0), ("_Total", 0.0)]))
        self.assertEqual(s._cpu_power(), 45.1)
        s._pdh = mock.Mock(array=mock.Mock(return_value=[]))
        self.assertIsNone(s._cpu_power())


class CpuTemperatureFromTheApu(unittest.TestCase):
    def setUp(self):
        sensors._last.update(at=-1e9, val=(None, None))
        sensors._amd.update(adl=None, names=None, at=-1e9)
        self.addCleanup(sensors._amd.update, adl=None, names=None, at=-1e9)
        self.addCleanup(sensors._last.update, at=-1e9, val=(None, None))

    def test_a_ryzen_with_its_graphics_driver_gets_a_temperature(self):
        a, _ = session()
        sensors._amd["adl"] = a
        with mock.patch.object(sensors, "HWINFO_NAME", "Local\\StellarHubNoSuchBlock"), \
                mock.patch.object(sensors, "CORETEMP_NAMES", ("Local\\StellarHubNoSuchBlock2",)), \
                mock.patch.object(sensors, "wmi_monitor", return_value=None), \
                mock.patch.object(telemetry, "_adapters", return_value=[("k1", RX), ("k2", IGPU)]), \
                mock.patch.object(telemetry, "_display_power_states", return_value={RX: 1, IGPU: 1}):
            self.assertEqual(sensors.cpu_temp(max_age=0), (68, "AMD Software"))

    def test_adl_is_not_opened_while_the_dedicated_radeon_sleeps(self):
        a, lib = session()
        sensors._amd["adl"] = a
        for states, want in (({RX: 4, IGPU: 1}, (None, None)), ({RX: 1, IGPU: 1}, (68, "AMD Software"))):
            with mock.patch.object(sensors, "HWINFO_NAME", "Local\\StellarHubNoSuchBlock"), \
                    mock.patch.object(sensors, "CORETEMP_NAMES", ("Local\\StellarHubNoSuchBlock2",)), \
                    mock.patch.object(sensors, "wmi_monitor", return_value=None), \
                    mock.patch.object(telemetry, "_adapters", return_value=[("k1", RX), ("k2", IGPU)]), \
                    mock.patch.object(telemetry, "_display_power_states", return_value=states):
                self.assertEqual(sensors.cpu_temp(max_age=0), want)
            if want[0] is None:
                self.assertIsNone(a.ctx)  # never created: listing the adapters could wake the card

    def test_without_amd_graphics_nothing_is_loaded(self):
        with mock.patch.object(sensors, "HWINFO_NAME", "Local\\StellarHubNoSuchBlock"), \
                mock.patch.object(sensors, "CORETEMP_NAMES", ("Local\\StellarHubNoSuchBlock2",)), \
                mock.patch.object(sensors, "wmi_monitor", return_value=None), \
                mock.patch.object(telemetry, "_adapters", return_value=[("k1", "NVIDIA GeForce RTX 5070 Laptop GPU"), ("k2", "Intel(R) UHD Graphics")]), \
                mock.patch.object(adl, "_load", side_effect=AssertionError("ADL must not be loaded")):
            self.assertEqual(sensors.cpu_temp(max_age=0), (None, None))


class HomeVideoMemory(unittest.TestCase):
    def test_the_pc_sheet_has_an_amd_cards_memory(self):
        with mock.patch.object(telemetry, "nvml_once", side_effect=AssertionError("not an NVIDIA card")), \
                mock.patch.object(telemetry, "_adapters", return_value=[("0000000000001111", RX)]), \
                mock.patch.dict(telemetry.VRAM, {"0000000000001111": 16 * 1024 ** 3}, clear=True):
            self.assertEqual(system._gpu_vram(RX), 16)

    def test_nvidia_still_asks_nvml_first(self):
        with mock.patch.object(telemetry, "nvml_once", return_value={"vramTotal": 8}), \
                mock.patch.object(telemetry, "nvidia_asleep", return_value=False):
            self.assertEqual(system._gpu_vram("NVIDIA GeForce RTX 5070 Laptop GPU"), 8)

    def test_a_sleeping_nvidia_card_is_not_woken_for_the_pc_sheet(self):
        with mock.patch.object(telemetry, "nvml_once", side_effect=AssertionError("NVML would wake the card")), \
                mock.patch.object(telemetry, "nvidia_asleep", return_value=True), \
                mock.patch.object(telemetry, "adapter_vram", return_value=8):
            self.assertEqual(system._gpu_vram("NVIDIA GeForce RTX 5070 Laptop GPU"), 8)


if __name__ == "__main__":
    unittest.main()
