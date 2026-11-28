"""AMD graphics sensors through ADL, the AMD Display Library (atiadlxx.dll) that the AMD Software / Radeon driver
installs in System32. It is AMD's own user-mode interface (what Radeon Software's overlay and LibreHardwareMonitor's
Radeon support use): no kernel driver of StellarHub's, nothing installed, read-only.

What it gives, depending on the card's Overdrive generation (ADL2_Overdrive_Caps):
- 8 (Vega 20, RDNA 1-4 and recent APUs): ADL2_New_QueryPMLogData_Get, one call with every sensor: edge and hotspot
  temperature, power draw, fan speed, clock, activity, and on APUs the processor's own temperature
  (PMLOG_TEMPERATURE_CPU), which Windows does not expose anywhere else without a kernel driver.
- 7 (OverdriveN: Polaris, Vega): temperature (millidegrees) and power (ADL2_Overdrive6_CurrentPower_Get, 1/256 W).
- 5 / 6 (older cards): temperature only.
Sensor numbers are the ADL SDK's ADL_PMLOG_SENSORS (include/adl_defines.h, GPUOpen display-library).

Calling conventions (adl_sdk.h): the library's functions are cdecl (CDLL; on 64-bit Windows there is only one), the
memory allocation callback is __stdcall (WINFUNCTYPE) and must stay referenced for as long as the context lives.
Every call goes through ctypes pointers (not byref) so tests can stand in for the library with plain Python."""
import ctypes
import threading

ADL_OK = 0
ADL_MAX_PATH = 256
PMLOG = {"clock": 1, "temp": 8, "memTemp": 9, "fanRpm": 14, "fanPct": 15, "activity": 19, "asicPower": 23,
         "hotspot": 27, "gfxTemp": 28, "cpuTemp": 32, "cpuPower": 33, "boardPower": 73}


class AdapterInfo(ctypes.Structure):
    _fields_ = [("iSize", ctypes.c_int), ("iAdapterIndex", ctypes.c_int), ("strUDID", ctypes.c_char * ADL_MAX_PATH),
                ("iBusNumber", ctypes.c_int), ("iDeviceNumber", ctypes.c_int), ("iFunctionNumber", ctypes.c_int),
                ("iVendorID", ctypes.c_int), ("strAdapterName", ctypes.c_char * ADL_MAX_PATH),
                ("strDisplayName", ctypes.c_char * ADL_MAX_PATH), ("iPresent", ctypes.c_int), ("iExist", ctypes.c_int),
                ("strDriverPath", ctypes.c_char * ADL_MAX_PATH), ("strDriverPathExt", ctypes.c_char * ADL_MAX_PATH),
                ("strPNPString", ctypes.c_char * ADL_MAX_PATH), ("iOSDisplayIndex", ctypes.c_int)]


class SingleSensor(ctypes.Structure):
    _fields_ = [("supported", ctypes.c_int), ("value", ctypes.c_int)]


class PMLogData(ctypes.Structure):
    _fields_ = [("size", ctypes.c_int), ("sensors", SingleSensor * 256)]


class Temperature(ctypes.Structure):
    _fields_ = [("iSize", ctypes.c_int), ("iTemperature", ctypes.c_int)]


_MALLOC = ctypes.WINFUNCTYPE(ctypes.c_void_p, ctypes.c_int)


def _load():
    # from System32 only (the driver installs it there), never a copy next to the program or in the current folder
    import os
    system = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")
    try:
        return ctypes.CDLL(os.path.join(system, "atiadlxx.dll"))
    except OSError:
        return ctypes.CDLL(os.path.join(system, "atiadlxy.dll"))  # the 32-bit name, on a 32-bit Python (SysWOW64)


def _plausible(v, lo=1, hi=125):
    return v is not None and lo <= v <= hi


