"""Health over time (3.0.0, WP2): a few numbers a day about this PC's health, kept only on this PC, and the plain words
that say whether something is slowly getting worse (spec section 2).

The contract below is frozen by the scaffold (WP0); WP2 writes the bodies. Until then everything answers "nothing
recorded yet", so Home's System health card and Settings behave as in 2.x.

    summary(range="30d"|"1y") -> {days, since, rows: [{id, icon, title, value, level, text, spark, action}], alert}
    alert()      -> {id, level, chip, text} or None   (at most one chip on the card)
    ack(rule_id) -> bool                              ("Got it")
    clear()      -> bool                              (Settings > Data > Health history > Clear)
    status()     -> {enabled, days, bytes}
Not exported (the app calls them): feed(sample) for every telemetry sample (O(1)), tick() every 10 s on the Scheduled
Tasks loop (also while hidden in the tray), headline(days) for the weekly report, attach(**hooks) at start."""
from .. import config, settings

EXPORTS = {"summary", "alert", "ack", "clear", "status"}
JOBS = set()

RANGES = ("30d", "1y")
_hooks = {}


def attach(**hooks):
    """Called once by app.py: emit(event, data) to every window, notify(text, title, on_click), is_shown(),
    open_sheet(kind). Isolated test copies never record (config.ISOLATED)."""
    _hooks.update(hooks)


def feed(sample):
    """One telemetry sample (the dict the UI gets): adds to the current minute. Must stay O(1) and never raise."""
    return None


def tick():
    """Every 10 s on the Scheduled Tasks thread: tray minutes, the daily snapshot, the day close."""
    return None


def summary(range="30d"):  # noqa: A002  (the UI's name for it)
    """The history sheet, and the weekly report's health part: nothing recorded yet."""
    return {"days": 0, "since": None, "range": range if range in RANGES else "30d", "rows": [], "alert": None}


def alert():
    """The one trend worth a chip on Home's card, or None."""
    return None


def ack(rule_id=None):
    """Got it: hides that rule's chip until it worsens. False: no such alert."""
    return False


def clear():
    """Deletes the recorded history (the folder <data>/health). True when there is nothing left."""
    return True


def status():
    """For Settings > Data: whether it records and how much it keeps."""
    return {"enabled": settings.health_history_on(settings.read()) and not config.ISOLATED, "days": 0, "bytes": 0}


def headline(days=7):
    """{level, text} for the weekly report ("Health: steady."), or None while there is no data."""
    return None
