"""The Windows event log read inside this process (wevtapi.dll through ctypes): no PowerShell, no new process.

    count(channel, xpath, cap=5000) -> how many events match (stops counting at cap)
    first_xml(channel, xpath, newest=True) -> the XML of the newest (or oldest) matching event, or None
    times(channel, xpath, cap=500) -> the matching events' times (epoch seconds), newest first

Used by Health over time (engine/health.py) once a day: crashes, blue screens, disk and hardware errors in the
System log, and Windows' own boot time (Diagnostics-Performance event 100, readable as administrator). A bad XPath or
a channel that does not exist raises OSError; a channel that is there but denied to this user also raises (the
caller decides what it means)."""
import ctypes
import re
from ctypes import wintypes

_EvtQueryChannelPath = 0x1
_EvtQueryForwardDirection = 0x100
_EvtQueryReverseDirection = 0x200
_EvtRenderEventXml = 1
_ERROR_NO_MORE_ITEMS = 259
_ERROR_INSUFFICIENT_BUFFER = 122
_BATCH = 64

_api = None


def _wevt():
    global _api
    if _api is None:
        w = ctypes.WinDLL("wevtapi", use_last_error=True)
        H = ctypes.c_void_p
        w.EvtQuery.restype = H
        w.EvtQuery.argtypes = [H, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD]
        w.EvtNext.restype = wintypes.BOOL
        w.EvtNext.argtypes = [H, wintypes.DWORD, ctypes.POINTER(H), wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
        w.EvtRender.restype = wintypes.BOOL
        w.EvtRender.argtypes = [H, H, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD),
                                ctypes.POINTER(wintypes.DWORD)]
        w.EvtClose.restype = wintypes.BOOL
        w.EvtClose.argtypes = [H]
        _api = w
    return _api


def _query(channel, xpath, reverse=False):
    w = _wevt()
    flags = _EvtQueryChannelPath | (_EvtQueryReverseDirection if reverse else _EvtQueryForwardDirection)
    h = w.EvtQuery(None, channel, xpath, flags)
    if not h:
        err = ctypes.get_last_error()
        raise OSError(err, f"EvtQuery failed ({err}) on {channel}")
    return h


def _each(h, cap):
    """Event handles of the query h, at most cap; each one is closed after the caller is done with it."""
    w = _wevt()
    arr = (ctypes.c_void_p * _BATCH)()
    got = wintypes.DWORD()
    seen = 0
    while seen < cap:
        if not w.EvtNext(h, min(_BATCH, cap - seen), arr, 2000, 0, ctypes.byref(got)):
            err = ctypes.get_last_error()
            if err == _ERROR_NO_MORE_ITEMS:
                return
            raise OSError(err, f"EvtNext failed ({err})")
        for i in range(got.value):
            try:
                yield arr[i]
            finally:
                w.EvtClose(arr[i])
        seen += got.value


def count(channel, xpath, cap=5000):
    """How many events of channel match xpath (an event-log XPath like '*[System[EventID=41]]'), at most cap."""
    h = _query(channel, xpath)
    try:
        return sum(1 for _ in _each(h, cap))
    finally:
        _wevt().EvtClose(h)


def _xml(ev):
    w = _wevt()
    used, props = wintypes.DWORD(), wintypes.DWORD()
    if not w.EvtRender(None, ev, _EvtRenderEventXml, 0, None, ctypes.byref(used), ctypes.byref(props)):
        if ctypes.get_last_error() != _ERROR_INSUFFICIENT_BUFFER:
            return None
    buf = ctypes.create_unicode_buffer(used.value // 2 + 1)
    if not w.EvtRender(None, ev, _EvtRenderEventXml, ctypes.sizeof(buf), buf, ctypes.byref(used), ctypes.byref(props)):
        return None
    return buf.value


def first_xml(channel, xpath, newest=True):
    """The XML text of the newest (or the oldest) event that matches, or None."""
    h = _query(channel, xpath, reverse=newest)
    try:
        for ev in _each(h, 1):
            return _xml(ev)
        return None
    finally:
        _wevt().EvtClose(h)


_TIME = re.compile(r"<TimeCreated SystemTime=['\"](\d{4})-(\d\d)-(\d\d)T(\d\d):(\d\d):(\d\d)")


def times(channel, xpath, cap=500):
    """The times (epoch seconds, UTC) of the matching events, newest first, at most cap."""
    import calendar
    h = _query(channel, xpath, reverse=True)
    out = []
    try:
        for ev in _each(h, cap):
            m = _TIME.search(_xml(ev) or "")
            if m:
                out.append(calendar.timegm(tuple(int(x) for x in m.groups()) + (0, 0, 0)))
    finally:
        _wevt().EvtClose(h)
    return out


def since_ms(ms):
    """The XPath condition 'in the last ms milliseconds' (to put inside System[...])."""
    return f"TimeCreated[timediff(@SystemTime) <= {int(max(1, ms))}]"


def data(xml, name):
    """The text of <Data Name="name"> in an event's XML, or None."""
    m = re.search(r"<Data Name=['\"]" + re.escape(name) + r"['\"]>([^<]*)</Data>", xml or "")
    return m.group(1) if m else None