def _milli_c(v):
    """A temperature from the OverdriveN / Overdrive6 / Overdrive5 calls: millidegrees, though some drivers answer
    in whole degrees. None when implausible (a card without that sensor can answer 54000 or -1)."""
    if v is None:
        return None
    c = v / 1000 if abs(v) >= 1000 else v
    return round(c) if _plausible(c) else None


def pick(sensors, version):
    """{temp, hotspot, power, fan, fanPct, clock, cpuTemp, cpuPower} from PMLog sensors ({number: value} of the supported
    ones), with what each card generation reports in which unit. Missing or implausible values are None."""
    s = sensors.get
    temp = s(PMLOG["temp"])
    if not _plausible(temp):
        temp = s(PMLOG["gfxTemp"])  # APUs without an edge sensor report the graphics core's own temperature
    hot = s(PMLOG["hotspot"])
    power = s(PMLOG["boardPower"]) or s(PMLOG["asicPower"])  # RDNA 3/4 report the board; older ones the ASIC
    clock = s(PMLOG["clock"])
    cpu = s(PMLOG["cpuTemp"])
    return {"temp": temp if _plausible(temp) else (hot if _plausible(hot) else None),
            "hotspot": hot if _plausible(hot) else None,
            "power": power if _plausible(power, 1, 1500) else None,
            "fan": s(PMLOG["fanRpm"]) if _plausible(s(PMLOG["fanRpm"]), 1, 10000) else None,
            "fanPct": s(PMLOG["fanPct"]) if _plausible(s(PMLOG["fanPct"]), 0, 100) else None,
            "clock": round(clock / 1000, 2) if _plausible(clock, 1, 10000) else None,
            "cpuTemp": cpu if _plausible(cpu, 15, 125) else None,
            "cpuPower": s(PMLOG["cpuPower"]) if _plausible(s(PMLOG["cpuPower"]), 1, 500) else None,
            "od": version}


