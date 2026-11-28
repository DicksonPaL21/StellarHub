"""Weekly report (3.0.0, WP4): once a week, a short summary of what StellarHub did and how the PC's health is trending,
with one useful tip (spec section 4). It replaces Scheduled Tasks' own weekly notification while it is on.

The contract below is frozen by the scaffold (WP0); WP4 writes the bodies. Until then there is never a report, so
nothing changes from 2.x (Scheduled Tasks still sends its weekly notification).

    latest()            -> the last report {id, from, to, lines, health, tip} or None
    dismiss(report_id)  -> bool   (closes it for good; "Don't send weekly reports" is the setting weeklyReport)
    preview()           -> this week so far, same shape as latest(), or None (tests and sample mode)
Not exported: tick() every 10 s on the Scheduled Tasks loop, attach(**hooks) at start. A new report is announced with
SH.emit('weekly', {kind: 'ready', id}) when the window is on screen, or notify(..., on_click=open_sheet) when hidden."""
from .. import settings

EXPORTS = {"latest", "dismiss", "preview"}
JOBS = set()

_hooks = {}


def attach(**hooks):
    """Called once by app.py: emit(event, data) to every window, notify(text, title, on_click), is_shown(),
    open_sheet(kind). Isolated test copies never report."""
    _hooks.update(hooks)


def enabled():
    return settings.weekly_report_on(settings.read())


def tick():
    """Every 10 s on the Scheduled Tasks thread: is a report due?"""
    return None


def latest():
    return None


def dismiss(report_id=None):
    return False


def preview():
    return None