class Adl:
    """One ADL session (ADL2 context), opened on the first read and kept; close() releases it."""

    def __init__(self, lib=None):
        self.lib = lib
        self.ctx = None
        self.missing = False
        self.adapters = None   # [(index, name, bus)] one per physical AMD GPU
        self._versions = {}
        self._lock = threading.RLock()
        self._keep = None      # the allocation callback must outlive the context

    def _ok(self, rc):
        return rc == ADL_OK

    def open(self):
        with self._lock:
            if self.ctx is not None:
                return True
            if self.missing:
                return False
            try:
                if self.lib is None:
                    self.lib = _load()
                self._keep = _MALLOC(_malloc)
                ctx = ctypes.c_void_p()
                if not self._ok(self.lib.ADL2_Main_Control_Create(self._keep, 1, ctypes.pointer(ctx))) or not ctx.value:
                    self.missing = True
                    return False
                self.ctx = ctx
                self.adapters = self._list()
                return True
            except (OSError, AttributeError, ValueError):
                self.close()          # a context made before the failure is not left open
                self.missing = True   # no AMD driver on this PC (or one too old for the ADL2 calls)
                return False

    def close(self):
        with self._lock:
            if self.ctx is not None and self.lib is not None:
                try:
                    self.lib.ADL2_Main_Control_Destroy(self.ctx)
                except (OSError, AttributeError):
                    pass
            self.ctx = None

    def _list(self):
        n = ctypes.c_int(0)
        if not self._ok(self.lib.ADL2_Adapter_NumberOfAdapters_Get(self.ctx, ctypes.pointer(n))) or n.value <= 0:
            return []
        arr = (AdapterInfo * n.value)()
        for a in arr:
            a.iSize = ctypes.sizeof(AdapterInfo)
        if not self._ok(self.lib.ADL2_Adapter_AdapterInfo_Get(self.ctx, ctypes.cast(arr, ctypes.POINTER(AdapterInfo)), ctypes.sizeof(arr))):
            return []
        out, seen = [], set()
        for a in arr:
            # ADL lists one entry per display output of each GPU: one per bus, the AMD ones (vendor 0x1002), present
            if a.iVendorID != 0x1002 or not a.iPresent or a.iBusNumber in seen:
                continue
            seen.add(a.iBusNumber)
            out.append((a.iAdapterIndex, a.strAdapterName.decode("utf-8", "replace").strip(), a.iBusNumber))
        return out

    def _version(self, idx):
        if idx not in self._versions:
            sup, en, ver = ctypes.c_int(0), ctypes.c_int(0), ctypes.c_int(0)
            try:
                ok = self._ok(self.lib.ADL2_Overdrive_Caps(self.ctx, idx, ctypes.pointer(sup), ctypes.pointer(en), ctypes.pointer(ver)))
            except AttributeError:
                ok = False
            self._versions[idx] = ver.value if ok and sup.value else 0
        return self._versions[idx]

    def _read_index(self, idx):
        ver = self._version(idx)
        if ver >= 8:
            data = PMLogData()
            if self._ok(self.lib.ADL2_New_QueryPMLogData_Get(self.ctx, idx, ctypes.pointer(data))):
                return pick({i: data.sensors[i].value for i in range(256) if data.sensors[i].supported}, ver)
            return None
        out = pick({}, ver)
        t = ctypes.c_int(0)
        if ver == 7:
            if self._ok(self.lib.ADL2_OverdriveN_Temperature_Get(self.ctx, idx, 1, ctypes.pointer(t))):  # 1 = edge
                out["temp"] = _milli_c(t.value)
            p = ctypes.c_int(0)
            try:
                if self._ok(self.lib.ADL2_Overdrive6_CurrentPower_Get(self.ctx, idx, 0, ctypes.pointer(p))):
                    w = p.value >> 8
                    out["power"] = w if _plausible(w, 1, 1500) else None
            except AttributeError:
                pass
        elif ver == 6:
            if self._ok(self.lib.ADL2_Overdrive6_Temperature_Get(self.ctx, idx, ctypes.pointer(t))):
                out["temp"] = _milli_c(t.value)
        elif ver == 5:
            tt = Temperature(ctypes.sizeof(Temperature), 0)
            if self._ok(self.lib.ADL2_Overdrive5_Temperature_Get(self.ctx, idx, 0, ctypes.pointer(tt))):
                out["temp"] = _milli_c(tt.iTemperature)
        return out

    def read(self, name=None):
        """Sensors of the AMD GPU called `name` (the Windows adapter name), or of the first AMD GPU; None without one."""
        with self._lock:
            if not self.open() or not self.adapters:
                return None
            want = (name or "").strip().lower()
            hit = next((a for a in self.adapters if want and a[1].lower() == want), None) or (None if want else self.adapters[0])
            if hit is None:
                return None
            try:
                return self._read_index(hit[0])
            except (OSError, AttributeError, ValueError):
                return None

    def cpu_temp(self, names):
        """The processor's temperature as an AMD APU's graphics driver reports it (Ryzen with Radeon graphics), asked
        only of the adapters in `names` (the integrated ones: asking a sleeping dedicated GPU would wake it)."""
        with self._lock:
            if not self.open() or not self.adapters:
                return None
            wanted = {n.strip().lower() for n in names if n}
            for idx, name, _bus in self.adapters:
                if name.lower() not in wanted:
                    continue
                try:
                    r = self._read_index(idx)
                except (OSError, AttributeError, ValueError):
                    r = None
                if r and r.get("cpuTemp") is not None:
                    return r["cpuTemp"]
            return None


def _malloc(n):
    """ADL's allocation callback, for calls that hand back lists (none of the calls above uses it). Memory from the C
    runtime's malloc, as the ADL samples do; ADL leaves freeing it to the caller."""
    try:
        crt = ctypes.CDLL("msvcrt")
        crt.malloc.restype = ctypes.c_void_p  # a 64-bit pointer, not the default int
        crt.malloc.argtypes = [ctypes.c_size_t]
        return crt.malloc(max(1, int(n)))
    except (OSError, AttributeError):
        return None
